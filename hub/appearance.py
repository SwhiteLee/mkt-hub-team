"""Shared public presentation, edited by administrators and stored with Hub state."""
import base64
import binascii
import copy
import hashlib
import json
import math
import os
import re
import threading
from contextlib import nullcontext
from pathlib import Path

from core import Refuse

MB = 1024 * 1024
MAX_BODY = 90 * MB
MEDIA_PREFIX = "/hub/ui-media/"
COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
MEDIA_KEY = re.compile(r"[0-9a-f]{64}\.(?:png|jpg|gif|webp|ico|mp4|webm|woff2?|ttf|otf)\Z")
IMAGE = {"png", "jpg", "gif", "webp"}
VIDEO = {"mp4", "webm"}
FONT = {"woff", "woff2", "ttf", "otf"}
FORMATS = {
    "png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
    "ico": "image/x-icon", "mp4": "video/mp4", "webm": "video/webm",
    "woff": "font/woff", "woff2": "font/woff2", "ttf": "font/ttf", "otf": "font/otf",
}
PAGE_KEYS = ("home", "apps", "software")


class Conflict(Exception):
    pass


def format_of(data):
    signatures = {
        b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF87a": "gif", b"GIF89a": "gif",
        b"\x00\x00\x01\x00": "ico", b"\x1a\x45\xdf\xa3": "webm",
        b"wOFF": "woff", b"wOF2": "woff2", b"OTTO": "otf", b"\x00\x01\x00\x00": "ttf", b"true": "ttf",
    }
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp":
        return "mp4"
    return next((ext for header, ext in signatures.items() if data.startswith(header)), None)


def object_value(value):
    if not isinstance(value, dict):
        raise Refuse("外观设置的格式不正确。")
    return value


def color(value):
    if not isinstance(value, str) or not COLOR.fullmatch(value):
        raise Refuse("颜色格式不正确，请重新选择。")
    return value.lower()


def number(value, limit=None):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0 and (limit is None or value <= limit)
    except OverflowError:
        valid = False
    if not valid:
        raise Refuse("外观设置的数值不正确。")
    return value


def background_style(data):
    out = {}
    for key in ("shadeColor", "gradientColor"):
        if key in data:
            out[key] = color(data[key])
    for key, maximum in (("shadeOpacity", 100), ("gradientOpacity", 100), ("blur", 32), ("gradientAngle", 360)):
        if key in data:
            out[key] = number(data[key], maximum)
    return out


def marks(data):
    out = {}
    if "size" in data:
        out["size"] = number(data["size"])
    if data.get("family") in ("sans", "serif", "upload"):
        out["family"] = data["family"]
    if data.get("weight") in (400, 600, 700):
        out["weight"] = data["weight"]
    if data.get("color") is not None:
        out["color"] = color(data["color"])
    for key in ("italic", "underline", "strike"):
        if isinstance(data.get(key), bool):
            out[key] = data[key]
    return out


def page_text(data, field):
    runs_key = field + "Runs"
    if runs_key in data:
        raw = data[runs_key]
        if not isinstance(raw, list) or len(raw) > 1500:
            raise Refuse("标题的格式片段过多。")
        runs = []
        for item in raw:
            item = object_value(item)
            if not isinstance(item.get("text"), str):
                raise Refuse("标题需要填写文字。")
            runs.append({"text": item["text"], "marks": marks(object_value(item.get("marks", {})))})
        text_value = "".join(run["text"] for run in runs)
        result = {field: text_value, runs_key: runs}
    else:
        text_value = data.get(field)
        result = {field: text_value}
    if not isinstance(text_value, str) or not text_value.strip() or len(text_value) > 6000:
        raise Refuse("请填写标题和副标题，每项最多 6000 个字符。")
    return result


def media_assets(settings):
    yield from (settings.get(key) for key in ("logo", "darkLogo", "favicon", "background"))
    yield (settings.get("homeBackground") or {}).get("background")
    for page in (settings.get("pages") or {}).values():
        yield page.get("font")


class Appearance:
    def __init__(self, state_dir):
        self.folder = Path(state_dir) / "appearance"
        self.path = self.folder / "settings.json"
        self.files = self.folder / "media"
        self.lock = threading.RLock()
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"revision": 0, "settings": {}}

    def read(self):
        with self.lock:
            return copy.deepcopy(self.state)

    def file(self, name):
        if not MEDIA_KEY.fullmatch(name or ""):
            return None
        with self.lock:
            active = {asset["url"] for asset in media_assets(self.state["settings"]) if asset}
            path = self.files / name
            if MEDIA_PREFIX + name in active and path.is_file():
                return path.read_bytes(), FORMATS[name.rpartition(".")[2]]
        return None

    def save(self, request, *, commit_guard=None):
        request = object_value(request)
        submitted = object_value(request.get("settings"))
        with self.lock:
            old = self.state
            if type(request.get("revision")) is not int or request["revision"] != old["revision"]:
                raise Conflict("外观已由其他人更新。请重新打开页面后再保存。")
            pending = {}
            settings = self._settings(submitted, old["settings"], pending)
            snapshot = {"revision": old["revision"] + 1, "settings": settings}
            self.files.mkdir(parents=True, exist_ok=True)
            created = []
            temporary = self.path.with_suffix(".tmp")
            try:
                for name, data in pending.items():
                    target = self.files / name
                    if not target.exists():
                        created.append(target)
                        with target.open("xb") as handle:
                            handle.write(data)
                temporary.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                with commit_guard if commit_guard is not None else nullcontext():
                    os.replace(temporary, self.path)
                    self.state = snapshot
            except (OSError, ValueError):
                temporary.unlink(missing_ok=True)
                for target in created:
                    target.unlink(missing_ok=True)
                raise
            active = {asset["url"].removeprefix(MEDIA_PREFIX) for asset in media_assets(settings) if asset}
            try:
                for path in self.files.iterdir():
                    if MEDIA_KEY.fullmatch(path.name) and path.name not in active:
                        path.unlink()
            except OSError:
                pass
            return copy.deepcopy(snapshot)

    @staticmethod
    def _asset(value, old, allowed, maximum, pending):
        if value is None:
            return None
        value = object_value(value)
        if "data" not in value:
            if old and value.get("url") == old.get("url"):
                return old
            raise Refuse("素材已经更新，请重新选择文件。")
        name = value.get("name")
        encoded = value["data"]
        if not isinstance(name, str) or not name.strip() or len(name) > 250 or not isinstance(encoded, str):
            raise Refuse("素材文件不正确。")
        if len(encoded) > ((maximum * MB + 2) // 3) * 4:
            raise Refuse(f"素材不得超过 {maximum} MB。")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise Refuse("素材文件无法读取。") from None
        ext = format_of(data)
        if len(data) < 12 or len(data) > maximum * MB or ext not in allowed:
            raise Refuse(f"素材格式不支持，或超过 {maximum} MB。")
        asset_key = hashlib.sha256(data).hexdigest() + "." + ext
        pending[asset_key] = data
        kind = "video" if ext in VIDEO else "font" if ext in FONT else "image"
        return {"name": name, "kind": kind, "url": MEDIA_PREFIX + asset_key}

    def _settings(self, value, old, pending):
        out = background_style(value)
        if "accent" in value:
            out["accent"] = color(value["accent"])
        for key, allowed, maximum in (("logo", IMAGE, 2), ("darkLogo", IMAGE, 2), ("favicon", {"ico", "png"}, 2),
                                      ("background", IMAGE | VIDEO, 10)):
            out[key] = self._asset(value.get(key), old.get(key), allowed, maximum, pending)
        home = object_value(value.get("homeBackground", {}))
        out["homeBackground"] = background_style(home)
        out["homeBackground"]["background"] = self._asset(home.get("background"), (old.get("homeBackground") or {}).get("background"),
                                                         IMAGE | VIDEO, 10, pending)
        for key in ("lightBacklightColor", "darkBacklightColor", "glowColor"):
            if home.get(key) is not None:
                out["homeBackground"][key] = color(home[key])
        if "backlightOpacity" in home:
            out["homeBackground"]["backlightOpacity"] = number(home["backlightOpacity"], 100)
        out["pages"] = {}
        pages = object_value(value.get("pages", {}))
        previous_pages = old.get("pages", {})
        for key in PAGE_KEYS:
            if key not in pages:
                continue
            page = object_value(pages[key])
            item = {**page_text(page, "title"), **page_text(page, "subtitle")}
            sanitized = marks({**page, "family": page.get("fontFamily")})
            for mark in ("size", "family", "color", "weight", "italic"):
                if mark in sanitized:
                    item["fontFamily" if mark == "family" else mark] = sanitized[mark]
            item["font"] = self._asset(page.get("font"), previous_pages.get(key, {}).get("font"), FONT, 12, pending)
            out["pages"][key] = item
        return out
