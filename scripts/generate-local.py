#!/usr/bin/env python3
"""Generate reviewable local service configurations, without applying them."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
import settings


def render(config, guest_write=False, vpn_transport=False, wwn=None):
    lan, iface = config['lan'], config['interface']
    public = settings.public_path(config)
    hosts = settings.local_hosts(config)
    samba = f'''[global]
   workgroup = WORKGROUP
   server role = standalone server
   server string = WD Home NAS
   server min protocol = SMB2_10
   disable netbios = yes
   smb ports = 445
   map to guest = Bad User
   restrict anonymous = 0
   hosts allow = {hosts}
   hosts deny = ALL
   load printers = no
   printing = bsd
   printcap name = /dev/null
   disable spoolss = yes
   logging = file
   log file = /var/log/samba/log.%m
   max log size = 1000
   log level = 1
   use sendfile = yes
   aio read size = 0
   aio write size = 1
   strict sync = yes
   vfs objects = catia fruit streams_xattr
   fruit:metadata = stream
   fruit:model = MacSamba
   include = registry
'''
    registry = f'''[Public]
   path = {public}
   read only = {'no' if guest_write else 'yes'}
   guest ok = yes
   browseable = yes
   hosts allow = {hosts}
'''
    transport = f'        iifname "{iface}" udp dport 51820 accept\n' if vpn_transport else ''
    firewall = f'''#!/usr/sbin/nft -f
flush ruleset
table inet filter {{
    chain input {{
        type filter hook input priority filter; policy drop;
        iifname "lo" accept
        iifname "wt-home" drop comment "WD NetBird deny"
        ct state established,related accept
        ct state invalid drop
        iifname "{iface}" ip saddr {lan} tcp dport {{ 22, 445, 5357, 8200, 9090 }} accept
        iifname "{iface}" ip saddr {lan} udp dport {{ 1900, 3702, 5353, 5355 }} accept
        iifname "{iface}" udp sport 67 udp dport 68 accept
        iifname "{iface}" ip saddr {lan} ip protocol icmp accept
        meta l4proto ipv6-icmp accept
{transport}    }}
    chain forward {{ type filter hook forward priority filter; policy drop; }}
    chain output {{ type filter hook output priority filter; policy accept; }}
}}
'''
    minidlna = f'''port=8200
network_interface={iface}
friendly_name=WD Home NAS
media_dir={public}
db_dir={config['data_mount']}/.home-nas/minidlna
log_dir=/var/log
inotify=yes
'''
    mount_guard = f'''[Unit]
RequiresMountsFor={config['data_mount']}
ConditionPathIsMountPoint={config['data_mount']}
'''
    files = {'smb.conf': samba, 'registry.conf': registry, 'nftables.conf': firewall,
             'minidlna.conf': minidlna, 'archive-mount.conf': mount_guard}
    if wwn is not None:
        if not re.fullmatch(r'0x[0-9a-fA-F]+', wwn):
            raise ValueError('Invalid disk WWN. Read ID_WWN with udevadm on the target NAS.')
        files['99-wd-hdd-read-ahead.rules'] = f'ACTION=="add|change", SUBSYSTEM=="block", ENV{{DEVTYPE}}=="disk", ENV{{ID_WWN}}=="{wwn}", ATTR{{queue/read_ahead_kb}}="1024"\n'
    return files


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--guest-write', action='store_true')
    parser.add_argument('--vpn-transport', action='store_true')
    parser.add_argument('--wwn', help='Actual target SATA disk ID_WWN, optional')
    args=parser.parse_args()
    config=settings.load(args.config)
    files=render(config,args.guest_write,args.vpn_transport,args.wwn)
    args.output.mkdir(parents=True,exist_ok=False)
    for name,text in files.items():
        (args.output/name).write_text(text,encoding='utf-8',newline='\n')
    print(f'Generated {len(files)} files; review them before applying.')


if __name__=='__main__': main()
