#!/usr/bin/env python3
"""Offline generator for the Gen 1 Barebox slot-6 boot layout. Writes files only."""
import argparse
import hashlib
import re
import struct
from pathlib import Path
import zlib

SLOT_PREFIX = 10 * 1024 * 1024
ENV_SIZE = 1024 * 1024


def validate_partuuid(value):
    if not re.fullmatch(r'(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{2}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})', value):
        raise ValueError('Invalid PARTUUID.')
    return value.lower()


def validate_kernel(data):
    if len(data) < 64 or len(data) >= SLOT_PREFIX:
        raise ValueError('Expected a uImage smaller than the slot prefix.')
    header = struct.unpack('>7I4B32s', data[:64])
    if header[0] != 0x27051956 or len(data) != 64+header[3] or zlib.crc32(data[64:]) != header[6] or zlib.crc32(data[:4]+bytes(4)+data[8:64]) != header[1]:
        raise ValueError('Invalid uImage header, size or CRC.')


def pack(stock, script):
    if len(stock) != ENV_SIZE:
        raise ValueError('Expected the 1 MiB factory environment image.')
    fields = list(struct.unpack('<7I', stock[:28]))
    magic, size, namelen, empty = struct.unpack('<4I', stock[28:44])
    if fields[0] != 0x798fba79 or magic != 0x67a8c78d or namelen != 1 or empty != 0 or not 16 <= fields[3] <= ENV_SIZE-28 or not 0 < size <= fields[3]-16:
        raise ValueError('Unsupported Barebox environment layout.')
    if zlib.crc32(stock[:24]) != fields[6] or zlib.crc32(stock[28:28+fields[3]]) != fields[2]:
        raise ValueError('Original environment CRC mismatch.')
    def encode(content):
        body = struct.pack('<4I', magic, len(content), namelen, empty)+content+bytes((-len(content))%4)
        updated = fields[:]
        updated[2], updated[3] = zlib.crc32(body), len(body)
        head = struct.pack('<6I', *updated[:6])
        result = head+struct.pack('<I', zlib.crc32(head))+body
        if len(result) > len(stock): raise ValueError('New environment is too large.')
        return result+stock[len(result):]
    if encode(stock[44:44+size]) != stock:
        raise ValueError('Original environment cannot be reproduced exactly.')
    return encode(script)


def boot_args(root, marker):
    root = validate_partuuid(root)
    return ('bootargs="console=ttyS0,115200n8 rdinit=/init raid=noautodetect panic=15"\n'
            f'bootargs="$bootargs root=PARTUUID={root} rootfstype=ext4 rw rootwait=30"\n'
            'bootargs="$bootargs mac_addr=$eth0.ethaddr"\n'
            f'bootargs="$bootargs model=$model serial=$serial board_test=$board_test wd_autoboot={marker}"\n')


def generate(kernel, stock, redundant, root, recovery):
    validate_kernel(kernel)
    if stock != redundant[:len(stock)]: raise ValueError('Factory boot environments do not match.')
    probe = '#!/bin/sh\naddpart /dev/mem 16M@0x3008000(uImage)\ntftp uImage /dev/mem.uImage\n'+boot_args(root,'hdd-probe')+'led s y\nbootm /dev/mem.uImage\n'
    script = ('#!/bin/sh\naddpart /dev/mem 16M@0x3008000(uImage)\nbtn_status=0\nget_button_status\n'
              'sata\nsatapart 0x3008000 6 0x5000\nsata stop\n'+boot_args(root,'hdd-slot6')+'bootm /dev/mem.uImage\n'
              'tftp uImage /dev/mem.uImage\n'+boot_args(recovery,'hdd-network-recovery')+'bootm /dev/mem.uImage\n')
    return {'startup.sh':probe.encode('ascii'),'boot.sh':script.encode('ascii'),
            'sda7-hdd.img':pack(stock,script.encode('ascii')),'sda6-prefix.img':kernel.ljust(SLOT_PREFIX,b'\0')}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('kernel','stock-env','redundant-env','output'): p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--root-partuuid',required=True);p.add_argument('--recovery-partuuid',required=True)
    a=p.parse_args()
    files=generate(a.kernel.read_bytes(),a.stock_env.read_bytes(),a.redundant_env.read_bytes(),a.root_partuuid,a.recovery_partuuid)
    a.output.mkdir(parents=True,exist_ok=False)
    for name,data in files.items(): (a.output/name).write_bytes(data)
    (a.output/'SHA256SUMS').write_text(''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name,data in files.items()),encoding='ascii')
    print('Generated offline images. No block device was opened or written.')


if __name__=='__main__': main()
