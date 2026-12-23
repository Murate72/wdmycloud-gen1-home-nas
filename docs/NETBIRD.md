# Remote file access with NetBird

Remote access is optional. This project uses a dedicated NetBird Cloud account/network with device approval and Samba authentication. The NAS initiates outbound connections; no router TCP port forwarding is needed. Keep Cockpit, SSH and DLNA in the LAN. The overlay uses SMB TCP 445 only.

## 1. Kernel and safety guard

The reference setup ran a 6.18.66 kernel from [symops/MCG1-6.18](https://github.com/symops/MCG1-6.18), pinned commit `11cc9c25b784afe8a7481ffd220103190fdcac21`. UDP TX checksum offload caused intermittent complete loss of Ethernet before the fix. The supplied [PFE patch](../patches/pfe-udp-checksum.patch) withdraws checksum-offload features for UDP partial-checksum packets while leaving TCP offload enabled. It must be applied and tested against the exact compatible kernel, not an arbitrary kernel version. From a clean clone of that pinned source on a build host:

```sh
git checkout 11cc9c25b784afe8a7481ffd220103190fdcac21
git apply --check /path/to/wdmycloud-gen1-home-nas/patches/pfe-udp-checksum.patch
git apply /path/to/wdmycloud-gen1-home-nas/patches/pfe-udp-checksum.patch
```

Use the upstream kernel build procedure for ARM, keeping the actual target configuration and required initramfs/DTB. Trial-boot the result, test sustained TCP and UDP traffic, and verify the original recovery kernel before committing it to the HDD. The patch itself is not an installer and this repo does not distribute a private kernel image. The temporary `ethtool` workaround that disabled TX checksum offload was useful during diagnosis, but the stable reference deployment uses the targeted kernel patch instead.

In a separate kernel WireGuard experiment, Ethernet became unavailable and the device automatically rebooted; the exact cause was not captured. The provided runner deliberately selects **userspace WireGuard**, limits Go memory and CPU usage, and stops on low available memory or repeated gateway failures. It requires a locally recorded verified kernel build and an nftables default-deny overlay rule. Do not create the kernel marker merely to bypass these checks.

## 2. Prepare your dedicated Cloud network

In [NetBird Central](https://app.netbird.io/) create two empty groups, one for the NAS and one for approved client devices. Configure a policy from the approved group to the NAS-only group, TCP destination port 445. Remove any permissive default All-to-All policy in this dedicated network. Never add the NAS to the client-device group. Do not alter an existing business network for this project.

Create a short-lived one-use setup key for the NAS and direct it to the NAS-only group. Obtain NetBird's official Linux ARM binary for the version you test. Reference version: [v0.85.2](https://github.com/netbirdio/netbird/releases/tag/v0.85.2), `linux_armv6` artifact compatible with the board's ARMv7 CPU. Verify the vendor's published checksums before installing the `netbird` executable at `/usr/local/sbin/netbird`; inspect `netbird version` and `netbird up --help` for the exact release. The API integration uses NetBird Cloud, not a self-hosted controller.

Generate the local firewall with `--vpn-transport` as explained in [INSTALL.md](INSTALL.md) and validate/reload it from the LAN or console. The rule permits the NetBird transport port (UDP 51820) on the LAN interface for NAT traversal; the overlay itself is default-deny before stateful accept. No router port forwarding is required. The default-deny comment `WD NetBird deny` must appear exactly once in `table inet filter` / `chain input`. Never open TCP 445 directly on the WAN.

When the patched kernel has been tested and the firewall verified, record the running kernel build locally (root):

```sh
umask 077
uname -v > /etc/wd-home-nas/netbird-kernel-version
systemctl enable --now wd-netbird.service
```

Save the short-lived setup key to a root-only file using a secure local editor. Enroll through the running daemon with the reference release's CLI (check flags for other versions):

```sh
netbird up --setup-key-file /root/netbird-setup-key \
  --hostname wd-home-nas --interface-name wt-home --wireguard-port 51820
netbird status
```

Remove the setup key file after enrollment and revoke the key in Central. The NetBird client creates its own local identity/configuration. Never copy another NAS's identity or enroll personal clients using a server setup key. The service stores its profile in `/var/lib/netbird/wd-home-nas.json` for the reference release.

## 3. Enable Cockpit integration

Find the enrolled NAS peer ID and VPN IP, and the approved-client group ID/name in your own NetBird account. Update `/etc/wd-home-nas/config.json` on the NAS (not the repository), adding a `netbird` object with these fields:

```json
{
  "nas_id": "REPLACE_WITH_NAS_PEER_ID",
  "nas_ip": "100.64.50.10",
  "approved_group_id": "REPLACE_WITH_APPROVED_GROUP_ID",
  "approved_group_name": "Home NAS approved"
}
```

The IP is a fictional example in the CGNAT range NetBird uses. Use the actual assigned address. Create a time-limited administrator API token for the dedicated account. In Cockpit **Home NAS → Remote access → NetBird API token**, enter the token. The helper checks the peer identity, VPN address and approved group before storing the token in a root-only file. The token is sent over the local Cockpit session to the NAS and used only over certificate-validated TLS to NetBird's API. Use only a trusted Cockpit TLS connection.

Invite a user, let them accept the invitation and enroll their own device, map their NetBird identity to an existing Samba account (or guest), select shares and approve the device. The user must still present Samba credentials when accessing authenticated shares. Granting a NetBird device does not grant arbitrary share access. The UI synchronizes the approved cloud group, nftables per-IP SMB rules, global Samba hosts allow, and per-share host ACLs. Mapping only supports explicit individual Samba users, not group expressions. On revocation, existing affected SMB tree connections are closed.

Use `\\<NAS-VPN-IP>\Public` on Windows and `smb://<NAS-VPN-IP>/Public` in Finder or the iOS Files app. Install the official NetBird client and sign in using the invited account. Guest access may be refused by Windows security policy; use a Samba username and password instead. Test from another network, verify that private shares neither open nor become writable without the matching Samba permissions, and verify that Cockpit / SSH / DLNA are unreachable through the VPN.

If access is inconsistent after a Cloud-side modification, open Remote access and use **Synchronize saved access**. This is an on-demand design and does not continuously poll the Cloud. API errors are shown in the interface. If the remote account or VPN address changes, review the local configuration first. To disable VPN, stop and disable `wd-netbird.service` and remove its device approvals in Central; continue local SMB over the LAN.
