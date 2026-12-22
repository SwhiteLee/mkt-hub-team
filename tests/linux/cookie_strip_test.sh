#!/bin/bash
# S0 审查 #1 实测：nginx 转发给同事应用时去掉 hub_sid / hub_next，应用自己的 Cookie 保留；登录检查（auth_request）仍能看到 hub_sid。
# 只在测试机跑（要真 nginx）。用法：sudo bash tests/linux/cookie_strip_test.sh <仓库根目录>
set -uo pipefail
REPO="${1:?仓库根目录}"
[ -e /usr/local/lib/mkt-hub/hubd.py ] && { echo "像是正式机，拒绝运行"; exit 2; }
command -v nginx >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx-light >/dev/null || apt-get install -y -qq nginx >/dev/null; }
PASS=0; FAIL=0
ok()  { echo "  通过  $1"; PASS=$((PASS+1)); }
bad() { echo "  失败  $1"; FAIL=$((FAIL+1)); }
CONF=/etc/nginx/conf.d/zz-cookie-test.conf
cleanup() { rm -f "$CONF"; kill $ECHO 2>/dev/null; nginx -t -q 2>/dev/null && systemctl reload nginx 2>/dev/null; true; }
trap cleanup EXIT

# 从 build_portal 生成的 map 原样拿来（和正式 mkt.conf 一字不差）
MAPS=$(cd "$REPO/portal" && python3 -c "import build_portal; print(build_portal.APP_COOKIE_MAP)")
# 假应用：把收到的 Cookie 原样吐回来；/auth 模拟中枢登录检查：带 hub_sid=good 才放行
python3 - <<'PY' &
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        c = self.headers.get("Cookie")
        if self.path.startswith("/auth"):
            self.send_response(200 if c and "hub_sid=good" in c else 401); self.end_headers(); return
        body = ("COOKIE=" + (c if c is not None else "<none>")).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", 8189), H).serve_forever()
PY
ECHO=$!
cat > "$CONF" <<EOF
$MAPS
server {
    listen 127.0.0.1:8188;
    location = /hub/auth { internal; proxy_pass http://127.0.0.1:8189/auth; proxy_pass_request_body off; proxy_set_header Content-Length ""; }
    location /app/ {
        auth_request /hub/auth;
        proxy_set_header Cookie \$mkt_app_cookie;
        proxy_pass http://127.0.0.1:8189/;
    }
}
EOF
nginx -t -q && systemctl reload nginx 2>/dev/null || systemctl restart nginx
sleep 1
nginx -t -q && ok "nginx 配置检查通过（map 语法对）" || bad "nginx 配置检查没过"
get() { curl -s -H "Cookie: $1" http://127.0.0.1:8188/app/x; }
chk() {  # 发送的 Cookie / 应用应收到的 / 说明
  got=$(get "$1")
  [ "$got" = "COOKIE=$2" ] && ok "$3（收到：${got#COOKIE=}）" || bad "$3：发 [$1] 应收 [$2] 实收 [${got#COOKIE=}]"
}
chk "hub_sid=good" "<none>" "只有登录凭证 → 应用什么都收不到"
chk "hub_sid=good; theme=dark" "theme=dark" "凭证在开头 → 去掉，应用 Cookie 保留"
chk "theme=dark; hub_sid=good" "theme=dark" "凭证在结尾 → 去掉"
chk "a=1; hub_sid=good; b=2" "a=1; b=2" "凭证在中间 → 去掉，两边保留"
chk "hub_sid=good; hub_next=%2Fx; a=1" "a=1" "凭证 + 登录跳转都去掉"
chk "a=1; hub_next=%2Fx; hub_sid=good" "a=1" "顺序反过来也都去掉"
chk "my_hub_sid=1; hub_sid=good; xhub_sid=2" "my_hub_sid=1; xhub_sid=2" "名字像的应用 Cookie 不误删"
chk "hub_sid=good;a=1" "a=1" "没有空格的写法也去掉"
code=$(curl -s -o /dev/null -w '%{http_code}' -H "Cookie: theme=dark" http://127.0.0.1:8188/app/x)
[ "$code" = 401 ] && ok "没登录凭证时登录检查照样拦（$code）" || bad "没凭证应 401，实际 $code"
# Codex 复审补充
chk "hub_sid=fake; hub_sid=good; a=1" "<none>" "同名凭证两个（应用自己种了一个）→ 整个不给"
chk "a=1; hub_sid=fake; t=x; hub_sid=good" "<none>" "同名凭证分散两处 → 整个不给"
chk "hub_sid=good; a=1; hub_next=x; hub_next=y" "<none>" "同名跳转两个 → 整个不给"
chk $'a=1;\thub_sid=good' "a=1" "制表符分隔也去掉"
chk "hub_sid=good; ;" "<none>" "去掉后只剩分号 → 不发 Cookie 头"
chk "hub_sid2=1; hub_sid=good; a=hub_sid=x" "hub_sid2=1; a=hub_sid=x" "值里含 hub_sid= 不误判"
# 模拟登录检查只看第一条 Cookie 头，所以凭证放第一条
got=$(curl -s -H "Cookie: hub_sid=good" -H "Cookie: a=1" http://127.0.0.1:8188/app/x)
[ "$got" = "COOKIE=a=1" ] && ok "两条 Cookie 请求头也去掉（收到：${got#COOKIE=}）" || bad "两条 Cookie 头：实收 [${got#COOKIE=}]"
code=$(curl -s -o /dev/null -w '%{http_code}' -H "Cookie: a=1; hub_sid=good" http://127.0.0.1:8188/app/x)
[ "$code" = 200 ] && ok "有凭证时登录检查放行（200）" || bad "有凭证应 200，实际 $code"
echo "== 结果：通过 $PASS，失败 $FAIL"
[ "$FAIL" -eq 0 ]
