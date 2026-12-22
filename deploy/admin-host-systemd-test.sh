#!/usr/bin/env bash
# 仅在 Linux/systemd 测试机运行：sudo bash deploy/admin-host-systemd-test.sh ./hub
# 使用测试机已有证书。可用 TEST_TLS_CERT / TEST_TLS_KEY 指定，不拷贝证书或私钥。
set -euo pipefail
die() { echo "失败：$*" >&2; exit 1; }
[[ -d /run/systemd/system && ! -e /usr/local/lib/mkt-hub/hubd.py ]] || die "请用独立的 systemd 测试机"
for bin in nginx curl python3; do command -v "$bin" >/dev/null || die "缺少 $bin"; done
hub=$(cd "${1:-$(dirname "$0")/../hub}" && pwd)
repo=$(dirname "$hub")
export TEST_TLS_CERT=${TEST_TLS_CERT:-/etc/ssl/certs/ssl-cert-snakeoil.pem}
export TEST_TLS_KEY=${TEST_TLS_KEY:-/etc/ssl/private/ssl-cert-snakeoil.key}
[[ -r $TEST_TLS_CERT && -r $TEST_TLS_KEY ]] || die "请指定本机可读的测试证书和对应私钥"
umask 077
work=$(mktemp -d)
hub_pid= nginx_pid=
cleanup() {
    for pid in "$nginx_pid" "$hub_pid"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export PYTHONPATH="$hub:$repo/portal" PYTHONDONTWRITEBYTECODE=1
main=mkt.bolegames.com
admin=mkt-admin.bolegames.com
export HUB_MAIN_ORIGIN="https://$main" HUB_ADMIN_ORIGIN="https://$admin"

# 临时中枢只在本机监听，使用假管理员和独立状态。凭证通过管道传给 curl。
coproc HUBPROC { exec python3 -u - "$work" <<'PY'
import sys
from pathlib import Path
import hubd
srv = hubd.Server(("127.0.0.1", 0), Path(sys.argv[1]) / "state", None, dry=True)
email = "test-admin@example.invalid"
srv.state.add_admin(email)
sid = srv.sessions.create(email, "测试")
print(srv.server_port, sid, srv.sessions.get(sid)["csrf"])
srv.serve_forever()
PY
}
hub_pid=$HUBPROC_PID
read -r hub_port sid csrf <&"${HUBPROC[0]}"

# 直接用项目生成器。测试只替换监听端口、证书、上游地址和日志/临时文件目录。
read -r http_port tls_port < <(python3 - "$work" "$repo" "$hub_port" <<'PY'
import json, os, re, socket, sys
from pathlib import Path
import build_portal
w, repo = map(Path, sys.argv[1:3])
reg = json.loads((repo / "portal/sites.json").read_text())
reg["tls"].update(cert=os.environ["TEST_TLS_CERT"], key=os.environ["TEST_TLS_KEY"])
reg["hub"].update(target="http://127.0.0.1:" + sys.argv[3], apps_conf=str(w / "apps.conf"))
(w / "apps.conf").touch()
conf = build_portal.nginx(reg)
with socket.socket() as http, socket.socket() as tls:
    ports = []
    for old, sock in ((80, http), (443, tls)):
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        ports.append(port)
        conf = re.sub(rf"listen {old}\b", f"listen 127.0.0.1:{port}", conf)
conf = conf.replace("/data/nginx-body", str(w / "body")).replace("/var/log/nginx/", str(w) + "/")
conf = conf.replace("/var/log/mkt-hub/", str(w) + "/")
(w / "mkt.conf").write_text(conf)
(w / "nginx.conf").write_text(f"""daemon off;
master_process off;
pid {w}/nginx.pid;
error_log {w}/error.log;
events {{}}
http {{
    access_log off;
    client_body_temp_path {w}/body;
    proxy_temp_path {w}/proxy;
    fastcgi_temp_path {w}/fastcgi;
    scgi_temp_path {w}/scgi;
    uwsgi_temp_path {w}/uwsgi;
    include {w}/mkt.conf;
}}
""")
print(*ports)
PY
)
nginx_args=(-p "$work/" -c "$work/nginx.conf" -e "$work/error.log")
nginx "${nginx_args[@]}" -t
nginx "${nginx_args[@]}" &
nginx_pid=$!

request() {
    local host=$1 path=$2
    shift 2
    curl --silent --show-error --insecure --noproxy '*' --max-time 5 \
         --connect-to "$host:443:127.0.0.1:$tls_port" -H "Host: $host" "$@" "https://$host$path"
}
fmt=(-o /dev/null -w '%{http_code} %{redirect_url}')
for ((i=0; i<50; i++)); do
    kill -0 "$nginx_pid" 2>/dev/null || die "临时 nginx 没有启动"
    if request "$admin" /hub/me -o /dev/null 2>/dev/null; then break; fi
    sleep 0.1
done
http_result=$(curl --silent --show-error --noproxy '*' --max-time 5 --connect-to "$admin:80:127.0.0.1:$http_port" \
                   -H "Host: $admin" "${fmt[@]}" "http://$admin/hub/me")
[[ $http_result == "301 https://$admin/hub/me" ]] || die "管理网址 HTTP 没有转 HTTPS"
[[ $(request "$admin" /hub/me "${fmt[@]}") == "302 https://$main/hub/admin-ticket?next=%2Fhub%2Fme" ]] || die "借道登录跳转不对"
status=(-o /dev/null -w '%{http_code}')
code=$(printf 'Cookie: hub_sid=%s\n' "$sid" | request "$main" /hub/admin-ticket -H @- "${status[@]}")
[[ $code == 403 ]] || die "已有主站会话、缺少浏览器导航头时应拒绝拿票"
printf 'Cookie: hub_sid=%s\nX-CSRF: %s\n' "$sid" "$csrf" | \
    request "$main" /admin/api/action -H @- -H "Origin: https://$main" -H 'Content-Type: application/json' \
        --data '{"act":"admin_split","on":true}' | python3 -c 'import json,sys; assert json.load(sys.stdin)["admin_split"] is True'
result=$(printf 'Cookie: hub_sid=%s\n' "$sid" | request "$main" /admin/api/state -H @- -w '\n%{http_code}')
[[ ${result##*$'\n'} == 403 ]] || die "切换后主网址管理接口应返回 403"
printf '%s' "${result%$'\n'*}" | python3 -c 'import json,os,sys; assert json.load(sys.stdin) == {"error":"管理页已搬到 " + os.environ["HUB_ADMIN_ORIGIN"]}'
echo "通过：nginx 配置、管理网址 HTTPS 跳转、借道登录、无导航头拒绝签票、切换后旧管理接口 403。"
