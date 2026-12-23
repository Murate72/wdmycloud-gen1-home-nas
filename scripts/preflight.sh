#!/bin/sh
# Read-only inventory for an owner planning a migration. Output is private.
set -eu
tr '\000' '\n' </proc/device-tree/compatible | grep -Fxq wdc,mycloud-gen1
printf 'Model: '; tr '\000' '\n' </proc/device-tree/model
printf 'Kernel: '; uname -r
lsblk -o NAME,TYPE,SIZE,FSTYPE,PARTUUID,MOUNTPOINTS,TRAN
findmnt -n -o SOURCE,FSTYPE,OPTIONS /
printf '\nReview this inventory locally; it contains instance-specific disk identities.\n'
