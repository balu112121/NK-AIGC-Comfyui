# NK-AIGC-Comfyui/nodes/persistent_image_display.py
# 南光AIGC - 持久显示图像（子节点）
#
# 需求：图像进 → 图像出，图上一直留着这张图。
# 官方「预览图像」刷新网页就黑掉，因为它只把图丢进 temp，靠一次性的 ui 消息渲染；
# 这里改成「落盘 + 归档 + 存档」三件事一起做：
#   1. 落盘：按参数写进 output/（或 temp/），供正常取用；
#   2. 归档：同一份图再存到 ComfyUI/user/nk_aigc_persist/，节点显示读的是这一份，
#      output/ 被「清理输出目录」或手动删掉也不会让节点变空白；
#   3. 存档：前端把文件名写进 node.properties，工作流 JSON 里也带着，
#      重新打开工作流 / 重启软件后前端按存档重新读图，所以节点上一直有图。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import json
import os
import shutil

import numpy as np
import torch
from PIL import Image, PngImagePlugin

import folder_paths

CATEGORY = "南光AIGC/图像"

# Windows 文件名非法字符 + 换行，前缀里出现就剔掉，免得存盘直接抛异常
_非法字符 = '<>:"|?*\0\r\n\t'
_默认目录 = "output"
_默认前缀 = "南光AIGC"
# 填这几个值时直接落在 output 根目录，不再套一层 output/output/
_根目录别名 = {"output", "outputs"}
# 归档目录名（位于 ComfyUI/user/ 下，不归 output、temp 管，清输出目录时不会被带走）
_归档子目录 = "nk_aigc_persist"


def 归档目录():
    """ComfyUI/user/nk_aigc_persist —— 显示用的那份原件放这里，output 被清也还在。"""
    base = getattr(folder_paths, "base_path", None)
    if not base:
        base = os.path.dirname(folder_paths.get_output_directory())
    path = os.path.join(base, "user", _归档子目录)
    os.makedirs(path, exist_ok=True)
    return path


def _清洗路径片段(value, fallback, limit=60):
    """把用户填的目录/前缀洗成安全的相对路径，剔除 .. 与非法字符。"""
    text = str(value or "").replace("\\", "/").strip()
    pieces = []
    for piece in text.split("/"):
        piece = piece.strip()
        if not piece or piece in (".", ".."):
            continue
        piece = "".join(ch for ch in piece if ch not in _非法字符).strip(" .")
        if piece:
            pieces.append(piece[:limit])
    return "/".join(pieces) or fallback


def _帧转图(frame):
    """单帧 BHWC/CHW float 或 numpy → PIL Image。"""
    if isinstance(frame, torch.Tensor):
        arr = frame.detach().to(torch.float32).cpu().numpy()
    else:
        arr = np.asarray(frame)

    if arr.dtype != np.uint8:
        arr = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)

    if arr.ndim == 2:
        return Image.fromarray(arr, "L")
    if arr.shape[2] == 1:
        return Image.fromarray(arr[..., 0], "L")
    if arr.shape[2] >= 4:
        return Image.fromarray(arr[..., :4], "RGBA")
    return Image.fromarray(arr[..., :3], "RGB")


def _加文本(info, key, value):
    """写入 PNG 文本块。中文必须走 iTXt（tEXt 只认 latin-1，会丢字）。"""
    if value is None or value == "":
        return
    text = str(value)
    try:
        info.add_itxt(key, text)
    except Exception:
        try:
            info.add_text(key, text)
        except Exception:
            pass


def _转字符串(obj):
    try:
        return json.dumps(obj, ensure_ascii=False)
    except Exception:
        return str(obj)


def 保存图像(images, 保存目录, 文件名前缀, 覆盖同名文件, 保留文件, 显示帧序号,
               prompt=None, extra_pnginfo=None):
    """落盘并返回 (ui 的 images 列表, 元信息, 最后一帧的绝对路径)。"""
    if images is None:
        raise ValueError("没有收到图像：请把图像连到「图像」输入端。")

    if isinstance(images, (list, tuple)):
        if not images:
            raise ValueError("图像列表是空的，没有可显示的内容。")
        frames = list(images)
        total = len(frames)
        h, w = int(frames[0].shape[0]), int(frames[0].shape[1])
    else:
        if not hasattr(images, "shape") or len(images.shape) != 4:
            raise ValueError(f"图像数据格式不对：期望 [批次, 高, 宽, 通道]，实际 {getattr(images, 'shape', type(images))}")
        total = int(images.shape[0])
        if total == 0:
            raise ValueError("图像批次是空的，没有可显示的内容。")
        frames = [images[i] for i in range(total)]
        h, w = int(images.shape[1]), int(images.shape[2])

    base_dir = folder_paths.get_output_directory() if 保留文件 else folder_paths.get_temp_directory()
    kind = "output" if 保留文件 else "temp"

    folder = _清洗路径片段(保存目录, _默认目录)
    if folder.casefold() in _根目录别名:
        # 「保存目录」填 output 就是 output 根目录，避免变成 output/output/
        folder = ""
    prefix = _清洗路径片段(文件名前缀, _默认前缀)
    combined = f"{folder}/{prefix}" if folder else prefix

    full_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
        combined, base_dir, w, h)
    os.makedirs(full_folder, exist_ok=True)

    text = {"Software": "NK-AIGC-Comfyui / 南光AIGC-持久显示图像"}
    if prompt is not None:
        text["prompt"] = _转字符串(prompt)
    if extra_pnginfo and "workflow" in extra_pnginfo:
        text["workflow"] = _转字符串(extra_pnginfo["workflow"])

    results = []
    last_path = ""
    last_preview = ""
    归档 = 归档目录()
    for i, frame in enumerate(frames):
        if 覆盖同名文件:
            # 固定名：重跑只更新同一张，不会把磁盘堆满；同前缀的两个节点会互相覆盖
            name = f"{filename}_{i + 1:02d}.png"
        else:
            name = f"{filename}_{counter:05}_.png"
            counter += 1

        path = os.path.join(full_folder, name)
        info = PngImagePlugin.PngInfo()
        for key, value in text.items():
            _加文本(info, key, value)

        image = _帧转图(frame)
        image.save(path, "PNG", pnginfo=info, compress_level=6, optimize=False)

        # 再往 user/nk_aigc_persist 存一份：节点上显示的就是这一份，
        # 这样「清理 output」「temp 重启被清」都不会让节点变成空白。
        preview = ""
        try:
            if os.path.normcase(os.path.abspath(归档)) != os.path.normcase(os.path.abspath(full_folder)):
                shutil.copyfile(path, os.path.join(归档, name))
                preview = name
        except Exception as e:
            print(f"[南光AIGC-持久显示图像] 归档副本写入失败（不影响 output 里的文件）：{e}")

        item = {"filename": name, "subfolder": subfolder, "type": kind}
        if preview:
            item["nk_preview"] = preview
        results.append(item)
        last_path = path
        last_preview = preview
        size_mb = os.path.getsize(path) / (1024 * 1024)
        print(f"[南光AIGC-持久显示图像] 第 {i + 1}/{total} 帧 → {path}  "
              f"{w}x{h}  {size_mb:.1f}MB  ({kind})")

    want = max(1, min(int(显示帧序号), total))
    meta = {
        "count": total,
        "index": want,
        "width": w,
        "height": h,
        "path": last_path,
        "type": kind,
        "subfolder": subfolder,
        "preview": last_preview,
    }
    return results, meta, want


class NK_AIGC_PersistentImage:
    """南光AIGC-持久显示图像"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                "保存目录": ("STRING", {
                    "default": _默认目录,
                    "multiline": False,
                    "tooltip": "填 output 就是 ComfyUI 的 output 根目录；填别名以外的是 output 下的子目录；留空同 output",
                }),
                "文件名前缀": ("STRING", {
                    "default": _默认前缀,
                    "multiline": False,
                    "tooltip": "存成 前缀_01.png。开着「覆盖同名文件」时，同前缀的节点会互相覆盖",
                }),
                "覆盖同名文件": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "开：重跑覆盖同一张，不占磁盘；关：每次新建带编号的文件",
                }),
                "保留文件": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "开：同时存进 output；关：output 里不留。两种都会在 user/nk_aigc_persist 留一份供节点显示",
                }),
                "预览高度": ("INT", {
                    "default": 360, "min": 120, "max": 2000, "step": 10,
                    "tooltip": "节点上预览区的最大高度（像素），宽度随节点宽度自适应",
                }),
                "显示帧序号": ("INT", {
                    "default": 1, "min": 1, "max": 999, "step": 1,
                    "tooltip": "批次里显示第几帧；超出会自动取最后一帧",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "显示"
    CATEGORY = CATEGORY
    # 必须是输出节点：输出端没接任何东西时，普通节点会被跳过不执行，
    # 那样图既不会落盘也不会显示。设成输出节点后它就是执行的终点，同时仍能往下游传图。
    OUTPUT_NODE = True
    DESCRIPTION = "把图像落到磁盘并常驻显示在节点上，重开工作流、重启软件都不掉图"

    def 显示(self, 图像, 保存目录, 文件名前缀, 覆盖同名文件, 保留文件,
             预览高度, 显示帧序号, prompt=None, extra_pnginfo=None):
        results, meta, want = 保存图像(
            图像, 保存目录, 文件名前缀, 覆盖同名文件, 保留文件, 显示帧序号,
            prompt, extra_pnginfo)

        picked = results[want - 1]
        state = {
            "filename": picked.get("filename", ""),
            "subfolder": picked.get("subfolder", ""),
            "type": picked.get("type", "output"),
            "preview": picked.get("nk_preview", ""),
            "width": meta.get("width", 0),
            "height": meta.get("height", 0),
            "count": meta.get("count", 1),
            "index": want,
            "path": meta.get("path", ""),
            "frames": results,
        }

        # 注意：新版 ComfyUI 会把 ui 里的 dict 值压成一串键名（dict → list(keys)），
        # 所以状态必须用「列表 + JSON 字符串」传，不能直接丢 dict。
        # 同时不再返回 ui.images：这个前端会自动把 images 再渲染成一个原生预览，
        # 和节点自己的预览框叠在一起（就是画面上多出来的那张图）。
        return {
            "ui": {"nk_state": [json.dumps(state, ensure_ascii=False)]},
            "result": (图像,),
        }


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_PersistentImage": NK_AIGC_PersistentImage,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_PersistentImage": "南光AIGC-持久显示图像",
}


# ── 前端读取归档副本的专用路由 ────────────────────────────────
# output 目录被清理（绘世启动器的「清理输出」、手动删、临时目录重启清空）后，
# 节点仍能从 user/nk_aigc_persist 把图读出来，所以这条路由是「持久」的关键。
def _注册归档路由():
    try:
        from aiohttp import web
        from server import PromptServer

        routes = getattr(PromptServer, "instance", None)
        if routes is None:
            return
        routes = routes.routes
    except Exception as e:
        print(f"[南光AIGC-持久显示图像] 归档路由未注册（不影响节点本身）：{e}")
        return

    async def 取归档图(request):
        name = os.path.basename(request.query.get("name", "") or "")
        if not name or name in (".", ".."):
            return web.Response(status=404)
        path = os.path.join(归档目录(), name)
        if not os.path.isfile(path):
            return web.Response(status=404)
        return web.FileResponse(path, headers={"Cache-Control": "no-cache, max-age=0"})

    try:
        取归档图.__name__ = "nk_aigc_persist_image"
        # 热重载时避免重复注册同一条路由（aiohttp 会因此报「route never executed」）
        if any(getattr(d, "path", "") == "/nk_aigc/persist_image" for d in routes):
            return
        routes.get("/nk_aigc/persist_image")(取归档图)
    except Exception as e:
        print(f"[南光AIGC-持久显示图像] 归档路由注册失败：{e}")


_注册归档路由()
