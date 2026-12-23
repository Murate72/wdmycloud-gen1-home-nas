"""Serve a local-only, synthetic dashboard preview without a NAS."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOCK = r"""
const result = {
    overview: {host:"sample-nas", disk:{mounted:true,used:1e12,total:3e12,free:2e12},
        memory:{available:145e6,total:238e6,file_cache:82e6}, ethernet:1000,
        lan_ip:"192.168.50.5", system_disk:"SATA", uptime:86400, shares_dir:"/srv/archive/shares",
        services:{smbd:"active",minidlna:"active","wd-netbird":"active","avahi-daemon":"active",wsdd2:"active",chrony:"active"}},
    smart:{healthy:true,temperature:38,hours:1234,model:"Example HDD"},
    shares:[{name:"Public",guest:true,readonly:true},{name:"Family",guest:false,users:"sample",readonly:false}],
    "dlna-settings":{name:"Home NAS",dirs:["Videos"]},
    "media-counts":{video:42,image:20,audio:0},
    "netbird-status":{nas_ip:"100.64.50.5",sync_required:false,accounts:["sample"],shares:["Public","Family"],
        users:[{id:"sample-user",name:"Sample user",email:"sample@example.invalid",eligible:{"":["Public"],sample:["Public","Family"]},mapping:{account:"sample",shares:["Public"]}}],
        peers:[{id:"sample-peer",name:"Sample device",owner:"sample-user",ip:"100.64.50.6",approved:true,connected:true}]}
};
window.cockpit = {
    spawn(args) { return Promise.resolve(JSON.stringify(result[args[1]] || {})); },
    jump(path) { console.log("Preview navigation:", path); }
};
"""
class Preview(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path == "/base1/cockpit.js":
            body = MOCK.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/cockpit/"):
            super().do_GET()
        else:
            self.send_error(404)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8765), Preview).serve_forever()
