# NK-AIGC-Comfyui/nodes/save_print.py
# 南光AIGC - 16bit存盘
# 不用自带 SaveImage 的三个原因：
#   1. 只出 8bit，印厂要 16bit 时会被退回；
#   2. 不写 pHYs，排版软件按 72dpi 算，60cm 的图会被当成 2.1m；
#   3. 无法保留高位深。
# 不依赖 PIL：PIL 根本写不了 16bit RGB PNG（只支持 16bit 灰度），
# 所以这里用标准库 zlib + struct 自己拼 PNG，按行流式压缩，8K 图也不会一次吃掉几百 MB。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import json
import os
import struct
import zlib

import folder_paths
import numpy as np
import torch

CATEGORY = "南光AIGC/图像"

位深列表 = ["16", "8"]


# ── 精简 PNG 写出器（8bit / 16bit + DPI + UTF-8 元数据）─────────────
def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _itxt(key, value):
    # keyword \0 压缩标志 \0 压缩方法 \0 语言标签 \0 翻译词条 \0 UTF-8 正文
    payload = (key.encode("latin-1", "replace") + b"\x00"
               + b"\x00\x00" + b"\x00" + b"\x00"
               + str(value).encode("utf-8"))
    return _chunk(b"iTXt", payload)


def _行字节(row, bit_depth):
    """单行 -> PNG 采样字节。

    逐行转换是这里最关键的一条：整图 astype 会在 150MP 时多占 5GB 以上，
    逐行只占几百 KB，600MP 的图也能存。
    torch 行是 float32 0~1，numpy 行可能是 float 或整数。
    """
    if isinstance(row, torch.Tensor):
        a = row.detach().to(torch.float32).cpu().numpy()
        if bit_depth == 16:
            # 大端序：PNG 规定多字节采样值用网络字节序
            return np.clip(a * 65535.0 + 0.5, 0, 65535).astype(">u2").tobytes()
        return np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8).tobytes()

    a = np.asarray(row)
    if bit_depth == 16:
        if a.dtype != np.uint16:
            a = np.clip(a * 65535.0 + 0.5, 0, 65535).astype(np.uint16)
        return a.astype(">u2", copy=False).tobytes()
    if a.dtype != np.uint8:
        a = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return a.tobytes()


def write_png(path, frame, bit_depth=16, dpi=300, text=None, compress_level=6):
    """frame: torch [H,W,C] float 或 numpy uint8/uint16，形状 [H,W,3] / [H,W,4]。"""
    if getattr(frame, "ndim", None) != 3 or frame.shape[2] not in (3, 4):
        raise ValueError(f"不支持的图像形状 {tuple(frame.shape)}，需要 [H,W,3] 或 [H,W,4]")

    h, w, c = int(frame.shape[0]), int(frame.shape[1]), int(frame.shape[2])
    color_type = 2 if c == 3 else 6          # 2=RGB, 6=RGBA
    row_bytes = w * c * (2 if bit_depth == 16 else 1)

    comp = zlib.compressobj(compress_level)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, 0)))

        if dpi:
            ppm = int(round(float(dpi) / 0.0254))     # 每米像素数
            f.write(_chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1)))

        for key, value in (text or {}).items():
            if value is None or value == "":
                continue
            f.write(_itxt(key, value))

        buf = bytearray()
        flush_at = 8 << 20
        for y in range(h):
            buf += b"\x00"                            # 每行滤波器类型：None
            buf += _行字节(frame[y], bit_depth)        # 逐行转换，不整图 astype
            if len(buf) >= flush_at:
                f.write(_chunk(b"IDAT", comp.compress(bytes(buf))))
                buf.clear()
        if buf:
            f.write(_chunk(b"IDAT", comp.compress(bytes(buf))))

        tail = comp.flush()
        if tail:
            f.write(_chunk(b"IDAT", tail))
        f.write(_chunk(b"IEND", b""))

    return row_bytes * h


def _dumps(obj):
    try:
        return json.dumps(obj, ensure_ascii=False)
    except Exception:
        return str(obj)


def save_print_images(images, filename_prefix, dpi, bit_depth="16",
                      embed_workflow=True, compress_level=6,
                      prompt=None, extra_pnginfo=None):
    """返回 (ui 用的 images 列表, 最后一个文件绝对路径)。"""
    output_dir = folder_paths.get_output_directory()
    depth = 16 if str(bit_depth) == "16" else 8
    h, w = int(images.shape[1]), int(images.shape[2])

    full_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
        filename_prefix, output_dir, w, h)

    text = {"Software": "NK-AIGC-Comfyui / 南光AIGC-16bit存盘",
            "Resolution": f"{dpi} dpi"}
    if embed_workflow:
        if prompt is not None:
            text["prompt"] = _dumps(prompt)
        if extra_pnginfo and "workflow" in extra_pnginfo:
            text["workflow"] = _dumps(extra_pnginfo["workflow"])

    results = []
    last_path = ""
    for i in range(images.shape[0]):
        name = f"{filename}_{counter:05}_.png"
        path = os.path.join(full_folder, name)
        # 直接把整帧张量交给 writer，行内逐行量化；不再整图转 numpy
        write_png(path, images[i], bit_depth=depth, dpi=dpi,
                  text=text, compress_level=int(compress_level))

        size_mb = os.path.getsize(path) / (1024 * 1024)
        print(f"[南光AIGC-16bit存盘] 已保存 {path}  {w}x{h}  "
              f"{depth}bit  {dpi}dpi  {size_mb:.1f}MB")

        results.append({"filename": name, "subfolder": subfolder, "type": "output"})
        last_path = path
        counter += 1

    return results, last_path


class NK_AIGC_SavePrint:
    """南光AIGC-16bit存盘"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                "文件名前缀": ("STRING", {"default": "南光AIGC/超分"}),
                "输出DPI": ("INT", {
                    "default": 300, "min": 72, "max": 1200, "step": 1,
                    "tooltip": "必须与排版时的实际输出尺寸一致",
                }),
                "位深": (位深列表, {"default": "16"}),
                "内嵌工作流": ("BOOLEAN", {"default": True}),
                "压缩等级": ("INT", {
                    "default": 6, "min": 1, "max": 9, "step": 1,
                    "tooltip": "9 体积最小但很慢；6 是平衡点",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("文件路径",)
    FUNCTION = "save"
    CATEGORY = CATEGORY
    OUTPUT_NODE = True
    DESCRIPTION = "保存 16bit PNG，写入 DPI 与工作流元数据"

    def save(self, 图像, 文件名前缀, 输出DPI, 位深, 内嵌工作流, 压缩等级,
             prompt=None, extra_pnginfo=None):
        results, last_path = save_print_images(
            图像, 文件名前缀, 输出DPI, 位深, 内嵌工作流, 压缩等级,
            prompt, extra_pnginfo)
        return {"ui": {"images": results}, "result": (last_path,)}


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_SavePrint": NK_AIGC_SavePrint,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_SavePrint": "南光AIGC-16bit存盘",
}
