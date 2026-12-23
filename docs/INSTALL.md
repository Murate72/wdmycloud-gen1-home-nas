# Install the home NAS extension

## Prerequisites

- A single-bay **Gen 1** WD My Cloud with device-tree compatibility `wdc,mycloud-gen1`, Debian 13 armhf, and SSH or console access as root.
- A healthy, already-mounted ext4 archive containing `shares/Public`. The original Debian port normally mounts it at `/srv/data`. A different mount is supported through configuration.
- A readable independent backup of irreplaceable data and the original system/boot partitions before any migration. Keep a console or disk-out recovery route if changing network or boot settings.

On a fresh Debian system, install the dependencies from the distribution (no desktop packages needed):

```sh
sudo apt update
sudo apt install --no-install-recommends python3 samba samba-common-bin \
  cockpit-ws cockpit-bridge cockpit-system nftables smartmontools \
  minidlna avahi-daemon wsdd2 chrony iproute2 iputils-ping acl ca-certificates
```

Use a regular administrator with a strong local password and sudo privileges. Cockpit uses the operating system's normal authentication and asks for administrative access where required. Never reuse the factory credentials or expose Cockpit to the public Internet.

## 1. Identify the target configuration

From the cloned project directory:

```sh
cd wdmycloud-gen1-home-nas
sudo sh scripts/preflight.sh
ip -4 addr show
ls -l /dev/disk/by-id/
findmnt -n -o SOURCE,FSTYPE --mountpoint /srv/data
cp config/example.json local-config.json
```

Edit `local-config.json`: set the actual RFC 1918 LAN subnet, LAN interface, mounted archive path and the whole SATA disk's stable `/dev/disk/by-id/` link. Do not use a partition link for `disk`. The example uses a fictional network and disk placeholder; do not copy those values as-is. Keep `netbird` null until remote access is configured. Keep this file off Git.

To test the exact installation file layout on another computer without root rights:

```sh
python3 scripts/install.py --config config/example.json --stage /tmp/wd-home-nas-stage
python3 scripts/generate-local.py --config config/example.json --output /tmp/wd-home-nas-generated
```

On the actual NAS only:

```sh
sudo python3 scripts/install.py --config local-config.json --apply
```

It checks the device tree, Debian version, SATA disk relationship and mounted ext4 archive. Files are installed under `/usr/local/lib/wd-home-nas`, `/usr/local/sbin`, `/usr/local/share/cockpit/home-nas` and `/etc/wd-home-nas`. It refuses to overwrite a differing existing file. An identical reinstall is safe.

## 2. Generate and review the service configurations

This step is intended for a dedicated home NAS and does not apply anything automatically. It changes the design of the firewall and share registry when you later apply the files. The generator never copies data or modifies the archive. Existing Samba shares and users must be reviewed first.

```sh
sudo python3 scripts/generate-local.py --config local-config.json --output /root/wd-home-nas-generated
sudo testparm -s /root/wd-home-nas-generated/smb.conf
sudo nft -c -f /root/wd-home-nas-generated/nftables.conf
sudo net conf list
```

If you explicitly want guest write access to Public, add `--guest-write` when generating. The default is guest read-only. Guest access depends on the receiving client's SMB security policy; modern Windows may reject guest authentication. Keep authenticated Samba accounts for personal shares. The generated `registry.conf` contains only Public, and importing it replaces registry share definitions; merge any existing desired definitions into it first. Preserve explicit `valid users` and corresponding filesystem ownership/ACLs for private directories. Do not recursively change existing archive ownership without understanding the prior permissions.

With a local console or recovery access available, close all active file transfers and back up service configurations to a new private directory. For example as root:

```sh
backup=$(mktemp -d /root/wd-home-nas-config.XXXXXX)
cp -a /etc/samba/smb.conf /etc/nftables.conf /etc/minidlna.conf "$backup/"
net conf list > "$backup/registry.conf"
```

Review the generated files, then apply the **specific files** (run as root). If other services are in use, merge their needed rules instead of replacing the firewall blindly. The template permits LAN administration and SMB/DLNA; IPv6 administration is intentionally not enabled.

```sh
generated=/root/wd-home-nas-generated
systemctl stop smbd minidlna
install -m 0644 "$generated/smb.conf" /etc/samba/smb.conf
net conf import "$generated/registry.conf"
testparm -s
install -m 0644 "$generated/minidlna.conf" /etc/minidlna.conf
install -m 0644 "$generated/nftables.conf" /etc/nftables.conf
nft -c -f /etc/nftables.conf
```

Create only the new DLNA database directory (set `archive` to the actual configured mount); the existing archive itself stays in place:

```sh
archive=/srv/data   # replace with your own configured mount
install -d -o minidlna -g minidlna -m 0750 "$archive/.home-nas/minidlna"
install -d /etc/systemd/system/smbd.service.d /etc/systemd/system/minidlna.service.d
install -m 0644 "$generated/archive-mount.conf" /etc/systemd/system/smbd.service.d/50-archive.conf
install -m 0644 "$generated/archive-mount.conf" /etc/systemd/system/minidlna.service.d/50-archive.conf
systemctl daemon-reload
systemctl enable --now nftables smbd minidlna avahi-daemon wsdd2 chrony cockpit.socket
systemctl restart nftables smbd minidlna
```

If the new firewall causes a loss of LAN connectivity, restore the saved `nftables.conf` from local console and reload it. If Samba or DLNA fails, restore the corresponding config and registry backup, validate with `testparm`, then restart the affected service. See [recovery](MIGRATION.md).

## 3. Local users, discovery, administration

In Cockpit `https://<NAS-LAN-IP>:9090/`, open **Home NAS** with a normal administrator account. Use the system's trusted certificate setup for HTTPS. Optional `cockpit-files` can be installed from a supported Debian repository (the reference device used `trixie-backports`); the dashboard Files button opens the data-share directory. The optional Samba editor link requires a compatible `file-sharing` Cockpit extension (independently distributed, e.g. [45Drives cockpit-file-sharing](https://github.com/45Drives/cockpit-file-sharing)). The standard Cockpit file manager is an administrative tool and its initial directory is a convenience, not a filesystem security boundary.

Samba itself supports managing shares without these optional UI packages. For a new household account, create a local account and a separate Samba password. For illustration only, `familyuser` and `Family` below are example names; use your actual nonsecret account and folder names.

```sh
sudo useradd -M -s /usr/sbin/nologin familyuser
sudo smbpasswd -a familyuser
sudo net conf addshare Family /srv/data/shares/Family writeable=y guest_ok=n
sudo net conf setparm Family 'valid users' familyuser
sudo net conf setparm Family 'hosts allow' '127.0.0.1 192.168.50.0/24'
sudo smbcontrol all reload-config
```

Replace the path and example subnet before executing. The target directory must already exist and the account must have appropriate POSIX permissions. Configure a new empty directory with the intended owner or grant an explicit ACL on a reviewed existing directory. Avoid `force user = root`. To use remote access, use explicit individual Samba users in `valid users`; the NetBird mapper currently does not infer group-based ACLs.

Windows: `\\<NAS-LAN-IP>\Public`. macOS/iOS: `smb://<NAS-LAN-IP>/Public`. DLNA and Bonjour are local services; use the native client for media. For Windows network discovery use a private LAN profile and SMB2/3.

## 4. Persistent read-ahead tuning

The reference hardware benefited from `aio read size = 0` with `use sendfile = yes` and 1 MiB disk read-ahead. Keep write AIO enabled and the normal thread limit. To persist read-ahead, use the actual whole SATA disk's WWN reported by `udevadm info --query=property --name=<whole-disk>`. Regenerate the files to a different empty directory with `--wwn <actual-ID_WWN>`, review the rule and validate it before installing:

```sh
sudo udevadm verify /root/wd-home-nas-generated-tuned/99-wd-hdd-read-ahead.rules
sudo install -m 0644 /root/wd-home-nas-generated-tuned/99-wd-hdd-read-ahead.rules /etc/udev/rules.d/
sudo udevadm control --reload
```

Use `blockdev --setra 2048 <whole-disk>` to apply 1 MiB immediately (units are 512-byte sectors). Verify `read_ahead_kb` under `/sys/block/<disk>/queue/` now and after reboot. Record the original value before tuning, so it can be restored. If a workload becomes slower, revert the setting and re-measure.
