#!/usr/bin/env python3
"""Install the independent Cockpit package, or stage the exact files off-device."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import settings


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def preflight(config):
    if os.geteuid() != 0 or not settings.hardware_supported():
        raise RuntimeError('Run as root on a WD My Cloud Gen 1; use --stage for any other system.')
    release = dict(x.split('=', 1) for x in Path('/etc/os-release').read_text().splitlines() if '=' in x)
    if release.get('ID', '').strip('"') != 'debian' or release.get('VERSION_ID','').strip('"') != '13':
        raise RuntimeError('Debian 13 is required.')
    disk = Path(config['disk']).resolve(strict=True)
    mounted = output('findmnt', '-n', '-o', 'SOURCE,FSTYPE', '--mountpoint', config['data_mount']).split()
    if len(mounted) != 2 or mounted[1] != 'ext4':
        raise RuntimeError('Mount the existing ext4 data partition first.')
    if output('lsblk', '-ndo', 'PKNAME', mounted[0]) != disk.name or output('lsblk', '-ndo', 'TRAN', str(disk)) != 'sata':
        raise RuntimeError('Configured disk is not the SATA device hosting the archive.')
    if not Path(settings.public_path(config)).is_dir():
        raise RuntimeError('The archive must contain shares/Public. Create or migrate it separately.')
    for command in ('cockpit-bridge', 'smbd', 'testparm', 'net', 'nft', 'smartctl', 'minidlnad', 'systemctl'):
        if not shutil.which(command):
            raise RuntimeError(f'Install the required Debian packages first: {command} missing.')


def write(path, contents, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != contents:
        raise RuntimeError(f'Existing file differs: {path}. Back it up and review the update manually.')
    path.write_bytes(contents)
    path.chmod(mode)


def install(config, destination):
    files = {
        '/etc/wd-home-nas/config.json': (json.dumps(config, indent=2).encode()+b'\n', 0o600),
        '/usr/local/sbin/wd-home-nas': (b'#!/bin/sh\nexec /usr/bin/python3 /usr/local/lib/wd-home-nas/wd-home-nas.py "$@"\n', 0o755),
        '/usr/local/sbin/wd-netbird-run': ((ROOT/'scripts/wd-netbird-run.sh').read_bytes(), 0o755),
        '/etc/systemd/system/wd-netbird.service': ((ROOT/'config/wd-netbird.service').read_bytes(), 0o644),
    }
    for src in (ROOT/'src').glob('*.py'):
        files['/usr/local/lib/wd-home-nas/'+src.name] = (src.read_bytes(), 0o644)
    for src in (ROOT/'cockpit').iterdir():
        if src.is_file():
            files['/usr/local/share/cockpit/home-nas/'+src.name] = (src.read_bytes(), 0o644)
    for name, (data, mode) in files.items():
        target = destination / name.lstrip('/')
        if target.exists() and target.read_bytes() != data:
            raise RuntimeError(f'Existing file differs: {target}. No files copied.')
    for name, (data, mode) in files.items():
        write(destination / name.lstrip('/'), data, mode)
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--stage', type=Path, help='Copy installation files into a new empty directory, without touching the host.')
    mode.add_argument('--apply', action='store_true', help='Install on a supported running NAS.')
    args = parser.parse_args()
    config = settings.load(args.config)
    if args.stage:
        destination = args.stage.resolve()
        if destination.exists() and any(destination.iterdir()):
            raise RuntimeError('Staging directory must be empty.')
        if destination == Path(destination.anchor):
            raise RuntimeError('Staging at a filesystem root is forbidden.')
    else:
        preflight(config)
        destination = Path('/')
    count = install(config, destination)
    print(f'Installed {count} files. No disk partition or share contents changed.')
    if args.apply:
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        print('Follow docs/INSTALL.md to configure local services and enable Cockpit.')


if __name__ == '__main__':
    main()
