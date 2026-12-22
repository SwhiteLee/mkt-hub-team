"""Shared layout for the hub's own pages."""
import json
import re
from html import escape

SCRIPTS = ("theme.js", "account.js", "react.js", "react-dom.js")
VIEW_TYPE = "application/vnd.mkt-hub.view+json"
PAGE_SCRIPTS = {"admin", "appearance", "guide", "log", "me", "notices", "software"}
GROUPS = (
    ("发布管理", (
        ("s-wait", "审核上架"), ("s-draft", "内测区"), ("s-live", "已上架项目"),
    )),
    ("权限与功能", (("s-login", "人员与权限"), ("s-share", "Share 素材库"),
                    ("s-dir", "通讯录名单"), ("notices", "钉钉通知"))),
    ("系统", (("s-server", "服务器"),
              ("log", "操作记录"), ("s-more", "其他后台"))),
)
DESTINATIONS = {"notices": "/admin/notices", "log": "/log/"}


def assets(*, nonce="", page=""):
    authorization = f' nonce="{escape(nonce)}"' if nonce else ""
    styles = ("reset.css", "home.css", "pages.css", "components.css", "management.css", "p3-layout.css", "projects.css")
    scripts = (*SCRIPTS, "dayjs.js", "antd.js", "icons.js", "appearance.js", "components.js", "home.js",
               "public-pages.js", "console.js", "project-editor.js", "navigation.js")
    if page in PAGE_SCRIPTS:
        scripts += (page + "-page.js",)
    css = "".join(f'<link rel="stylesheet" href="/hub/ui/{name}">' for name in styles)
    return css + "".join(
        f'<script{" defer" if name != "theme.js" else ""}{authorization} src="/hub/ui/{name}"></script>'
        for name in scripts
    )


def script_policy(sources, image_origin=""):
    images = " " + image_origin if image_origin else ""
    return ("default-src 'none'; script-src " + sources + " 'strict-dynamic'; "
            f"style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' https: data: blob:{images}; "
            "media-src 'self' blob:; font-src 'self' data:; form-action 'self'; base-uri 'none'")


def secure_assets(nonce, page, image_origin=""):
    policy = script_policy(f"'nonce-{nonce}'", image_origin)
    return f'<meta http-equiv="Content-Security-Policy" content="{policy}">' + assets(nonce=nonce, page=page)


def view(page, title, main, profile, *, body_class="hub-portal hub-interior", sidebar="", styles="", sidecars=""):
    return json.dumps(dict(page=page, title=title, bodyClass=body_class, main=main, profile=profile,
                           sidebar=sidebar, styles=styles, sidecars=sidecars), ensure_ascii=False)


def template_view(html, page, profile, sidebar):
    # These are repository-owned templates. Sidecars and page styles are explicitly marked in them.
    body = re.search(r'<body class="([^"]+)"', html)[1]
    main = re.search(r"<main\b.*?</main>", html, re.S)[0]
    title = re.search(r"<title>(.*?)</title>", html, re.S)[1]
    styles = "".join(re.findall(r"<style data-hub-page-style>.*?</style>", html, re.S))
    sidecars = "".join(match[0] for match in re.finditer(r"<(\w+) data-hub-page-sidecar\b.*?</\1>", html, re.S))
    return view(page, title, main, profile, body_class=body, sidebar=sidebar, styles=styles, sidecars=sidecars)


def masthead(origin="", console=False, page="", account=None):
    home = "/hub/workbench/" if (account or {}).get("workbench_origin") else escape(origin) + "/"
    login = escape(origin) + "/hub/login/start"
    navigation = (f'<nav class="hub-main-nav" aria-label="网站导航"><a href="{home}#apps">应用集</a>'
                  f'<a href="{home}software/">软件下载</a></nav>')
    profile = f' data-account="{escape(json.dumps(account, ensure_ascii=False))}"' if account is not None else ""
    return (f'<div id="hub-page-header" data-hub-area="{"console" if console else "public"}"'
            f' data-main-origin="{escape(origin)}" data-page="{escape(page)}"{profile}>'
            f'<header class="hub-main-header"><div class="hub-main-bar">'
            f'<a class="hub-main-brand" href="{home}">博乐市场中枢</a>{navigation}'
            f'<a class="hub-account-menu" href="{login}">登录</a></div></header></div>')


AUDIT_LINKS = (
    '<a class="row linkrow" href="/admin/notices" id="noticerow" hidden><div><h3>钉钉通知</h3>'
    '<div class="meta">查看发送记录，开通或暂停应用通知。</div></div></a>'
    '<a class="row linkrow" href="/log/" id="logrow" hidden><div><h3>操作记录</h3>'
    '<div class="meta">按时间、人员和应用查询记录，导出 CSV。</div></div></a>'
)


def console_nav(active, can_audit=False):
    accessible = []
    for title, entries in GROUPS:
        links = []
        for key, label in entries:
            if key in {"log", "notices"} and not can_audit:
                continue
            path = DESTINATIONS.get(key, "/admin/#" + key)
            current = ' aria-current="page"' if key == active else ""
            links.append(f'<li><a href="{escape(path)}" data-console-key="{key}"{current}><span>{label}</span></a></li>')
        accessible.append(f'<div class="console-group"><p>{title}</p><ul>{"".join(links)}</ul></div>')
    return ('<aside class="console-sider"><nav class="console-menu" aria-label="管理员控制台模块">'
            f'<h2 class="console-sider-title">管理员控制台</h2>{"".join(accessible)}</nav></aside>')


def document(title, body, *, page="", script="", origin="", nonce="", account=None):
    bundle = secure_assets(nonce, page, origin if account else "") if nonce else assets(page=page)
    body_class = "hub-portal" if page == "portal" else "hub-portal hub-interior"
    page_title = title if page == "portal" else title + " · 博乐市场中枢"
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(page_title)}</title>{bundle}</head>'
            f'<body class="{body_class}" data-hub-page="{escape(page)}">'
            f'{masthead(origin, page=page, account=account)}{body}{script}</body></html>')


def result(title, message, action="回到首页", target="/", *, origin=""):
    home = escape(origin) + "/"
    body = ('<main class="hub-page-inner"><nav class="hub-breadcrumb" aria-label="当前位置">'
            f'<a href="{home}">公共首页</a><span aria-hidden="true">/</span><span aria-current="page">{escape(title)}</span></nav>'
            f'<section class="hub-result"><h1>{escape(title)}</h1><p>{escape(message)}</p>'
            f'<a class="hub-primary" href="{escape(target)}">{escape(action)}</a></section></main>')
    return document(title, body, origin=origin)
