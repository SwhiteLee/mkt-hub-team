"""mkt.bolegames.com front desk: one register (sites.json) -> the nginx config and the homepage.

Each site gets its own subdomain (reports.mkt.bolegames.com …). "proxy" forwards and keeps the new
address in the browser; "redirect" sends the visitor to the original address (used for https pages
until the front desk has a certificate). Add a page = add one line to sites.json and rerun.

    python build_portal.py            -> out/mkt.conf and out/index.html
"""
import base64
import hashlib
import json
import re
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
HUB = HERE.parent / "hub"
# 操作记录（中枢 /log/ 用）：受管网址另写一份，一行一个 JSON。只记路径不记查询参数（参数里可能有令牌）。
ACTIVITY_FORMAT = ("log_format mkt_activity escape=json '{\"t\":\"$time_iso8601\",\"u\":\"$hub_user\",\"ip\":\"$remote_addr\","
                   "\"m\":\"$request_method\",\"p\":\"$uri\",\"s\":$status,\"b\":$body_bytes_sent,"
                   "\"d\":\"$http_sec_fetch_dest\",\"r\":\"$http_range\"}';")
# 详细请求日志（2026-11-27 加，查问题用，不进操作记录页）：谁、几点、哪个地址、结果、花了多久、浏览器。
# 只记路径不记查询参数；来源页也去掉 ? 后面的部分（登录回调的令牌在参数里）。30 天后自动删（logrotate）。
_DETAIL_FIELDS = [("t", "$time_iso8601"), ("u", "$hub_user"), ("ip", "$remote_addr"), ("host", "$host"),
                  ("m", "$request_method"), ("p", "$uri"), ("s", "$status", 1), ("b", "$body_bytes_sent", 1),
                  ("in", "$request_length", 1), ("rt", "$request_time", 1), ("us", "$upstream_status"),
                  ("ut", "$upstream_response_time"), ("d", "$http_sec_fetch_dest"), ("ref", "$mkt_ref"),
                  ("ua", "$http_user_agent"), ("rid", "$request_id")]
DETAIL_FORMAT = ('map $http_referer $mkt_ref {\n    "~^(?<mkt_ref_path>[^?#]*)" $mkt_ref_path;\n    default "";\n}\n'
                 "log_format mkt_detail escape=json '{"
                 + ",".join(f'"{f[0]}":{f[1]}' if len(f) > 2 else f'"{f[0]}":"{f[1]}"' for f in _DETAIL_FIELDS)
                 + "}';")
DETAIL_LOG = "        access_log /var/log/nginx/access.log;\n        access_log /var/log/mkt-hub/requests.log mkt_detail;"
# 转发给同事应用时去掉中枢自己的登录 Cookie（hub_sid 登录凭证、hub_next 登录后跳转），应用自己的 Cookie 原样保留。
# 否则同事应用能拿到看它的人（含管理员）的登录凭证去冒充他。core.nginx_locations 里用 $mkt_app_cookie。
# 每个 Cookie 一层 map：在开头的去掉“名=值; ”，在中间/结尾的去掉“; 名=值”。（S0 审查 #1，2026-11-27）
# 最后一层兜底：同名 Cookie 出现多次（比如应用自己 Set-Cookie 了一个 hub_sid）去不干净时，整个 Cookie 都不给应用
# （宁可应用丢 Cookie，也不漏登录凭证）；只剩分号/空白时也不发 Cookie 头。（Codex 复审 #1 #2）
def _strip_cookie_map(src, dst, name):
    return (f"map ${src} ${dst} {{\n"
            f'    "~^[ \\t]*{name}=[^;]*;?[ \\t]*(?<{dst}_a>.*)$" ${dst}_a;\n'
            f'    "~^(?<{dst}_b>.*?);[ \\t]*{name}=[^;]*(?<{dst}_c>.*)$" "${dst}_b${dst}_c";\n'
            f"    default ${src};\n}}")
APP_COOKIE_MAP = (_strip_cookie_map("http_cookie", "mkt_ck_nosid", "hub_sid") + "\n"
                  + _strip_cookie_map("mkt_ck_nosid", "mkt_ck_nonext", "hub_next") + "\n"
                  + "map $mkt_ck_nonext $mkt_app_cookie {\n"
                  + '    "~(^|;)[ \\t]*hub_(sid|next)=" "";\n'
                  + '    "~^[; \\t]*$" "";\n'
                  + "    default $mkt_ck_nonext;\n}")
ACTIVITY_LOG = DETAIL_LOG + "\n        access_log /var/log/mkt-hub/activity.log mkt_activity;"
LOGIN_GATE = ("\n        auth_request /hub/auth;\n        auth_request_set $hub_user $upstream_http_x_hub_user;"
              "\n        error_page 401 = @hub_login;")
WEB_ROOT = "/opt/mkt-portal"


def sso_callback(reg):
    """Where Bole Auth sends people back with ?token=. Not written to the access log, so the token never lands in a file."""
    s = reg.get("sso")
    if not s:
        return ""
    out = f"""
    location = {s["path"]} {{
        access_log off;
        proxy_pass {s["target"]};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;{f'''
        proxy_set_header X-Forwarded-Prefix {s["prefix"]};''' if s.get("prefix") else ""}
    }}"""
    if s.get("forward_to"):   # the hub hands logins it did not start to this app's own callback; keep the token out of the log there too
        f = s["forward_to"]
        out += f"""
    location = {f["path"]} {{
        access_log off;
        proxy_pass {f["target"]};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Prefix {f["prefix"]};{NO_IDENTITY}
    }}"""
    return out


def hub_blocks(reg):
    """中枢：管理页、登录、发布接口，以及同事应用的转发（由中枢写进 /etc/nginx/mkt-apps.conf）。"""
    h = reg.get("hub")
    if not h:
        return ""
    t = h["target"].rstrip("/")
    return f"""
    set $mkt_hub_target {t};
    location = /admin {{ return 301 /admin/; }}
    location = /log {{ return 301 /log/; }}
    location /log/ {{
        proxy_pass {t};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Real-IP $remote_addr;
    }}
    location /admin/ {{
        proxy_pass {t};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        client_max_body_size 32m;
        client_body_temp_path /data/nginx-body;
    }}
    location /hub/ {{
        proxy_pass {t};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
{DETAIL_LOG}
        client_max_body_size 1100m;
        client_body_temp_path /data/nginx-body;
        proxy_read_timeout 1200s;
        proxy_send_timeout 600s;
    }}
    location = /hub/auth {{
        internal;
        proxy_pass {t}/hub/auth;
        proxy_pass_request_body off;
        proxy_set_header X-Original-URI $request_uri;
        proxy_set_header Content-Length "";
        proxy_set_header Host $host;
    }}
    location /software/ {{
        proxy_pass {t};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }}
    location = /software {{ return 301 /software/; }}
    location /software/simplay-dl/ {{{LOGIN_GATE}
{ACTIVITY_LOG}
        proxy_pass https://192.168.0.76:8446/downloads/;
        proxy_set_header Host $proxy_host;
        proxy_ssl_verify off;
        proxy_buffering off;
        proxy_read_timeout 1800s;
    }}
    location @hub_login {{ return 302 /hub/login?next=$request_uri; }}
    location @hub_down {{
        rewrite ^ /hub/down break;
        proxy_pass {t};
        proxy_set_header X-Original-URI $request_uri;
        proxy_set_header Host $host;
    }}
    include {h.get("apps_conf", "/etc/nginx/mkt-apps.conf")};"""


HOME_BTN_HTML = '''<a href="/" style="position:fixed;left:12px;bottom:12px;z-index:2147483000;padding:6px 13px;border-radius:999px;background:#1f2430;color:#fff;font:700 13px/1.5 sans-serif;text-decoration:none;opacity:.88;box-shadow:0 2px 8px rgba(0,0,0,.25)">← 主页</a>'''


def home_btn(site):
    """固定入口的页面左下角加“← 主页”。"""
    if site.get("home_btn") is False:     # 自己页面里已经有“主页”按钮的（竞品洞察工作台），不再叠一个
        return ""
    enc = "" if site.get("root_links") else '\n        proxy_set_header Accept-Encoding "";'   # 有 root_links 的已经设过了
    return enc + f"\n        sub_filter '</body>' '{HOME_BTN_HTML}</body>';"


IDENTITY = """
        auth_request_set $hub_name $upstream_http_x_hub_name;
        auth_request_set $hub_role $upstream_http_x_hub_role;
        auth_request_set $hub_access $upstream_http_x_hub_access;
        proxy_set_header X-Hub-User $hub_user;
        proxy_set_header X-Hub-Name $hub_name;
        proxy_set_header X-Hub-Role $hub_role;
        proxy_set_header X-Hub-Access $hub_access;"""
NO_IDENTITY = """
        proxy_set_header X-Hub-User "";
        proxy_set_header X-Hub-Name "";
        proxy_set_header X-Hub-Role "";
        proxy_set_header X-Hub-Access "";"""


def site_gate(site):
    """sites.json 里写了 "login": true 的要先公司登录（中枢按权限表放行）；"identity": true 的再把中枢认定的
    身份（邮箱、姓名、身份、能操作/只读）交给它，浏览器自己带的同名请求头会被覆盖；"track": true 的进操作记录。"""
    out = LOGIN_GATE if site.get("login") else ""
    if site.get("login") and site.get("identity"):
        out += IDENTITY
    if site.get("track"):
        out += "\n" + ACTIVITY_LOG
    elif site.get("login"):
        out += "\n" + DETAIL_LOG       # 登录了但不进操作记录的（竞品洞察），也留详细请求日志查问题
    return out


def open_paths(site):
    """不走中枢登录的子路径（比如采集插件用自己的钥匙）。身份请求头一律清空，防止有人伪造。"""
    out = ""
    for sub in site.get("open_paths") or []:
        out += f"""
    location {site["path"]}{sub} {{
        proxy_pass {site["target"].rstrip("/")}/{sub};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Prefix {site["path"].rstrip("/")};
        proxy_read_timeout 300s;
        proxy_buffering off;
        client_max_body_size 110m;{NO_IDENTITY}
    }}"""
    return out


def fix_links(site):
    """An old site that links from the root (/play/…): those links get its path in front on the way out."""
    rules = site.get("root_links") or []
    if not rules:
        return ""
    pad = "\n        "
    body = "".join(f"""{pad}sub_filter 'href="/{r}' 'href="{site['path']}{r}';""" for r in rules)
    return f'{pad}proxy_set_header Accept-Encoding "";{body}{pad}sub_filter_once off;{pad}sub_filter_types text/html;'


def nginx(reg):
    domain = reg["domain"]
    blocks = [f"""# Generated from sites.json by build_portal.py — edit sites.json, not this file.
{ACTIVITY_FORMAT}
{DETAIL_FORMAT}
{APP_COOKIE_MAP}
# Browsers try https:// first; answering 443 at once (no certificate yet) makes them fall back to http without
# the ~2 s wait a closed port costs on Windows.
server {{
    listen 443 ssl default_server;
    ssl_reject_handshake on;
}}

server {{
    listen 80 default_server;
    server_name {domain} _;
    root {WEB_ROOT};
    index index.html;
    location / {{ try_files $uri $uri/ =404; }}
}}"""]
    tls = reg.get("tls")
    under = [s for s in reg["sites"] if s["mode"] == "path"]
    if tls:
        paths = "".join(f"""
    location = {s["path"].rstrip("/")} {{ return 301 {s["path"]}; }}
    location {s["path"]} {{
        proxy_pass {s["target"]};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Prefix {s["path"].rstrip("/")};
        proxy_read_timeout 300s;
        proxy_buffering off;
        client_max_body_size 110m;{fix_links(s)}{site_gate(s)}{home_btn(s)}
    }}{open_paths(s)}""" for s in under)
        blocks.append(f"""server {{
    listen 443 ssl;
    server_name {domain};
    ssl_certificate {tls["cert"]};
    ssl_certificate_key {tls["key"]};
    root {WEB_ROOT};
    index index.html;
    location / {{ try_files $uri $uri/ =404; }}{paths}{sso_callback(reg)}{hub_blocks(reg)}
}}""")
        if reg.get("hub"):
            # 只转给中枢。管理域的两份日志都省略查询参数，避免一次性登录票据落盘。
            admin_headers = """    add_header X-Frame-Options DENY always;
    add_header Content-Security-Policy "frame-ancestors 'none'" always;
    add_header Referrer-Policy no-referrer always;
    access_log /var/log/mkt-hub/requests.log mkt_detail;
    access_log /var/log/mkt-hub/activity.log mkt_activity;"""
            blocks.append(f"""server {{
    listen 80;
    server_name mkt-admin.bolegames.com;
{admin_headers}
    return 301 https://mkt-admin.bolegames.com$request_uri;
}}

server {{
    listen 443 ssl;
    server_name mkt-admin.bolegames.com;
    ssl_certificate {tls["cert"]};
    ssl_certificate_key {tls["key"]};
{admin_headers}
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_hide_header X-Frame-Options;
    proxy_hide_header Content-Security-Policy;
    proxy_hide_header Referrer-Policy;
    location = /hub/admin-login {{
        # nginx 的上游错误信息会带完整请求行。兑换失败仍写上面两份去参数的访问日志。
        error_log /dev/null;
        proxy_pass {reg["hub"]["target"].rstrip("/")};
    }}
    location / {{
        proxy_pass {reg["hub"]["target"].rstrip("/")};
        client_max_body_size 1100m;
        client_body_temp_path /data/nginx-body;
        proxy_read_timeout 1200s;
        proxy_send_timeout 600s;
    }}
}}""")
        # The Hub homepage needs the same secure origin as its account and UI endpoints.
        # Keep the default HTTP host's behavior for other paths.
        entries = ("/", "/index.html") if reg.get("hub") else ()
        redirects = "".join(f"\n    location = {path} {{ return 301 https://{domain}$request_uri; }}" for path in entries)
        redirects += "".join(f"\n    location {s['path']} {{ return 301 https://$host$request_uri; }}" for s in under)
        blocks[0] = blocks[0].replace("    location / { try_files $uri $uri/ =404; }\n}", "    location / { try_files $uri $uri/ =404; }"
                                      + redirects + "\n}")
    for s in reg["sites"]:
        if s["mode"] in ("link", "path"):      # a card on the homepage; a path is served in the https block above
            continue
        if s["mode"] == "moved":               # an old address that now lives under a path of the main address
            blocks.append(f"server {{\n    listen 80;\n    server_name {s['host']}.{domain};\n    location / {{ return 301 https://{domain}{s['to'].rstrip('/')}$request_uri; }}\n}}")
            continue
        host = f'{s["host"]}.{domain}'
        if s["mode"] == "proxy":
            # An https backend (SimPlay's servers) expects its own address as Host; our own sites get the new domain.
            host_header = "$proxy_host" if s["target"].startswith("https") else "$host"
            start = f'    location = / {{ return 302 {s["path"]}; }}\n' if s.get("path") else ""
            # SimPlay's servers refuse any request that carries X-Forwarded-* headers, so those go to our own sites only.
            forwarded = ("" if s["target"].startswith("https") else
                         '        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n        proxy_set_header X-Forwarded-Proto $scheme;\n')
            body = (start + f'    location / {{\n        proxy_pass {s["target"]};\n        proxy_set_header Host {host_header};\n'
                    + forwarded + '        proxy_ssl_verify off;\n        client_max_body_size 200m;\n    }')
        else:
            # The bare subdomain opens the page people actually use (e.g. /admin); other paths pass through.
            start = s.get("path", "/")
            body = (f'    location = / {{ return 302 {s["target"]}{start}; }}\n'
                    f'    location / {{ return 302 {s["target"]}$request_uri; }}')
        blocks.append(f"server {{\n    listen 80;\n    server_name {host};\n{body}\n}}")
    return "\n\n".join(blocks) + "\n"


def card_path(reg, s):
    """卡片在本站的路径（主页按它隐藏没权限的卡片）。不在本站的返回空。"""
    if s["mode"] == "path":
        return s["path"]
    url = s.get("url") or ""
    prefix = "https://" + reg["domain"]
    return url[len(prefix):] if s["mode"] == "link" and url.startswith(prefix + "/") else ""


def homepage(reg, template=HERE / "index.template.html"):
    cards = "".join(
        f'<a class="site" data-category="{escape(s.get("group") or ("下载" if s.get("software") else "市场工具"))}" href="{escape(s["url"] if s["mode"] == "link" else "https://" + reg["domain"] + s["path"] if s["mode"] == "path" else "http://" + s["host"] + "." + reg["domain"] + "/")}"'
        + (f' data-path="{escape(card_path(reg, s))}"' if card_path(reg, s) else "")
        + f' aria-label="打开应用：{escape(s["name"])}"><span class="catalog-entry-main">'
        f'<span class="catalog-icon" aria-hidden="true">{escape(s["name"][:1])}</span>'
        f'<span class="catalog-entry-copy"><strong>{escape(s["name"])}</strong><span class="desc">{escape(s["desc"])}</span>'
        + (f'<span class="tip">{escape(s["tip"])}</span>' if s.get("tip") else "") + '</span></span><span class="go">'
        + (f'<em class="by">{escape(s["owner"])} 发布</em>' if s.get("owner") else "")
        + '<span class="hub-icon-action hub-card-action" aria-hidden="true">↗</span></span></a>'
        for s in reg["sites"] if not s.get("hidden") and card_path(reg, s).rstrip("/") != "/software")
    if template.is_file():
        page = template.read_text(encoding="utf-8").replace("<!--SITES-->", cards)
        marker = "<!--HUB-SCRIPT-POLICY-->"
        if marker in page:
            # The standalone portal packaging tools can render the homepage without the Hub bundle.
            if not (HUB / "webui.py").is_file():
                return page.replace(marker, "")
            sys.path.insert(0, str(HUB))
            try:
                from webui import script_policy
            finally:
                sys.path.remove(str(HUB))
            hashes = []

            def integrity(match):
                content = (HUB / "ui" / match[2]).read_bytes()
                digest = "sha256-" + base64.b64encode(hashlib.sha256(content).digest()).decode("ascii")
                hashes.append(f"'{digest}'")
                return f'{match[1]} integrity="{digest}">'

            page = re.sub(r'(<script[^>]* src="/hub/ui/([\w.-]+\.js)")>', integrity, page)
            policy = script_policy(" ".join(hashes))
            page = page.replace(marker, f'<meta http-equiv="Content-Security-Policy" content="{policy}">')
        return page
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>市场部入口</title></head><body><h1>市场部入口</h1>{cards}</body></html>')


def main():
    reg = json.loads((HERE / "sites.json").read_text(encoding="utf-8"))
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    (out / "mkt.conf").write_text(nginx(reg), encoding="utf-8", newline="\n")
    page = homepage(reg)
    # index.base.html 给中枢用：上架的应用会填进 <!--HUB-APPS--> 的位置；index.html 是还没有上架应用时的样子
    (out / "index.base.html").write_text(page, encoding="utf-8", newline="\n")
    (out / "index.html").write_text(page.replace("<!--HUB-APPS-->", ""), encoding="utf-8", newline="\n")
    print(out / "mkt.conf", out / "index.html", out / "index.base.html")


if __name__ == "__main__":
    main()
