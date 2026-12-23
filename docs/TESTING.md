# Verification and performance

## Hardware reference results

Reference hardware: first-generation single-bay WD My Cloud, ARMv7, 256 MB RAM (about 227 MiB usable), original 3 TB SATA HDD and a negotiated 1 Gbit/s Ethernet link. Debian 13 armhf; Linux 6.18.66 with the PFE fix; Samba 4.22.11, Cockpit 337, MiniDLNA 1.3.3 and NetBird 0.85.2 userspace. All results came from one device; these are empirical measurements, not specifications.

| Scenario | Results |
| --- | --- |
| Direct HDD read, two 256 MiB direct-I/O samples to `/dev/null` | 105.7 / 118.9 MB/s |
| Existing video, sequential SMB before tuning | 26.3–31.8 MB/s |
| DLNA HTTP Range before tuning | 52.7–61.4 MB/s |
| Baseline vs synchronous SMB (`aio read size=0`) with 8 MiB read-ahead, native Windows 2 × 256 MiB | 30.2 vs 51.4 MB/s |
| Synchronous + 1 MiB read-ahead, native Windows 2 × 256 MiB | 54.0 / 54.5 MB/s |
| Final SMB with two 512 MiB sequential reads | 49.2 / 51.1 MB/s |
| SMB after reboot, after background activity settled | 47.7 / 50.2 MB/s |
| DLNA after reboot, 64 MiB HTTP Range | 59.7 MB/s |
| NetBird userspace isolated P2P TCP, 64 MiB per direction, same physical LAN | 9.8 Mbit/s NAS read, 12.0 Mbit/s NAS write |

Samba trials used an existing large media file read-only, selected ranges, cache eviction for just that file on Linux, fresh SMB sessions for candidate settings, and Windows `FILE_FLAG_NO_BUFFERING` for native reads. A separate 64 MiB SHA-256 comparison matched the bytes on the NAS. No content, filenames or instance identifiers are included. Results in MB/s use decimal megabytes, sizes in MiB use binary units.

The 128 MiB guest-session sweep measured means of 29.6 MB/s with async plus 100 threads, 29.7 with 4 threads, 30.5 with 8 threads, and 50.0 with synchronous reads plus 8 MiB read-ahead. Synchronous + 1 / 2 / 4 MiB yielded 52.2 / 39.8 / 41.6 MB/s respectively; larger sample confirmation showed a smaller gain on the guest client. Native Windows confirmed the strongest improvement. We retained the default 100-thread *limit* because lowering it did not reliably improve throughput; writing stayed asynchronous and synchronization semantics were preserved.

The first SMB sample immediately after reboot was 37.8 MB/s and the second 51.6 MB/s; a later pair established the 48–50 MB/s range. No OOM kills were observed during the comparison and short post-reboot checks. Available memory frequently exceeded 130 MiB under the single-reader tests. This is not a long-duration stress certification.

### Negative and inconclusive experiments

- ZeroTier was abandoned for the reference deployment after remote iOS connection difficulties; it is not required by the release.
- NetBird without the PFE fix caused Ethernet loss. The patched userspace mode restored stable use, including a previously tested remote iOS file-access scenario and Windows SMB over VPN.
- Kernel WireGuard temporarily caused Ethernet and ARP loss, followed by automatic reboot. The failure prevented measuring kernel-mode throughput; the precise kernel fault was not recorded. Userspace mode is retained.
- A read-only sample of 12 large media files had `e4defrag -c` score zero. No full defragmentation was attempted.
- No second physical unit has been deployed with this public release. The portability tests below validate parameterization and source/install layout separately from the prior hardware results.

## Release package verification

The portable release was checked independently of the reference benchmarks:

| Check | Result |
| --- | --- |
| Python portability, configuration, boot-image validation, SMB ACL and mock NetBird tests | 10 passed |
| Clean Debian 13 amd64 container | 10 tests passed; JavaScript and shell syntax passed; 12 files staged; generated Samba and nftables configurations validated |
| PFE patch against the pinned upstream source | git apply --check passed |
| GitHub Actions, initial private candidate | Verification workflow passed |
| Physical Gen 1 with Debian 13 armhf | Hardware, mounted SATA ext4 archive and dependency preflight passed; 12 files staged in temporary RAM storage |
| Physical Gen 1, generated configuration | Samba and nftables syntax checks passed |
| Physical Gen 1, read-only dashboard backend | Storage overview, SMART status, service status, Samba registry and DLNA index queries passed |
| ARMv7 container on the development host | Blocked by missing ARM emulation; native ARM validation was performed on the reference NAS instead |
| Browser preview of the English dashboard | Passed navigation through Overview, Shares, Media, Remote access and System using synthetic data; mock share-access save displayed confirmation; no browser console warnings or errors observed |

The physical package check used a temporary directory in RAM and did not apply configuration, change the live dashboard, modify partitions, or write archive files. The native deployment checklist below is still required on any second device.

For an isolated UI preview on a development computer, run `python3 tests/ui-preview.py` and open `http://127.0.0.1:8765/cockpit/index.html`. It uses synthetic data and no NAS or cloud credentials. The screenshots in the README show this interface with example data; live service changes still need target acceptance testing.


## Reproduce the portable package checks

From the project root on Linux:

```sh
python3 -m unittest discover -s tests -v
python3 -m compileall -q src scripts
node --check cockpit/app.js
sh -n scripts/preflight.sh scripts/wd-netbird-run.sh
python3 scripts/install.py --config config/example.json --stage /tmp/home-nas-stage
python3 scripts/generate-local.py --config config/example.json --output /tmp/home-nas-configs
```

Use new empty output directories for repeated staging. Unit tests use synthetic device IDs, networks, and boot images; they make no NetBird Cloud calls or device writes. The CI workflow stages files, checks syntax and validates generated Samba configuration in Linux. A target operator must run the real-device checks below; a container cannot provide the Gen 1 SATA, Barebox or PFE hardware.

## Target hardware acceptance checklist

1. The target compatibility string is `wdc,mycloud-gen1`. Record the original disk layout and verify independent backups. Start from a proven bootable Debian system.
2. Install using the target-specific config. Verify `findmnt` shows the intended data mount, `testparm -s` is successful, and `nft -c -f /etc/nftables.conf` is successful.
3. Open the Cockpit dashboard on LAN, verify SMART, memory, shares, media settings and visible controls. Check Windows/macOS SMB and DLNA on a local player. With authorization, create and remove a new test file; compare SHA-256 and never overwrite an existing filename.
4. Confirm the desired permissions on both Public and private shares using separate accounts. If enabling NetBird, test a peer outside the LAN, revoke it, and verify it loses SMB access. Verify that other management services are blocked on the overlay.
5. Close ongoing file transfers and DLNA playback, reboot normally, confirm every expected service and the mount, check read-ahead and Samba parameters, then repeat the sequential read test. Check `MemAvailable` and `oom_kill` in `/proc` and compare the same workload.
