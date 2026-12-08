# NK-AIGC-Comfyui/nodes/南光AIGC-图像对比预览.py
# 南光AIGC - 图像对比预览（子节点）
#
# 需求：原始图像 + 最终图像 两张图进，节点上叠成一张，拖竖线左右擦看修图前后。
# 关键约束：两张图的比例必须严格一致，否则擦看时会错位（左边露出右边的内容），
# 所以这里在出图前先做比例校验，不一致就直接报错停止，或由用户显式选择自动对齐。
#
# 后端只做三件事：
#   1. 校验：逐对比较 宽/高 比例，偏差超过 1% 视为不一致；
#   2. 存盘：两张图都写进 ComfyUI/temp（用标准 /view 路由给前端读，不占 output）；
#   3. 回传：把文件名、尺寸、比例、帧列表打成 JSON 交给前端画滑线对比。
# 像素数据本身不做任何修改（「等比缩放自动对齐」只影响预览用的那份副本）。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import json
import math
import os
import time

import numpy as np
import torch
from PIL import Image

import folder_paths

CATEGORY = "南光AIGC/图像"

# 存盘前缀用纯 ASCII，避免中文文件名在 /view 查询串里被二次编码
_前缀_原始 = "NK_AIGC_compare_before"
_前缀_最终 = "NK_AIGC_compare_after"
# 允许的比例偏差（相对值）。1024×1536 与 1365×2048 这种「同比例、分辨率不同」算一致
# 0.01 = 允许 1% 偏差：1080×602 与 1024×576（16:9）这类轻微不一致可放行，避免误拦截
_比例容差 = 0.01
# Pillow 9 用 Image.LANCZOS，10+ 迁到 Image.Resampling.LANCZOS，这里两种都兼容
_缩放滤镜 = getattr(Image, "Resampling", Image).LANCZOS


def _帧转图(frame):
    """单帧 CHW/HWC 的 float 张量或 numpy → PIL.Image。"""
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


def _取帧列表(images, 名称):
    """IMAGE（[批次,高,宽,通道]）或帧列表 → PIL 列表。"""
    if images is None:
        raise ValueError(f"「{名称}」没有接入图像，请把图像连到该输入端。")

    if isinstance(images, (list, tuple)):
        raw = list(images)
    else:
        if not hasattr(images, "shape") or len(images.shape) != 4:
            raise ValueError(
                f"「{名称}」的数据格式不对：期望 [批次, 高, 宽, 通道]，"
                f"实际是 {getattr(images, 'shape', type(images))}"
            )
        raw = [images[i] for i in range(int(images.shape[0]))]

    if not raw:
        raise ValueError(f"「{名称}」是空的批次，里面没有任何一帧可以对比。")

    return [_帧转图(frame) for frame in raw]


def _宽高(frame):
    w, h = frame.size
    return int(w), int(h)


def _比例偏差(w1, h1, w2, h2):
    """两张图宽高比的相对偏差（百分比）。任一张尺寸为 0 时返回 100。"""
    if not w1 or not h1 or not w2 or not h2:
        return 100.0
    r1, r2 = w1 / h1, w2 / h2
    return abs(r1 - r2) / max(r1, r2) * 100.0


def _比例文本(w, h):
    """1024×1536 → '2:3'；用于报错提示与节点底栏。"""
    try:
        g = math.gcd(int(w), int(h))
        return f"{int(w) // g}:{int(h) // g}" if g else "—"
    except Exception:
        return "—"


def _等比对齐(frame, 目标宽, 目标高):
    """等比放大铺满后居中裁剪到目标尺寸：不改内容构图中心，只切掉多出来的边。"""
    src_w, src_h = frame.size
    if src_w == 目标宽 and src_h == 目标高:
        return frame

    scale = max(目标宽 / src_w, 目标高 / src_h)
    new_w = max(目标宽, int(round(src_w * scale)))
    new_h = max(目标高, int(round(src_h * scale)))
    scaled = frame.resize((new_w, new_h), _缩放滤镜)

    left = max(0, (new_w - 目标宽) // 2)
    top = max(0, (new_h - 目标高) // 2)
    return scaled.crop((left, top, left + 目标宽, top + 目标高))


def _保存序列(frames, 前缀):
    """把整批帧写进 temp 目录，返回 /view 需要的描述列表。"""
    w, h = frames[0].size
    full_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
        前缀, folder_paths.get_temp_directory(), w, h
    )
    os.makedirs(full_folder, exist_ok=True)

    items = []
    for frame in frames:
        name = f"{filename}_{counter:05}_.png"
        counter += 1
        frame.save(os.path.join(full_folder, name), "PNG", compress_level=3)
        items.append({"filename": name, "subfolder": subfolder, "type": "temp"})
    return items


def _比例报错(第几帧, w1, h1, w2, h2, 偏差):
    return (
        "「南光AIGC-图像对比预览」发现两张图比例不一致，已停止执行：\n"
        f"· 原始图像：{w1}×{h1}（比例 {_比例文本(w1, h1)}）\n"
        f"· 最终图像：{w2}×{h2}（比例 {_比例文本(w2, h2)}）\n"
        f"· 相对偏差 {偏差:.1f}%，超过允许的 {_比例容差 * 100:.1f}%"
        + (f"（第 {第几帧} 帧）" if 第几帧 > 1 else "")
        + "\n滑线对比要求两张图比例完全相同，否则擦看时左右会错位。"
        "可以这样处理：\n"
        "  1. 用「图像缩放」「图像裁剪」等节点把最终图像改成与原始图像相同的比例"
        "（同比例放大缩小不影响对比）；\n"
        "  2. 或把本节点的「比例不符处理」改成「等比缩放自动对齐」，"
        "由节点在预览时自动裁剪缩放（不改动输出图像）。"
    )


class NK_AIGC_ImageCompare:
    """南光AIGC-图像对比预览"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "原始图像": ("IMAGE", {
                    "tooltip": "处理前的原图，作为对比底板（滑线左侧）",
                }),
                "最终图像": ("IMAGE", {
                    "tooltip": "处理后的成品图（滑线右侧）。比例必须与原始图像完全一致",
                }),
                "预览高度": ("INT", {
                    "default": 400, "min": 120, "max": 2000, "step": 10,
                    "tooltip": "对比区的最大高度（像素）。宽度随节点宽度自适应，按原图比例缩放",
                }),
                "分割线位置": ("FLOAT", {
                    "default": 0.5, "min": 0.0, "max": 1.0, "step": 0.01,
                    "tooltip": "滑线初始位置：0 = 全看最终图，1 = 全看原图。节点上拖动滑线会同步回这个值并存进工作流",
                }),
                "比例不符处理": (
                    ["报错并停止", "等比缩放自动对齐"],
                    {
                        "default": "报错并停止",
                        "tooltip": "报错并停止：比例不一致就中断执行并说明原因；"
                                   "等比缩放自动对齐：预览时把最终图居中裁剪缩放成原图比例（不改动输出图像）",
                    },
                ),
                "显示标签": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "在对比图左上、右上显示两张图的名称标签",
                }),
                "原始标签": ("STRING", {
                    "default": "原始图像", "multiline": False,
                    "tooltip": "左上角标签文字，例如「原图」「修图前」",
                }),
                "最终标签": ("STRING", {
                    "default": "最终图像", "multiline": False,
                    "tooltip": "右上角标签文字，例如「成品」「修图后」",
                }),
                "对比帧序号": ("INT", {
                    "default": 1, "min": 1, "max": 9999, "step": 1,
                    "tooltip": "两张图都是批次时，对比第几帧（超出会自动取最后一帧）。"
                               "节点上改这个值可直接切帧，不用重跑",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("最终图像",)
    FUNCTION = "对比"
    CATEGORY = CATEGORY
    # 输出端没接东西时普通节点会被跳过，那样节点上就不会出图；设成输出节点保证一定执行
    OUTPUT_NODE = True
    DESCRIPTION = (
        "把原始图像与最终图像叠在一起，拖一条竖线左右擦看修图前后；"
        "严格校验两张图比例必须一致，比例不符直接报错提示"
    )

    def 对比(self, 原始图像, 最终图像, 预览高度, 分割线位置, 比例不符处理,
             显示标签, 原始标签, 最终标签, 对比帧序号):
        原始帧 = _取帧列表(原始图像, "原始图像")
        最终帧 = _取帧列表(最终图像, "最终图像")

        对数 = min(len(原始帧), len(最终帧))
        if 对数 <= 0:
            raise ValueError("「南光AIGC-图像对比预览」两张图都没有可对比的帧。")

        序号 = max(1, min(int(对比帧序号), 对数))

        # ── 严格比例校验：逐对比较，第一对不一致就按策略处理 ──
        自动对齐 = 比例不符处理 == "等比缩放自动对齐"
        for i in range(对数):
            w1, h1 = _宽高(原始帧[i])
            w2, h2 = _宽高(最终帧[i])
            偏差 = _比例偏差(w1, h1, w2, h2)
            if 偏差 > _比例容差 * 100.0:
                if not 自动对齐:
                    raise ValueError(_比例报错(i + 1, w1, h1, w2, h2, 偏差))
                最终帧[i] = _等比对齐(最终帧[i], w1, h1)

        # 只存会被对比的那几对，批次再大也不会写一堆用不上的临时文件
        原始帧 = 原始帧[:对数]
        最终帧 = 最终帧[:对数]

        原始项 = _保存序列(原始帧, _前缀_原始)
        最终项 = _保存序列(最终帧, _前缀_最终)

        选中原始 = 原始项[序号 - 1]
        选中最终 = 最终项[序号 - 1]
        w1, h1 = _宽高(原始帧[序号 - 1])
        w2, h2 = _宽高(最终帧[序号 - 1])

        state = {
            "before": 选中原始,
            "after": 选中最终,
            "before_frames": 原始项,
            "after_frames": 最终项,
            "count": 对数,
            "index": 序号,
            "before_width": w1,
            "before_height": h1,
            "after_width": w2,
            "after_height": h2,
            "ratio": _比例文本(w1, h1),
            "height": int(预览高度),
            "split": max(0.0, min(1.0, float(分割线位置))),
            "show_labels": bool(显示标签),
            "before_label": str(原始标签 or ""),
            "after_label": str(最终标签 or ""),
            "mode": 比例不符处理,
            "time": int(time.time() * 1000),
        }

        print(
            f"[南光AIGC-图像对比预览] {w1}×{h1} → {w2}×{h2} | "
            f"比例 {state['ratio']} | 对比第 {序号}/{对数} 帧 | "
            f"{'已自动对齐' if 自动对齐 else '比例校验通过'}"
        )

        # 新版 ComfyUI 会把 ui 里的 dict 压成键名列表，所以状态必须用
        # 「列表 + JSON 字符串」传；同时不返回 ui.images，免得前端再叠一个原生预览框
        return {
            "ui": {"nk_state": [json.dumps(state, ensure_ascii=False)]},
            "result": (最终图像,),
        }


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ImageCompare": NK_AIGC_ImageCompare,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ImageCompare": "南光AIGC-图像对比预览",
}
