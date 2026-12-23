# WD My Cloud Gen 1 Home NAS

Give the first-generation, single-bay WD My Cloud a second life with Debian 13, a lightweight home-focused Cockpit dashboard, modern SMB, DLNA and optional NetBird remote file access.

This is a community project for the **Gen 1 hardware (WDBCTL…-00, LS1024A / Comcerto 2000, ARMv7, 256 MB RAM)**. Gen 2 and other My Cloud variants are outside the supported scope. If you are looking for a WD My Cloud OS 3 replacement or a self-hosted NAS for retired hardware such as the WDBCTL0030HWT-00, this project extends the existing Debian port, with a tested-on-hardware deployment design, a portable installer for an already-booted Debian system, configuration generators and recovery tools.

## What it provides

- A small Cockpit dashboard: disk health, memory and filesystem cache, service state, SMB shares, media settings and power controls.
- Samba 2/3 with tuned sequential file reads, Apple-compatible metadata and configurable household shares.
- MiniDLNA for TV and media players, Avahi and Windows network discovery through Debian packages.
- Optional file browsing and account administration through standard Cockpit modules.
- Optional NetBird Cloud access, restricted to SMB. Each device is approved individually and each share retains its Samba ACL and authentication.
- A UDP checksum-offload fix for the PFE driver, a guarded low-memory NetBird runner, and an offline Barebox boot-environment generator.

## Screenshots

The English Home NAS dashboard is a lightweight Cockpit extension. These screenshots were captured from the actual web interface using synthetic example data.

### Overview

![Home NAS Cockpit dashboard showing storage, SMART health, RAM, service status and Gigabit Ethernet](docs/screenshots/overview.jpg)

### Remote access

![NetBird remote SMB access in Cockpit, with user-to-Samba mapping, share permissions and per-device approval](docs/screenshots/remote-access.jpg)

<details>
<summary>More screenshots: SMB network shares, DLNA and system administration</summary>

### Shares

![Samba SMB 2 and SMB 3 network shares with guest and authenticated access](docs/screenshots/shares.jpg)

### DLNA media server

![MiniDLNA media server settings, media directories and service controls](docs/screenshots/media.jpg)

### System

![NAS uptime, SATA system device, restart, shutdown and Cockpit administration controls](docs/screenshots/system.jpg)

</details>

## Installation

1. Check [hardware and migration](docs/MIGRATION.md) before touching any system or boot partition.
2. Boot Debian 13 armhf on the correct Gen 1 device and mount the existing ext4 archive.
3. Follow [the local installation guide](docs/INSTALL.md) for packages, the dashboard, service configuration, file permissions and persistent read-ahead tuning.
4. Optionally follow [remote access](docs/NETBIRD.md) for the PFE patch, NetBird setup and peer approvals.
5. Run the [verification checklist](docs/TESTING.md), including a reboot and sequential read comparison.

The installer in this repository installs only application and service files into an existing Debian system. It refuses other hardware and an unmounted archive. It does not partition, format or flash anything. The offline boot generator writes files, not block devices. Migration from stock WD firmware requires verified backups and a recovery route.

## Measured performance

One original 3 TB SATA HDD and 1 Gbit/s Ethernet, on Gen 1 running Debian 13 armhf. Single-client sequential Windows SMB 3.1.1 reads, using the existing media archive without modifying files:

| Test | Throughput |
| --- | ---: |
| Direct sequential HDD reads | 106–119 MB/s |
| SMB before tuning | 30.2 MB/s |
| SMB, synchronous reads + sendfile, 1 MiB read-ahead (256 MiB samples) | 54.3 MB/s |
| SMB, sustained 512 MiB samples | 49–51 MB/s |
| SMB after reboot and settling | 48–50 MB/s |
| DLNA after reboot | 60 MB/s |

See [test methods, limitations and negative results](docs/TESTING.md). NetBird userspace mode was selected because testing kernel WireGuard caused loss of Ethernet and an automatic reboot on this board. Results vary with disk layout, clients, signing, firmware and network.

## Architecture

```text
LAN clients                  Approved NetBird peers
     |                            |
     | SMB / DLNA                 | NetBird (SMB only)
     +------------+---------------+
                  |
       nftables + Samba ACLs
                  |
       Debian 13 on WD Gen 1
        |        |        |
      Samba   MiniDLNA  Cockpit (LAN administration)
        |        |
      ext4 archive on SATA HDD
```

No separate always-on PC is required after a successful supported boot setup. A second physical Gen 1 unit has not been available for independent hardware installation testing. Review the limitations before using this with irreplaceable data.

## Source and licensing

This project builds on [frebergguru/wdmycloud-gen1-debian](https://github.com/frebergguru/wdmycloud-gen1-debian) (MIT) and [symops/MCG1-6.18](https://github.com/symops/MCG1-6.18) (Linux kernel). The original copyright notice is retained in [LICENSE](LICENSE). Project scripts and documentation are provided under MIT; the derivative kernel patch is GPL-2.0-only, consistent with the Linux kernel. Debian, Cockpit, Samba, MiniDLNA, NetBird and other dependencies retain their respective licenses and are installed from their own distribution sources.

Configurations, credentials, private keys, boot images, filesystem backups and instance logs are deliberately excluded from this source repository.
