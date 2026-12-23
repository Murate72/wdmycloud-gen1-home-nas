# Gen 1 migration and recovery

The extension is for **WD My Cloud Gen 1** (`WDBCTL…-00`, ARMv7, 256 MB RAM). Gen 2 (`-10`) uses different hardware and boot firmware. Do not rely solely on a printed enclosure or a capacity label. Verify `wdc,mycloud-gen1` in the device tree after booting Linux and confirm the disk layout before planning changes.

## Recommended path for a second device

With a spare SATA disk or verified independent full backup, follow the [upstream Debian 13 firmware project](https://github.com/frebergguru/wdmycloud-gen1-debian), including its installation, building and recovery docs. Its author labels the one-shot installer as a candidate not yet exercised on hardware; review its current status before starting. Once a working Debian system is available, mount the data partition and run [INSTALL.md](INSTALL.md). This repo's application installer is independent of whether Debian lives in the upstream RAID system volume or a separately prepared ext4 root.

## Reference hardware migration

The reference device was first booted from USB using a temporary network-loaded kernel. The original SATA disk was kept read-only during early trials. After the boot, system management, SMB and DLNA were established, verified images of the original system and boot partitions were copied to another computer. The root filesystem was migrated to the second original system partition, an ext4 filesystem. The existing data partition (partition 4) was mounted separately and kept intact. The root on the HDD was trial-booted before modifying any boot configuration.

The familiar factory GPT layout has approximately 2 GB system partitions 1/2, swap 3, data 4, and kernel/environment partitions 5–8. On the reference device, the working autonomous boot used the kernel in slot 6 and boot environment in slot 7, preserving the primary factory kernel slot and redundant environment. The subsequent final kernel was 6.18.66 with the PFE UDP checksum patch. It was rebooted successfully with the USB device removed. This describes a result on one device; it is not a universal flash recipe for arbitrary disks or GPT layouts.

### Offline boot-image generator

`scripts/build-boot-environment.py` adapts the tested Barebox packing algorithm to target-specific inputs. It validates the uImage length and CRC, the original environment length, both original CRCs, and the matching redundant factory environment. It then builds a network trial script, permanent slot-6 script, padded kernel prefix and new environment image, along with SHA-256 digests. It opens only supplied files and does not write to a device.

```sh
python3 scripts/build-boot-environment.py \
  --kernel recovery-work/uImage \
  --stock-env recovery-work/original-p7.img \
  --redundant-env recovery-work/original-p8.img \
  --root-partuuid <YOUR_HDD_ROOT_PARTUUID> \
  --recovery-partuuid <YOUR_USB_RECOVERY_PARTUUID> \
  --output recovery-work/generated
```

Replace angle-bracket values with the verified PARTUUIDs of the target device. Keep `recovery-work` and generated images private and off Git. The input uImage must already include the target-compatible kernel/DTB and initramfs; an initramfs that uses target-specific partition identifiers must be rebuilt for this device. Do not flash a kernel image from a different device or use the factory image as the prepared patched kernel. See [the upstream kernel repo](https://github.com/symops/MCG1-6.18) for hardware support and build context.

The generator's `startup.sh` is for a controlled Barebox/TFTP test. Boot it temporarily with the intended root and verify the actual root mount, data mount, SSH, services and disk protections. The permanent `boot.sh` first attempts slot 6, then a network recovery kernel if Barebox itself returns from a failed boot. A kernel hang does not necessarily return to Barebox. Maintain independently tested recovery media or serial access.

## Backup and recovery boundary

No partition writer is included in the release. Before any destructive system migration, inventory the target with `scripts/preflight.sh`, read original partitions to an independent disk, verify sizes and SHA-256, and test the restoration path. The data partition must never be formatted as part of installing this extension. A backup of the boot/system partitions is not a backup of the archive. Avoid experimenting on the only copy of irreplaceable data.

For factory and network recovery use the upstream [RECOVERY.md](https://github.com/frebergguru/wdmycloud-gen1-debian/blob/main/docs/RECOVERY.md) and the device's own saved sector images. If the normal kernel cannot boot, the appropriate recovery route depends on which boot stage has failed; serial console or removal of the SATA disk may be necessary. Do not flash SPI or run generic commands intended for Gen 2. Preserve original partition identities and boot images privately.

For application recovery after a service configuration change, restore the saved Samba, firewall, DLNA and registry files. Validate with `testparm` and `nft -c -f`; restart only the affected services. For read-ahead rollback, remove the generated WWN-specific udev rule and restore the previously measured `read_ahead_kb`. Reboot only after confirming the new configuration can start with the archive mounted.
