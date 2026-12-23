#!/bin/sh
set -eu
umask 077

# Require the explicitly verified kernel build and the local default-deny rule.
test "$(uname -v)" = "$(cat /etc/wd-home-nas/netbird-kernel-version)"
nft list chain inet filter input | grep -Fq 'iifname "wt-home" drop comment "WD NetBird deny"'
iface=$(python3 -c 'import json; print(json.load(open("/etc/wd-home-nas/config.json"))["interface"])')
gateway=$(ip -4 route show default dev "$iface" | awk '$1=="default" && $2=="via" {print $3; exit}')
test -n "$gateway"
for attempt in $(seq 1 12); do
    if ping -I "$iface" -q -c 1 -W 1 "$gateway" >/dev/null 2>&1; then break; fi
    sleep 5
done
ping -I "$iface" -q -c 1 -W 1 "$gateway" >/dev/null

env GOMEMLIMIT=45MiB GOGC=50 GOMAXPROCS=1 \
    NB_WG_KERNEL_DISABLED=true NB_DISABLE_EBPF_WG_PROXY=true \
    NB_FORCE_RELAY=false NB_DISABLE_SSH_CONFIG=true \
    nice -n 10 /usr/local/sbin/netbird service run \
    -c /var/lib/netbird/wd-home-nas.json --allow-group root \
    --log-file console --log-level warn &
pid=$!
cleanup() {
    kill -TERM "$pid" 2>/dev/null || true
    for attempt in 1 2 3 4 5; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
    done
    kill -KILL "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    if ip link show dev wt-home >/dev/null 2>&1; then ip link delete dev wt-home || true; fi
}
trap cleanup EXIT
trap 'exit 0' INT TERM
failures=0
while kill -0 "$pid" 2>/dev/null; do
    available=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
    rss=$(awk '/^VmRSS:/ {print $2}' /proc/"$pid"/status || true)
    if [ "$available" -lt 53248 ] || [ "${rss:-0}" -gt 92160 ]; then
        echo 'NetBird stopped: memory threshold' >&2; exit 2
    fi
    if ping -I "$iface" -q -c 1 -W 1 "$gateway" >/dev/null 2>&1; then failures=0; else failures=$((failures + 1)); fi
    if [ "$failures" -ge 3 ]; then echo 'NetBird stopped: LAN gateway unreachable' >&2; exit 3; fi
    sleep 5
done
exit 1
