"""南光AIGC 素材库 · 存储层 + HTTP 路由（单文件）

目录结构（两层，对应界面上的「图库」和「TAB」）：

    <素材根目录>/<图库>/<子分类>/001_小波浪短发.png    ← 图库=发型  子分类=短发（TAB）
    <素材根目录>/<图库>/image/001_小波浪短发.png      ← 未分类
    <素材根目录>/<图库>/001_小波浪短发.png            ← 直接丢在图库根上，也算未分类
    <素材根目录>/<图库>/index.json                    ← 图库索引

素材根目录优先级：
    1. 设置面板保存的路径（nanko_settings.json 里的 asset_root）
    2. 环境变量 NANKO_ASSET_ROOT
    3. 默认 <ComfyUI>/models/Nanko_Library
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import quote

from aiohttp import web
from PIL import Image
from server import PromptServer

import folder_paths

DEFAULT_LIBRARY_DIRNAME = "Nanko_Library"
SETTINGS_FILENAME = "nanko_settings.json"
INDEX_FILENAME = "index.json"
CATEGORY_IMAGE_SUBDIR = "image"
UNGROUPED_LABEL = "未分类"

DEFAULT_CATEGORIES = ["人像", "服装", "发型", "姿势"]
RESERVED_CATEGORY_NAMES = {CATEGORY_IMAGE_SUBDIR, ".trash", ".cache"}
SKIP_DIRS = {".trash", ".cache"}
MAX_SCAN_DEPTH = 3

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_SPACES = re.compile(r"\s+")
_INDEX_RE = re.compile(r"^(\d{3,})(?=[_\-. ]|$)")
_LEADING_INDEX_RE = re.compile(r"^\d{3,}[_\-. ]*")
_TOKEN_SPLIT_RE = re.compile(r"[_\-\s.]+")

THUMB_SIZE = 400
THUMB_QUALITY = 80
THUMB_FORMAT = "WEBP"

INDEX_VERSION = 1


# ==============================================================================
# 根目录 / 分类
# ==============================================================================

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _settings_path() -> str:
    return os.path.join(_PLUGIN_DIR, SETTINGS_FILENAME)


def load_settings() -> dict:
    try:
        with open(_settings_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(patch: dict) -> dict:
    data = load_settings()
    data.update(patch or {})
    try:
        with open(_settings_path(), "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return data


def configured_root() -> str:
    value = load_settings().get("asset_root")
    return value.strip() if isinstance(value, str) else ""


def comfy_root() -> str:
    return os.path.abspath(getattr(folder_paths, "base_path", os.getcwd()))


def models_dir() -> str:
    value = getattr(folder_paths, "models_dir", "")
    return os.path.abspath(value) if value else os.path.join(comfy_root(), "models")


def default_root() -> str:
    return os.path.join(models_dir(), DEFAULT_LIBRARY_DIRNAME)


def portable_path(path) -> str:
    full = os.path.abspath(os.path.expanduser(str(path or "")))
    base = comfy_root()
    try:
        rel = os.path.relpath(full, base)
    except ValueError:
        return full
    if rel == ".." or rel.startswith(".." + os.sep) or rel.startswith("../"):
        return full
    return rel.replace("\\", "/")


def resolve_path(text) -> str:
    raw = str(text or "").strip()
    if not raw:
        return default_root()
    raw = os.path.expanduser(raw)
    if os.path.isabs(raw) or re.match(r"^[a-zA-Z]:[\\/]", raw):
        return os.path.abspath(raw)
    return os.path.abspath(os.path.join(comfy_root(), raw.replace("/", os.sep)))


def asset_root() -> str:
    root = configured_root() or os.environ.get("NANKO_ASSET_ROOT", "").strip() or default_root()
    root = resolve_path(root)
    os.makedirs(root, exist_ok=True)
    return root


def root_display() -> str:
    return portable_path(asset_root())


def set_asset_root(raw) -> str:
    text = str(raw or "").strip()
    if not text:
        save_settings({"asset_root": ""})
        return asset_root()
    root = resolve_path(text)
    if os.path.exists(root) and not os.path.isdir(root):
        raise ValueError("目标路径不是文件夹")
    os.makedirs(root, exist_ok=True)
    save_settings({"asset_root": portable_path(root)})
    return root


def _drives() -> list[str]:
    if os.name != "nt":
        return []
    import string
    found = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if os.path.exists(root):
            found.append(root)
    return found


def list_subdirs(path: str = "") -> dict:
    raw = str(path or "").strip()
    target = resolve_path(raw) if raw else asset_root()
    if not os.path.isdir(target):
        target = asset_root()
    dirs = []
    try:
        with os.scandir(target) as entries:
            for entry in entries:
                if entry.is_dir() and not entry.name.startswith("."):
                    dirs.append({"name": entry.name, "path": entry.path})
    except OSError:
        pass
    dirs.sort(key=lambda item: item["name"].lower())
    parent = os.path.dirname(target)
    if parent == target or os.path.normcase(parent) == os.path.normcase(target):
        parent = ""
    shortcuts = [
        {"name": "ComfyUI 根目录", "path": comfy_root()},
        {"name": "models", "path": models_dir()},
        {"name": "当前素材库", "path": asset_root()},
    ]
    return {
        "path": target,
        "display": portable_path(target),
        "parent": parent,
        "parent_display": portable_path(parent) if parent else "",
        "dirs": dirs,
        "drives": _drives(),
        "shortcuts": shortcuts,
    }


def _thumb_dir() -> str:
    path = Path.home() / ".ai_cache" / "nanko_thumbs"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def safe_category(raw) -> str:
    name = _SPACES.sub(" ", _BAD_CHARS.sub("_", str(raw or ""))).strip(" .")
    if not name:
        raise ValueError("分类名不能为空")
    if name in RESERVED_CATEGORY_NAMES:
        raise ValueError(f"分类名「{name}」是保留名，请换一个")
    return name[:40]


def safe_label(raw) -> str:
    name = _SPACES.sub(" ", _BAD_CHARS.sub(" ", str(raw or ""))).strip(" .")
    return name[:60]


def category_dir(category: str) -> str:
    return os.path.join(asset_root(), safe_category(category))


def list_categories() -> list[str]:
    root = asset_root()
    names = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.is_dir() and not entry.name.startswith("."):
                    names.append(entry.name)
    except OSError:
        pass

    for default in DEFAULT_CATEGORIES:
        if default not in names:
            try:
                _ensure_category_dir(default)
                names.append(default)
            except (ValueError, OSError):
                pass

    return sorted(names)


def category_stats() -> dict:
    stats = {}
    for name in list_categories():
        try:
            stats[name] = len(_iter_image_files(name, refresh=False))
        except OSError:
            stats[name] = 0
    return stats


# ==============================================================================
# 子分类（界面上的 TAB）
# ==============================================================================

def sub_of_rel(rel: str) -> str:
    parts = str(rel or "").replace("\\", "/").split("/")
    if len(parts) < 2:
        return ""
    head = parts[0]
    return "" if head == CATEGORY_IMAGE_SUBDIR else head


def list_subs(category: str) -> list[dict]:
    cat = safe_category(category)
    buckets: dict[str, int] = {}
    for rel in _iter_image_files(cat, refresh=False):
        key = sub_of_rel(rel)
        buckets[key] = buckets.get(key, 0) + 1

    # 额外列出「空子分类目录」：用户新建的自定义子分类还没塞图时也能显示成 TAB（count=0）
    base = category_dir(cat)
    if os.path.isdir(base):
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    if not entry.is_dir() or entry.name.startswith("."):
                        continue
                    if entry.name in SKIP_DIRS or entry.name == CATEGORY_IMAGE_SUBDIR:
                        continue
                    buckets.setdefault(entry.name, 0)
        except OSError:
            pass

    subs = [
        {"key": key, "name": key or UNGROUPED_LABEL, "count": count}
        for key, count in buckets.items()
    ]
    subs.sort(key=lambda item: (item["key"] != "", item["name"].lower()))
    return subs


def create_sub(category: str, sub: str) -> str:
    """新建一个二级分类（子分类）目录。返回创建的目录绝对路径。"""
    cat = safe_category(category)
    name = safe_category(sub)  # 复用分类名校验（去非法字符、保留名、限长）
    if not name:
        raise ValueError("子分类名不能为空")
    target = os.path.join(category_dir(cat), name)
    if not is_within_root(target):
        raise ValueError("目标位置在素材库之外")
    os.makedirs(target, exist_ok=True)
    return target


def create_category(name: str) -> str:
    """新建一个一级图库分类目录（含 image/ 子目录 + index.json）。返回目录绝对路径。"""
    cat = safe_category(name)
    if not cat:
        raise ValueError("分类名不能为空")
    return _ensure_category_dir(cat)


def sub_dir(category: str, sub: str = "") -> str:
    base = category_dir(category)
    if not str(sub or "").strip():
        return os.path.join(base, CATEGORY_IMAGE_SUBDIR)
    return os.path.join(base, safe_category(sub))


# ==============================================================================
# 索引（index.json）
# ==============================================================================

def index_path(category: str) -> str:
    return os.path.join(category_dir(category), INDEX_FILENAME)


def display_name(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0].strip()
    cleaned = _LEADING_INDEX_RE.sub("", stem).strip(" _-.")
    return cleaned or stem


def derive_tags(filename: str) -> list[str]:
    stem = os.path.splitext(os.path.basename(filename))[0]
    parts = [p for p in _TOKEN_SPLIT_RE.split(stem) if p and not p.isdigit()]
    return parts[:8]


def _sort_key(rel: str):
    group = sub_of_rel(rel)
    base = os.path.basename(rel)
    match = _INDEX_RE.match(base)
    seq = (0, int(match.group(1)), base.lower()) if match else (1, 0, base.lower())
    return (1 if group == "" else 0, group.lower(), seq)


def _iter_image_files(category: str, refresh: bool = True) -> list[str]:
    base = category_dir(category)
    if not os.path.isdir(base):
        return []

    found: list[str] = []
    base_depth = base.rstrip("\\/").count(os.sep)

    for folder, dirs, files in os.walk(base):
        depth = folder.rstrip("\\/").count(os.sep) - base_depth
        if depth >= MAX_SCAN_DEPTH:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]

        for name in files:
            if name.startswith(".") or name == INDEX_FILENAME:
                continue
            if os.path.splitext(name)[1].lower() not in IMAGE_EXTS:
                continue
            rel = os.path.relpath(os.path.join(folder, name), base).replace("\\", "/")
            found.append(rel)

    found.sort(key=_sort_key)
    return found


def _read_index(category: str) -> dict:
    path = index_path(category)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    entries = data.get("items") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return {}
    out = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = entry.get("file") or entry.get("filename") or entry.get("path")
        if isinstance(key, str) and key:
            out[key.replace("\\", "/")] = entry
    return out


def _write_index(category: str, entries: list[dict]) -> None:
    path = index_path(category)
    payload = {
        "version": INDEX_VERSION,
        "category": category,
        "count": len(entries),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": entries,
    }
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def sync_index(category: str, write: bool = True) -> list[dict]:
    cat = safe_category(category)
    base = category_dir(cat)
    files = _iter_image_files(cat)
    old = _read_index(cat)

    entries: list[dict] = []
    dirty = set(old) != set(files)

    for rel in files:
        full = os.path.join(base, rel.replace("/", os.sep))
        try:
            stat = os.stat(full)
        except OSError:
            dirty = True
            continue

        previous = old.get(rel) or {}
        width = int(previous.get("w") or 0)
        height = int(previous.get("h") or 0)
        mtime = int(stat.st_mtime * 1000)
        if not width or not height or int(previous.get("mtime") or 0) != mtime:
            try:
                with Image.open(full) as image:
                    width, height = image.size
            except Exception:
                width, height = 0, 0
            dirty = True

        label = str(previous.get("name") or "").strip() or display_name(rel)
        tags = previous.get("tags")
        if not isinstance(tags, list):
            tags = derive_tags(rel)

        entry = {
            "file": rel,
            "name": label,
            "tags": tags,
            "w": width,
            "h": height,
            "mtime": mtime,
        }
        entry["added"] = previous.get("added") or time.strftime("%Y-%m-%d %H:%M:%S")

        if previous.get("name") != label or previous.get("w") != width or previous.get("h") != height:
            dirty = True

        entry["path"] = full
        entry["filename"] = os.path.basename(rel)
        entries.append(entry)

    if write and (dirty or not os.path.isfile(index_path(cat))):
        _write_index(cat, [
            {k: v for k, v in entry.items() if k not in ("path", "filename")} for entry in entries
        ])
    return entries


def update_index_entry(category: str, rel: str, patch: dict) -> bool:
    cat = safe_category(category)
    entries = sync_index(cat, write=False)
    found = False
    for entry in entries:
        if entry["file"] == rel:
            if "name" in patch:
                entry["name"] = safe_label(patch["name"]) or display_name(rel)
            if "tags" in patch and isinstance(patch["tags"], list):
                entry["tags"] = [safe_label(tag) for tag in patch["tags"] if safe_label(tag)][:12]
            found = True
            break
    if not found:
        return False
    _write_index(cat, [
        {k: v for k, v in entry.items() if k not in ("path", "filename")} for entry in entries
    ])
    return True


# ==============================================================================
# 编号 / 写盘
# ==============================================================================

def next_index(category: str, sub: str = "") -> int:
    top = 0
    base = category_dir(category)
    name = str(sub or "").strip()
    if name:
        folders = [os.path.join(base, safe_category(name))]
    else:
        folders = [base, os.path.join(base, CATEGORY_IMAGE_SUBDIR)]
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        with os.scandir(folder) as entries:
            for entry in entries:
                match = _INDEX_RE.match(entry.name)
                if match:
                    top = max(top, int(match.group(1)))
    return top + 1


def _ensure_category_dir(category: str) -> str:
    cat = safe_category(category)
    base = os.path.join(asset_root(), cat)
    os.makedirs(os.path.join(base, CATEGORY_IMAGE_SUBDIR), exist_ok=True)
    if not os.path.isfile(os.path.join(base, INDEX_FILENAME)):
        _write_index(cat, [])
    return base


def write_asset(category: str, label: str, data: bytes, ext: str = ".png", sub: str = "") -> dict:
    cat = safe_category(category)
    label = safe_label(label)
    ext = ext.lower() if ext and ext.lower() in IMAGE_EXTS else ".png"

    _ensure_category_dir(cat)
    group = safe_category(sub) if str(sub or "").strip() else ""
    image_dir = sub_dir(cat, group)
    os.makedirs(image_dir, exist_ok=True)

    index = next_index(cat, group)
    while True:
        filename = f"{index:03d}" + (f"_{label}" if label else "") + ext
        target = os.path.join(image_dir, filename)
        if not os.path.exists(target):
            break
        index += 1

    with open(target, "wb") as handle:
        handle.write(data)

    sync_index(cat)

    return {
        "ok": True,
        "category": cat,
        "sub": group,
        "filename": filename,
        "label": label or display_name(filename),
        "index": index,
        "path": target,
    }


def import_local_file(category: str, label: str, source_path: str, sub: str = "") -> dict:
    full = os.path.abspath(os.path.expanduser(str(source_path or "")))
    if not os.path.isfile(full):
        raise ValueError("源文件不存在")
    ext = os.path.splitext(full)[1].lower()
    if ext not in IMAGE_EXTS:
        raise ValueError(f"不支持的图片格式：{ext or '无扩展名'}")
    with open(full, "rb") as handle:
        data = handle.read()
    return write_asset(category, label, data, ext, sub)


# ==============================================================================
# 路径解析
# ==============================================================================

def is_within_root(path: str) -> bool:
    root = os.path.normcase(os.path.abspath(asset_root()))
    full = os.path.normcase(os.path.abspath(path))
    try:
        return os.path.commonpath([root, full]) == root
    except ValueError:
        return False


def asset_name(full_path: str) -> str:
    full = os.path.abspath(full_path)
    try:
        rel = os.path.relpath(full, folder_paths.get_input_directory()).replace("\\", "/")
        if rel != ".." and not rel.startswith("../"):
            return rel
    except ValueError:
        pass
    return full


# ==============================================================================
# 列表 / 缩略图
# ==============================================================================

def list_assets(category: str, sub=None) -> list[dict]:
    cat = safe_category(category)
    want = None if sub is None else str(sub)
    items = []
    for entry in sync_index(cat):
        group = sub_of_rel(entry["file"])
        if want is not None and group != want:
            continue
        items.append({
            "filename": entry["filename"],
            "rel": entry["file"],
            "label": entry["name"],
            "category": cat,
            "tags": list(entry.get("tags") or []),
            "name": asset_name(entry["path"]),
            "path": entry["path"],
            "sub": group,
            "w": entry["w"],
            "h": entry["h"],
            "mtime": entry["mtime"] / 1000.0,
        })
    return items


def thumb_path(full_path: str) -> str:
    stat = os.stat(full_path)
    key = hashlib.md5(
        f"{os.path.basename(full_path)}|{stat.st_size}|{int(stat.st_mtime * 1000)}".encode("utf-8")
    ).hexdigest()
    return os.path.join(_thumb_dir(), key + ".webp")


def _legacy_thumb_path(full_path: str) -> str:
    stat = os.stat(full_path)
    key = hashlib.md5(
        f"{os.path.abspath(full_path)}|{int(stat.st_mtime * 1000)}".encode("utf-8")
    ).hexdigest()
    return os.path.join(_thumb_dir(), key + ".webp")


def ensure_thumb(full_path: str) -> str:
    cache = thumb_path(full_path)
    if os.path.isfile(cache):
        return cache
    legacy = _legacy_thumb_path(full_path)
    if os.path.isfile(legacy) and os.path.abspath(legacy) != os.path.abspath(cache):
        try:
            os.replace(legacy, cache)
            return cache
        except OSError:
            pass
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BILINEAR)
    with Image.open(full_path) as image:
        image = image.convert("RGB")
        image.thumbnail((THUMB_SIZE, THUMB_SIZE), resample)
        image.save(cache, THUMB_FORMAT, quality=THUMB_QUALITY, method=4)
    return cache


def drop_thumb(full_path: str) -> None:
    for path in (thumb_path(full_path), _legacy_thumb_path(full_path)):
        try:
            os.remove(path)
        except OSError:
            pass


# ==============================================================================
# 收藏
# ==============================================================================
FAVORITES_FILENAME = ".favorites.json"
FAVORITES_ROUTE = "/nanko/asset/favorites"
FAVORITE_ROUTE = "/nanko/asset/favorite"


def _favorites_path() -> str:
    return os.path.join(asset_root(), FAVORITES_FILENAME)


def _fav_key(path: str) -> str:
    return os.path.abspath(path)


def _load_favorites() -> dict:
    try:
        with open(_favorites_path(), "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return {}
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return {}
    return {key: value for key, value in items.items() if isinstance(value, dict)}


def _save_favorites(items: dict) -> None:
    path = _favorites_path()
    tmp = path + ".tmp"
    payload = {"version": 1, "count": len(items), "items": items}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def list_favorites() -> list[dict]:
    raw = _load_favorites()
    alive = {key: value for key, value in raw.items() if os.path.isfile(key)}
    if len(alive) != len(raw):
        _save_favorites(alive)
    items = []
    for path, snapshot in alive.items():
        item = dict(snapshot)
        item["path"] = path
        item["thumb"] = _thumb_url(path)
        item["url"] = _file_url(path)
        items.append(item)
    items.sort(key=lambda item: item.get("added") or 0, reverse=True)
    return items


def set_favorite(path: str, snapshot: dict | None, on: bool) -> dict:
    items = _load_favorites()
    key = _fav_key(path)
    if on:
        entry = dict(snapshot or {})
        entry.pop("thumb", None)
        entry.pop("url", None)
        entry["path"] = key
        entry["added"] = time.time()
        items[key] = entry
    else:
        items.pop(key, None)
    _save_favorites(items)
    return {"ok": True, "on": on, "count": len(items)}


# ==============================================================================
# HTTP 路由 · 入库 / 删除
# ==============================================================================
IMPORT_ROUTE = "/nanko/asset/import"
CATEGORIES_ROUTE = "/nanko/asset/categories"
DELETE_ROUTE = "/nanko/asset/delete"
MOVE_ROUTE = "/nanko/asset/move"


def _pending_helpers():
    """取「保存图像」节点模块里的 get_pending / drop_pending。

    节点文件是中文名（南光AIGC-保存图像.py），不能用常规 from import 引用；
    它由 __init__.py 以 nk_aigc.nodes.南光AIGC-保存图像 身份加载进 sys.modules，
    这里直接从 sys.modules 里找（同时兼容旧英文模块名 save_image）。
    """
    import sys as _sys
    for name in ("nk_aigc.nodes.南光AIGC-保存图像", "nk_aigc.nodes.save_image"):
        mod = _sys.modules.get(name)
        if mod is None:
            continue
        get_pending = getattr(mod, "get_pending", None)
        drop_pending = getattr(mod, "drop_pending", None)
        if callable(get_pending) and callable(drop_pending):
            return get_pending, drop_pending

    # 兜底：节点模块由 __init__.py 用 importlib 动态加载，并存进
    # nk_aigc._loaded_modules（module_name = 文件 stem）。若因加载时机差异
    # 尚未写入 sys.modules，则从 _loaded_modules 里按文件名直取。
    pkg = _sys.modules.get("nk_aigc")
    if pkg is not None:
        loaded = getattr(pkg, "_loaded_modules", None)
        if isinstance(loaded, dict):
            for module_name in ("南光AIGC-保存图像", "save_image"):
                mod = loaded.get(module_name)
                if mod is None:
                    continue
                get_pending = getattr(mod, "get_pending", None)
                drop_pending = getattr(mod, "drop_pending", None)
                if callable(get_pending) and callable(drop_pending):
                    return get_pending, drop_pending
    return None, None


async def import_asset(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

    token = str(payload.get("token") or "").strip()
    if not token:
        return web.json_response({"ok": False, "error": "缺少 token"}, status=400)

    get_pending, drop_pending = _pending_helpers()
    if get_pending is None:
        return web.json_response({"ok": False, "error": "保存图像节点未加载，无法入库"}, status=500)

    data = get_pending(token)
    if not data:
        return web.json_response(
            {"ok": False, "error": "图片缓存已失效，请重新生成后再入库"}, status=410
        )

    try:
        result = await asyncio.to_thread(
            write_asset,
            payload.get("category") or "",
            payload.get("name") or "",
            data,
            ".png",
            payload.get("sub") or "",
        )
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"写盘失败：{error}"}, status=500)

    drop_pending(token)
    return web.json_response(result)


async def list_asset_categories(request):
    return web.json_response({"ok": True, "categories": list_categories()})


def _remove(path: str) -> str:
    drop_thumb(path)

    trash_dir = os.path.join(asset_root(), ".trash")
    os.makedirs(trash_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = os.path.join(trash_dir, f"{stamp}_{os.path.basename(path)}")
    shutil.move(path, target)

    favorites = _load_favorites()
    key = _fav_key(path)
    if key in favorites:
        favorites.pop(key)
        _save_favorites(favorites)

    try:
        rel = os.path.relpath(path, asset_root()).replace("\\", "/")
        category = rel.split("/")[0] if "/" in rel else ""
        if category:
            sync_index(safe_category(category))
    except (ValueError, OSError):
        pass
    return target


def _move(path: str, target: str, level: str = "third") -> str:
    root = asset_root()
    full = os.path.abspath(path)
    rel_root = os.path.relpath(full, root).replace("\\", "/")
    parts = rel_root.split("/")
    if len(parts) < 3 or parts[0] in (".trash", ".cache"):
        raise ValueError("素材不在可整理的结构里")
    category = parts[0]
    sub = parts[1] if len(parts) >= 3 else ""
    name = os.path.basename(full)

    target = safe_category(target) if str(target or "").strip() else ""
    if level == "sub":
        if not target:
            raise ValueError("二级分类名不能为空")
        target_dir = os.path.join(root, category, target)
    else:
        target_dir = os.path.join(root, category, sub, target) if target else os.path.join(root, category, sub)
    os.makedirs(target_dir, exist_ok=True)
    dst = os.path.abspath(os.path.join(target_dir, name))

    if not is_within_root(dst):
        raise ValueError("目标位置在素材库之外")
    if os.path.abspath(dst) == full:
        return full
    if os.path.exists(dst):
        raise ValueError("目标文件夹已有同名素材，未覆盖")

    shutil.move(full, dst)

    favorites = _load_favorites()
    old_key, new_key = _fav_key(full), _fav_key(dst)
    if old_key in favorites:
        favorites[new_key] = favorites.pop(old_key)
        _save_favorites(favorites)

    sync_index(safe_category(category))
    return dst


async def move_asset(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

    path = str(payload.get("path") or "").strip()
    target = str(payload.get("target") or "").strip()
    level = str(payload.get("level") or "third").strip()
    if level not in ("sub", "third"):
        level = "third"
    if not path or not os.path.isfile(path):
        return web.json_response({"ok": False, "error": "文件不存在"}, status=404)
    if not is_within_root(path):
        return web.json_response({"ok": False, "error": "文件不在素材库目录内"}, status=403)

    rel_root = os.path.relpath(os.path.abspath(path), asset_root()).replace("\\", "/").split("/")
    if len(rel_root) < 3 or rel_root[0] in (".trash", ".cache"):
        return web.json_response({"ok": False, "error": "该素材不是分类文件夹结构，无法移动"}, status=400)

    try:
        dst = await asyncio.to_thread(_move, path, target, level)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"移动失败：{error}"}, status=500)

    return web.json_response({"ok": True, "moved_to": dst, "path": dst})


async def delete_asset(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

    path = str(payload.get("path") or "").strip()
    if not path or not os.path.isfile(path):
        return web.json_response({"ok": False, "error": "文件不存在"}, status=404)
    if not is_within_root(path):
        return web.json_response({"ok": False, "error": "文件不在素材库目录内"}, status=403)

    try:
        target = await asyncio.to_thread(_remove, path)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"删除失败：{error}"}, status=500)

    return web.json_response({"ok": True, "moved_to": target})


# ==============================================================================
# HTTP 路由 · 浏览 / 配置 / 上传
# ==============================================================================
LIBRARY_ROUTE = "/nanko/asset/library"
THUMB_ROUTE = "/nanko/asset/thumb"
FILE_ROUTE = "/nanko/asset/file"
CONFIG_ROUTE = "/nanko/asset/config"
BROWSE_ROUTE = "/nanko/asset/browse"
UPLOAD_ROUTE = "/nanko/asset/upload"
IMPORT_FILE_ROUTE = "/nanko/asset/import-file"
UPDATE_ROUTE = "/nanko/asset/update"
SUBS_ROUTE = "/nanko/asset/subs"
SUB_CREATE_ROUTE = "/nanko/asset/sub-create"
CATEGORY_CREATE_ROUTE = "/nanko/asset/category-create"
ICON_ROUTE = "/nanko/icon"

ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")
_ICON_NAME_RE = re.compile(r"^[a-z0-9_]+\.svg$")


def list_icon_names() -> list[str]:
    try:
        with os.scandir(ICON_DIR) as entries:
            return sorted(
                os.path.splitext(entry.name)[0].lower()
                for entry in entries
                if entry.is_file() and _ICON_NAME_RE.match(entry.name.lower())
            )
    except OSError:
        return []


def _thumb_url(path: str) -> str:
    return f"{THUMB_ROUTE}?path={quote(path)}"


def _file_url(path: str) -> str:
    return f"{FILE_ROUTE}?path={quote(path)}"


def _snapshot(category: str, has_sub: bool, sub: str) -> dict:
    items = list_assets(category, sub if has_sub else None) if category else []
    for item in items:
        item["thumb"] = _thumb_url(item["path"])
        item["url"] = _file_url(item["path"])
    return {
        "items": items,
        "subs": list_subs(category) if category else [],
        "categories": list_categories(),
        "stats": category_stats(),
    }


async def library(request):
    category = (request.query.get("category") or "").strip()
    has_sub = "sub" in request.query
    sub = (request.query.get("sub") or "").strip()
    try:
        data = await asyncio.to_thread(_snapshot, category, has_sub, sub)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)

    return web.json_response({
        "ok": True,
        "root": asset_root(),
        "root_display": root_display(),
        "category": category,
        "sub": sub if has_sub else None,
        "icons": list_icon_names(),
        **data,
    })


async def favorites(request):
    try:
        items = await asyncio.to_thread(list_favorites)
    except OSError as error:
        return web.json_response({"ok": False, "error": f"读取收藏失败：{error}"}, status=500)
    return web.json_response({"ok": True, "items": items})


async def favorite(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

    path = str(payload.get("path") or "").strip()
    if not path:
        return web.json_response({"ok": False, "error": "缺少 path"}, status=400)
    if not is_within_root(path):
        return web.json_response({"ok": False, "error": "文件不在素材库目录内"}, status=403)

    snapshot = payload.get("item") if isinstance(payload.get("item"), dict) else None
    result = await asyncio.to_thread(set_favorite, path, snapshot, bool(payload.get("on")))
    return web.json_response(result)


def _resolve(request) -> str:
    path = (request.query.get("path") or "").strip()
    if not path:
        raise web.HTTPBadRequest(text="缺少 path")
    if not os.path.isfile(path):
        raise web.HTTPNotFound(text="文件不存在")
    if not is_within_root(path):
        raise web.HTTPForbidden(text="文件不在素材库目录内")
    return path


async def thumb(request):
    path = _resolve(request)
    try:
        cache = await asyncio.to_thread(ensure_thumb, path)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"生成缩略图失败：{error}"}, status=500)
    return web.FileResponse(cache, headers={"Cache-Control": "public, max-age=86400"})


async def file(request):
    return web.FileResponse(_resolve(request))


def _config_payload() -> dict:
    return {
        "ok": True,
        "root": asset_root(),
        "root_display": root_display(),
        "configured": configured_root(),
        "default": default_root(),
        "default_display": portable_path(default_root()),
        "base": comfy_root(),
    }


async def config(request):
    if request.method == "GET":
        return web.json_response(_config_payload())
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)
    try:
        set_asset_root(payload.get("root") or "")
    except (ValueError, OSError) as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    return web.json_response({
        **_config_payload(),
        "categories": await asyncio.to_thread(list_categories),
        "stats": await asyncio.to_thread(category_stats),
    })


async def browse(request):
    path = (request.query.get("path") or "").strip()
    return web.json_response({"ok": True, **list_subdirs(path)})


async def upload(request):
    category = ""
    label = ""
    sub = ""
    data = None
    ext = ".png"

    if (request.content_type or "").startswith("multipart/"):
        reader = await request.multipart()
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "category":
                category = await part.text()
            elif part.name == "sub":
                sub = await part.text()
            elif part.name == "name":
                label = await part.text()
            elif part.name == "file":
                ext = os.path.splitext(part.filename or "")[1].lower() or ".png"
                data = await part.read()
    else:
        return web.json_response({"ok": False, "error": "请用 multipart 上传"}, status=400)

    if not data:
        return web.json_response({"ok": False, "error": "没有收到图片数据"}, status=400)

    try:
        return web.json_response(await asyncio.to_thread(write_asset, category, label, data, ext, sub))
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"写盘失败：{error}"}, status=500)


async def import_file(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)
    try:
        result = await asyncio.to_thread(
            import_local_file,
            payload.get("category") or "",
            payload.get("name") or "",
            payload.get("path") or "",
            payload.get("sub") or "",
        )
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"导入失败：{error}"}, status=500)
    return web.json_response(result)


async def update_entry(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)
    try:
        category = safe_category(payload.get("category") or "")
        rel = str(payload.get("rel") or "").replace("\\", "/")
        patch = {}
        if "name" in payload:
            patch["name"] = payload.get("name")
        if "tags" in payload:
            tags = payload.get("tags")
            if isinstance(tags, str):
                tags = [part.strip() for part in tags.replace("，", ",").split(",") if part.strip()]
            patch["tags"] = tags if isinstance(tags, list) else []
        if not rel or not patch:
            return web.json_response({"ok": False, "error": "缺少 rel 或要修改的字段"}, status=400)
        ok = await asyncio.to_thread(update_index_entry, category, rel, patch)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    if not ok:
        return web.json_response({"ok": False, "error": "索引里没有这条素材"}, status=404)
    return web.json_response({
        "ok": True,
        "items": await asyncio.to_thread(list_assets, category),
        "subs": await asyncio.to_thread(list_subs, category),
    })


async def subs(request):
    category = (request.query.get("category") or "").strip()
    if not category:
        return web.json_response({"ok": True, "subs": []})
    try:
        return web.json_response({"ok": True, "subs": list_subs(category)})
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)


async def sub_create(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)
    category = str(payload.get("category") or "").strip()
    sub = str(payload.get("sub") or "").strip()
    if not category:
        return web.json_response({"ok": False, "error": "缺少图库 category"}, status=400)
    try:
        target = await asyncio.to_thread(create_sub, category, sub)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"创建失败：{error}"}, status=500)
    return web.json_response({"ok": True, "sub": safe_category(sub), "path": target,
                              "subs": await asyncio.to_thread(list_subs, category)})


async def category_create(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "请求体不是合法 JSON"}, status=400)
    name = str(payload.get("name") or "").strip()
    try:
        target = await asyncio.to_thread(create_category, name)
    except ValueError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=400)
    except Exception as error:
        return web.json_response({"ok": False, "error": f"创建失败：{error}"}, status=500)
    return web.json_response({"ok": True, "category": safe_category(name), "path": target,
                              "categories": await asyncio.to_thread(list_categories),
                              "stats": await asyncio.to_thread(category_stats)})


async def icon(request):
    name = (request.match_info.get("name") or "").strip().lower()
    if not name.endswith(".svg"):
        name += ".svg"
    if not _ICON_NAME_RE.match(name):
        raise web.HTTPNotFound()
    path = os.path.join(ICON_DIR, name)
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={
        "Content-Type": "image/svg+xml",
        "Cache-Control": "public, max-age=604800",
    })


def register_routes() -> bool:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return True
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return False

    instance.routes.post(IMPORT_ROUTE)(import_asset)
    instance.routes.get(CATEGORIES_ROUTE)(list_asset_categories)
    instance.routes.post(DELETE_ROUTE)(delete_asset)
    instance.routes.post(MOVE_ROUTE)(move_asset)

    instance.routes.get(LIBRARY_ROUTE)(library)
    instance.routes.get(SUBS_ROUTE)(subs)
    instance.routes.post(SUB_CREATE_ROUTE)(sub_create)
    instance.routes.post(CATEGORY_CREATE_ROUTE)(category_create)
    instance.routes.get(THUMB_ROUTE)(thumb)
    instance.routes.get(FILE_ROUTE)(file)
    # config 同时支持 GET(读设置) 和 POST(保存设置)，分别注册避免 aiohttp 的 "*" 通配失效
    instance.routes.get(CONFIG_ROUTE)(config)
    instance.routes.post(CONFIG_ROUTE)(config)
    instance.routes.get(FAVORITES_ROUTE)(favorites)
    instance.routes.post(FAVORITE_ROUTE)(favorite)
    instance.routes.get(BROWSE_ROUTE)(browse)
    instance.routes.post(UPLOAD_ROUTE)(upload)
    instance.routes.post(IMPORT_FILE_ROUTE)(import_file)
    instance.routes.post(UPDATE_ROUTE)(update_entry)
    instance.routes.get(ICON_ROUTE + "/{name}")(icon)

    _ROUTES_REGISTERED = True
    return True


_ROUTES_REGISTERED = False
register_routes()
