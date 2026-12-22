"""中枢的软件下载列表、安装包详情和内测软件预览。"""
import hashlib
import re
import time
from html import escape
from pathlib import Path
from urllib.parse import quote

import webui
import showcase

META_FILES = {"app.json", "AGENTS.md", "CLAUDE.md", ".gitignore", "开始看这里.txt", "index.html", "发布规矩.md", "publish.py"}
ICON_NAMES = ("icon.png", "logo.png", "icon.svg", "logo.svg", "icon.webp", "logo.webp", "icon.jpg", "logo.jpg", "icon.jpeg", "logo.jpeg")
SUMS = re.compile(r"(sha\d*|md5|checksum|校验)", re.I)
OS_OF = {".exe": "Windows", ".msi": "Windows", ".pkg": "Mac", ".dmg": "Mac", ".apk": "安卓", ".crx": "浏览器插件"}


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(folder):
    """主文件（下载按钮）、说明（显示在详情里）。校验码文件忽略（系统自己算），图标文件只当图标。"""
    folder = Path(folder)
    main, docs = [], []
    for f in sorted(folder.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(folder).as_posix()
        if rel in META_FILES or rel.lower() in ICON_NAMES or rel.startswith((".", "hub-assets/")) or "/." in rel:
            continue
        size = f.stat().st_size
        low = f.suffix.lower()
        if low in (".txt", ".md") and SUMS.search(f.name):
            continue
        if low in (".txt", ".md") and size < 20000:
            docs.append((rel, f.read_text(encoding="utf-8-sig", errors="ignore")))
            continue
        main.append((rel, size))
    if not main:   # 只有文本的话，文本本身就是要下载的东西
        main = [(rel, len(text.encode())) for rel, text in docs]
        docs = []
    return main, docs


def file_infos(folder, cached=None):
    """主文件的名字、大小、校验码（有缓存就用缓存，没有就现算）。"""
    main, docs = classify(folder)
    cache = {f["name"]: f for f in (cached or [])}
    out = []
    for rel, size in main:
        c = cache.get(rel)
        sha = c["sha256"] if c and c.get("size") == size else sha256_of(Path(folder) / rel)
        out.append({"name": rel, "size": size, "sha256": sha})
    return out, docs


def find_icon(folder):
    for n in ICON_NAMES:
        for f in Path(folder).iterdir():
            if f.is_file() and f.name.lower() == n:
                return f.name
    return None


def steps_html(text):
    raw = [l.strip() for l in (text or "").splitlines() if l.strip()]
    if len(raw) == 1 and raw[0].count("。") >= 2:          # 一大段话就按句号拆成几步
        raw = [s.strip() + "。" for s in raw[0].split("。") if s.strip()]
    lines = [re.sub(r"^\s*(?:\d+[.、)）]|[-*·•])\s*", "", l) for l in raw]
    if not lines:
        return ""
    if len(lines) == 1:
        return f"<p>{escape(lines[0])}</p>"
    return "<ol>" + "".join(f"<li>{escape(l)}</li>" for l in lines) + "</ol>"


def icon_html(c):
    if c.get("icon"):
        return f'<img class="software-icon" src="{escape(c["icon"])}" alt="">'
    letter = c["name"].strip()[:1] or "·"
    return f'<span class="catalog-icon software-icon" aria-hidden="true">{escape(letter)}</span>'


def gallery(shots):
    if not shots:
        return ""
    first = shots[0]
    thumbs = controls = ""
    if len(shots) > 1:
        controls = ('<button type="button" data-slide="-1" aria-label="上一张">‹</button>'
                    '<button type="button" data-slide="1" aria-label="下一张">›</button>')
        thumbs = "".join(
            f'<button type="button" data-frame="{i}" aria-label="第 {i+1} 张" aria-pressed="{str(i == 0).lower()}"'
            f' data-demo="{int(s["illustration"])}"><img src="{escape(s["url"])}" alt=""></button>'
            for i, s in enumerate(shots))
        thumbs = f'<div class="shot-strip">{thumbs}<output>1 / {len(shots)}</output></div>'
    return ('<section class="software-frame shot-gallery" aria-label="软件截图">'
            '<div class="shot-stage"><button type="button" class="shot-main" aria-label="放大查看">'
            f'<img src="{escape(first["url"])}" alt="软件预览"><span class="shot-label"'
            f'{" " if first["illustration"] else " hidden"}>功能示意图</span><span class="shot-expand">⤢</span>'
            f'</button>{controls}</div>{thumbs}</section>')


def card(c, detail=False, *, show_cover=True, directory="/software/"):
    slug = escape(c["slug"])
    name = escape(c["name"])
    desc = escape(c["desc"])
    icon = icon_html(c)
    facts = [f"版本 {escape(c['version'])}" if c.get("version") else "", escape(c.get("date") or ""),
             f"{escape(c['owner'])} 发布" if c.get("owner") else "", "软件内自动更新" if c.get("auto_update") else ""]
    meta = "".join(f"<span>{x}</span>" for x in facts if x)
    if not detail:
        return (f'<a class="software-tile" data-category="{escape(c.get("group") or "软件工具")}" id="{slug}" '
                f'href="{directory}?app={quote(c["slug"])}" aria-label="下载详情：{name}">'
                f'<span class="catalog-entry-main">{icon}<span class="catalog-entry-copy">'
                f'<strong>{name}</strong><span class="desc">{desc}</span></span></span>'
                f'<span class="hub-card-meta"><span class="package-facts" '
                f'data-version="{escape(c.get("version") or "")}" data-owner="{escape(c.get("owner") or "")}">{meta}</span>'
                f'<span class="hub-icon-action hub-card-action" aria-hidden="true">↓</span></span></a>')
    btns = "".join(
        f'<div class="package-row"><div><strong>{escape(os_ or (c["name"] if label == "下载" else label.removeprefix("下载 ")))}</strong>'
        f'<small>{escape(sub)}</small></div>'
        f'<a class="hub-primary" href="{escape(href)}" data-os="{escape(os_ or "")}"{attrs}>'
        f'<span>{escape(label)}</span></a></div>' for label, href, sub, os_, attrs in c["buttons"])
    notes = []
    if c.get("notes"):
        changes = "".join(f"<p>{escape(line)}</p>" for line in c["notes"].splitlines() if line.strip())
        notes.append(f"<details open><summary>本次更新</summary>{changes}</details>")
    if c.get("how"):
        notes.append(f'<details open><summary>安装说明</summary>{steps_html(c["how"])}</details>')
    for title, text in c.get("docs") or []:
        notes.append(f'<details><summary>{escape(title)}</summary>{steps_html(text)}</details>')
    if c.get("sums"):
        rows = "".join(f"<div><span>{escape(n)}</span><code>{escape(h)}</code></div>" for n, h in c["sums"])
        notes.append(f'<details class="sums"><summary>校验码（SHA-256）</summary>{rows}</details>')
    artwork = (f'<div class="software-frame"><img src="/hub/ui/cover-{slug}.webp" alt=""></div>'
               if show_cover and c["slug"] in {"simplay", "pack", "type", "toolbox"} else "")
    if c.get("screenshots"):
        artwork = gallery(c["screenshots"])
    facts_line = f'<div class="package-facts">{meta}</div>' if meta else ""
    story = f'<section class="software-box software-notes" aria-label="软件说明">{"".join(notes)}</section>' if notes else ""
    return (f'<article id="{slug}"><header class="software-heading"><span class="software-mark">{icon}</span><div>'
            f'<h1>{name}</h1><p>{desc}</p>{facts_line}</div></header>'
            f'<div class="software-layout">{artwork}'
            f'<div class="software-stack"><section class="software-box software-packages">'
            f'<h2>安装包</h2><div class="package-list{" many" if len(c["buttons"]) > 1 else ""}">'
            f'{btns or "<p>暂无可下载的文件。</p>"}<p class="status" role="status"></p></div></section>{story}</div></div></article>')


def hub_card(app, folder, cached_files=None, base=None, *, detail=False, show_cover=True, directory="/software/"):
    """中枢发布的软件。base 是文件的网址前缀。"""
    files, docs = file_infos(folder, cached_files)
    base = base or ("/" + app["slug"] + "/")
    many = len(files) > 1
    buttons = []
    for f in files:
        ext = Path(f["name"]).suffix.lower()
        os_name = OS_OF.get(ext)
        label = f"下载 {os_name} 版" if many and os_name else (f"下载 {Path(f['name']).stem}" if many else "下载")
        sub = " · ".join(x for x in (os_name if not many else "", ext.lstrip("."), human_size(f["size"])) if x)
        buttons.append((label, base + quote(f["name"]), sub, os_name or "", " download"))
    how = app.get("how") or ""
    doc_blocks = []
    for rel, text in docs:
        if not how and len(docs) == 1:
            how = text
        else:
            doc_blocks.append((Path(rel).stem, text))
    presentation = showcase.fields(app)
    icon = find_icon(folder) if "icon_asset" not in app else None
    date = time.strftime("%m月%d日更新", time.localtime(app["published_at"])).lstrip("0") if app.get("published_at") else ""
    return card({"name": app["name"], "desc": app.get("desc", ""), "slug": app["slug"],
                 "icon": presentation["icon"] or (base + quote(icon) if icon else None),
                 "screenshots": presentation["screenshots"], "version": app.get("version"), "date": date,
                 "owner": app.get("owner_name"), "group": app.get("group"), "buttons": buttons, "notes": app.get("notes"), "how": how,
                 "docs": doc_blocks, "sums": [(f["name"], f["sha256"]) for f in files]}, detail,
                show_cover=show_cover and not app.get("screens_cleared"), directory=directory), files


RECOMMEND_PACKAGE = r"""
(function(){
  const agent = navigator.userAgent;
  const desktopMac = /Macintosh|Mac OS X/.test(agent) && !/iPhone|iPad/.test(agent);
  const os = desktopMac ? 'Mac' : /Windows/.test(agent) ? 'Windows' : '';
  if (!os) return;
  document.querySelectorAll('.package-list.many').forEach(list => {
    const match = list.querySelector('[data-os="' + os + '"]');
    if (!match) return;
    const row = match.closest('.package-row');
    row.classList.add('mine');
    const hint = row.querySelector('small');
    hint.append(hint.textContent ? ' · 推荐' : '推荐');
  });
})();
"""


# Keep the archived index usable alongside an older Hub without the shared UI bundle.
STANDALONE_STYLE = """
:root { color-scheme: light dark; font: 16px/1.6 system-ui, sans-serif; }
main { max-width: 800px; margin: auto; padding: 24px; }
nav { display: flex; flex-wrap: wrap; gap: 8px; }
.hub-software-back { display: inline-grid; place-items: center; width: 40px; height: 40px; color: inherit;
  border: 1px solid currentColor; border-radius: 6px; text-decoration: none; }
.hub-software-back svg { width: 20px; height: 20px; }
h1, h2 { line-height: 1.25; }
.software-heading img { width: 48px; height: 48px; object-fit: contain; }
.package-row a { display: inline-flex; flex-wrap: wrap; gap: 8px; padding: 8px 12px; margin: 0 8px 8px 0;
  border: 1px solid currentColor; border-radius: 8px; text-decoration: none; }
.package-list { display: grid; gap: 8px; }
.package-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.package-row small { display: block; }
.package-list .mine { order: -1; font-weight: 700; }
.package-list .status:empty { display: none; }
.package-facts { display: flex; flex-wrap: wrap; gap: 8px; }
details { margin-block: 8px; }
code { overflow-wrap: anywhere; }
"""


def page(title, lede, cards, *, detail=False, standalone=False, fragment=False, profile=None, nonce="",
         origin="", directory="/software/"):
    if detail:
        back = (f'<a class="hub-icon-action hub-software-back" href="{escape(directory)}" aria-label="返回软件下载" title="返回软件下载">'
                '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2"'
                ' stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5m7 7-7-7 7-7"/></svg></a>')
        body = back + "".join(cards)
    else:
        heading = f'<div id="hub-software-heading"><h1>{escape(title)}</h1><p>{escape(lede)}</p></div>'
        body = heading + ('<div class="software-grid">' + "".join(cards) + "</div>"
                          if cards else '<div class="software-grid"><p>暂无可下载软件。</p></div>')
    content = f'<main class="hub-software"><div class="hub-public-main">{body}</div></main>'
    if standalone:
        recommendation = f"<script>{RECOMMEND_PACKAGE}</script>" if detail else ""
        return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<title>{escape(title)}</title><style>{STANDALONE_STYLE}</style></head>'
                f'<body>{content}{recommendation}</body></html>')
    if fragment:
        return webui.view("software", title + " · 博乐市场中枢", content, profile)
    return webui.document(title, content, page="software", nonce=nonce, origin=origin, account=profile)


# ---------------------------------------------------------------- SimPlay（读它公开的下载页和版本列表，不改它）
SIMPLAY_PROXY = "/software/simplay-dl/"


def simplay_card(page_html, releases, cfg, *, detail=False, queue_page=""):
    """page_html：SimPlay /downloads 页面；releases：/downloads/releases.json。cfg：sites.json 里的说明文字。"""
    links = dict((label, q) for q, label in re.findall(r'data-q="([^"]+)"\s+data-label="([^"]+)"', page_html))
    logo = re.search(r'<img class="logo"[^>]*src="(data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+)"', page_html)
    latest = {}
    for r in sorted(releases.get("releases", []), key=lambda r: r.get("sequence", 0)):
        latest[r.get("platform")] = r
    buttons, notes, ver = [], [], []
    for plat, label, os_, ext in (("windows", "下载 Windows 版", "Windows", "exe"), ("mac", "下载 Mac 版", "Mac", "pkg")):
        q = links.get(label)
        if not q:
            continue
        r = latest.get(plat, {})
        size = human_size(r["full_bytes"]) if r.get("full_bytes") else ""
        sub = " · ".join(x for x in (r.get("version", ""), size) if x)
        if queue_page:
            buttons.append((label, queue_page + "#" + plat, sub, os_, ' target="_blank" rel="noopener"'))
        else:
            buttons.append((label, SIMPLAY_PROXY + q.removeprefix("/downloads/"), sub, os_,
                            f' data-q="{escape(q)}" data-base="{SIMPLAY_PROXY}"'))
        if r.get("notes"):
            notes.append(f"{os_} 版：{r['notes']}")
        if r.get("version"):
            ver.append(f"{os_} {r['version']}")
    if not buttons:
        return ""
    return card({"name": cfg.get("name", "SimPlay"), "desc": cfg.get("desc", ""), "slug": "simplay",
                 "icon": logo.group(1) if logo else None, "version": " / ".join(ver), "buttons": buttons,
                 "notes": "\n".join(notes), "how": cfg.get("how", ""), "docs": list((cfg.get("docs") or {}).items()),
                 "auto_update": True}, detail)
