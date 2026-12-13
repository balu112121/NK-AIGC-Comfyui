"""南光AIGC-文本编码 节点

把官方文本编码器吞进节点内部：工作台数据包里的 9 张参考图直接打包成官方 `images` 字典，
不再对外暴露 9 个 IMAGE 口。家族由前端读 CLIPLoader 的 `type` 自动识别，内部自动切换。

连线输入：工作台 / CLIP / VAE / 触发词
输出：正向条件 / 负向条件 / Latent
"""
from __future__ import annotations

import logging
import math

from ..image_workbench import encoders

NODE_CATEGORY = "南光AIGC/工作台"
WORKBENCH_TYPE = "NK_WORKBENCH"

REF_AREA_TWO_IMAGES = 2048 * 2048
REF_AREA_FOUR_IMAGES = 1024 * 1024
REF_AREA_MANY_IMAGES = 768 * 768


def _ref_resolution(width: int, height: int, count: int) -> int:
    count = max(0, int(count))
    if count <= 0:
        return 1024
    if count <= 2:
        area = min(max(1, int(width) * int(height)), REF_AREA_TWO_IMAGES)
    elif count <= 4:
        area = REF_AREA_FOUR_IMAGES
    else:
        area = REF_AREA_MANY_IMAGES
    side = round(math.sqrt(area) / 32) * 32
    return max(256, min(2048, int(side)))


def _override_resolution(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ("自动", "auto", "0"):
        return None
    try:
        side = int(round(float(text)))
    except (TypeError, ValueError):
        return None
    if side <= 0:
        return None
    return max(256, min(2048, round(side / 32) * 32))


class NK_TextEncode:
    @staticmethod
    def _latest_sample():
        """取模型管理器里最新保存的样本（按 created 倒序第一个）。

        样本数据由 server.py 的 load_samples() 提供，样本结构：
        { name, state, gen: { prompt, negative, size: [w,h], params }, ... }。
        样本可能不存在、server 模块未加载、或数据缺失，均返回 None。
        """
        import sys as _sys
        server = _sys.modules.get("nk_aigc.server")
        loader = getattr(server, "load_samples", None) if server is not None else None
        if not callable(loader):
            return None
        try:
            samples = loader()
        except Exception:
            return None
        if not isinstance(samples, list) or not samples:
            return None
        return samples[0]

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "clip": ("CLIP",),
                "model_family": ("STRING", {"default": "", "hidden": True}),
                "cfg": ("FLOAT", {"default": 1.0, "hidden": True}),
            },
            "optional": {
                "workbench": ("NK_WORKBENCH",),
                "vae": ("VAE",),
                "trigger": ("STRING", {"default": "", "forceInput": True}),
                "negative_prompt": ("STRING", {"default": "", "multiline": True}),
            },
        }

    RETURN_TYPES = ("CONDITIONING", "CONDITIONING", "LATENT")
    RETURN_NAMES = ("正向条件", "负向条件", "Latent")
    FUNCTION = "execute"
    CATEGORY = NODE_CATEGORY

    def execute(self, workbench=None, clip=None, model_family="", cfg=1.0, vae=None,
                trigger=None, negative_prompt=""):
        data = workbench if isinstance(workbench, dict) else {}

        # —— workbench 未连接（或为空）：改用模型管理器里最新保存的样本做纯文生图 ——
        sample_prompt = ""
        sample_negative = ""
        sample_size = None
        if not data.get("prompt"):
            latest = self._latest_sample()
            if latest:
                gen = latest.get("gen") or {}
                sample_prompt = str(gen.get("prompt") or "")
                sample_negative = str(gen.get("negative") or "")
                size = gen.get("size")
                if isinstance(size, (list, tuple)) and len(size) >= 2:
                    try:
                        sample_size = (int(size[0]), int(size[1]))
                    except (TypeError, ValueError):
                        sample_size = None
                if sample_prompt:
                    data = dict(data)
                    data["prompt"] = sample_prompt

        prompt = str(data.get("prompt") or "")

        # 触发词 / 引导词：从 workbench 包里取出（工作台节点把这两个字段打进数据包），
        # 按「触发词 + 引导词 + 主提示词」顺序拼到 prompt 前面。
        trigger_words = str(data.get("trigger_words") or "").strip()
        guide_words = str(data.get("guide_words") or "").strip()
        lead = "\n".join(p for p in (trigger_words, guide_words) if p)
        if lead:
            prompt = f"{lead}\n{prompt}" if prompt else lead

        if trigger is not None and str(trigger).strip():
            head = str(trigger).strip().rstrip(",，、 ")
            prompt = f"{head}, {prompt}" if prompt else head

        # 画布尺寸：优先取 workbench 里的有效宽高；缺失/无效时回退到样本尺寸，再回退 1024。
        # 「文生图」开关关掉时，切换节点会输出不含 width/height 的空包，此时应落到样本尺寸。
        def _pick_dim(value, sample):
            if value is None:
                return sample if sample else 1024
            try:
                n = int(value)
            except (TypeError, ValueError):
                return sample if sample else 1024
            return n if n > 0 else (sample if sample else 1024)

        width = _pick_dim(data.get("width"), sample_size[0] if sample_size else None)
        height = _pick_dim(data.get("height"), sample_size[1] if sample_size else None)

        # 样本的负向提示词优先于节点上的 negative_prompt（workbench 未连时）
        if sample_negative and not str(negative_prompt or "").strip():
            negative_prompt = sample_negative

        load = data.get("load")
        refs = []
        if isinstance(load, dict):
            refs = list(load.get("images") or [])[:9]

        ref_res = _override_resolution(data.get("ref_res"))
        source = "工作台设定"
        if not ref_res:
            ref_res = _ref_resolution(width, height, len(refs))
            source = "按张数自动"
        qwen_resolution = ref_res
        if refs:
            tokens = (width // 16) * (height // 16) + len(refs) * (qwen_resolution // 16) ** 2
            logging.info(
                "南光AIGC 文本编码：参考图 %d 张 → 每张 %dpx（面积 %.2fMP，来源：%s），画布 %dx%d，总 token≈%d",
                len(refs), qwen_resolution, qwen_resolution ** 2 / 1048576, source, width, height, tokens,
            )

        positive, negative, latent = encoders.encode(
            family=model_family,
            clip=clip,
            vae=vae,
            prompt=prompt,
            negative_prompt=str(negative_prompt or ""),
            refs=refs,
            width=width,
            height=height,
            cfg=cfg,
            resolution=qwen_resolution,
        )
        return (positive, negative, latent)


NODE_CLASS_MAPPINGS = {"NK_TextEncode": NK_TextEncode}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_TextEncode": "南光AIGC-文本编码"}
