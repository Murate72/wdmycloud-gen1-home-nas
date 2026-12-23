"""On-demand NetBird account management for the home NAS."""
import configparser
from contextlib import closing
import http.client
import ipaddress
import json
import re
import socket
import ssl
import sys
from pathlib import Path

TOKEN = Path("/etc/wd-home-nas/netbird.token")
STATE = Path("/etc/wd-home-nas/netbird-state.json")
GROUP_ID = NAS_ID = NAS_IP = GROUP_NAME = None
NETBIRD_RANGE = ipaddress.ip_network("100.64.0.0/10")
GUARD = 'iifname "wt-home" drop comment "WD NetBird deny"'
COMMENT = "WD NetBird managed SMB"
OLD_COMMENT = "WD NetBird legacy SMB"
LOCAL_SHARE_HOSTS = None


def configure(config):
    global GROUP_ID, NAS_ID, NAS_IP, GROUP_NAME, LOCAL_SHARE_HOSTS
    profile = config.get("netbird")
    if not profile:
        raise RuntimeError("Configure the NetBird profile in /etc/wd-home-nas/config.json first.")
    GROUP_ID = profile["approved_group_id"]
    NAS_ID = profile["nas_id"]
    NAS_IP = profile["nas_ip"]
    GROUP_NAME = profile["approved_group_name"]
    LOCAL_SHARE_HOSTS = "127.0.0.1 " + config["lan"]


class NetBirdConnection(http.client.HTTPSConnection):
    """Connect directly to NetBird, preferring the NAS's working IPv4 route."""

    def __init__(self):
        self.context = ssl.create_default_context()
        super().__init__("api.netbird.io", timeout=12, context=self.context)

    def connect(self):
        addresses = socket.getaddrinfo(self.host, self.port, socket.AF_UNSPEC, socket.SOCK_STREAM)
        last_error = OSError("No address for NetBird API")
        # Some home networks advertise IPv6 DNS without working IPv6 routing.
        for family, kind, protocol, _, address in sorted(addresses, key=lambda item: item[0] != socket.AF_INET):
            sock = socket.socket(family, kind, protocol)
            try:
                sock.settimeout(self.timeout)
                sock.connect(address)
            except OSError as error:
                sock.close()
                last_error = error
                continue
            try:
                self.sock = self.context.wrap_socket(sock, server_hostname=self.host)
            except OSError:
                sock.close()
                raise
            return
        raise last_error


def api(path, method="GET", body=None, token=None, connection=None):
    if token is None:
        if not TOKEN.is_file():
            raise RuntimeError("Add a NetBird API token.")
        if TOKEN.stat().st_mode & 0o077:
            raise RuntimeError("The NetBird token file must be root-only (0600).")
        token = TOKEN.read_text(encoding="utf-8").strip()
    own_connection = connection is None
    if own_connection:
        connection = NetBirdConnection()
    try:
        connection.request(method, "/api" + path,
                           body=None if body is None else json.dumps(body).encode("utf-8"),
                           headers={"Authorization": "Token " + token, "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise RuntimeError("NetBird rejected the API token. Check its expiry and administrator permissions.") from None
        if response.status == 409:
            raise RuntimeError("NetBird reported a conflict. Check the existing user or invitation.") from None
        if not 200 <= response.status < 300:
            raise RuntimeError(f"NetBird API error (HTTP {response.status}).")
        content = response.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise RuntimeError("NetBird API response is too large.")
        return json.loads(content) if content else None
    except (OSError, http.client.HTTPException):
        raise RuntimeError("NetBird API is unavailable. Try again later.") from None
    finally:
        if own_connection:
            connection.close()


def snapshot(token=None):
    with closing(NetBirdConnection()) as connection:
        users = {u["id"]: u for u in api("/users", token=token, connection=connection) if not u.get("is_service_user")}
        peers = {p["id"]: p for p in api("/peers", token=token, connection=connection)}
        group = api("/groups/" + GROUP_ID, token=token, connection=connection)
    if peers.get(NAS_ID, {}).get("ip") != NAS_IP or group.get("name") != GROUP_NAME or group.get("resources"):
        raise RuntimeError("The token belongs to a different account or the NAS access group changed.")
    approved = {p["id"] for p in group.get("peers") or []}
    if NAS_ID in approved:
        raise RuntimeError("The NAS must not be in the client-device group.")
    return users, peers, approved


def state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"users": {}, "approved": []}


def shares(nas):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(nas.run("net", "conf", "list", timeout=20))
    return {name: dict(parser[name]) for name in parser.sections() if name.lower() != "global"}


def samba_users(nas):
    return sorted(line.split(":", 1)[0] for line in nas.run("pdbedit", "-L", timeout=20).splitlines() if ":" in line)


def eligible(share, account):
    if share.get("guest ok", "no") == "yes":
        return True
    if not account or share.get("guest only", "no") == "yes":
        return False
    # Only explicit individual Samba users are supported by the mapper.
    allowed = share.get("valid users", "").split()
    denied = share.get("invalid users", "").split()
    if any(x.startswith(("@", "+", "&")) for x in allowed + denied):
        return False
    return (not allowed or account in allowed) and account not in denied


def peer_ip(peer):
    address = ipaddress.ip_address(peer["ip"])
    if address not in NETBIRD_RANGE or str(address) == NAS_IP:
        raise ValueError("Invalid peer VPN address.")
    return str(address)


def desired(config, users, peers, records):
    addresses = {}
    per_share = {name: [] for name in records}
    for peer_id in config["approved"]:
        peer = peers.get(peer_id)
        if not peer:
            continue
        uid = peer.get("user_id")
        user = users.get(uid)
        mapping = config["users"].get(uid)
        if not mapping or user is None or user.get("is_blocked") or user.get("pending_approval") or not mapping["shares"]:
            continue
        ip = peer_ip(peer)
        if ip in addresses.values():
            raise ValueError("Duplicate VPN address.")
        addresses[peer_id] = ip
        for name, share in records.items():
            if name in mapping["shares"] and eligible(share, mapping["account"]):
                per_share[name].append(ip)
    return addresses, per_share


def firewall_text(old, addresses):
    lines = [line for line in old.splitlines() if COMMENT not in line and OLD_COMMENT not in line]
    guards = [i for i, line in enumerate(lines) if GUARD in line]
    if len(guards) != 1:
        raise ValueError("NetBird default-deny rule was not found.")
    index = guards[0]
    rules = [f'\t\tiifname "wt-home" ip saddr {ip} ip daddr {NAS_IP} tcp dport 445 counter accept comment "{COMMENT}"'
             for ip in sorted(addresses)]
    return "\n".join(lines[:index] + rules + lines[index:]) + "\n"


def samba_text(old, addresses):
    pattern = r"(?im)^([ \t]*hosts allow[ \t]*=[ \t]*)([^\r\n]*)$"
    matches = list(re.finditer(pattern, old))
    if len(matches) != 1:
        raise ValueError("Samba global hosts allow list was not found.")
    hosts = [h for h in matches[0].group(2).split()
             if not ipaddress.ip_network(h, strict=False).subnet_of(NETBIRD_RANGE)]
    return re.sub(pattern, lambda m: m.group(1) + " ".join(hosts + sorted(addresses)), old)


def close_revoked(nas, per_share):
    sessions = nas.read_json("smbstatus", "--json", default=None)
    if not isinstance(sessions, dict):
        raise RuntimeError("Unable to inspect open SMB sessions.")
    for tree in sessions.get("tcons", {}).values():
        ip = tree.get("machine", "")
        try:
            is_netbird = ipaddress.ip_address(ip) in NETBIRD_RANGE
        except ValueError:
            continue
        name = tree.get("service")
        pid = str(tree.get("server_id", {}).get("pid", ""))
        if is_netbird and name in per_share and ip not in per_share[name] and pid.isdigit():
            nas.run("smbcontrol", pid, "close-share", name)


def apply_local(nas, records, addresses, per_share):
    old_fw, old_smb = nas.read_text(nas.FIREWALL), nas.read_text(nas.SAMBA)
    opened = firewall_text(old_fw, addresses.values())
    closed = firewall_text(old_fw, [])
    smb = samba_text(old_smb, addresses.values())
    changes = {name: LOCAL_SHARE_HOSTS + (" " + " ".join(sorted(ips)) if ips else "")
               for name, ips in per_share.items()}
    changes = {name: value for name, value in changes.items() if records[name].get("hosts allow") != value}
    if not changes and opened == old_fw and smb == old_smb:
        return
    nas.check_config(("nft", "-c", "-f"), opened)
    nas.check_config(("nft", "-c", "-f"), closed)
    nas.check_config(("testparm", "-s"), smb)
    # Disallow overlay packets while the per-share and global ACLs are being updated.
    nas.atomic_write(nas.FIREWALL, closed)
    nas.run("nft", "-f", str(nas.FIREWALL))
    touched = []
    try:
        for name, value in changes.items():
            nas.run("net", "conf", "setparm", name, "hosts allow", value)
            touched.append(name)
        nas.atomic_write(nas.SAMBA, smb)
        nas.run("testparm", "-s", str(nas.SAMBA))
        nas.run("smbcontrol", "all", "reload-config")
        close_revoked(nas, per_share)
        nas.atomic_write(nas.FIREWALL, opened)
        nas.run("nft", "-f", str(nas.FIREWALL))
    except Exception:
        for name in touched:
            previous = records[name].get("hosts allow")
            if previous is None:
                nas.run("net", "conf", "delparm", name, "hosts allow")
            else:
                nas.run("net", "conf", "setparm", name, "hosts allow", previous)
        nas.atomic_write(nas.SAMBA, old_smb)
        nas.run("smbcontrol", "all", "reload-config")
        nas.atomic_write(nas.FIREWALL, old_fw)
        nas.run("nft", "-f", str(nas.FIREWALL))
        raise


def reconcile(nas, config, users, peers, cloud_approved):
    records = shares(nas)
    addresses, per_share = desired(config, users, peers, records)
    apply_local(nas, records, addresses, per_share)
    nas.atomic_write(STATE, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    if set(addresses) != cloud_approved:
        api("/groups/" + GROUP_ID, "PUT", {"name": GROUP_NAME, "peers": sorted(addresses), "resources": []})


def status(nas):
    users, peers, cloud_approved = snapshot()
    config = state()
    records = shares(nas)
    accounts = samba_users(nas)
    addresses, per_share = desired(config, users, peers, records)
    firewall = nas.read_text(nas.FIREWALL)
    smb = nas.read_text(nas.SAMBA)
    options = {a: [n for n, s in records.items() if eligible(s, a)] for a in [""] + accounts}
    return {
        "nas_ip": NAS_IP, "accounts": accounts, "shares": list(records),
        "sync_required": set(addresses) != cloud_approved or firewall != firewall_text(firewall, addresses.values())
        or smb != samba_text(smb, addresses.values())
        or any(records[n].get("hosts allow") != LOCAL_SHARE_HOSTS + (" " + " ".join(sorted(ips)) if ips else "")
               for n, ips in per_share.items()),
        "users": [{"id": uid, "email": u.get("email"), "name": u.get("name"), "role": u.get("role"),
                   "status": u.get("status"), "blocked": bool(u.get("is_blocked")),
                   "mapping": config["users"].get(uid),
                   "eligible": options}
                  for uid, u in users.items()],
        "peers": [{"id": pid, "name": p.get("name"), "ip": p.get("ip"), "os": p.get("os"),
                   "owner": p.get("user_id"), "connected": bool(p.get("connected")),
                   "approved": pid in addresses and pid in cloud_approved,
                   "requested": pid in config["approved"]} for pid, p in peers.items() if pid != NAS_ID],
    }


def change(action, args, nas):
    if action == "netbird-token" and not args:
        token = sys.stdin.read(4096).strip()
        if not token or len(token) > 1024 or any(c.isspace() for c in token):
            raise ValueError("Enter the NetBird API token.")
        snapshot(token)
        nas.atomic_write(TOKEN, token + "\n")
        return
    users, peers, approved = snapshot()
    config = state()
    if action == "netbird-invite" and len(args) == 2:
        email, name = (a.strip() for a in args)
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254 or not name or len(name) > 100:
            raise ValueError("Enter a name and email address.")
        if any((u.get("email") or "").lower() == email.lower() for u in users.values()):
            raise ValueError("User already exists.")
        api("/users", "POST", {"name": name, "email": email, "role": "user", "auto_groups": [], "is_service_user": False})
        return
    if action == "netbird-map" and len(args) == 3:
        uid, account, selected = args
        if uid not in users or (account and account not in samba_users(nas)):
            raise ValueError("User not found.")
        records = shares(nas)
        selected = json.loads(selected)
        if not isinstance(selected, list) or any(not isinstance(n, str) or n not in records or not eligible(records[n], account) for n in selected):
            raise ValueError("The share is unavailable for the selected Samba account.")
        config["users"][uid] = {"account": account, "shares": sorted(set(selected))}
    elif action in ("netbird-allow", "netbird-revoke") and len(args) == 1:
        pid = args[0]
        if pid == NAS_ID or pid not in peers:
            raise ValueError("Device not found.")
        if action == "netbird-allow":
            uid = peers[pid].get("user_id")
            if uid not in config["users"] or uid not in users or users[uid].get("is_blocked") or not config["users"][uid]["shares"]:
                raise ValueError("Map the user and assign shares first.")
            config["approved"] = sorted(set(config["approved"]) | {pid})
        else:
            config["approved"] = [p for p in config["approved"] if p != pid]
    elif action != "netbird-sync" or args:
        raise ValueError("Unknown NetBird command.")
    reconcile(nas, config, users, peers, approved)
