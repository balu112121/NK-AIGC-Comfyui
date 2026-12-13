"""南光AIGC-多模态图像工作台 节点

只管：提示词、分辨率、把参考图原样递给 南光AIGC-文本编码。不做任何图像处理，也不做任何文本编码。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from ..image_workbench.core import DEFAULT_CANVAS_MULTIPLE, MAX_RESOLUTION, round_to_multiple

NODE_CATEGORY = "南光AIGC/工作台"
NK_IMAGES = "NK_IMAGES"
WORKBENCH_TYPE = "NK_WORKBENCH"

# 分辨率：比例 / 百万像素（按总像素算）/ 倍数取整
ASPECT_ADAPTIVE = "自适应"
ASPECTS = [ASPECT_ADAPTIVE, "1:1", "4:3", "3:4", "3:2", "2:3", "16:9", "9:16", "21:9"]
DEFAULT_MEGAPIXELS = 2.0


def calculate_canvas(aspect_ratio, megapixels, multiple, source_width=None, source_height=None):
    """由 比例 + 总像素 算出画布宽高，并按「倍数取整」对齐。"""
    if aspect_ratio == ASPECT_ADAPTIVE:
        if source_width and source_height and source_width > 0 and source_height > 0:
            ratio = source_width / source_height
        else:
            ratio = 1.0
    else:
        try:
            a, b = str(aspect_ratio).split(":")
            ratio = float(a) / float(b)
        except (ValueError, ZeroDivisionError):
            ratio = 1.0

    multiple = max(1, int(multiple or DEFAULT_CANVAS_MULTIPLE))
    total_pixels = max(0.01, float(megapixels or DEFAULT_MEGAPIXELS)) * 1024 * 1024
    width = round_to_multiple(math.sqrt(total_pixels * ratio), multiple)
    height = round_to_multiple(math.sqrt(total_pixels / ratio), multiple)
    return min(width, MAX_RESOLUTION), min(height, MAX_RESOLUTION)


# ---- 分镜出图 ----
_IMAGE_TAG = re.compile(
    r"<\s*(?:image|picture|图片|图像|图)\s*#?\s*([1-9])\s*>|"
    r"(?<![\w<])(?:image|picture)\s*#?\s*([1-9])(?!\d)(?!\s*>)|"
    r"(?:图片|图像|图)\s*#?\s*([1-9])(?!\d)",
    re.IGNORECASE,
)


def normalize_image_tags(prompt):
    return _IMAGE_TAG.sub(lambda m: f"<image{m.group(1) or m.group(2) or m.group(3)}>", prompt or "")


_SHOT_MARK = re.compile(r"【\s*\d+\s*】")


def split_shots(text):
    text = str(text or "")
    marks = list(_SHOT_MARK.finditer(text))
    if not marks:
        return text.strip(), []
    prefix = text[:marks[0].start()].strip()
    shots = []
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        shots.append(text[mark.end():end].strip())
    return prefix, shots


def pick_shot(text, shot_index):
    try:
        index = int(shot_index or 0)
    except (TypeError, ValueError):
        index = 0
    if index <= 0:
        return text
    prefix, shots = split_shots(text)
    shots = [shot for shot in shots if shot]
    if not shots:
        return text
    shot = shots[min(index, len(shots)) - 1]
    return f"{prefix}\n{shot}" if prefix else shot


def _parse_state(state_json):
    try:
        state = json.loads(state_json or "{}")
    except (TypeError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


FIXED_PROMPT_ROOT = Path(__file__).resolve().parents[1] / "prompt" / "fixed_prompt"


def read_fixed_prompt(name):
    value = str(name or "").strip()
    if value.lower().endswith(".md"):
        value = value[:-3].strip()
    if not value or value.startswith(".") or "/" in value or "\\" in value:
        return ""
    try:
        return (FIXED_PROMPT_ROOT / f"{value}.md").read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def _extract_shot_index(state):
    try:
        return int(state.get("shot_index", 0))
    except (TypeError, ValueError):
        return 0


class NK_ImageWorkbench:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "aspect_ratio": (ASPECTS, {"default": ASPECT_ADAPTIVE}),
                "megapixels": ("FLOAT", {"default": DEFAULT_MEGAPIXELS, "min": 0.1, "max": 16.0, "step": 0.1}),
                "multiple": ("INT", {"default": DEFAULT_CANVAS_MULTIPLE, "min": 8, "max": 256, "step": 8}),
                "prompt": ("STRING", {"default": "", "multiline": True, "hidden": True}),
                "trigger_words": ("STRING", {"default": "", "multiline": True, "hidden": True}),
                "guide_words": ("STRING", {"default": "", "multiline": True, "hidden": True}),
                "state_json": ("STRING", {"default": "", "hidden": True}),
            },
            "optional": {
                "images": ("NK_IMAGES",),
            },
        }

    RETURN_TYPES = ("NK_WORKBENCH",)
    RETURN_NAMES = ("工作台",)
    FUNCTION = "execute"
    CATEGORY = NODE_CATEGORY

    def execute(self, aspect_ratio, megapixels, multiple, prompt, trigger_words="", guide_words="", state_json="", images=None):
        state = _parse_state(state_json)

        fixed_text = read_fixed_prompt(state.get("fixed_preset"))
        if fixed_text.strip():
            prompt = fixed_text
        else:
            if isinstance(state.get("prompt"), str):
                prompt = state["prompt"]
            prompt = pick_shot(prompt, _extract_shot_index(state))
            prompt = normalize_image_tags(prompt)

        # 触发词 / 引导词：优先读 state（前端编辑器实时写回），否则退回独立控件值。
        # 这里只透传原始字段进数据包，不在此拼接；由文本编码节点从 workbench 包里
        # 取出后按「触发词 + 引导词 + 主提示词」顺序统一拼接。
        trigger = state.get("trigger_words")
        if not isinstance(trigger, str):
            trigger = trigger_words or ""
        guide = state.get("guide_words")
        if not isinstance(guide, str):
            guide = guide_words or ""

        source_w = source_h = None
        if isinstance(images, dict):
            refs = list(images.get("images") or [])
            if refs:
                first = refs[0]
                source_w, source_h = int(first.shape[2]), int(first.shape[1])

        width, height = calculate_canvas(aspect_ratio, megapixels, multiple, source_w, source_h)

        return ({"prompt": prompt, "trigger_words": trigger, "guide_words": guide,
                 "width": width, "height": height, "load": images},)


NODE_CLASS_MAPPINGS = {"NK_ImageWorkbench": NK_ImageWorkbench}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_ImageWorkbench": "南光AIGC-多模态图像工作台"}
