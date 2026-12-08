# -*- coding: utf-8 -*-
# nodes/南光AIGC-自定义加载图库.py
"""
南光AIGC-自定义加载图库（NK-AIGC-Comfyui 子节点）

功能：
    1. 指定本地电脑上的任意文件夹作为「图库」，自动扫描其中的图像文件；
    2. 「选择图像」下拉框直接列出图库里的图（支持递归子文件夹、四种排序）；
    3. 选中哪张，就输出哪张（IMAGE），像素内容原样输出，不做任何重采样；
    4. 同时输出「图像名称 / 图像路径」两个字符串，
       把「图像名称」接到 SaveImage 的 filename_prefix，
       存盘文件就以选中图像的名字命名（例：001.jpg → 001_00001_.png）。

配套前端：web/js/nk_custom_gallery.js
    - 节点内嵌预览图 + 尺寸信息；
    - 「🔄 刷新图库列表」重新扫描文件夹；
    - 「🖼 浏览图库」缩略图九宫格弹窗，点图即选中；
    - 「⬆ 上一级 / 子文件夹」在弹窗内换目录。

依赖：只用到 torch / numpy / Pillow，全部是 ComfyUI 自带，无需额外安装。
"""

import os
import io
import time
import shutil
import asyncio
import threading
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageOps

# 节点类别（严格遵循规范）
CATEGORY = "南光AIGC/图像"

# ── 常量 ────────────────────────────────────────────────────
IMAGE_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".tif", ".tiff", ".gif", ".avif",
)

SORT_MODES = ["名称升序", "名称降序", "修改时间降序", "修改时间升序"]

# 空图库时下拉框里的占位项（前端用同一条字符串判断，改动请同步 js）
EMPTY_PLACEHOLDER = "（当前文件夹没有可用图像）"

MAX_FILES = 6000          # 单个图库最多收录多少张，防止超大目录把界面拖死
CACHE_TTL = 3.0           # 扫描结果缓存秒数（下拉框/接口会被反复调用）
THUMB_CACHE_MAX = 240     # 缩略图内存缓存条数

# 扫描缓存 { (文件夹, 是否递归, 排序) : (时间戳, 文件列表, 子文件夹列表, mtime 表) }
_scan_cache = {}
_scan_lock = threading.Lock()

# 缩略图缓存 { (路径, mtime, 宽度) : (bytes, mime) }
_thumb_cache = {}
_thumb_lock = threading.Lock()

# 运行锁：PIL 解码放到线程里跑，避免阻塞 ComfyUI 事件循环
_IO_LOCK = threading.Lock()


# ══════════════════════════════════════════════════════════
# 路径工具
# ══════════════════════════════════════════════════════════
def _default_folder() -> str:
    """默认图库目录：ComfyUI 的 input 目录（用户机器上一定存在）。"""
    try:
        import folder_paths

        path = folder_paths.get_input_directory()
        if path and os.path.isdir(path):
            return os.path.abspath(path)
    except Exception:
        pass
    return os.path.abspath(os.getcwd())


def _clean_path(value) -> str:
    """去掉首尾空格与误粘进来的引号，展开 ~ 与环境变量。"""
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    if not text:
        return ""
    text = os.path.expandvars(os.path.expanduser(text))
    return text.replace("\\", os.sep).replace("/", os.sep)


def _comfy_base() -> str:
    """ComfyUI 根目录（用于相对路径的第二候选）。"""
    try:
        import folder_paths

        base = getattr(folder_paths, "base_path", "")
        if base and os.path.isdir(base):
            return os.path.abspath(base)
    except Exception:
        pass
    return ""


def _resolve_folder(raw) -> str:
    """把用户填的路径解析成绝对路径。

    绝对路径直接用；相对路径先按 ComfyUI 的 input 目录展开，
    找不到再按 ComfyUI 根目录展开（所以示例工作流里填「input」就能跑）。
    """
    text = _clean_path(raw)
    if not text:
        return ""
    if os.path.isabs(text):
        return os.path.abspath(text)

    candidates = []
    default_dir = _default_folder()
    if default_dir:
        candidates.append(os.path.join(default_dir, text))
    base_dir = _comfy_base()
    if base_dir:
        candidates.append(os.path.join(base_dir, text))
    candidates.append(os.path.abspath(text))

    for candidate in candidates:
        if os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return os.path.abspath(candidates[0])


def _safe_image_path(folder: str, name: str):
    """图库内相对路径 → 绝对路径，并挡掉 ../ 越权与非图片文件。"""
    if not folder:
        return None
    rel = str(name or "").strip().replace("\\", "/").lstrip("/")
    if not rel:
        return None
    full = os.path.abspath(os.path.join(folder, rel.replace("/", os.sep)))
    base = os.path.abspath(folder)
    # 必须仍在图库目录内（允许等于目录本身的情况由下层 isfile 拦掉）
    try:
        inside = os.path.commonpath([base, full]) == base
    except ValueError:  # 不同盘符，commonpath 会抛错
        inside = False
    if full != base and not inside:
        return None
    if os.path.splitext(full)[1].lower() not in IMAGE_EXTENSIONS:
        return None
    return full


# ══════════════════════════════════════════════════════════
# 图库扫描
# ══════════════════════════════════════════════════════════
def _scan_folder(folder: str, recursive: bool = True, sort_mode: str = "名称升序",
                 use_cache: bool = True):
    """扫描图库，返回 (图片相对路径列表, 子文件夹名列表, {相对路径: mtime})。

    相对路径统一用 / 分隔，存进工作流后跨平台都能读。
    """
    if not folder or not os.path.isdir(folder):
        return [], [], {}

    key = (folder.lower(), bool(recursive), sort_mode)
    now = time.time()
    if use_cache:
        with _scan_lock:
            hit = _scan_cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                return list(hit[1]), list(hit[2]), dict(hit[3])

    files = []
    dirs = []
    mtimes = {}
    truncated = False

    try:
        if recursive:
            for root, sub_dirs, names in os.walk(folder):
                sub_dirs[:] = sorted(d for d in sub_dirs if not d.startswith("."))
                if root == folder:
                    dirs = list(sub_dirs)
                for name in names:
                    if name.startswith("."):
                        continue
                    if os.path.splitext(name)[1].lower() not in IMAGE_EXTENSIONS:
                        continue
                    full = os.path.join(root, name)
                    rel = os.path.relpath(full, folder).replace(os.sep, "/")
                    files.append(rel)
                    try:
                        mtimes[rel] = os.path.getmtime(full)
                    except OSError:
                        mtimes[rel] = 0.0
                    if len(files) >= MAX_FILES:
                        truncated = True
                        break
                if truncated:
                    break
        else:
            for name in sorted(os.listdir(folder)):
                full = os.path.join(folder, name)
                if os.path.isdir(full):
                    if not name.startswith("."):
                        dirs.append(name)
                    continue
                if name.startswith("."):
                    continue
                if os.path.splitext(name)[1].lower() not in IMAGE_EXTENSIONS:
                    continue
                files.append(name)
                try:
                    mtimes[name] = os.path.getmtime(full)
                except OSError:
                    mtimes[name] = 0.0
                if len(files) >= MAX_FILES:
                    truncated = True
                    break
    except OSError:
        return [], [], {}

    # 排序
    if sort_mode == "名称降序":
        files.sort(key=lambda p: p.lower(), reverse=True)
    elif sort_mode.startswith("修改时间"):
        files.sort(
            key=lambda p: (mtimes.get(p, 0.0), p.lower()),
            reverse=(sort_mode == "修改时间降序"),
        )
    else:  # 名称升序
        files.sort(key=lambda p: p.lower())

    if truncated:
        print(f"[南光AIGC-自定义加载图库] 图库超过 {MAX_FILES} 张，只收录前 {MAX_FILES} 张：{folder}")

    if use_cache:
        with _scan_lock:
            if len(_scan_cache) > 64:
                _scan_cache.clear()
            _scan_cache[key] = (now, list(files), list(dirs), dict(mtimes))

    return files, dirs, mtimes


def list_images(folder, recursive=True, sort_mode="名称升序"):
    """对外：返回图库内图片的相对路径列表。"""
    resolved = _resolve_folder(folder)
    files, _, _ = _scan_folder(resolved, recursive, sort_mode)
    return files


# ══════════════════════════════════════════════════════════
# 图像读取
# ══════════════════════════════════════════════════════════
def _load_tensor(path: str) -> torch.Tensor:
    """读图 → [1, H, W, 3] 的 float32 张量（0~1），像素内容不缩放、不裁剪。"""
    with _IO_LOCK:
        with Image.open(path) as im:
            im.load()
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            # 动图（gif/webp）只取第一帧
            if getattr(im, "n_frames", 1) > 1:
                try:
                    im.seek(0)
                except Exception:
                    pass

            # 16 位 / 32 位灰度与浮点图，先按最大值归一化
            if im.mode in ("I;16", "I;16B", "I;16L", "I"):
                arr = np.asarray(im, dtype=np.float32)
                peak = float(arr.max()) if arr.size else 0.0
                if peak > 1.0:
                    arr = arr / peak
                arr = np.repeat(arr[..., None], 3, axis=2)
                return torch.from_numpy(np.ascontiguousarray(arr))[None,]

            if im.mode != "RGB":
                if im.mode in ("RGBA", "LA", "P", "CMYK", "YCbCr"):
                    im = im.convert("RGBA" if "A" in im.mode or im.mode == "P" else "RGB")
                if im.mode == "RGBA":
                    background = Image.new("RGB", im.size, (0, 0, 0))
                    background.paste(im, mask=im.split()[-1])
                    im = background
                elif im.mode != "RGB":
                    im = im.convert("RGB")

            arr = np.asarray(im, dtype=np.float32) / 255.0

    return torch.from_numpy(np.ascontiguousarray(arr))[None,]


def _thumb_bytes(path: str, width: int):
    """生成缩略图（JPEG），带内存缓存；返回 (bytes, mime)。"""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    key = (path, mtime, width)

    with _thumb_lock:
        hit = _thumb_cache.get(key)
        if hit is not None:
            return hit

    with _IO_LOCK:
        with Image.open(path) as im:
            im.load()
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            if getattr(im, "n_frames", 1) > 1:
                try:
                    im.seek(0)
                except Exception:
                    pass
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
                if im.mode == "RGBA":
                    background = Image.new("RGB", im.size, (0, 0, 0))
                    background.paste(im, mask=im.split()[-1])
                    im = background
            if im.mode != "RGB":
                im = im.convert("RGB")

            long_side = max(im.size)
            if long_side > width:
                scale = width / float(long_side)
                new_size = (max(1, int(im.size[0] * scale)), max(1, int(im.size[1] * scale)))
                try:
                    resample = Image.Resampling.LANCZOS
                except AttributeError:  # Pillow < 9.1
                    resample = Image.LANCZOS
                im = im.resize(new_size, resample)

            buffer = io.BytesIO()
            im.save(buffer, format="JPEG", quality=88, optimize=True)
            data = buffer.getvalue()

    with _thumb_lock:
        if len(_thumb_cache) > THUMB_CACHE_MAX:
            _thumb_cache.clear()
        _thumb_cache[key] = (data, "image/jpeg")

    return data, "image/jpeg"


# ══════════════════════════════════════════════════════════
# 同名存盘
# ══════════════════════════════════════════════════════════
def _save_same_name(src_path: str, rel_name: str):
    """把选中图像按「原文件名」原样拷到 output/南光AIGC图库/；已存在则跳过，不覆盖。"""
    try:
        import folder_paths

        out_root = folder_paths.get_output_directory()
    except Exception:
        out_root = os.path.join(os.path.dirname(os.path.dirname(__file__)), "output")

    target_dir = os.path.join(out_root, "南光AIGC图库")
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as error:
        print(f"[南光AIGC-自定义加载图库] 无法创建输出目录：{error}")
        return ""

    file_name = os.path.basename(str(rel_name).replace("/", os.sep))
    target = os.path.join(target_dir, file_name)
    if os.path.exists(target):
        return target
    try:
        shutil.copy2(src_path, target)
    except OSError as error:
        print(f"[南光AIGC-自定义加载图库] 同名存盘失败：{error}")
        return ""
    return target


# ══════════════════════════════════════════════════════════
# 节点
# ══════════════════════════════════════════════════════════
class NK_AIGC_GalleryLoader:
    """南光AIGC-自定义加载图库"""

    @classmethod
    def INPUT_TYPES(cls):
        folder = _default_folder()
        images = list_images(folder, True, "名称升序")
        values = images if images else [EMPTY_PLACEHOLDER]
        return {
            "required": {
                "图库文件夹": ("STRING", {
                    "default": folder,
                    "multiline": False,
                    "tooltip": "本地图库的绝对路径，例如 D:\\图库\\人物；"
                               "也可以填相对路径（相对 ComfyUI 的 input 目录）",
                }),
                "选择图像": (values, {
                    "default": values[0],
                    "tooltip": "下拉框列出图库里的全部图像；改完文件夹点「🔄 刷新图库列表」即可更新",
                }),
                "排序方式": (SORT_MODES, {
                    "default": "名称升序",
                    "tooltip": "决定下拉框里图像的排列顺序",
                }),
                "递归子文件夹": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "开启后会把子文件夹里的图像也一起收进图库",
                }),
                "同名存盘": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "开启后运行一次，就把选中图像按「原文件名」原样拷到 "
                               "output/南光AIGC图库/ 里；同名已存在则跳过，不覆盖",
                }),
            }
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("图像", "图像名称", "图像路径")
    FUNCTION = "load_image"
    CATEGORY = CATEGORY
    OUTPUT_NODE = True  # 单独用也能点「运行」，预览与「同名存盘」才会触发
    DESCRIPTION = (
        "加载本地电脑任意文件夹作为图库，选中哪张就输出哪张图像；"
        "「图像名称」接 SaveImage 的 filename_prefix，存盘文件即以选中图像名字命名"
    )

    # 下拉框的选项随文件夹变化，跳过 ComfyUI 对 COMBO 的静态校验，
    # 否则换了文件夹后旧值会直接报 “value not in list”。
    @classmethod
    def VALIDATE_INPUTS(cls, **kwargs):
        return True

    # 同名文件被覆盖时也要重新执行（否则会命中缓存、输出旧图）
    @classmethod
    def IS_CHANGED(cls, 图库文件夹="", 选择图像="", **kwargs):
        folder = _resolve_folder(图库文件夹)
        path = _safe_image_path(folder, 选择图像)
        if path and os.path.isfile(path):
            try:
                stat = os.stat(path)
                return f"{path}|{stat.st_mtime_ns}|{stat.st_size}"
            except OSError:
                pass
        return float("nan")

    def load_image(self, 图库文件夹, 选择图像, 排序方式="名称升序",
                   递归子文件夹=True, 同名存盘=False):
        folder = _resolve_folder(图库文件夹)
        if not folder:
            raise RuntimeError(
                "【南光AIGC-自定义加载图库】还没有填写「图库文件夹」。\n"
                "请点节点上的「🖼 浏览图库」选一个目录，或直接把路径粘贴进去。"
            )
        if not os.path.isdir(folder):
            raise RuntimeError(
                f"【南光AIGC-自定义加载图库】图库文件夹不存在或无法访问：\n{folder}\n"
                "请检查路径是否正确（Windows 路径形如 D:\\图库\\人物）。"
            )

        name = str(选择图像 or "").strip()
        if not name or name.startswith("（"):
            images = list_images(folder, 递归子文件夹, 排序方式)
            if not images:
                raise RuntimeError(
                    f"【南光AIGC-自定义加载图库】这个文件夹里没有找到可用图像：\n{folder}\n"
                    f"支持的格式：{'、'.join(ext.lstrip('.') for ext in IMAGE_EXTENSIONS)}"
                )
            name = images[0]
            print(f"[南光AIGC-自定义加载图库] 未选择图像，自动取第一张：{name}")

        path = _safe_image_path(folder, name)
        if path is None:
            raise RuntimeError(
                f"【南光AIGC-自定义加载图库】图像路径不合法（必须位于图库文件夹内、且是图片格式）：\n{name}"
            )
        if not os.path.isfile(path):
            raise RuntimeError(
                f"【南光AIGC-自定义加载图库】找不到这张图像：\n{path}\n"
                "文件可能被移动或改名了，点节点上的「🔄 刷新图库列表」重新选择。"
            )

        try:
            image = _load_tensor(path)
        except Exception as error:
            raise RuntimeError(
                f"【南光AIGC-自定义加载图库】读取图像失败：\n{path}\n{error}"
            )

        stem = Path(name).stem
        rel = Path(name).as_posix()
        height, width = image.shape[1], image.shape[2]
        print(
            f"[南光AIGC-自定义加载图库] 输出 {rel} → {width}x{height}"
            f"（文件名：{stem}）"
        )

        if 同名存盘:
            saved = _save_same_name(path, rel)
            if saved:
                print(f"[南光AIGC-自定义加载图库] 同名存盘 → {saved}")

        return (image, stem, rel)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_GalleryLoader": NK_AIGC_GalleryLoader,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_GalleryLoader": "南光AIGC-自定义加载图库",
}


# ══════════════════════════════════════════════════════════
# 给前端用的 HTTP 接口（注册失败也不影响节点本体）
# ══════════════════════════════════════════════════════════
def _register_routes():
    from aiohttp import web
    from server import PromptServer

    routes = getattr(PromptServer.instance, "routes", None)
    if routes is None:
        raise RuntimeError("PromptServer.instance.routes 不可用")

    @routes.get("/nk_aigc/local_gallery/list")
    async def _gallery_list(request):
        raw = request.query.get("folder", "")
        recursive = request.query.get("recursive", "1") not in ("0", "false", "False")
        sort_mode = request.query.get("sort", "名称升序")
        if sort_mode not in SORT_MODES:
            sort_mode = "名称升序"

        folder = _resolve_folder(raw)
        if not folder or not os.path.isdir(folder):
            return web.json_response({
                "ok": False,
                "folder": folder or raw,
                "error": f"文件夹不存在：{folder or raw or '（空）'}",
                "count": 0,
                "images": [],
                "dirs": [],
                "parent": "",
            })

        files, dirs, mtimes = await asyncio.to_thread(
            _scan_folder, folder, recursive, sort_mode
        )
        images = [{"name": item, "mtime": int(mtimes.get(item, 0) * 1000)} for item in files]
        parent = os.path.dirname(folder.rstrip("\\/"))
        if parent == folder:
            parent = ""
        return web.json_response({
            "ok": True,
            "folder": folder,
            "parent": parent,
            "count": len(images),
            "images": images,
            "dirs": dirs,
        })

    @routes.get("/nk_aigc/local_gallery/thumb")
    async def _gallery_thumb(request):
        raw = request.query.get("folder", "")
        name = request.query.get("name", "")
        try:
            width = int(request.query.get("w", "512"))
        except (TypeError, ValueError):
            width = 512
        width = max(64, min(2048, width))

        folder = _resolve_folder(raw)
        path = _safe_image_path(folder, name)
        if not path or not os.path.isfile(path):
            return web.Response(status=404, text="图像不存在")

        try:
            if os.path.getsize(path) > 200 * 1024 * 1024:
                return web.Response(status=413, text="图像超过 200MB，已跳过")
            data, mime = await asyncio.to_thread(_thumb_bytes, path, width)
        except Exception as error:
            return web.Response(status=500, text=f"读取失败：{error}")

        return web.Response(
            body=data,
            content_type=mime,
            headers={"Cache-Control": "public, max-age=300"},
        )


try:
    _register_routes()
    print("[南光AIGC-自定义加载图库] 图库接口已挂载：list / thumb")
except Exception as _route_error:  # pragma: no cover
    print(f"[南光AIGC-自定义加载图库] 图库接口未挂载（节点本体不受影响）：{_route_error}")
