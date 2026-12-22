"""中枢展示资料。图片单独落盘，只给能看对应版本的人读取。"""
import base64
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import zlib
from pathlib import Path

import core

try:
    from PIL import Image, ImageDraw, ImageOps, features
except ImportError:
    Image = None

HAS_WEBP = bool(Image and features.check("webp"))
PNG = b"\x89PNG\r\n\x1a\n"

PREFIX = "/hub/project-media/"
IMAGE_LIMIT = 6 * 1024 * 1024
REQUEST_LIMIT = 32 * 1024 * 1024
FIXED = {"fixed-insight": ("竞品分析", "查看竞品投放趋势和创意表现。"),
         "fixed-reports": ("竞品分析", "浏览竞品素材报告。")}
COMMON = ("name", "group", "display_name", "display_group", "icon_asset", "icon_auto")
MEDIA_NAME = re.compile(r"[0-9a-f]{64}\.(?:webp|png)")


def related(apps, a):
    return [b for b in apps.values() if b.get("owner_email") and core.share_key(b) == core.share_key(a)]


def assets(app):
    return {x for x in [app.get("icon_asset"), *(p["file"] for p in app.get("screens", []))] if x}


def url(app, file):
    return PREFIX + app["id"] + "/" + file if file else ""


def fields(app):
    props = dict(icon=url(app, app.get("icon_asset")), how=app.get("how", ""),
                 upload_format="webp" if HAS_WEBP else "png",
                 screenshots=[dict(url=url(app, p["file"]), illustration=p["illustration"])
                              for p in app.get("screens", [])],
                 auto_screens=not app.get("screens_cleared"), group=app.get("group", ""))
    # 编辑中若发生新发布、下架或另一次保存，拒绝旧页面覆盖。
    values = [props, *(app.get(k) for k in ("name", "desc", "type", "version", "published_at",
                                           "status", "in_nav", "media_revision"))]
    props["revision"] = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
    return props


def media_name(blob):
    return hashlib.sha256(blob).hexdigest() + (".png" if blob.startswith(PNG) else ".webp")


def _png(header, rows):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(data, zlib.crc32(tag))))
    return PNG + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def _basic_png(raw):
    """仅有标准库时，接收浏览器画布生成的 8 位 RGB/RGBA PNG，校验后只保留图像数据。"""
    if not raw.startswith(PNG):
        raise core.Refuse("当前环境只接收 PNG 发布图片。也可在「编辑信息」选择原图，由网页转换。")
    invalid = core.Refuse("请使用有效的非交错 RGB 或 RGBA 静态 PNG 图片，最多 1600 万像素。")
    offset, header, compressed = len(PNG), None, bytearray()
    while offset + 12 <= len(raw):
        length, tag = struct.unpack_from(">I4s", raw, offset)
        end = offset + 8 + length
        if end + 4 > len(raw) or zlib.crc32(raw[offset+4:end]) != struct.unpack_from(">I", raw, end)[0]:
            raise invalid
        data = raw[offset+8:end]
        offset = end + 4
        if header is None:
            if tag != b"IHDR" or length != 13 or data[8:] not in (b"\x08\x02\0\0\0", b"\x08\x06\0\0\0"):
                raise invalid
            header = data
            width, height = struct.unpack_from(">II", header)
            if not width or not height or max(width, height) > 8192 or width * height > 16000000:
                raise invalid
            stride = 1 + width * (4 if header[9] == 6 else 3)
        elif tag == b"IDAT":
            compressed.extend(data)
        elif tag == b"IEND":
            if length or offset != len(raw) or not compressed:
                raise invalid
            decoder = zlib.decompressobj()
            try:
                rows = decoder.decompress(compressed, height * stride + 1)
            except zlib.error as exc:
                raise invalid from exc
            if (len(rows) != height * stride or not decoder.eof or decoder.unused_data
                    or any(x > 4 for x in rows[::stride])):
                raise invalid
            return _png(header, rows)
        elif not tag[0] & 32 or tag in (b"acTL", b"fcTL", b"fdAT", b"tRNS"):
            raise invalid
    raise invalid


def normalise(raw, icon):
    if len(raw) > IMAGE_LIMIT:
        raise core.Refuse("单张图片不能超过 6 MB。")
    if Image is None:
        return _basic_png(raw)
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 16000000 or max(image.size) > 8192 or getattr(image, "is_animated", False):
                raise ValueError()
            image.load()
            pic = ImageOps.exif_transpose(image).convert("RGBA")
            resample = getattr(Image, "Resampling", Image).LANCZOS
            if icon:
                pic = ImageOps.fit(pic, (512, 512), method=resample)
            else:
                pic.thumbnail((2400, 2400), resample)
            buf = io.BytesIO()
            pic.save(buf, "WEBP" if HAS_WEBP else "PNG", quality=90)
            return buf.getvalue()
    except (Image.DecompressionBombError, ValueError, OSError, SyntaxError, OverflowError) as exc:
        raise core.Refuse("请选择有效的 PNG、JPG 或 WebP 静态图片，最多 1600 万像素。") from exc


def fallback(name, kind):
    """没有发布端 AI 或可用原图时，也为旧客户端保留一个有效的图标。"""
    hue = hashlib.sha256(name.encode()).digest()[0] % 5
    color = ("#345bd8", "#107c89", "#7549c5", "#1a76be", "#c24f35")[hue]
    if Image is None:
        # 无外部依赖也能生成默认四格图标，普通应用发布不依赖图片处理包。
        bg = bytes.fromhex(color[1:])
        tile = bg * 12 + (b"\xff" * 48 + bg * 8) * 2 + bg * 4
        row = b"\0" + tile
        blank = b"\0" + bg * 64
        rows = blank * 12 + row * 16 + blank * 8 + row * 16 + blank * 12
        return _png(struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0), rows)
    pic = Image.new("RGBA", (512, 512))
    pen = ImageDraw.Draw(pic)
    pen.rounded_rectangle((0, 0, 511, 511), radius=116, fill=color)
    if re.search("视频|转码|播放器|动效", name):
        pen.polygon([(195, 132), (389, 256), (195, 380)], fill="white")
    elif re.search("报告|分析|报表|统计", name):
        for i in range(3):
            pen.rounded_rectangle((116 + 100*i, 267 - 74*i, 188 + 100*i, 387), 16, fill="white")
    elif kind == "download":
        pen.line([(256, 116), (256, 320)], fill="white", width=45)
        pen.line([(163, 232), (256, 320), (349, 232)], fill="white", width=42, joint="curve")
        pen.rounded_rectangle((115, 365, 397, 405), 18, fill="white")
    else:
        for x in [119, 274]:
            for y in [119, 274]:
                pen.rounded_rectangle((x, y, x+119, y+119), 27, fill="white")
    buf = io.BytesIO()
    pic.save(buf, "WEBP" if HAS_WEBP else "PNG", lossless=True)
    return buf.getvalue()


class Media:
    def __init__(self, root):
        self.root = Path(root) / "project-media"

    def put(self, blob):
        name = media_name(blob)
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        target = self.root / name
        if not target.is_file():
            with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as tmp:
                tmp.write(blob)
            try:
                os.replace(tmp.name, target)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return name

    def clean(self, data, candidates):
        keep = set()
        for app in (*data["apps"].values(), *data.get("fixed_display", {}).values()):
            keep.update(assets(app))
        for name in candidates - keep:
            if MEDIA_NAME.fullmatch(name):
                try:
                    (self.root / name).unlink(missing_ok=True)
                except OSError:
                    pass

    def publish(self, app, peers, staged):
        """新包只补缺，不覆盖手动编辑。截图目录不进入安装包或应用站点。"""
        for peer in peers:
            if peer["stage"] == "lab" and peer["status"] == "approved" and app["stage"] == "live":
                continue
            for key in COMMON:
                if key in peer and (key not in ("name", "group") or peer.get("display_" + key)):
                    app[key] = peer[key]
        # 已上架的内测记录仅代表上次提交，新一轮从当前正式资料继承人工改动。
        live = next((p for p in peers if p["stage"] == "live"), {})
        previous = next((p for p in peers if p["id"] == app["id"]), {})
        if app["stage"] == "lab" and previous.get("status") == "approved" and live:
            for key in ("screens", "screens_cleared", "screens_edited", "screens_inherited", "display_desc", "display_how"):
                app.pop(key, None)
            for key in ("display_desc", "display_how"):
                if key in live and live["type"] == app["type"]:
                    app[key] = live[key]
        for key in ("name", "group", "desc", "how"):
            if "display_" + key in app:
                app[key] = app["display_" + key]
        folder = staged / "hub-assets"
        original = app.get("icon_asset")
        if not original or app.get("icon_auto"):
            for base in (folder, staged):
                found = next((base / f"{n}.{ext}" for n in ("icon", "logo") for ext in ("png", "webp", "jpg", "jpeg")
                              if (base / f"{n}.{ext}").is_file()), None)
                if found:
                    try:
                        if found.stat().st_size > IMAGE_LIMIT:
                            raise core.Refuse("图标不能超过 6 MB。")
                        app.update(icon_asset=self.put(normalise(found.read_bytes(), True)), icon_auto=False)
                        break
                    except core.Refuse:
                        if base == folder:
                            raise
            if not app.get("icon_asset"):
                app.update(icon_asset=self.put(fallback(app["name"], app["type"])), icon_auto=True)
        if app["type"] != "download":
            for field in ("screens", "screens_cleared", "screens_edited", "screens_inherited", "display_how", "how"):
                app.pop(field, None)
        elif (app["stage"] == "lab" and live.get("type") == "download" and not app.get("screens_edited")
              and (app.get("screens_inherited") or not app.get("screens"))):
            app.update(screens_inherited=True, screens=list(live.get("screens", [])),
                       screens_cleared=bool(live.get("screens_cleared")))
        if folder.is_dir():
            files = sorted(folder.iterdir())
            pattern = r"(screen|illustration)-[1-5]\.(png|webp|jpe?g)"
            if any(not p.is_file() or not re.fullmatch(r"(?:icon|logo)\.(?:png|webp|jpe?g)|" + pattern, p.name)
                   for p in files):
                raise core.Refuse("hub-assets 只放图标和 screen-1 至 screen-5 或 illustration-1 至 illustration-5。")
            pics = sorted((p for p in files if re.fullmatch(pattern, p.name)), key=lambda p: p.stem[-1])
            if len(pics) > 5 or len({p.stem[-1] for p in pics}) != len(pics) or (pics and app["type"] != "download"):
                raise core.Refuse("只有软件能配截图，最多 5 张，序号不能重复。")
            if pics and not app.get("screens") and not app.get("screens_cleared"):
                if any(p.stat().st_size > IMAGE_LIMIT for p in pics):
                    raise core.Refuse("单张截图不能超过 6 MB。")
                app["screens_inherited"] = False
                blobs = [normalise(p.read_bytes(), False) for p in pics]
                app["screens"] = []
                for p, blob in zip(pics, blobs):
                    app["screens"].append(dict(file=self.put(blob), illustration=p.name.startswith("illustration-")))
            for p in files:
                p.unlink()
            folder.rmdir()
        app["media_revision"] = core.new_rev()

    def prepare(self, req):
        """请求体解码在锁外，授权复核后才可落盘。"""
        if (not isinstance(req.get("versions", []), list) or len(req.get("versions", [])) > 2
                or any(not isinstance(row, dict) or not isinstance(row.get("screenshots", []), list)
                       or len(row.get("screenshots", [])) > 5 for row in req.get("versions", []))):
            raise core.Refuse("每个版本最多 5 张截图。")
        uploads = {}
        images = [req.get("icon")] + [v for row in req.get("versions", []) for v in row.get("screenshots", [])]
        for index, v in enumerate(images):
            if not isinstance(v, str) or not v.startswith("data:"):
                continue
            icon = index == 0
            if (v, icon) in uploads:
                continue
            if len(uploads) >= 11:
                raise core.Refuse("图片数量过多。")
            if not re.match(r"^data:image/(?:png|jpeg|webp);base64,", v):
                raise core.Refuse("不支持这种图片格式。")
            try:
                raw = base64.b64decode(v.split(",", 1)[1], validate=True)
            except ValueError as exc:
                raise core.Refuse("图片内容不完整，请重新选择。") from exc
            uploads[v, icon] = normalise(raw, icon)
        return uploads

    def edit(self, req, target, peers, uploads, admin):
        """先组装新副本。图片引用必须是该版本自己的，不接受外部地址或跨项目复制。"""
        def string(row, key, limit, *, required=True, multiline=False):
            v = row.get(key, "")
            if (not isinstance(v, str) or len(v) > limit or (required and not v.strip())
                    or any((ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029")
                           and not (multiline and c in "\r\n\t") for c in v)):
                raise core.Refuse("请检查名称、分类、简介和安装说明的内容与长度。")
            return v.strip()

        def image(value, icon=False):
            if not isinstance(value, str) or (value, icon) not in uploads:
                raise core.Refuse("请重新选择图片。")
            return media_name(uploads[value, icon])

        if "in_nav" in req and (not admin or type(req["in_nav"]) is not bool or target["type"] == "download"
                                or target.get("personal") or target.get("status") != "listed"):
            raise core.Refuse("只有管理员能设置已上架应用的导航。")
        name, group = string(req, "name", 40), string(req, "group", 20)
        if req.get("revision", fields(target)["revision"]) != fields(target)["revision"]:
            raise core.Refuse("项目已变动，请刷新后再编辑。")
        result = {x["id"]: dict(x) for x in peers}
        for app in result.values():
            app.update(name=name, group=group, display_name=name, display_group=group)
            if "icon" in req:
                app.update(icon_asset="" if req["icon"] is None else image(req["icon"], True), icon_auto=False)
        if "in_nav" in req:
            result[target["id"]]["in_nav"] = req["in_nav"]
        seen = set()
        for row in req.get("versions", []):
            aid = str(row.get("id", ""))
            app = result.get(aid)
            old = next((p for p in peers if p["id"] == aid), None)
            if not old or aid in seen or row.get("revision") != fields(old)["revision"]:
                raise core.Refuse("版本已变化，请刷新后再编辑。")
            seen.add(aid)
            if "desc" in row:
                app["desc"] = app["display_desc"] = string(row, "desc", 240, multiline=True)
            if app["type"] != "download" and {"screenshots", "how", "auto_screens"}.intersection(row):
                raise core.Refuse("只有软件可以设置截图和安装说明。")
            if "how" in row:
                app["how"] = app["display_how"] = string(row, "how", 600, required=False, multiline=True)
            if "screenshots" in row:
                old = {url(app, p["file"]): p for p in app.get("screens", [])}
                app["screens"] = [old[p] if isinstance(p, str) and p in old else
                                  dict(file=image(p), illustration=False) for p in row["screenshots"]]
                app["screens_edited"] = True
                app["screens_cleared"] = not app["screens"] and row.get("auto_screens") is not True
        for app in result.values():
            app["media_revision"] = core.new_rev()
        return result
