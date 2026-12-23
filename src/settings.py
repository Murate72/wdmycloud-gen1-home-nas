"""Validated, machine-specific configuration; no instance identity is shipped."""
import ipaddress
import json
import re
from pathlib import Path, PurePosixPath

CONFIG = Path('/etc/wd-home-nas/config.json')
CGNAT = ipaddress.ip_network('100.64.0.0/10')
PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def validated(config):
    lan = ipaddress.ip_network(config['lan'], strict=True)
    if lan.version != 4 or not any(lan.subnet_of(net) for net in PRIVATE):
        raise ValueError('LAN must be a specific RFC 1918 IPv4 subnet.')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', config['interface']):
        raise ValueError('Invalid LAN interface.')
    for key in ('data_mount', 'disk'):
        value = config[key]
        if not isinstance(value, str) or not PurePosixPath(value).is_absolute() or any(c.isspace() for c in value) or '..' in PurePosixPath(value).parts:
            raise ValueError(f'{key} must be an absolute path without whitespace.')
    if not config['disk'].startswith('/dev/') or config['data_mount'] in ('/', '/dev', '/proc', '/sys'):
        raise ValueError('Select the physical disk and a dedicated data mount.')
    nb = config.get('netbird')
    if nb is not None:
        for key in ('nas_id', 'approved_group_id'):
            if not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', nb[key]):
                raise ValueError(f'Invalid NetBird {key}.')
        address = ipaddress.ip_address(nb['nas_ip'])
        if address.version != 4 or address not in CGNAT:
            raise ValueError('NAS NetBird address must be in 100.64.0.0/10.')
        if not isinstance(nb.get('approved_group_name'), str) or not nb['approved_group_name'].strip():
            raise ValueError('Specify the approved-device group name.')
    return config


def load(path=CONFIG):
    return validated(json.loads(Path(path).read_text(encoding='utf-8')))


def hardware_supported(model_file=Path('/proc/device-tree/compatible')):
    try:
        return b'wdc,mycloud-gen1' in model_file.read_bytes().split(b'\0')
    except OSError:
        return False


def public_path(config):
    return PurePosixPath(config['data_mount']) / 'shares' / 'Public'


def local_hosts(config):
    return '127.0.0.1 ' + config['lan']
