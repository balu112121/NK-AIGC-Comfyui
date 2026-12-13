"""南光AIGC 文本编码 · 官方编码器适配层（一个文件，四个分区）

设计原则：**不复制任何官方算法代码**。只 import ComfyUI 内核里的节点类，直接调用它们的
`execute()` / `generate()` / `zero_out()`。官方升级自动跟随。

分区：
  [1] 普通 CLIP          —— 没有参考图 / 家族未识别时的默认分支
  [2] Qwen Image 2.1     —— comfy_extras.nodes_qwen.TextEncodeQwenImage21
  [3] MOSS-Image Edit    —— comfy_extras.nodes_moss_image.TextEncodeMOSSImageEdit
  [4] MiniMax-H3-Image   —— comfy_extras.nodes_minimax_h3.MiniMaxH3ImageConditioning
  [LT] 空 latent         —— 通用 EmptyLatentImage / Flux2 EmptyFlux2LatentImage

家族由前端读 CLIPLoader 的 `type` widget 得到，经隐藏 widget `model_family` 传到这里。
"""
from __future__ import annotations

from nodes import ConditioningZeroOut, EmptyLatentImage

from .core import round_to_multiple

# CLIPLoader 的 type → 内部分区键
FAMILY_ALIASES = {
    "qwen_image": "qwen21",
    "qwen21": "qwen21",
    "moss_image": "moss",
    "moss": "moss",
    "minimax": "h3image",
    "h3image": "h3image",
    "flux2": "flux2",
    "klein": "flux2",
}

MAX_IMAGES = 9
EDIT_FORMAT = "Moss-Image-Edit"
QWEN_RESOLUTION = 1024
QWEN_LATENT_CHANNELS = 64
QWEN_LATENT_STRIDE = 16


def normalize_family(value) -> str:
    return FAMILY_ALIASES.get(str(value or "").strip().lower(), "plain")


# ==============================================================================
# [LT] 空 latent
# ==============================================================================

def _generic_latent(width: int, height: int) -> dict:
    return EmptyLatentImage().generate(int(width), int(height), 1)[0]


def _flux2_latent(width: int, height: int) -> dict:
    from comfy_extras.nodes_flux import EmptyFlux2LatentImage
    return EmptyFlux2LatentImage.execute(int(width), int(height), 1)[0]


def _zero_negative(conditioning):
    return ConditioningZeroOut().zero_out(conditioning)[0]


def _image_slots(refs, start: int) -> dict:
    return {f"image_{i + start}": image for i, image in enumerate(refs[:MAX_IMAGES])}


# ==============================================================================
# [1] 普通 CLIP
# ==============================================================================

def _plain(clip, prompt, negative_prompt, width, height, cfg, flux2_latent=False):
    positive = clip.encode_from_tokens_scheduled(clip.tokenize(prompt))
    if cfg > 1.0:
        negative = clip.encode_from_tokens_scheduled(clip.tokenize(negative_prompt or ""))
    else:
        negative = _zero_negative(positive)
    latent = _flux2_latent(width, height) if flux2_latent else _generic_latent(width, height)
    return positive, negative, latent


# ==============================================================================
# [2] Qwen Image 2.1
# ==============================================================================

def _qwen21_latent(width: int, height: int) -> dict:
    import torch
    import comfy.model_management

    w = max(32, round_to_multiple(width, 32))
    h = max(32, round_to_multiple(height, 32))
    samples = torch.zeros(
        [1, QWEN_LATENT_CHANNELS, h // QWEN_LATENT_STRIDE, w // QWEN_LATENT_STRIDE],
        device=comfy.model_management.intermediate_device(),
    )
    return {"samples": samples}


def _qwen21(clip, vae, prompt, negative_prompt, refs, resolution, width, height):
    from comfy_extras.nodes_qwen import TextEncodeQwenImage21
    out = TextEncodeQwenImage21.execute(
        clip, prompt, negative_prompt or "",
        vae=vae, resolution=resolution, images=_image_slots(refs, 1),
    )
    import logging as _logging
    _logging.info(
        "[南光AIGC·诊断] _qwen21 官方编码完成：正向条件带 reference_latents=%s，resolution=%d",
        _cond_has_ref(out[0]), resolution,
    )
    return out[0], out[1], _qwen21_latent(width, height)


def _cond_has_ref(cond):
    """判断 conditioning 里是否真的写入了 reference_latents（姿势迁移的最终证据）。

    conditioning 结构：[[tensor, {dict}], ...]，即 cond[0] 是第一个条目，
    条目[0]=tensor、条目[1]=dict（含 reference_latents / pooled_output 等）。
    """
    try:
        if not isinstance(cond, (list, tuple)) or not cond:
            return "空conditioning"
        entry = cond[0]
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            return "条目结构异常"
        d = entry[1]
        if not isinstance(d, dict):
            return "dict异常"
        has = "reference_latents" in d
        n = len(d.get("reference_latents") or []) if has else 0
        return f"True(张数={n})" if has else "False(无reference_latents键)"
    except Exception as e:
        return f"未知({e!r})"


# ==============================================================================
# [3] MOSS-Image Edit
# ==============================================================================

def _moss(clip, vae, prompt, negative_prompt, refs, width, height, cfg):
    from comfy_extras.nodes_moss_image import TextEncodeMOSSImageEdit
    images = _image_slots(refs, 0)
    positive = TextEncodeMOSSImageEdit.execute(
        clip, prompt, EDIT_FORMAT, images, vae=vae, image_strength=1.0,
    )[0]
    if cfg > 1.0:
        negative = TextEncodeMOSSImageEdit.execute(
            clip, negative_prompt or "", EDIT_FORMAT, images, vae=vae, image_strength=1.0,
        )[0]
    else:
        negative = _zero_negative(positive)
    return positive, negative, _flux2_latent(width, height)


# ==============================================================================
# [4] MiniMax-H3-Image
# ==============================================================================

def _h3image(clip, vae, prompt, negative_prompt, refs, width, height, cfg):
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3ImageConditioning
    out = MiniMaxH3ImageConditioning.execute(
        clip, prompt, int(width), int(height), vae=vae, images=_image_slots(refs, 0),
    )
    positive, latent = out[0], out[1]
    if cfg > 1.0:
        negative = MiniMaxH3ImageConditioning.execute(
            clip, negative_prompt or "", int(width), int(height), vae=None, images={},
        )[0]
    else:
        negative = _zero_negative(positive)
    return positive, negative, latent


# ==============================================================================
# 统一入口
# ==============================================================================

def encode(*, family, clip, vae, prompt, negative_prompt, refs, width, height,
           cfg=1.0, resolution=QWEN_RESOLUTION):
    """返回 (positive, negative, latent)。CFG <= 1 时负向条件一律零化。"""
    refs = list(refs or [])[:MAX_IMAGES]
    key = normalize_family(family)
    cfg = float(cfg if cfg is not None else 1.0)
    width, height = int(width), int(height)

    import logging as _logging
    _logging.info(
        "[南光AIGC·诊断] family=%r -> key=%r | refs=%d | vae=%s | width=%d height=%d | cfg=%s | 分支=%s",
        family, key, len(refs), "有" if vae is not None else "空(None)",
        width, height, cfg,
        ("图生图-编辑" if (refs and key == "qwen21" and vae is not None) else
         ("文生图/纯文本(无参考图或vae缺失)" if not refs or vae is None else "其他家族")),
    )

    if not refs:
        return _plain(clip, prompt, negative_prompt, width, height, cfg,
                      flux2_latent=(key == "flux2"))

    if key == "qwen21":
        positive, negative, latent = _qwen21(
            clip, vae, prompt, negative_prompt, refs, resolution, width, height
        )
        if cfg <= 1.0:
            negative = _zero_negative(negative)
    elif key == "moss":
        positive, negative, latent = _moss(clip, vae, prompt, negative_prompt, refs, width, height, cfg)
    elif key == "h3image":
        positive, negative, latent = _h3image(clip, vae, prompt, negative_prompt, refs, width, height, cfg)
    else:
        return _plain(clip, prompt, negative_prompt, width, height, cfg,
                      flux2_latent=(key == "flux2"))

    return positive, negative, latent
