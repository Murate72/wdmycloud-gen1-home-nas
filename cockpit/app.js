"use strict";
const $ = id => document.getElementById(id);
const helper = "/usr/local/sbin/wd-home-nas";
let active = "overview", overview = null, busy = false;

function element(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    return node;
}
function write(id, value) { $(id).textContent = value ?? "—"; }
function message(value, error = false) {
    $("message").hidden = !value;
    $("message").textContent = value || "";
    $("message").className = error ? "error" : "";
}
function call(args, input) {
    const process = cockpit.spawn([helper, ...args], {superuser: "require", err: "message"});
    if (input !== undefined) process.input(input);
    return process;
}
async function query(...args) { return JSON.parse(await call(args)); }
const mib = bytes => (bytes / 1048576).toFixed(1) + " MiB";
const gib = bytes => (bytes / 1073741824).toFixed(1) + " GiB";

async function refreshOverview() {
    overview = await query("overview");
    write("host", "WD My Cloud · " + overview.host);
    const d = overview.disk;
    write("disk-used", d.mounted ? gib(d.used) + " / " + gib(d.total) : "Archive not mounted");
    write("disk-free", d.mounted ? gib(d.free) + " available" : "Check the data mount before sharing files.");
    $("disk-bar").style.width = d.mounted ? Math.min(100, d.used * 100 / d.total) + "%" : "0";
    write("ram", mib(overview.memory.available) + " available");
    write("ram-detail", mib(overview.memory.total) + " total · File cache " + mib(overview.memory.file_cache));
    write("ethernet", Number(overview.ethernet) > 0 ? overview.ethernet + " Mbit/s" : "Unavailable");
    write("lan", overview.lan_ip || "No LAN address");
    write("root", overview.system_disk);
    write("uptime", Math.floor(overview.uptime / 3600) + " h " + Math.floor(overview.uptime % 3600 / 60) + " min");
    $("services").replaceChildren();
    for (const [id, label] of [["smbd", "Samba"], ["minidlna", "DLNA"], ["wd-netbird", "NetBird"], ["avahi-daemon", "Bonjour"], ["wsdd2", "Windows discovery"], ["chrony", "Time sync"]]) {
        const state = overview.services[id];
        const value = element("dd", state === "active" ? "Running" : state || "Unknown");
        value.className = state === "active" ? "good" : "muted";
        $("services").append(element("dt", label), value);
    }
    if (d.mounted) {
        const disk = await query("smart");
        write("smart", disk.healthy === true ? "Passed" : disk.healthy === false ? "Warning" : "Unavailable");
        write("temp", disk.temperature == null ? "—" : disk.temperature + " °C");
        write("hours", disk.hours); write("model", disk.model);
    }
}

async function refreshShares() {
    if (!overview) overview = await query("overview");
    const shares = await query("shares");
    $("share-list").replaceChildren();
    for (const share of shares) {
        const row = element("tr");
        const access = share.guest ? "Guest" : share.users || "Authenticated";
        row.append(element("td", share.name), element("td", access + (share.readonly ? " · Read-only" : " · Read/write")),
            element("td", "\\\\" + overview.lan_ip + "\\" + share.name));
        $("share-list").append(row);
    }
    write("share-status", shares.length ? "SMB 2 / 3" : "No registry shares configured.");
}

async function refreshMedia() {
    const config = await query("dlna-settings");
    $("media-name").value = config.name;
    $("media-dirs").value = config.dirs.join("\n");
    const counts = await query("media-counts");
    write("media-counts", Object.entries(counts).map(([k,v]) => k + ": " + v).join(" · ") || "Media index unavailable.");
}

function renderNetBird(data) {
    write("nb-address", "\\\\" + data.nas_ip + "\\Public");
    write("nb-smb", "smb://" + data.nas_ip + "/Public");
    write("nb-status", data.sync_required ? "Saved access differs from active settings." : "Access synchronized.");
    $("nb-sync").hidden = !data.sync_required;
    $("nb-content").hidden = false;
    $("nb-users").replaceChildren(); $("nb-peers").replaceChildren();
    const owners = new Map(data.users.map(u => [u.id, u]));
    for (const user of data.users) {
        const form = element("form"); form.className = "nb-user";
        const title = element("h4", user.name || user.email || user.id);
        const account = element("select"), label = element("label", "Samba account"); label.append(account);
        account.setAttribute("aria-label", "Samba account for " + (user.name || user.id));
        for (const [value, text] of [["__unset", "Select account"], ["", "Guest"], ...data.accounts.map(a => [a,a])]) {
            const item = element("option", text); item.value = value; account.append(item);
        }
        account.value = user.mapping?.account ?? "__unset";
        const checks = element("div"); checks.className = "nb-checks";
        const save = element("button", "Save access"); save.type = "submit";
        function draw(selected) {
            checks.replaceChildren();
            for (const name of data.shares) {
                const item = element("label"), check = element("input"); check.type = "checkbox"; check.value = name;
                check.disabled = !(user.eligible[account.value] || []).includes(name);
                check.checked = !check.disabled && selected.includes(name);
                item.append(check, document.createTextNode(name)); checks.append(item);
            }
            save.disabled = account.value === "__unset";
        }
        draw(user.mapping?.shares || []);
        account.addEventListener("change", () => draw([]));
        form.addEventListener("submit", event => {
            event.preventDefault();
            const selected = [...checks.querySelectorAll("input:checked")].map(x => x.value);
            operate(["netbird-map", user.id, account.value, JSON.stringify(selected)], "Share access saved.");
        });
        form.append(title, element("p", user.blocked ? "Blocked" : user.email || user.role), label, checks, save);
        $("nb-users").append(form);
    }
    for (const peer of data.peers) {
        const owner = owners.get(peer.owner), row = element("tr"), cell = element("td");
        for (const value of [peer.name || peer.id, owner?.name || owner?.email || "Unknown", peer.ip || "—", peer.approved ? (peer.connected ? "Allowed · online" : "Allowed · offline") : "Blocked"]) row.append(element("td", value));
        const revoke = peer.requested || peer.approved, button = element("button", revoke ? "Revoke" : "Allow");
        button.className = "secondary"; button.disabled = !revoke && (!owner?.mapping?.shares?.length || owner.blocked);
        button.addEventListener("click", () => {
            if (revoke && !window.confirm("Revoke this device's NAS access?")) return;
            operate([revoke ? "netbird-revoke" : "netbird-allow", peer.id], revoke ? "Device access revoked." : "Device allowed.");
        });
        cell.append(button); row.append(cell); $("nb-peers").append(row);
    }
    if (!data.users.length) $("nb-users").append(element("p", "No users."));
    if (!data.peers.length) { const row = element("tr"), cell = element("td", "No client devices enrolled."); cell.colSpan = 5; row.append(cell); $("nb-peers").append(row); }
}

async function refreshRemote() {
    $("nb-content").hidden = true;
    write("nb-status", "Loading users and devices…");
    try { renderNetBird(await query("netbird-status")); }
    catch (err) { write("nb-status", err.message || String(err)); }
}

async function refresh() {
    if (busy) return;
    busy = true; $("refresh").disabled = true;
    try {
        if (active === "overview" || active === "system") await refreshOverview();
        else if (active === "shares") await refreshShares();
        else if (active === "media") await refreshMedia();
        else await refreshRemote();
    } catch (err) { message(err.message || String(err), true); }
    finally { busy = false; $("refresh").disabled = false; }
}

async function operate(args, notice, input) {
    if (busy) return;
    busy = true; $(active).inert = true; message("Working…");
    try { await call(args, input); message(notice); }
    catch (err) { message(err.message || String(err), true); }
    finally { busy = false; $(active).inert = false; }
    if (args[0] !== "power") await refresh();
}

document.querySelectorAll("[data-tab]").forEach(button => button.addEventListener("click", () => {
    if (busy) return;
    active = button.dataset.tab; message("");
    document.querySelectorAll(".view").forEach(view => view.hidden = view.id !== active);
    document.querySelectorAll("[data-tab]").forEach(b => b.setAttribute("aria-selected", String(b === button)));
    refresh();
}));
$("refresh").onclick = refresh;
$("advanced").onclick = () => cockpit.jump("/system");
$("files").onclick = async () => {
    try { overview ||= await query("overview"); cockpit.jump("/files#/?path=" + encodeURIComponent(overview.shares_dir)); }
    catch (err) { message(err.message || String(err), true); }
};
for (const [id,path] of [["share-admin","/file-sharing"],["accounts","/users"],["system-info","/system"],["logs","/system/logs"],["services-admin","/system/services"]]) $(id).onclick = () => cockpit.jump(path);
$("media-form").onsubmit = event => { event.preventDefault(); operate(["dlna-save", $("media-name").value, $("media-dirs").value], "Media settings saved."); };
document.querySelectorAll("[data-service]").forEach(button => button.onclick = () => operate(["dlna-service", button.dataset.service], "Media service updated."));
$("nb-sync").onclick = () => operate(["netbird-sync"], "Access synchronized.");
$("nb-invite").onsubmit = event => { event.preventDefault(); if (window.confirm("Send a NetBird invitation to this email address?")) operate(["netbird-invite", $("nb-email").value, $("nb-name").value], "Invitation sent."); };
$("nb-token").onsubmit = event => { event.preventDefault(); const token = $("token").value; $("token").value = ""; operate(["netbird-token"], "API token saved.", token); };
document.querySelectorAll("[data-power]").forEach(button => button.onclick = () => { if (window.confirm(button.textContent + "?")) operate(["power", button.dataset.power], "Power command accepted."); });
refresh();
