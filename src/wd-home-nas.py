#!/usr/bin/python3
"""Privileged Cockpit helper for a locally administered WD My Cloud Gen 1."""
import configparser
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import settings

SAMBA = Path('/etc/samba/smb.conf')
FIREWALL = Path('/etc/nftables.conf')
DLNA = Path('/etc/minidlna.conf')
SMART_CACHE = Path('/run/wd-home-nas-smart.json')
CONFIG = None


def run(*args, check=True, timeout=10):
    result = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f'{args[0]} failed')
    return result.stdout.strip()


def read_json(*args, default=None):
    try:
        return json.loads(run(*args, check=False))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return default


def read_text(path):
    return Path(path).read_text(encoding='utf-8', errors='replace')


def atomic_write(path, value, owner=None):
    path = Path(path)
    old = path.stat() if path.exists() else None
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.wd-nas-', delete=False) as file:
        temp = Path(file.name)
        file.write(value)
        file.flush()
        if old:
            os.fchmod(file.fileno(), old.st_mode & 0o777)
        if owner is not None:
            os.fchown(file.fileno(), *owner)
        elif old:
            os.fchown(file.fileno(), old.st_uid, old.st_gid)
        os.fsync(file.fileno())
    try:
        os.replace(temp, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def check_config(command, value):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as file:
        file.write(value)
        file.flush()
        run(*command, file.name, timeout=20)


def require_archive():
    mount = CONFIG['data_mount']
    if not run('findmnt', '-n', '-o', 'SOURCE', '--mountpoint', mount, check=False):
        raise RuntimeError('The archive is not mounted; refusing to use directories on the system disk.')
    return Path(mount)


def usage(path):
    st = os.statvfs(path)
    return {'total': st.f_blocks * st.f_frsize, 'used': (st.f_blocks - st.f_bfree) * st.f_frsize,
            'free': st.f_bavail * st.f_frsize}


def smart_status():
    now = time.monotonic()
    try:
        cached = json.loads(read_text(SMART_CACHE))
        age = now - cached['at']
        if 0 <= age < 120:
            return dict(cached['disk'], smart_age=int(age))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    smart = read_json('smartctl', '-j', '-n', 'standby', '-H', '-A', CONFIG['disk'], default={}) or {}
    disk = {'healthy': smart.get('smart_status', {}).get('passed'),
            'temperature': smart.get('temperature', {}).get('current'),
            'hours': smart.get('power_on_time', {}).get('hours'),
            'model': smart.get('model_name') or run('lsblk', '-dn', '-o', 'MODEL', CONFIG['disk'], check=False)}
    atomic_write(SMART_CACHE, json.dumps({'at': now, 'disk': disk}))
    return dict(disk, smart_age=0)


def service_states():
    names = ('smbd', 'minidlna', 'chrony', 'wd-netbird', 'avahi-daemon', 'wsdd2')
    output = run('systemctl', 'show', '-p', 'Id', '-p', 'ActiveState', *(n+'.service' for n in names), check=False)
    states = {name: 'unknown' for name in names}
    for block in output.split('\n\n'):
        fields = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
        name = fields.get('Id', '').removesuffix('.service')
        if name in states:
            states[name] = fields.get('ActiveState', 'unknown')
    return states


def dlna_settings():
    result = {'name': 'WD My Cloud', 'dirs': []}
    public = Path(settings.public_path(CONFIG))
    for line in read_text(DLNA).splitlines():
        if line.startswith('friendly_name='):
            result['name'] = line.split('=', 1)[1]
        elif line.startswith('media_dir='):
            path = Path(line.split('=', 1)[1])
            if path.is_relative_to(public):
                result['dirs'].append(str(path.relative_to(public)))
    return result


def media_counts():
    try:
        with urllib.request.urlopen('http://127.0.0.1:8200/', timeout=2) as response:
            html = response.read(65536).decode('utf-8', 'replace')
        return dict(re.findall(r'(Audio files|Video files|Image files)\s*</td>\s*<td[^>]*>\s*(\d+)', html, re.I))
    except OSError:
        return {}


def dlna_save(name, folders):
    require_archive()
    if not name.strip() or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError('Enter a media server name of 1–80 characters.')
    public = Path(settings.public_path(CONFIG)).resolve(strict=True)
    paths = []
    for line in folders.splitlines():
        folder = Path(line.strip())
        if not line.strip():
            continue
        if folder.is_absolute() or '..' in folder.parts:
            raise ValueError('Use relative paths within Public.')
        path = (public / folder).resolve(strict=True)
        if not path.is_dir() or not path.is_relative_to(public):
            raise ValueError('Choose an existing directory within Public.')
        if path not in paths:
            paths.append(path)
    if not paths:
        raise ValueError('Add at least one media directory. A dot means all of Public.')
    old = read_text(DLNA)
    lines = [line for line in old.splitlines() if not line.startswith(('friendly_name=', 'media_dir='))]
    atomic_write(DLNA, '\n'.join(lines + ['friendly_name=' + name.strip()] + ['media_dir=' + str(p) for p in paths]) + '\n')
    try:
        run('systemctl', 'try-restart', 'minidlna', timeout=30)
    except Exception:
        atomic_write(DLNA, old)
        run('systemctl', 'try-restart', 'minidlna', timeout=30)
        raise


def share_status():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(run('net', 'conf', 'list', timeout=20))
    return [{'name': name, 'guest': parser[name].get('guest ok', 'no') == 'yes',
             'users': parser[name].get('valid users', ''), 'readonly': parser[name].get('read only', 'yes') == 'yes'}
            for name in parser.sections() if name.lower() != 'global']


def overview():
    mounted = bool(run('findmnt', '-n', '-o', 'SOURCE', '--mountpoint', CONFIG['data_mount'], check=False))
    disk = {'mounted': mounted}
    if mounted:
        disk.update(usage(CONFIG['data_mount']))
    memory = dict(re.findall(r'^(\w+):\s+(\d+)\s+kB', read_text('/proc/meminfo'), re.M))
    try:
        ethernet = read_text('/sys/class/net/' + CONFIG['interface'] + '/speed').strip()
    except OSError:
        ethernet = None
    addresses = read_json('ip', '-j', '-4', 'addr', 'show', 'dev', CONFIG['interface'], default=[]) or []
    lan_ip = next((a['local'] for item in addresses for a in item.get('addr_info', []) if a.get('scope') == 'global'), '')
    return {'disk': disk, 'memory': {'total': int(memory['MemTotal'])*1024,
            'available': int(memory['MemAvailable'])*1024,
            'file_cache': max(0, int(memory.get('Cached', 0))-int(memory.get('Shmem', 0)))*1024},
            'host': os.uname().nodename, 'lan_ip': lan_ip, 'ethernet': ethernet,
            'uptime': int(float(read_text('/proc/uptime').split()[0])), 'system_disk': run('findmnt', '-no', 'SOURCE', '/'),
            'shares_dir': str(Path(CONFIG['data_mount'])/'shares'), 'services': service_states(),
            'netbird_configured': bool(CONFIG.get('netbird'))}


def change(action, args):
    if action.startswith('netbird-'):
        require_archive()
        import wd_netbird_access as nb
        nb.configure(CONFIG)
        nb.change(action, args, sys.modules[__name__])
    elif action == 'power' and len(args) == 1 and args[0] in ('reboot', 'poweroff'):
        sessions = read_json('smbstatus', '--json', default=None)
        if not isinstance(sessions, dict) or 'open_files' not in sessions:
            raise RuntimeError('Unable to verify SMB sessions; use the system administration page.')
        if sessions['open_files']:
            raise RuntimeError('Close open SMB files before changing power state.')
        run('systemctl', '--no-block', args[0])
    elif action == 'dlna-save' and len(args) == 2:
        dlna_save(*args)
    elif action == 'dlna-service' and len(args) == 1 and args[0] in ('start', 'stop', 'restart'):
        if args[0] != 'stop':
            require_archive()
        run('systemctl', args[0], 'minidlna', timeout=30)
    else:
        raise ValueError('Unknown command.')


def main():
    global CONFIG
    if os.geteuid() != 0 or not settings.hardware_supported():
        raise RuntimeError('Root privileges on a WD My Cloud Gen 1 are required.')
    CONFIG = settings.load()
    action, *args = sys.argv[1:]
    reads = {'overview': overview, 'smart': smart_status, 'media-counts': media_counts,
             'dlna-settings': dlna_settings, 'shares': share_status}
    if action == 'netbird-status':
        require_archive()
        import wd_netbird_access as nb
        nb.configure(CONFIG)
        print(json.dumps(nb.status(sys.modules[__name__])))
    elif action in reads and not args:
        print(json.dumps(reads[action]()))
    else:
        with open('/run/wd-home-nas.lock', 'w', encoding='utf-8') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            change(action, args)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
