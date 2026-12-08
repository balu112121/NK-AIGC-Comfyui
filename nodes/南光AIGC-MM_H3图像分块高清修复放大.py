# -*- coding: utf-8 -*-
"""
NK-AIGC / 子节点：南光AIGC-MM_H3图像分块高清修复放大

节点键名 : NanguangAIGCMMH3TileFixUpscale
分类     : 南光AIGC/放大

默认加载（可在节点上直接改）：
  模型 : minimax_h3_image_pruned_int8_convrot.safetensors
  CLIP : qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors
  VAE  : minimaxh3_image_vae_fp16.safetensors
  LoRA : Minimax-H3-Image-分块高清放大_NK.safetensors

流程：
  1. 载入模型 / CLIP / VAE（优先用连线上游的，未连线则用节点内下拉框里的文件）
  2. 依次叠加 LoRA 到 MODEL / CLIP
  3. 【高清修复】原分辨率分块 img2img，清噪点与压缩痕迹
  4. 【分块放大】Lanczos 等算法放大，再分块 img2img 精修补纹理
  5. 余弦羽化权重融合，消除接缝
"""

import gc
import math
import os

import numpy as np
import torch

import folder_paths
import comfy.utils
import comfy.sd
import comfy.samplers
import comfy.sample
import comfy.model_management as mm

try:  # ComfyUI 内置采样封装，兼容性最好
    from nodes import common_ksampler
except Exception:  # pragma: no cover
    common_ksampler = None


MAX_LORAS = 6
NODE_CLASS_NAME = "NanguangAIGCMMH3TileFixUpscale"
NODE_DISPLAY_NAME = "南光AIGC-MM_H3图像分块高清修复放大"
CATEGORY = "南光AIGC/放大"

# ------------------------------ 默认加载文件 ------------------------------ #
DEFAULT_MODEL = "minimax_h3_image_pruned_int8_convrot.safetensors"
DEFAULT_CLIP = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
DEFAULT_VAE = "minimaxh3_image_vae_fp16.safetensors"
DEFAULT_LORA = "Minimax-H3-Image-分块高清放大_NK.safetensors"

# 模型对象缓存：避免每次执行都从磁盘重读
_LOADER_CACHE = {}
_CACHE_LIMIT = 8


def _cache_put(key, value):
    if len(_LOADER_CACHE) >= _CACHE_LIMIT and key not in _LOADER_CACHE:
        _LOADER_CACHE.pop(next(iter(_LOADER_CACHE)), None)
    _LOADER_CACHE[key] = value
    return value


# --------------------------------------------------------------------------- #
# 文件列表 / 加载
# --------------------------------------------------------------------------- #
def _resolve_name(folder_keys, name):
    """把文件名字符串解析成 ComfyUI 真正认得的相对路径。

    兼容三种写法：
      1. 带子目录的相对路径（models 下分类存放时的标准写法）
      2. 只写文件名（自动在所有子目录里按文件名查找）
      3. Windows 反斜杠路径
    返回 (相对路径, 绝对路径)；找不到返回 (None, None)。
    """
    if not name or name == "None":
        return None, None

    norm = str(name).replace("\\", "/")

    # 1) 与目录列表项精确匹配（返回原样的列表项，避免出现重复项）
    for k in folder_keys:
        try:
            files = folder_paths.get_filename_list(k)
        except Exception:
            continue
        for f in files:
            if str(f).replace("\\", "/") == norm:
                try:
                    p = folder_paths.get_full_path(k, f)
                except Exception:
                    p = None
                if p:
                    return f, p

    # 2) 直接按路径查（用户手写相对路径 / 旧列表缓存）
    for k in folder_keys:
        try:
            p = folder_paths.get_full_path(k, norm)
        except Exception:
            p = None
        if p:
            return norm, p

    # 3) 仅写文件名：在各目录（含子目录）里按 basename 匹配
    base = os.path.basename(norm)
    for k in folder_keys:
        try:
            files = folder_paths.get_filename_list(k)
        except Exception:
            continue
        for f in files:
            if os.path.basename(str(f).replace("\\", "/")) == base:
                try:
                    p = folder_paths.get_full_path(k, f)
                except Exception:
                    p = None
                if p:
                    return f, p

    # 4) 宽松匹配：忽略下划线/连字符/空格与大小写（默认文件名与磁盘命名略有出入时兜底）
    def _loose(s):
        return "".join(ch for ch in str(s).lower() if ch not in "_- .")

    want = _loose(base)
    candidates = []
    for k in folder_keys:
        try:
            files = folder_paths.get_filename_list(k)
        except Exception:
            continue
        for f in files:
            if _loose(os.path.basename(str(f).replace("\\", "/"))) == want:
                candidates.append((k, f))

    if candidates:
        candidates.sort(key=lambda kf: len(str(kf[1])))
        k, f = candidates[0]
        try:
            p = folder_paths.get_full_path(k, f)
        except Exception:
            p = None
        if p:
            print(f"[NK-AIGC MM_H3] 文件名宽松匹配：{name} -> {f}")
            return f, p

    return None, None


def _is_oom(exc):
    """判断异常是否为显存不足。"""
    if isinstance(exc, getattr(torch.cuda, "OutOfMemoryError", ())):
        return True
    text = str(exc).lower()
    return ("out of memory" in text) or ("allocation on device" in text)


def _safe_tile_size(requested):
    """按显卡显存给分块尺寸设一个安全上限，避免一上来就爆显存。"""
    try:
        total_gb = mm.get_total_memory(mm.get_torch_device()) / (1024 ** 3)
    except Exception:
        return requested

    if total_gb <= 0:
        return requested

    if total_gb < 13.5:
        limit = 1024
    elif total_gb < 20:
        limit = 1536
    elif total_gb < 40:
        limit = 2048
    else:
        return requested

    if requested > limit:
        print(f"[NK-AIGC MM_H3] 显存约 {total_gb:.1f}GB，分块尺寸 {requested} 偏大，"
              f"自动下调为 {limit}（如需更大请换大显存卡）")
        return limit
    return requested


def _hint_names(folder_key, keyword):
    """报错时列出相近的可用文件，方便直接照着改。"""
    try:
        files = [f for f in folder_paths.get_filename_list(folder_key)
                 if keyword in str(f).lower()]
    except Exception:
        return ""
    if not files:
        return ""
    files = files[:8]
    return "\n当前可用的相近文件：\n  " + "\n  ".join(files)


def _file_list(folder_keys, default=None, put_first=True, extra=None):
    """合并多个模型目录的文件名，去重保序；默认项解析成真实相对路径后置顶。

    extra 用于兼容旧工作流里保存的旧写法（如不带子目录的纯文件名），
    这样重新打开老工作流不会报「值不在列表中」。
    """
    names = []
    for k in folder_keys:
        try:
            names.extend(folder_paths.get_filename_list(k))
        except Exception:
            pass

    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)

    if default:
        picked, _ = _resolve_name(folder_keys, default)
        picked = picked or default
        if picked in out:
            out.remove(picked)
        out.insert(0, picked)   # 默认项放首位，任何前端版本都会默认选中

    for alias in (extra or []):
        if alias and alias not in out:
            out.append(alias)
    return out


def _lora_list(default=None, extra=None):
    files = _file_list(["loras"])
    if not default:
        return ["None"] + files
    picked, _ = _resolve_name(["loras"], default)
    picked = picked or default
    files = [f for f in files if f != picked]
    out = [picked, "None"] + files
    for alias in (extra or []):
        if alias and alias not in out:
            out.append(alias)
    return out


def _unet_dtype_options():
    try:
        from nodes import UNETLoader

        opts = UNETLoader.INPUT_TYPES()["required"]["weight_dtype"][0]
        return list(opts) if opts else ["default"]
    except Exception:
        return ["default"]


def _clip_type_options():
    try:
        from nodes import CLIPLoader

        req = CLIPLoader.INPUT_TYPES()["required"]
        for key in ("type", "clip_type"):
            if key in req:
                return list(req[key][0])
    except Exception:
        pass
    return ["stable_diffusion"]


def _default_clip_type():
    options = _clip_type_options()
    lowered = [(o, str(o).lower()) for o in options]
    for kw in ("minimax", "qwen3", "qwen"):
        for raw, low in lowered:
            if kw in low:
                return raw
    for raw, low in lowered:
        if low == "stable_diffusion":
            return raw
    return options[0]


def _default_dtype():
    options = _unet_dtype_options()
    for o in options:
        if str(o).lower() == "default":
            return o
    return options[0]


def _load_model_file(name, weight_dtype):
    from nodes import UNETLoader

    real_name, path = _resolve_name(("diffusion_models", "unet"), name)
    real_name = real_name or name

    key = ("model", real_name, str(weight_dtype))
    if key in _LOADER_CACHE:
        return _LOADER_CACHE[key]

    if not path:
        raise FileNotFoundError(
            f"[NK-AIGC MM_H3] 未找到模型文件「{name}」。\n"
            f"请确认它放在 ComfyUI/models/diffusion_models/（或 models/unet/）下，"
            f"或在节点「模型文件」里重新选择一个。"
            + _hint_names("diffusion_models", "minimax")
        )

    loader = UNETLoader()
    try:
        model = loader.load_unet(real_name, weight_dtype)[0]
    except TypeError:
        model = loader.load_unet(real_name)[0]

    print(f"[NK-AIGC MM_H3] 已加载模型: {real_name} ({weight_dtype})")
    return _cache_put(key, model)


def _load_clip_file(name, clip_type):
    from nodes import CLIPLoader

    real_name, path = _resolve_name(("text_encoders", "clip"), name)
    real_name = real_name or name

    key = ("clip", real_name, str(clip_type))
    if key in _LOADER_CACHE:
        return _LOADER_CACHE[key]

    if not path:
        raise FileNotFoundError(
            f"[NK-AIGC MM_H3] 未找到文本编码器「{name}」。\n"
            f"请放到 ComfyUI/models/text_encoders/（或 models/clip/）下。"
            + _hint_names("text_encoders", "qwen")
        )

    loader = CLIPLoader()
    clip = None
    for args in ((real_name, clip_type), (real_name, clip_type, "default"), (real_name,)):
        try:
            clip = loader.load_clip(*args)[0]
            break
        except TypeError:
            continue
    if clip is None:
        raise RuntimeError(f"[NK-AIGC MM_H3] 文本编码器加载失败: {real_name} / 类型 {clip_type}")

    print(f"[NK-AIGC MM_H3] 已加载 CLIP: {real_name} ({clip_type})")
    return _cache_put(key, clip)


def _load_vae_file(name):
    from nodes import VAELoader

    real_name, path = _resolve_name(("vae",), name)
    real_name = real_name or name

    key = ("vae", real_name)
    if key in _LOADER_CACHE:
        return _LOADER_CACHE[key]

    if not path:
        raise FileNotFoundError(
            f"[NK-AIGC MM_H3] 未找到 VAE「{name}」。\n"
            f"请放到 ComfyUI/models/vae/ 下。"
            + _hint_names("vae", "minimax")
        )

    vae = VAELoader().load_vae(real_name)[0]
    print(f"[NK-AIGC MM_H3] 已加载 VAE: {real_name}")
    return _cache_put(key, vae)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _encode(clip, text):
    """兼容新旧 ComfyUI 的 CLIP 编码。"""
    tokens = clip.tokenize(text or "")
    try:
        return clip.encode_from_tokens_scheduled(tokens)
    except AttributeError:
        cond, pooled = clip.encode_from_tokens(tokens, return_pooled=True)
        return [[cond, {"pooled_output": pooled}]]


def _resize(img_hwc, w, h, method):
    """HWC float32 -> HWC float32；lanczos 走 PIL，其余走 torch。"""
    x = img_hwc.permute(2, 0, 1).unsqueeze(0)
    if method == "lanczos":
        from PIL import Image

        arr = (x.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0).round()
        im = Image.fromarray(arr.astype(np.uint8), mode="RGB")
        im = im.resize((int(w), int(h)), Image.LANCZOS)
        return torch.from_numpy(np.asarray(im).astype(np.float32) / 255.0)

    out = comfy.utils.common_upscale(x, int(w), int(h), method, "disabled")
    return out.squeeze(0).permute(1, 2, 0).clamp(0, 1)


def _axis_positions(length, tile, stride):
    """一维分块起始坐标，最后一格贴边。"""
    if length <= tile:
        return [0]
    pos = list(range(0, length - tile, stride))
    if not pos or pos[-1] + tile < length:
        pos.append(length - tile)
    return pos


def _blend_mask(th, tw, top, bottom, left, right, feather):
    """余弦羽化遮罩：只在存在相邻块的边上淡出，重叠区权重和被归一化后无接缝。"""
    fy = min(feather, max(1, th // 2))
    fx = min(feather, max(1, tw // 2))

    mh = torch.ones(th, dtype=torch.float32)
    if fy > 1:
        ramp = 0.5 - 0.5 * torch.cos(torch.linspace(0.0, math.pi, fy + 2)[1:-1])
        if top:
            mh[:fy] = ramp
        if bottom:
            mh[th - fy:] = torch.flip(ramp, [0])

    mw = torch.ones(tw, dtype=torch.float32)
    if fx > 1:
        ramp = 0.5 - 0.5 * torch.cos(torch.linspace(0.0, math.pi, fx + 2)[1:-1])
        if left:
            mw[:fx] = ramp
        if right:
            mw[tw - fx:] = torch.flip(ramp, [0])

    return (mh[:, None] * mw[None, :]).unsqueeze(-1)


def _vae_align(vae):
    """取 VAE 的空间下采样倍率：普通模型 8，MiniMax H3 等新模型 16。"""
    dr = getattr(vae, "downscale_ratio", None)
    if isinstance(dr, (tuple, list)) and dr:
        try:
            return max(8, int(dr[-1]))
        except Exception:
            pass
    if isinstance(dr, int) and dr > 0:
        return max(8, int(dr))
    return 8


def _unwrap(out):
    """兼容两种 VAE API：新版本直接返回张量，老版本返回 {"samples": 张量}。"""
    if isinstance(out, dict):
        return out.get("samples", out)
    return out


def _vae_encode(vae, pixels, use_tiling, tile_px, ratio=8):
    out = None
    if use_tiling and hasattr(vae, "encode_tiled"):
        try:
            out = vae.encode_tiled(
                pixels,
                tile_x=max(32, tile_px // ratio),
                tile_y=max(32, tile_px // ratio),
                overlap=max(4, 128 // ratio),
            )
        except Exception:
            out = None
    if out is None:
        out = vae.encode(pixels)
    # 得到 [B,C,h,w] 或 [B,C,T,h,w]
    return _unwrap(out)


def _vae_decode(vae, samples, use_tiling, tile_px, ratio=8):
    out = None
    if use_tiling and hasattr(vae, "decode_tiled"):
        try:
            out = vae.decode_tiled(
                samples,
                tile_x=max(32, tile_px // ratio),
                tile_y=max(32, tile_px // ratio),
                overlap=max(4, 128 // ratio),
            )
        except Exception:
            out = None
    if out is None:
        out = vae.decode(samples)

    # 统一成 [B,H,W,C]：视频式 VAE 会多一个时间维 [B,T,H,W,C]
    if isinstance(out, dict):
        out = out.get("samples", out)
    if torch.is_tensor(out) and out.dim() == 5:
        if out.shape[-1] in (1, 3, 4):        # [B,T,H,W,C]
            out = out[:, 0]
        else:                                  # [B,C,T,H,W]
            out = out[:, :, 0].permute(0, 2, 3, 1)
    return out


def _sample(model, seed, steps, cfg, sampler_name, scheduler, cond, uncond, latent, denoise):
    if common_ksampler is not None:
        return common_ksampler(
            model, seed, steps, cfg, sampler_name, scheduler,
            cond, uncond, latent, denoise=denoise,
        )[0]

    noise = comfy.sample.prepare_noise(latent["samples"], seed)
    return comfy.sample.sample(
        model, noise, steps, cfg, sampler_name, scheduler,
        cond, uncond, latent, denoise=denoise, disable_pbar=True,
    )


# --------------------------------------------------------------------------- #
# 节点
# --------------------------------------------------------------------------- #
class NanguangMMH3TileFixUpscale:
    @classmethod
    def INPUT_TYPES(cls):
        # 默认文件解析成真实相对路径（模型库常按分类放子目录）
        model_def = _resolve_name(("diffusion_models", "unet"), DEFAULT_MODEL)[0] or DEFAULT_MODEL
        clip_def = _resolve_name(("text_encoders", "clip"), DEFAULT_CLIP)[0] or DEFAULT_CLIP
        vae_def = _resolve_name(("vae",), DEFAULT_VAE)[0] or DEFAULT_VAE
        lora_def = _resolve_name(("loras",), DEFAULT_LORA)[0] or DEFAULT_LORA

        lora_slot1 = _lora_list(lora_def, extra=[DEFAULT_LORA])   # 默认选中指定 LoRA
        lora_rest = ["None"] + [x for x in lora_slot1 if x != "None"]

        # 唯一连线输入只有「图像」，模型/CLIP/VAE/LoRA 全部由节点内下拉框加载
        inputs = {
            "required": {
                "图像": ("IMAGE",),
                "正向提示词": ("STRING", {
                    "multiline": True,
                    "default": "masterpiece, best quality, ultra detailed, sharp focus, fine skin texture, natural lighting, 8k",
                }),
                "负向提示词": ("STRING", {
                    "multiline": True,
                    "default": "blurry, low quality, jpeg artifacts, over-smoothed, plastic skin, watermark, text, extra fingers",
                }),
            },
        }

        req = inputs["required"]
        req.update({
            "模型文件": (_file_list(["diffusion_models", "unet"], model_def, extra=[DEFAULT_MODEL]),
                     {"default": model_def}),
            "模型精度": (_unet_dtype_options(), {"default": _default_dtype()}),
            "CLIP文件": (_file_list(["text_encoders", "clip"], clip_def, extra=[DEFAULT_CLIP]),
                     {"default": clip_def}),
            "文本编码器类型": (_clip_type_options(), {"default": _default_clip_type()}),
            "VAE文件": (_file_list(["vae"], vae_def, extra=[DEFAULT_VAE]), {"default": vae_def}),

            "LoRA数量": ("INT", {"default": 1, "min": 1, "max": MAX_LORAS, "step": 1, "display": "number"}),
        })

        for i in range(1, MAX_LORAS + 1):
            if i == 1:
                req[f"LoRA_{i}"] = (lora_slot1, {"default": lora_def})
            else:
                req[f"LoRA_{i}"] = (lora_rest, {"default": "None"})
            req[f"LoRA强度_{i}"] = ("FLOAT", {"default": 1.0, "min": -10.0, "max": 10.0, "step": 0.05})

        req.update({
            "处理模式": (["修复+放大", "仅修复(保持尺寸)", "仅放大"], {"default": "修复+放大"}),
            "放大倍数": ("FLOAT", {"default": 2.0, "min": 1.0, "max": 8.0, "step": 0.05}),
            "放大算法": (["lanczos", "bicubic", "bilinear", "nearest", "area"], {"default": "lanczos"}),

            "修复重绘幅度": ("FLOAT", {"default": 0.35, "min": 0.0, "max": 1.0, "step": 0.01}),
            "精修重绘幅度": ("FLOAT", {"default": 0.25, "min": 0.0, "max": 1.0, "step": 0.01}),

            "分块尺寸": ("INT", {"default": 1024, "min": 256, "max": 4096, "step": 64}),
            "分块重叠": ("INT", {"default": 128, "min": 0, "max": 1024, "step": 32}),

            "采样步数": ("INT", {"default": 20, "min": 1, "max": 200}),
            "提示词引导系数": ("FLOAT", {"default": 4.0, "min": 0.0, "max": 30.0, "step": 0.1}),
            "采样器": (comfy.samplers.KSampler.SAMPLERS, {"default": "dpmpp_2m"}),
            "调度器": (comfy.samplers.KSampler.SCHEDULERS, {"default": "karras"}),
            # 键名保持 seed，前端才会挂「生成后控制」；显示名由 JS 改成「随机种子」
            "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF}),
            "VAE分块解码": ("BOOLEAN", {"default": False}),
        })
        return inputs

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "process"
    CATEGORY = CATEGORY

    # ------------------------------------------------------------------ #
    def _apply_loras(self, model, clip, lora_count, kw):
        try:
            count = int(lora_count)
        except Exception:
            count = 1
        count = max(0, min(MAX_LORAS, count))

        for i in range(1, count + 1):
            name = kw.get(f"LoRA_{i}", "None")
            if not name or name == "None":
                continue

            try:
                s_model = float(kw.get(f"LoRA强度_{i}", 1.0))
            except Exception:
                s_model = 1.0
            try:
                s_clip = float(kw.get(f"LoRA_CLIP强度_{i}", s_model))
            except Exception:
                s_clip = s_model

            real_lora, path = _resolve_name(("loras",), name)
            if not path:
                print(f"[NK-AIGC MM_H3] 找不到 LoRA 文件，已跳过: {name}")
                continue

            lora = comfy.utils.load_torch_file(path, safe_load=True)
            model, clip = comfy.sd.load_lora_for_models(model, clip, lora, s_model, s_clip)
            print(f"[NK-AIGC MM_H3] LoRA {i} 已加载: {real_lora} | model {s_model:+.2f} | clip {s_clip:+.2f}")

        return model, clip

    # ------------------------------------------------------------------ #
    def _tiled_pass(self, img, model, vae, cond, uncond, denoise,
                    tile_size, tile_overlap, steps, cfg, sampler_name,
                    scheduler, seed, vae_tiling, tag=""):
        """对单张 HWC 图做分块 img2img。"""
        if denoise <= 0.0:
            return img

        H, W = int(img.shape[0]), int(img.shape[1])

        # 对齐单位跟随 VAE 的空间下采样倍率（普通模型 8，MiniMax H3 等新模型是 16）
        ratio = _vae_align(vae)
        pad_h = (ratio - H % ratio) % ratio
        pad_w = (ratio - W % ratio) % ratio
        work = img
        if pad_h or pad_w:
            t = work.permute(2, 0, 1).unsqueeze(0)
            try:
                t = torch.nn.functional.pad(t, (0, pad_w, 0, pad_h), mode="replicate")
            except Exception:  # 极小图时 replicate 非法
                t = torch.nn.functional.pad(t, (0, pad_w, 0, pad_h), mode="constant", value=0.0)
            work = t.squeeze(0).permute(1, 2, 0)
        Hp, Wp = int(work.shape[0]), int(work.shape[1])

        tile = max(256, int(tile_size) - int(tile_size) % ratio)
        overlap = max(0, min(int(tile_overlap), tile - 4 * ratio))
        overlap -= overlap % ratio
        stride = max(ratio, tile - overlap)
        feather = max(1, overlap // 2)

        ys = _axis_positions(Hp, tile, stride)
        xs = _axis_positions(Wp, tile, stride)
        total = len(ys) * len(xs)

        print(f"[NK-AIGC MM_H3] {tag} 分块: {len(xs)}x{len(ys)} = {total} 块 | "
              f"块 {tile}px 重叠 {overlap}px 对齐 {ratio}px denoise {denoise:.2f}")

        pbar = comfy.utils.ProgressBar(total)
        acc = torch.zeros((Hp, Wp, 3), dtype=torch.float32)
        wsum = torch.zeros((Hp, Wp, 1), dtype=torch.float32)

        idx = 0
        for y in ys:
            for x in xs:
                th = min(tile, Hp - y)
                tw = min(tile, Wp - x)

                patch = work[y:y + th, x:x + tw, :3]
                latent = _vae_encode(vae, patch.unsqueeze(0), vae_tiling, tile, ratio)

                tile_seed = (int(seed) + idx * 7919) % (2 ** 63)
                sampled = _sample(
                    model, tile_seed, int(steps), float(cfg), sampler_name, scheduler,
                    cond, uncond, {"samples": latent}, denoise,
                )
                pixels = _vae_decode(vae, sampled["samples"], vae_tiling, tile, ratio)

                pixels = pixels[0, :th, :tw, :3].to("cpu", dtype=torch.float32).clamp(0.0, 1.0)

                mask = _blend_mask(
                    th, tw,
                    top=(y > 0), bottom=(y + th < Hp),
                    left=(x > 0), right=(x + tw < Wp),
                    feather=feather,
                )

                acc[y:y + th, x:x + tw, :] += pixels * mask
                wsum[y:y + th, x:x + tw, :] += mask

                idx += 1
                pbar.update(1)
                if idx % 4 == 0:
                    mm.soft_empty_cache()

        out = acc / wsum.clamp_min(1e-6)
        if pad_h or pad_w:
            out = out[:H, :W, :]
        return out.clamp(0.0, 1.0)

    # ------------------------------------------------------------------ #
    def _tiled_pass_safe(self, img, **kw):
        """分块执行；若爆显存则自动把分块尺寸减半重试（最多两次）。"""
        tile = int(kw.get("tile_size", 1024))
        for attempt in range(3):
            try:
                return self._tiled_pass(img, **kw)
            except Exception as exc:
                if not _is_oom(exc) or tile <= 512 or attempt >= 2:
                    raise
                tile = max(512, tile // 2)
                kw["tile_size"] = tile
                print(f"[NK-AIGC MM_H3] 显存不足，自动下调 分块尺寸={tile} 后重试（第 {attempt + 1} 次）")
                mm.soft_empty_cache()
                gc.collect()

    # ------------------------------------------------------------------ #
    def process(self, **kw):
        image = kw["图像"]

        # ---- 三件套：全部按节点内下拉框的文件自动加载（无连线输入） ---- #
        model = _load_model_file(kw["模型文件"], kw.get("模型精度", "default"))
        clip = _load_clip_file(kw["CLIP文件"], kw.get("文本编码器类型", "stable_diffusion"))
        vae = _load_vae_file(kw["VAE文件"])

        model, clip = self._apply_loras(model, clip, kw.get("LoRA数量", 1), kw)

        cond = _encode(clip, kw.get("正向提示词", ""))
        uncond = _encode(clip, kw.get("负向提示词", ""))

        mode = kw.get("处理模式", "修复+放大")
        scale = float(kw.get("放大倍数", 2.0))
        method = kw.get("放大算法", "lanczos")
        repair = float(kw.get("修复重绘幅度", 0.35))
        refine = float(kw.get("精修重绘幅度", 0.25))

        common = dict(
            model=model, vae=vae, cond=cond, uncond=uncond,
            tile_size=_safe_tile_size(int(kw.get("分块尺寸", 1024))),
            tile_overlap=kw.get("分块重叠", 128),
            steps=kw.get("采样步数", 20), cfg=kw.get("提示词引导系数", 4.0),
            sampler_name=kw.get("采样器", "dpmpp_2m"), scheduler=kw.get("调度器", "karras"),
            seed=kw.get("seed", 0), vae_tiling=bool(kw.get("VAE分块解码", False)),
        )

        results = []
        for b in range(image.shape[0]):
            img = image[b].detach().to("cpu", dtype=torch.float32).clamp(0.0, 1.0)

            if mode in ("修复+放大", "仅修复(保持尺寸)") and repair > 0.0:
                img = self._tiled_pass_safe(img, denoise=repair, tag="高清修复", **common)

            if mode in ("修复+放大", "仅放大") and abs(scale - 1.0) > 1e-6:
                oh = max(8, int(round(img.shape[0] * scale)))
                ow = max(8, int(round(img.shape[1] * scale)))
                print(f"[NK-AIGC MM_H3] 放大: {img.shape[1]}x{img.shape[0]} -> {ow}x{oh} ({method})")
                img = _resize(img, ow, oh, method)
                if refine > 0.0:
                    img = self._tiled_pass_safe(img, denoise=refine, tag="分块放大精修", **common)

            results.append(img)

        return (torch.stack(results, dim=0),)


# --------------------------------------------------------------------------- #
# 节点注册映射
# --------------------------------------------------------------------------- #
NODE_CLASS_MAPPINGS = {
    NODE_CLASS_NAME: NanguangMMH3TileFixUpscale,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    NODE_CLASS_NAME: NODE_DISPLAY_NAME,
}
