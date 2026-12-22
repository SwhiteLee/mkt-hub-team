#!/usr/bin/env bash
# 仅在 systemd 测试机运行：sudo bash deploy/directory-systemd-test.sh ./hub
set -euo pipefail
source "$(dirname "$0")/../tests/linux/share_test_fixture.sh"
export APP_A="dir-a$$" APP_B="dir-b$$"
new_app "$APP_A" 9186
new_app "$APP_B" 9187
base=/var/lib/mkt-hub/directory
make_dir /var/lib/mkt-hub 700
make_dir "$base" 700
for aid in "$APP_A" "$APP_B"; do
    [[ ! -e "$base/$aid" && ! -L "$base/$aid" ]] || die "测试名单目录已经存在"
    make_dir "$base/$aid" 700
    fixture_files+=("$base/$aid/bj-overseas.json" "$base/$aid/_meta.json")
    peer="$APP_A"
    [[ $aid != "$APP_A" ]] || peer="$APP_B"
    echo "$peer" > "$MKT_APPS_ROOT/$aid/release/peer"
    cat > "$MKT_APPS_ROOT/$aid/release/app.py" <<'PY'
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

def read(path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, PermissionError):
        return None

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = Path("/hub-directory/bj-overseas.json")
        peer = Path("/var/lib/mkt-hub/directory", Path("peer").read_text().strip(), path.name)
        rows = read(path)
        writable = False
        if rows is not None:
            try:
                with path.open("ab"):
                    writable = True
            except OSError:
                pass
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(rows=rows, peer=read(peer), pid=os.getpid(), writable=writable)).encode())

HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
PY
done
systemctl daemon-reload
systemctl start "mkt-app-$APP_A" "mkt-app-$APP_B"
python3 - <<'PY'
import grp
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen

import core, dingtalk, hubd, ops

srv = hubd.Server(("127.0.0.1", 0), os.environ["MKT_STATE_DIR"], None, dry=True)
srv.dry = False  # 手工消费后台队列，核实每步完成的真实进程。
handler = SimpleNamespace(server=srv)
sid = "bj-overseas"
a, b = [srv.state.app(os.environ[k]) for k in ("APP_A", "APP_B")]
ding = srv.ding = dingtalk.DingTalk("fake", "fake", "fake", "")
def refresh(title):
    people = {"fake@example.invalid": dict(name="示例", depts=[43508191], active=True, title=title)}
    ding.snapshot = people, {43508191: dict(name="北京", parent=1)}, time.time()
    with hubd.LOCK:
        srv.directory_refresh()

def decide(app, action):
    with hubd.LOCK:
        revision = hubd.project_access.revisions(srv.state.data, app)["directory"]
        out = hubd.Handler.directory_decide(handler, action, app, {"list": sid, "expected_revision": revision},
                                            {"email": "admin@example.invalid"})
    assert out["ok"], out
    srv.share_apply_one(srv.share_q.get_nowait())
    assert not app.get("share_busy") and not app.get("directory_error"), app.get("directory_error")

def probe(app):
    with urlopen(f"http://127.0.0.1:{app['port']}/", timeout=5) as r:
        return json.load(r)

for app in (a, b):
    app["directory"] = [sid]
    assert ops.health(app["port"])
    assert probe(app)["rows"] is None
refresh("岗位一")
for app in (a, b):
    pid = probe(app)["pid"]
    decide(app, "directory_grant")
    result = probe(app)
    assert result["rows"][0]["title"] == "岗位一" and result["pid"] != pid and not result["writable"]
    folder = Path(core.DIRECTORY_ROOT, app["id"])
    for path, mode in ((folder, 0o750), (folder / (sid + ".json"), 0o640), (folder / "_meta.json", 0o640)):
        info = path.stat()
        assert (info.st_uid, grp.getgrgid(info.st_gid).gr_name, stat.S_IMODE(info.st_mode)) == (0, core.app_user(app), mode)
before = [probe(app)["pid"] for app in (a, b)]
refresh("岗位二")
for app, pid in zip((a, b), before):
    result = probe(app)
    assert result["pid"] == pid and result["rows"][0]["title"] == "岗位二" and result["peer"] is None
decide(a, "directory_revoke")
assert probe(a)["rows"] is None and probe(a)["pid"] != before[0]
assert probe(b)["pid"] == before[1] and probe(b)["rows"][0]["title"] == "岗位二"
decide(b, "directory_revoke")
assert probe(b)["rows"] is None
srv.server_close()
srv.activity.db.close()
print("通过：批准、只读权限、跨应用隔离、原进程刷新、撤销。")
PY
