# NK-AIGC-Comfyui/nodes/character_studio.py
# 南光AIGC - AI角色合成台
#
# 把线上三合一参考库（POSE & CHARACTER Atlas）接进 ComfyUI：
#   动作姿势库 1439 条 · 服装穿搭库 1407 套 · 人像颜值库 1499 张
# 面板里搜/筛/点选，节点把选中的三张图下载下来变成 IMAGE，并把三者拼成一条角色提示词。
#
# 设计要点：
#   · 索引走本站反代（/nk_aigc/gallery/index），本地快照/磁盘缓存秒开；
#   · 缩略图分三层：已落盘 → 本地反代（0ms）；未落盘 → 浏览器直连云端优先，
#     失败自动回退本地反代（由前端 /nk_aigc/gallery/cached 判定走哪一层）；
#   · 外站是跨境 Cloudflare 边缘（实测 7KB 图 4~20s），所以后台索引刷新必须
#     串行错峰，别和面板缩略图抢链路；
#   · 图库 JSON 有 24h TTL，面板上的「刷新」按钮可强制拉新；
#   · 下载原图后按「参考图长边」缩放，避免把 4K 参考图塞进 VRAM；
#   · 只用标准库 + Pillow + numpy + torch，不新增依赖。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import asyncio
import gzip
import hashlib
import io
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib

import numpy as np
import torch
from PIL import Image, ImageOps

try:
    import folder_paths
except Exception:            # 诊断脚本里单独跑时允许缺失
    folder_paths = None

CATEGORY = "南光AIGC/图像"

BASE_URL = "https://ai-pose-gallery.anhao.app"

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# lib -> 数据文件 / 中文名 / 用来做下拉分组的字段
_LIBS = {
    "pose": {"file": "data/pose-zh.json", "label": "动作姿势库", "group": "体系"},
    "costume": {"file": "data/costume-zh.json", "label": "服装穿搭库", "group": "分类"},
    "portrait": {"file": "data/portrait-zh.json", "label": "人像颜值库", "group": "分区"},
}

LIB_ORDER = ("pose", "costume", "portrait")
INDEX_TTL = 24 * 3600          # 图库索引缓存有效期（秒）
_TIMEOUT = 90
_IMAGE_TIMEOUT = 120           # 原图单次读取的超时时间；超时后可回退缩略图
_IMAGE_RETRIES = 2
# 缩略图只用于面板预览：外站慢时要快速失败，别让一张图把线程池挂住 60 秒
_THUMB_TIMEOUT = 15
_THUMB_RETRIES = 1

_LOCK = threading.Lock()
_INDEX_MEM = {}                # lib -> {"fetched": ts, "items": [...]}
# 同一时刻只允许一个后台索引下载：外站 14~40KB/s，三个库一起拉只会互相拖慢
_INDEX_FETCH_SEM = threading.BoundedSemaphore(1)


# ── 缓存目录 ────────────────────────────────────────────────
def _cache_root():
    """数据缓存目录：优先 ComfyUI 的 user 目录，退到 input 目录下。"""
    base = None
    try:
        if folder_paths is not None:
            fn = getattr(folder_paths, "get_user_directory", None)
            if fn is not None:
                base = fn()
            if not base:
                base = folder_paths.get_input_directory()
    except Exception:
        base = None
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".nk_aigc_gallery")
    path = os.path.join(base, "nk_aigc_gallery")
    os.makedirs(os.path.join(path, "img"), exist_ok=True)
    return path


def _index_file(lib):
    return os.path.join(_cache_root(), f"index_{lib}.json")


def _snapshot_file():
    """随包发布的索引快照（resources/gallery/index_snapshot.json.gz）。

    外站只有 20~40KB/s，首次打开面板要等近一分钟；快照让第一屏秒开，
    随后后台线程静默拉新覆盖。快照只有索引（不含图片），几百 KB。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "resources", "gallery", "index_snapshot.json.gz")


_SNAPSHOT = None


def _load_snapshot():
    global _SNAPSHOT
    if _SNAPSHOT is None:
        _SNAPSHOT = {}
        try:
            with gzip.open(_snapshot_file(), "rt", encoding="utf-8") as f:
                _SNAPSHOT = (json.load(f) or {}).get("libs") or {}
        except Exception:
            _SNAPSHOT = {}
    return _SNAPSHOT


_REFRESHING = set()


def _refresh_in_background(lib, delay=0.5):
    """后台静默拉新，失败不打扰用户。"""
    with _LOCK:
        if lib in _REFRESHING:
            return
        _REFRESHING.add(lib)

    def run():
        try:
            if delay:
                time.sleep(delay)
            # 排队拉索引，避免多个库同时占满慢速外站链路
            if not _INDEX_FETCH_SEM.acquire(timeout=180):
                print(f"[南光AIGC-角色合成台] {_LIBS[lib]['label']}：索引更新排队超时，稍后再试")
                return
            try:
                load_index(lib, refresh=True)
            finally:
                _INDEX_FETCH_SEM.release()
        except Exception as e:
            print(f"[南光AIGC-角色合成台] 后台更新{_LIBS[lib]['label']}失败: {e}")
        finally:
            with _LOCK:
                _REFRESHING.discard(lib)

    threading.Thread(target=run, name=f"nk_gallery_refresh_{lib}", daemon=True).start()


# ── HTTP ────────────────────────────────────────────────────
def _url(rel):
    if rel.startswith("http://") or rel.startswith("https://"):
        return rel
    return f"{BASE_URL}/{str(rel).lstrip('/')}"


def _http_once(url, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        # 图库 JSON 接近 1MB，站点跑在 Cloudflare 后面，主动要 gzip 能省 80% 时间
        "Accept-Encoding": "gzip, deflate",
        "Referer": BASE_URL + "/",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            enc = (resp.headers.get("Content-Encoding") or "").lower()
    except urllib.error.HTTPError:
        raise
    except Exception as first:
        text = f"{type(first).__name__}: {first}".upper()
        if "CERTIFICATE" not in text and "SSL" not in text:
            raise
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read()
            enc = (resp.headers.get("Content-Encoding") or "").lower()

    if "gzip" in enc:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    elif "deflate" in enc:
        try:
            raw = zlib.decompress(raw)
        except Exception:
            pass
    return raw


def _http_get(url, timeout=_TIMEOUT, retries=3):
    """带浏览器 UA 抓取，超时/断流自动重试；证书链有问题时降级为不校验。"""
    last = None
    for i in range(max(1, retries)):
        try:
            return _http_once(url, timeout)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}：{url}") from e
        except Exception as e:
            last = e
            if i + 1 < max(1, retries):
                time.sleep(1.5 * (i + 1))
    raise last


# ── 索引 ────────────────────────────────────────────────────
def _normalize(lib, raw):
    """把三种不同 schema 统一成面板能吃的字段。"""
    items = []
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        _id = str(r.get("id") or "").strip()
        if not _id:
            continue
        if lib == "pose":
            title = r.get("姿势名称") or ""
            group = r.get("体系") or ""
            sub = " · ".join(x for x in (r.get("分类"), r.get("角度")) if x)
            tags = [x for x in (r.get("分类"), r.get("角度"), r.get("姿势编号")) if x]
            kw = ""
        elif lib == "costume":
            title = r.get("服装名称") or ""
            group = r.get("分类") or ""
            sub = ""
            tags = list(r.get("标签") or [])[:8]
            kw = r.get("关键词") or ""
        else:
            title = r.get("标题") or r.get("发型名称") or ""
            group = r.get("分区") or ""
            sub = " · ".join(x for x in (r.get("发长"), r.get("发型名称")) if x)
            tags = [x for x in (r.get("发长"),) if x]
            kw = ""
        items.append({
            "id": _id,
            "lib": lib,
            "title": title,
            "group": group,
            "sub": sub,
            "tags": tags,
            "kw": kw,
            "thumb": r.get("缩略图") or "",
            "full": r.get("原图") or r.get("预览图") or r.get("缩略图") or "",
        })
    return items


def load_index(lib, refresh=False):
    """返回该库的条目列表；优先内存 → 磁盘缓存 → 线上拉取。"""
    meta = _LIBS.get(lib)
    if not meta:
        raise ValueError(f"未知图库 {lib}")
    now = time.time()

    with _LOCK:
        hot = _INDEX_MEM.get(lib)
        if hot and not refresh and now - hot["fetched"] < INDEX_TTL:
            return hot["items"]

    path = _index_file(lib)
    if not refresh and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if now - float(cached.get("fetched") or 0) < INDEX_TTL:
                items = cached.get("items") or []
                with _LOCK:
                    _INDEX_MEM[lib] = {"fetched": float(cached.get("fetched") or now),
                                       "items": items}
                return items
        except Exception:
            pass

    # 磁盘缓存过期/不存在 → 先用随包快照顶上，再后台拉新
    if not refresh:
        snap = _load_snapshot().get(lib)
        if snap:
            with _LOCK:
                _INDEX_MEM[lib] = {"fetched": now, "items": snap}
            print(f"[南光AIGC-角色合成台] {meta['label']}：先用内置快照（{len(snap)} 条），后台更新中")
            _refresh_in_background(lib)
            return snap

    try:
        raw = json.loads(_http_get(_url(meta["file"])).decode("utf-8"))
        items = _normalize(lib, raw)
        with _LOCK:
            _INDEX_MEM[lib] = {"fetched": now, "items": items}
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"fetched": now, "items": items}, f, ensure_ascii=False)
        except Exception as e:
            print(f"[南光AIGC-角色合成台] 索引缓存写入失败（不影响使用）: {e}")
        print(f"[南光AIGC-角色合成台] {meta['label']} 已更新：{len(items)} 条")
        return items
    except Exception as e:
        # 拉不到就退回旧缓存，总比面板空着好
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                items = cached.get("items") or []
                if items:
                    print(f"[南光AIGC-角色合成台] 网络异常（{e}），改用本地缓存"
                          f"（{len(items)} 条，可能是旧数据）")
                    with _LOCK:
                        _INDEX_MEM[lib] = {"fetched": float(cached.get("fetched") or now),
                                           "items": items}
                    return items
            except Exception:
                pass
        raise RuntimeError(
            f"拉不到{meta['label']}：{e}\n"
            f"  地址：{_url(meta['file'])}\n"
            f"  检查网络/代理后，在节点面板点「刷新图库」重试。"
        )


def find_record(lib, _id):
    for it in load_index(lib):
        if it["id"] == _id:
            return it
    return None


# ── 图片缓存与读取 ──────────────────────────────────────────
def _safe_name(s):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(s))[:80]


def _img_file(lib, _id, kind, rel):
    ext = os.path.splitext(str(rel))[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        ext = ".img"
    d = os.path.join(_cache_root(), "img", lib)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{_safe_name(_id)}_{kind}{ext}")


def _mime(data):
    head = data[:12]
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def _read_cached_image(path):
    """读取非空缓存；并发写入未完成或缓存损坏时当作未命中。"""
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            with open(path, "rb") as f:
                return f.read()
    except OSError:
        pass
    return None


def _write_image_cache(path, data):
    """先写临时文件再替换，避免面板与节点同时下载时读到半张图。"""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception as e:
        print(f"[南光AIGC-角色合成台] 图片缓存写入失败（不影响本次运行）: {e}")
    finally:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _download_image(rel, path, timeout, retries):
    data = _http_get(_url(rel), timeout=timeout, retries=retries)
    if not data:
        raise RuntimeError(f"服务器返回空内容：{_url(rel)}")
    _write_image_cache(path, data)
    return data


def get_image_bytes(lib, _id, kind="thumb"):
    """取图片字节；原图下载失败时回退缩略图，不让单张图中断整个工作流。"""
    rec = find_record(lib, _id)
    if rec is None:
        raise RuntimeError(f"{_LIBS[lib]['label']} 里没有 id={_id}（条目可能已下架，请重新选择）")
    rel = rec["thumb"] if kind == "thumb" else rec["full"]
    if not rel:
        raise RuntimeError(f"{_id} 没有{'缩略图' if kind == 'thumb' else '原图'}地址")

    path = _img_file(lib, _id, kind, rel)
    cached = _read_cached_image(path)
    if cached is not None:
        return cached

    try:
        return _download_image(rel, path, _IMAGE_TIMEOUT, _IMAGE_RETRIES)
    except Exception as full_error:
        if kind != "full":
            raise RuntimeError(
                f"{_LIBS[lib]['label']} {_id} 缩略图下载失败：{full_error}\n"
                f"  地址：{_url(rel)}"
            ) from full_error

        thumb_rel = rec.get("thumb") or ""
        if not thumb_rel or thumb_rel == rel:
            raise RuntimeError(
                f"{_LIBS[lib]['label']} {_id} 原图下载失败：{full_error}\n"
                f"  地址：{_url(rel)}\n"
                f"  检查网络/代理后重试；若持续超时，请稍后再运行。"
            ) from full_error

        thumb_path = _img_file(lib, _id, "thumb", thumb_rel)
        print(f"[南光AIGC-角色合成台] {_LIBS[lib]['label']} {_id} 原图下载失败，"
              f"改用缩略图：{type(full_error).__name__}: {full_error}")
        thumb = _read_cached_image(thumb_path)
        if thumb is not None:
            print(f"[南光AIGC-角色合成台]   已使用本地缩略图缓存：{thumb_path}")
            return thumb
        try:
            thumb = _download_image(thumb_rel, thumb_path, _THUMB_TIMEOUT, _THUMB_RETRIES)
            print(f"[南光AIGC-角色合成台]   缩略图下载成功（清晰度低于原图）：{_url(thumb_rel)}")
            return thumb
        except Exception as thumb_error:
            raise RuntimeError(
                f"{_LIBS[lib]['label']} {_id} 的原图和缩略图都下载失败。\n"
                f"  原图：{_url(rel)} → {type(full_error).__name__}: {full_error}\n"
                f"  缩略图：{_url(thumb_rel)} → {type(thumb_error).__name__}: {thumb_error}\n"
                f"  检查网络/代理后重试；若持续超时，请稍后再运行。"
            ) from thumb_error


def load_tensor(lib, _id, max_side=1536):
    """下载原图 → 按长边缩放 → float32 BHWC 张量。"""
    data = get_image_bytes(lib, _id, "full")
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception as e:
        rec = find_record(lib, _id) or {}
        raise RuntimeError(
            f"图片解码失败（{_id}）：{e}\n"
            f"  多半是外站返回了错误页而不是图片，地址：{_url(rec.get('full') or '')}\n"
            f"  在面板点「刷新图库」后重新选一次。"
        ) from e
    if max_side and max(im.size) > int(max_side):
        im.thumbnail((int(max_side), int(max_side)), Image.LANCZOS)
    arr = np.asarray(im, dtype=np.float32) / 255.0
    return torch.from_numpy(arr).unsqueeze(0).contiguous()


_PLACEHOLDER = None


def placeholder():
    """没选图时给一张中性灰，避免整条工作流报错。"""
    global _PLACEHOLDER
    if _PLACEHOLDER is None:
        _PLACEHOLDER = torch.full((1, 64, 64, 3), 0.5, dtype=torch.float32)
    return _PLACEHOLDER


# ── 配方与提示词 ────────────────────────────────────────────
_ALIAS = {
    "pose": ("pose", "姿势", "动作姿势", "动作"),
    "costume": ("costume", "outfit", "服装", "服装穿搭", "穿搭"),
    "portrait": ("portrait", "face", "人像", "人像颜值", "脸", "颜值"),
}


def parse_recipe(text):
    """面板写进来的是 JSON；也容忍 `姿势=xx,服装=yy` 这种手写。"""
    out = {"pose": "", "costume": "", "portrait": ""}
    if not text:
        return out
    text = str(text).strip()
    data = None
    try:
        data = json.loads(text)
    except Exception:
        data = None

    if isinstance(data, dict):
        for key, aliases in _ALIAS.items():
            for a in aliases:
                v = data.get(a)
                if v:
                    out[key] = str(v).strip()
                    break
        return out

    for chunk in re.split(r"[,;\n]+", text):
        if "=" in chunk:
            k, _, v = chunk.partition("=")
        elif ":" in chunk:
            k, _, v = chunk.partition(":")
        else:
            continue
        k, v = k.strip(), v.strip()
        for key, aliases in _ALIAS.items():
            if k in aliases:
                out[key] = v
    return out


def _piece(rec, lang):
    if not rec:
        return ""
    if rec["lib"] == "costume":
        base = rec["title"]
        if lang == "中英混合" and rec.get("kw"):
            base = f"{base}（{rec['kw']}）"
        return base
    if rec["lib"] == "pose":
        return rec["title"] + (f"，{rec['sub']}" if rec.get("sub") else "")
    return (rec.get("sub") or rec["title"])


DEFAULT_TEMPLATE = (
    "参考人像：{face}。服装：{outfit}。动作姿势：{pose}。"
    "保持面部特征、发型与服装版型一致，全身构图，柔和自然光，真实皮肤质感，写实摄影，高细节"
)


def build_prompt(records, lang, template, extra):
    pose = _piece(records.get("pose"), lang)
    outfit = _piece(records.get("costume"), lang)
    face = _piece(records.get("portrait"), lang)
    tags = "，".join(dict.fromkeys(
        [t for r in records.values() if r for t in (r.get("tags") or [])]
    ))

    body = (template or DEFAULT_TEMPLATE).strip()
    if "{pose}" not in body and "{outfit}" not in body and "{face}" not in body:
        # 用户模板里没写占位符：保留他自己的文字，把三个片段接在后面
        joined = "，".join(x for x in (face, outfit, pose) if x)
        body = f"{body}，{joined}" if (body and joined) else (body or joined)

    parts = {"{pose}": pose, "{outfit}": outfit, "{face}": face, "{tags}": tags}
    for key, val in parts.items():
        if not val:
            # 没选这一项时，把「参考人像：{face}。」整句删掉，别留一堆空冒号
            body = re.sub(r"[^。；;，,\n]*[：:]\s*" + re.escape(key) + r"\s*[。；;，,]?", "", body)
        body = body.replace(key, val)

    body = re.sub(r"[，,]{2,}", "，", body)
    body = re.sub(r"^[，,。；;]+", "", body)
    body = re.sub(r"[，,]\s*。", "。", body)
    body = re.sub(r"。{2,}", "。", body).strip()

    extra = (extra or "").strip()
    if extra:
        joiner = "" if (not body or body.endswith(("。", "，", ".", ","))) else "，"
        body = f"{body}{joiner}{extra}"
    return body


# ── 节点 ────────────────────────────────────────────────────
class NK_AIGC_CharacterStudio:
    """南光AIGC-AI角色合成台"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "配方": ("STRING", {
                    "default": "",
                    "tooltip": "由面板自动写入：{\"pose\":\"…\",\"costume\":\"…\",\"portrait\":\"…\"}",
                }),
                "提示词模板": ("STRING", {
                    "multiline": True,
                    "default": DEFAULT_TEMPLATE,
                    "tooltip": "可用占位符：{pose} {outfit} {face} {tags}",
                }),
                "提示词语言": (["中文", "中英混合"], {"default": "中文"}),
                "参考图长边": ("INT", {
                    "default": 1536, "min": 0, "max": 4096, "step": 64,
                    "tooltip": "参考图按长边缩到这个尺寸再进模型；0 = 用原图",
                }),
                "附加提示词": ("STRING", {
                    "multiline": True, "default": "",
                    "tooltip": "补在模板后面，例如光线、场景、后期风格",
                }),
            }
        }

    RETURN_TYPES = ("IMAGE", "IMAGE", "IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("姿势参考", "服装参考", "人像参考", "角色提示词", "选择信息")
    FUNCTION = "compose"
    CATEGORY = CATEGORY
    DESCRIPTION = "从线上姿势/服装/人像三库选参考图，输出三张 IMAGE 与拼好的角色提示词"

    def compose(self, 配方, 提示词模板, 提示词语言, 参考图长边, 附加提示词):
        recipe = parse_recipe(配方)
        records, images, info = {}, {}, {}

        for lib in LIB_ORDER:
            _id = recipe.get(lib) or ""
            label = _LIBS[lib]["label"]
            if not _id:
                images[lib] = placeholder()
                continue
            rec = find_record(lib, _id)
            if rec is None:
                raise RuntimeError(
                    f"{label} 里找不到 id={_id}，条目可能已下架。"
                    f"请在节点面板重新选一次，或点「刷新图库」。"
                )
            records[lib] = rec
            images[lib] = load_tensor(lib, _id, 参考图长边)
            info[lib] = {"id": _id, "title": rec["title"],
                         "group": rec["group"], "sub": rec["sub"]}

        prompt = build_prompt(records, 提示词语言, 提示词模板, 附加提示词)

        brief = " ｜ ".join(
            f"{_LIBS[k]['label'][:2]}:{info[k]['title']}" for k in LIB_ORDER if k in info
        ) or "未选择任何参考"
        print(f"[南光AIGC-角色合成台] {brief}")
        for k in LIB_ORDER:
            if k in records:
                h, w = images[k].shape[1], images[k].shape[2]
                print(f"[南光AIGC-角色合成台]   {_LIBS[k]['label']} → {w}x{h}")
        miss = [_LIBS[k]["label"] for k in LIB_ORDER if k not in records]
        if miss:
            print(f"[南光AIGC-角色合成台]   未选择：{'、'.join(miss)}（对应输出为 64x64 灰图占位）")

        return (images["pose"], images["costume"], images["portrait"],
                prompt, json.dumps(info, ensure_ascii=False))


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_CharacterStudio": NK_AIGC_CharacterStudio,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_CharacterStudio": "南光AIGC-AI角色合成台",
}


# ── 给面板用的 HTTP 接口（注册失败也不影响节点本体）──────────
def _register_routes():
    from aiohttp import web
    from server import PromptServer

    routes = getattr(PromptServer.instance, "routes", None)
    if routes is None:
        raise RuntimeError("PromptServer.instance.routes 不可用")

    @routes.get("/nk_aigc/gallery/index")
    async def _gallery_index(request):
        lib = request.query.get("lib", "pose")
        if lib not in _LIBS:
            return web.json_response({"error": f"未知图库 {lib}"}, status=400)
        refresh = request.query.get("refresh") in ("1", "true", "yes")
        try:
            items = await asyncio.to_thread(load_index, lib, refresh)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=502)
        return web.json_response({
            "lib": lib,
            "label": _LIBS[lib]["label"],
            "groupName": _LIBS[lib]["group"],
            "count": len(items),
            "items": items,
        })

    @routes.get("/nk_aigc/gallery/cached")
    async def _gallery_cached(request):
        """批量返回已落盘的缩略图 id。

        前端据此分层：命中的继续走本地反代（0ms），没命中的才直连云端优先。
        一次本地磁盘扫描，不碰外站。
        """
        lib = request.query.get("lib", "pose")
        if lib not in _LIBS:
            return web.json_response({"error": f"未知图库 {lib}"}, status=400)
        try:
            items = await asyncio.to_thread(load_index, lib)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=502)
        ids = []
        for it in items:
            rel = it.get("thumb")
            if not rel:
                continue
            path = _img_file(lib, it["id"], "thumb", rel)
            try:
                if os.path.isfile(path) and os.path.getsize(path) > 0:
                    ids.append(it["id"])
            except OSError:
                pass
        return web.json_response(
            {"lib": lib, "count": len(ids), "ids": ids},
            headers={"Cache-Control": "no-store"},
        )

    @routes.get("/nk_aigc/gallery/img")
    async def _gallery_img(request):
        lib = request.query.get("lib", "pose")
        _id = request.query.get("id", "")
        kind = "thumb" if request.query.get("kind", "thumb") == "thumb" else "full"
        if lib not in _LIBS or not _id:
            return web.Response(status=400, text="bad request")
        try:
            data = await asyncio.to_thread(get_image_bytes, lib, _id, kind)
        except Exception as e:
            return web.Response(status=404, text=str(e))
        etag = '"' + hashlib.md5(data).hexdigest()[:16] + '"'
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers={
                "ETag": etag, "Cache-Control": "public, max-age=604800"})
        return web.Response(body=data, content_type=_mime(data), headers={
            "Cache-Control": "public, max-age=604800",
            "Access-Control-Allow-Origin": "*",
            "ETag": etag,
        })


try:
    _register_routes()
    print("[南光AIGC-角色合成台] 图库接口已挂载：index / cached / img（缩略图已落盘优先）")
except Exception as _e:
    print(f"[南光AIGC-角色合成台] 图库接口未挂载（面板将直连外站，节点本身不受影响）: {_e}")


def _startup_refresh(delay=90):
    """启动后静默把过期的索引更新一遍。

    延后到 90s 且三库错峰：刚启动那段时间面板正在要缩略图，
    索引（~400KB/库）一旦抢上慢速链路，首屏会明显变慢。
    """
    def run():
        time.sleep(delay)
        for i, lib in enumerate(LIB_ORDER):
            try:
                if i:
                    time.sleep(15)
                path = _index_file(lib)
                if os.path.isfile(path) and time.time() - os.path.getmtime(path) < INDEX_TTL:
                    continue
                _refresh_in_background(lib, delay=0)
            except Exception:
                pass

    threading.Thread(target=run, name="nk_gallery_startup", daemon=True).start()


try:
    _startup_refresh()
except Exception:
    pass
