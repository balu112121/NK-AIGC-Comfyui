# NK-AIGC-Comfyui/nodes/南光AIGC-AI角色合成台-模特.py
# 南光AIGC - AI角色合成台 · 模特
#
# 「南光AIGC-AI角色合成台」的子节点。三路输入直接对接父节点的三个输出：
#   姿势参考 ← 姿势参考
#   服装参考 ← 服装参考
#   人像参考 ← 人像参考
#
# 这个节点自己把整条链路走完：装模型 → 编码提示词 → 建空 Latent → 采样 → 解码，
# **只输出一样东西：最终生成的图像**。
#   输出：图像（IMAGE）
#
# 界面原则：全部用 ComfyUI 原生控件，不自己画。
#   · 控件顺序 = INPUT_TYPES 顺序，颜色/圆角/间距全交给前端主题，不覆盖 node.color；
#   · 两个提示词是原生多行框，直接在这张节点上写；
#   · 三枚「启用××参考」是原生 BOOLEAN，关掉的那一路不参与合成。
#
# 实现要点：
#   · 精度走 model_options["dtype"]，和官方 UNETLoader 的 weight_dtype 同一套机制，
#     选 auto 时完全交给 ComfyUI 自己判断；
#   · 模型只从 models/unet 与 models/diffusion_models 取（folder_paths 的 diffusion_models
#     就是这两个目录的并集），和官方 UNET加载器同一份列表；
#   · 空 Latent 的通道数与缩放比从模型的 latent_format 读
#     （SD 4/8、Flux、SD3 16/8、Qwen-Image 2.1 64/16），不是写死；
#   · 采样走 comfy.sample.sample，和官方 KSampler 同一个入口；
#   · 参考图按模型族进条件（多图编辑的核心）：
#       Qwen-Image 2.1 → 视觉 token + VAE 参考潜空间（官方 TextEncodeQwenImage21 的做法）
#       Qwen-Image 旧版 → Picture 1/2/3 提示 + 参考潜空间（官方 ...EditPlus 的做法）
#       Flux Kontext 等 → 纯文本 + 参考潜空间
#       SD1.5 / SDXL 等不支持参考潜空间的 → 只按文本生成，并提示
#   · 「参考图影响」= 0 走上面的编辑/参考模式；> 0 改用第一张参考做图生图；
#   · 目录为空 / 缺模型都会给一句能看懂的报错，而不是丢一个 None 给采样器；
#   · 只用 ComfyUI 自带模块，不新增依赖。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入（根 __init__.py 用
#       spec_from_file_location 加载，没有包上下文）。
#
# CATEGORY 严格固定为「南光AIGC/图像」。

import math
import os

import torch

try:
    import folder_paths
except Exception:            # 诊断脚本里单独跑时允许缺失
    folder_paths = None

CATEGORY = "南光AIGC/图像"

NODE_ID = "NK_AIGC_CharacterStudioModel"
NODE_NAME = "南光AIGC-AI角色合成台-模特"

# ── 选项表（顺序即控件顺序，前端按这个顺序从上往下排）────
MODEL_PRECISIONS = ["auto", "fp32", "fp16", "bf16", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"]

# 兜底用的编码类型表；实际优先读当前 ComfyUI 的 comfy.sd.CLIPType，
# 这样升级 ComfyUI 后新增的编码类型会自动出现在下拉里。
_FALLBACK_CLIP_TYPES = [
    "stable_diffusion",
    "stable_cascade",
    "sd3",
    "qwen_image",
    "flux",
    "hunyuan_video",
    "wan",
    "ltxv",
    "mochi",
    "cosmos",
    "lumina2",
    "hidream",
    "chroma",
    "unknown",
]

_FALLBACK_SAMPLERS = [
    "euler", "euler_ancestral", "heun", "dpm_2", "dpm_2_ancestral",
    "lms", "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_sde",
    "dpmpp_sde_gpu", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_2m_sde_gpu",
    "dpmpp_3m_sde", "dpmpp_3m_sde_gpu", "ddpm", "lcm", "ddim", "uni_pc",
    "uni_pc_bh2",
]

_FALLBACK_SCHEDULERS = [
    "normal", "karras", "exponential", "sgm_uniform", "simple",
    "ddim_uniform", "beta", "linear_quadratic", "kl_optimal",
]

SIZE_PRESETS = [
    "1024x1024 (1:1)",
    "896x1152 (3:4)",
    "1152x896 (4:3)",
    "832x1216 (2:3)",
    "1216x832 (3:2)",
    "768x1344 (9:16)",
    "1344x768 (16:9)",
    "1024x1536 (2:3 大)",
    "1536x1024 (3:2 大)",
]

STYLE_PRESETS = [
    "写实摄影",
    "电影质感",
    "胶片质感",
    "日系清新",
    "商业广告",
    "时尚大片",
    "棚拍人像",
    "自然光",
    "无风格",
]

# 接了「角色提示词」之后，节点上的提示词框还算不算数
PROMPT_MODES = [
    "接入优先（忽略框内）",
    "接入+框内补充",
    "仅用框内",
]

# 画布尺寸从哪来
# 官方 TextEncodeQwenImage21 的空 latent 就是「第一张参考图缩放后的尺寸」，注释写得很直白：
# any other size shifts the edit —— 尺寸对不上，编辑会整体偏移，出图就成了照抄某一张参考图。
SIZE_BASES = [
    "跟随图1（推荐）",
    "按尺寸预设",
]

# 画风预设 → 追加到正向提示词里的风格串
STYLE_HINTS = {
    # 不再追加 documentary photography：它是纪实/抓拍语境，和「商业摄影」互相拉扯
    "写实摄影": "photorealistic, natural skin texture, fine detail",
    "电影质感": "cinematic lighting, anamorphic lens, film grain, teal and orange",
    "胶片质感": "analog film, kodak portra 400, soft halation, muted tones",
    "日系清新": "japanese style, soft daylight, airy tones, pastel color grading",
    "商业广告": "commercial photography, studio strobe, glossy retouch, high key",
    "时尚大片": "fashion editorial, vogue style, dramatic rim light, haute couture",
    "棚拍人像": "studio portrait, beauty dish, seamless backdrop, controlled shadow",
    "自然光": "available light, window light, soft shadow falloff",
    "无风格": "",
}

_DTYPE_MAP = {    "fp32": torch.float32,
    "fp16": torch.float16,
    "bf16": torch.bfloat16,
    "fp8_e4m3fn": getattr(torch, "float8_e4m3fn", None),
    "fp8_e4m3fn_fast": getattr(torch, "float8_e4m3fn", None),
    "fp8_e5m2": getattr(torch, "float8_e5m2", None),
}


# ── 目录读取（缺目录、缺 ComfyUI 都返回兜底值）────────────────
def _slash(name):
    """Windows 的 folder_paths 返回反斜杠，前端按 "/" 拆目录分组，
    统一成 "/" 才能显示成「Flux1.0 › 选择具体文件」那种分组下拉。"""
    return str(name).replace("\\", "/")


def _safe_list(folder_name, fallback=("None",)):
    if folder_paths is None:
        return list(fallback)
    try:
        items = folder_paths.get_filename_list(folder_name)
    except Exception:
        items = []
    return [_slash(x) for x in items] if items else list(fallback)


def _first_non_empty(*folder_names):
    """按顺序取第一个非空的模型目录，例如 text_encoders → clip。"""
    for name in folder_names:
        items = _safe_list(name, fallback=())
        if items:
            return items
    return ["None"]


def _with_none(items):
    """在列表首位补一个 None，表示「沿用主模型自带的」。
    必须是列表里真实存在的一项，否则 ComfyUI 提交时会直接判 value_not_in_list。
    """
    items = [x for x in items if x != "None"]
    return ["None"] + items


def _model_choices():
    """「模型文件」下拉：只列扩散模型。

    folder_paths 的 "diffusion_models" 这一个键，内部映射的就是
    models/unet + models/diffusion_models 两个目录的并集（见 folder_paths.py），
    和官方 UNETLoader 的 unet_name 是同一份来源、同样顺序，
    所以这里看到的目录结构（Flux1.0 / Qwen_Image / wan2.2 …）与官方加载器完全一致。
    不列 checkpoints：整合包是另一条加载路径，混进来只会让人选错。
    """
    return _safe_list("diffusion_models", fallback=()) or ["None"]


def _resolve_path(folder_names, filename):
    if not filename or filename == "None" or folder_paths is None:
        return None
    # 下拉里是 "/" 分隔，回到文件系统再换成本机的分隔符
    candidates = [str(filename), str(filename).replace("/", os.sep)]
    for name in folder_names:
        for cand in candidates:
            try:
                path = folder_paths.get_full_path(name, cand)
            except Exception:
                path = None
            if path and os.path.exists(path):
                return path
    return None


def _embedding_dirs():
    if folder_paths is None:
        return None
    try:
        return folder_paths.get_folder_paths("embeddings")
    except Exception:
        return None


def _clip_types():
    """优先返回当前 ComfyUI 真实支持的 CLIPType 列表。"""
    try:
        import comfy.sd as _sd
        names = [str(e.name).lower() for e in _sd.CLIPType]
        names = [n for n in names if n and not n.startswith("_")]
        if names:
            return names
    except Exception:
        pass
    return list(_FALLBACK_CLIP_TYPES)


def _samplers():
    try:
        import comfy.samplers
        names = list(comfy.samplers.KSampler.SAMPLERS)
        if names:
            return names
    except Exception:
        pass
    return list(_FALLBACK_SAMPLERS)


def _schedulers():
    try:
        import comfy.samplers
        names = list(comfy.samplers.KSampler.SCHEDULERS)
        if names:
            return names
    except Exception:
        pass
    return list(_FALLBACK_SCHEDULERS)


# ── 小工具 ─────────────────────────────────────────────────
def _parse_size(preset):
    """'896x1152 (3:4)' → (896, 1152)；解析不出来按 1024×1024。"""
    try:
        head = str(preset).split(" ")[0]
        w, h = head.lower().split("x")
        return int(w), int(h)
    except Exception:
        return 1024, 1024


def _append_style(prompt, hint):
    """把画风串按子句追加到提示词后面，已经写过的子句不重复追加。

    返回 (最终提示词, 本次真正追加的内容)。手写了风格串的一部分时，
    只补剩下的那几句，不会整段再贴一遍。
    """
    prompt = (prompt or "").strip()
    hint = (hint or "").strip()
    if not hint:
        return prompt, ""

    lowered = prompt.lower()
    missing = [
        seg.strip()
        for seg in hint.split(",")
        if seg.strip() and seg.strip().lower() not in lowered
    ]
    if not missing:
        return prompt, ""

    tail = ", ".join(missing)
    return (f"{prompt}, {tail}" if prompt else tail), tail


def _fit_image(image, width, height):
    """把一张 [B,H,W,C] 的参考图缩放到目标尺寸，并砍到 RGB 三通道。"""
    x = image[:1, :, :, :3].float()
    x = x.permute(0, 3, 1, 2)
    if x.shape[2] != height or x.shape[3] != width:
        x = torch.nn.functional.interpolate(
            x, size=(height, width), mode="bilinear", align_corners=False
        )
    return x.permute(0, 2, 3, 1)


# ── 图序说明 ───────────────────────────────────────────────
# 模型只按连线的先后拿图，它并不知道「第一张是姿势、第二张是服装」。
# 所以在提示词开头补一行「图1=姿势参考，图2=服装参考…」，把编号和角色对上。
_REF_LABELS = {"姿势": "姿势参考", "服装": "服装参考", "人像": "人像参考"}


def _has_legend(text):
    """已经手写过「图1=…」就不再重复加。"""
    t = str(text or "").replace("＝", "=").replace(" ", "").replace(" ", "")
    return "图1=" in t


def _ref_legend(keys, extras=0):
    """按真正喂进模型的顺序生成图序说明。

    顺序必须和 _build_conditioning 里 images 的排列一致（姿势 → 服装 → 人像）；
    关掉的那一路不占号，所以图1永远是当前第一张实际参与合成的图，不会错位。

    「姿势参考权重」> 1 时，加强用的副本排在最后，所以图1/图2/图3 的编号永远不变，
    只在末尾多出「图4=姿势参考（加强）」——正文里原有的「图N」不会因为加强而失效。
    """
    keys = [k for k in keys if k in _REF_LABELS]
    if not keys:
        return ""
    items = [_REF_LABELS[k] for k in keys]
    items += ["{}（加强）".format(_REF_LABELS["姿势"])] * max(0, int(extras))
    return "，".join(
        "图{}={}".format(i + 1, label) for i, label in enumerate(items)
    ) + "。"


def _latent_spec(model):
    """从模型自带的 latent_format 读通道数与空间缩放比。

    SD1.5 / SDXL 是 4 通道、缩放 8；Flux / SD3 / Qwen-Image 是 16 通道。
    写死 4 会在这类模型上直接崩，所以必须读。
    """
    base = getattr(model, "model", None)
    fmt = getattr(base, "latent_format", None)
    channels = int(getattr(fmt, "latent_channels", 4) or 4)
    scale = int(getattr(fmt, "spacial_downscale_ratio", 8) or 8)
    dims = int(getattr(fmt, "latent_dimensions", 2) or 2)
    return channels, scale, dims


def _encode_text(clip, text):
    """和官方 CLIP 文本编码节点走同一个入口。"""
    tokens = clip.tokenize(text or "")
    return clip.encode_from_tokens_scheduled(tokens)


# ── 参考图 → 条件（多图编辑的关键）──────────────────────────
def _tok_params(clip):
    """取当前文本编码器 tokenize 的形参名，用来判断属于哪一族。

    Qwen-Image 2.1 的分词器多了 keep_vision；Qwen-Image（旧）走 llama_template；
    其余（T5 / CLIP-L 这类）只吃纯文本。
    """
    tok = getattr(clip, "tokenizer", None)
    fn = getattr(tok, "tokenize_with_weights", None) or getattr(tok, "tokenize", None)
    try:
        import inspect

        return set(inspect.signature(fn).parameters)
    except Exception:
        return set()


def _supports_ref_latents(model):
    """扩散模型是否吃 reference_latents（Qwen-Image / Flux Kontext 一类编辑模型）。"""
    inner = getattr(model, "model", None)
    fn = getattr(inner, "forward", None)
    try:
        import inspect

        return "ref_latents" in inspect.signature(fn).parameters
    except Exception:
        return False


def _resize_ref(image, area):
    """把一张参考图缩放到约 area 像素（宽高取 32 的倍数，保持原比例）。

    返回 (rgb, full)：
      · full 保留原通道数，交给 VAE 编码成参考潜空间；
      · rgb 是三通道，四通道时把透明区域压到白底，交给视觉塔看。
    """
    x = image[:1].movedim(-1, 1).float()          # 1,C,H,W
    h, w = x.shape[2], x.shape[3]
    ratio = w / max(1, h)
    nw = max(32, int(round(math.sqrt(area * ratio) / 32.0)) * 32)
    nh = max(32, int(round(math.sqrt(area / ratio) / 32.0)) * 32)
    if (nw, nh) != (w, h):
        x = _lanczos_or_bilinear(x, nw, nh)
    full = x.movedim(1, -1)                        # 1,H,W,C
    rgb = full[..., :3]
    if full.shape[-1] > 3:
        alpha = full[..., 3:]
        rgb = rgb * alpha + (1.0 - alpha)
    return rgb, full


def _lanczos_or_bilinear(x, width, height):
    """优先用 comfy 自带的 lanczos 缩放，取不到就退回双线性。"""
    try:
        import comfy.utils

        return comfy.utils.common_upscale(x, width, height, "lanczos", "disabled")
    except Exception:
        return torch.nn.functional.interpolate(
            x, size=(height, width), mode="bilinear", align_corners=False
        )


def _set_refs(cond, latents):
    """把参考潜空间挂到条件上（官方 ReferenceLatent 节点用的就是这套）。"""
    import node_helpers

    return node_helpers.conditioning_set_values(
        cond, {"reference_latents": list(latents)}, append=True
    )


def _dup_note(weights):
    """权重大于 1 时在日志里标一下。"""
    extra = max(0, int(weights[0]) - 1) if weights else 0
    return f"，姿势图末尾再加挂 {extra} 份" if extra else ""


def _build_conditioning(clip, vae, model, pos_text, neg_text, refs, width, height, notes,
                        ref_weights=None):
    """按模型族把参考图送进条件，返回 (positive, negative, 模式说明)。

    Qwen-Image 2.1：图进视觉塔拿语义，同时 VAE 编码成参考潜空间，
                    视觉 token 由 DiT 按 image_slots 换成潜空间（官方 TextEncodeQwenImage21 的做法）。
    Qwen-Image 旧版：拼成 Picture 1/2/3 + 1024² 参考潜空间（官方 ...EditPlus 的做法）。
    其他编辑模型（Flux Kontext 等）：纯文本 + 参考潜空间。
    不支持参考潜空间的模型（SD1.5 / SDXL）：忽略参考图，只按文本生成。

    ★ 参考图加强只能「图 + 潜空间」成对复制。
      官方编码器是「一个视觉槽 = 一份潜空间」，image_slots 的个数等于喂进去的图片数；
      只把潜空间多挂几份，DiT 里 slots 会用文本长度补齐，那几份姿势潜空间被插到文本末尾，
      位置全乱 —— 现象就是模型干脆照抄其中一张参考图（比如无头的服装图）。
    """
    params = _tok_params(clip)
    refs = [r for r in refs if r is not None]
    area = max(256 * 256, int(width) * int(height))

    # 只有第 1 张（姿势）支持加强；副本一律排在最后，前面图1/图2/图3 的编号才不会动
    weights = list(ref_weights or [])
    weights = (weights + [1] * len(refs))[: len(refs)] if refs else []
    weights = [max(1, int(w)) for w in weights]
    extra = max(0, weights[0] - 1) if weights else 0

    # ── Qwen-Image 2.1 ──
    if "keep_vision" in params and refs and vae is not None:
        images_vl, ref_latents = [], []
        for im in refs:
            rgb, _full = _resize_ref(im, area)
            images_vl.append(rgb)
            # 一定喂三通道：带透明通道的图直接进 VAE 在分块路径上会报
            # Inplace update to inference tensor 的错
            ref_latents.append(vae.encode(rgb))
        # 加强：图和它的潜空间成对复制，且排在最后
        for _ in range(extra):
            images_vl.append(images_vl[0])
            ref_latents.append(ref_latents[0])
        keep_vision = len(ref_latents) == 0
        pos = clip.encode_from_tokens_scheduled(
            clip.tokenize(pos_text, images=images_vl, keep_vision=keep_vision, prevent_empty_text=True)
        )
        neg = clip.encode_from_tokens_scheduled(
            clip.tokenize(neg_text, images=images_vl, keep_vision=keep_vision, prevent_empty_text=True)
        )
        if ref_latents:
            pos = _set_refs(pos, ref_latents)
            neg = _set_refs(neg, ref_latents)
        return pos, neg, f"多图编辑（Qwen-Image 2.1，{len(refs)} 张参考{_dup_note(weights)}）"

    # ── Qwen-Image 旧版（Edit / EditPlus）──
    if "llama_template" in params and getattr(clip.tokenizer, "llama_template_images", None) and refs and vae is not None:
        images_vl, ref_latents = [], []
        for im in refs:
            rgb, _ = _resize_ref(im, 384 * 384)
            images_vl.append(rgb)
            _, full = _resize_ref(im, 1024 * 1024)
            ref_latents.append(vae.encode(full[..., :3]))
        for _ in range(extra):
            images_vl.append(images_vl[0])
            ref_latents.append(ref_latents[0])
        image_prompt = "".join(
            "Picture {}: <|vision_start|><|image_pad|><|vision_end|>".format(i + 1)
            for i in range(len(images_vl))
        )
        template = (
            "<|im_start|>system\nDescribe the key features of the input image (color, shape, "
            "size, texture, objects, background), then explain how the user's text instruction "
            "should alter or modify the image. Generate a new image that meets the user's "
            "requirements while maintaining consistency with the original input where "
            "appropriate.<|im_end|>\n<|im_start|>user\n{}<|im_end|>\n<|im_start|>assistant\n"
        )
        pos = clip.encode_from_tokens_scheduled(
            clip.tokenize(image_prompt + pos_text, images=images_vl, llama_template=template)
        )
        neg = clip.encode_from_tokens_scheduled(clip.tokenize(neg_text))
        pos = _set_refs(pos, ref_latents)
        return pos, neg, f"多图编辑（Qwen-Image，{len(refs)} 张参考{_dup_note(weights)}）"

    # ── 其他编辑模型：Flux Kontext 一类 ──
    pos = _encode_text(clip, pos_text)
    neg = _encode_text(clip, neg_text)
    if refs and vae is not None and _supports_ref_latents(model):
        ref_latents = []
        for im in refs:
            _, full = _resize_ref(im, area)
            ref_latents.append(vae.encode(full[..., :3]))
        for _ in range(extra):
            ref_latents.append(ref_latents[0])
        pos = _set_refs(pos, ref_latents)
        neg = _set_refs(neg, ref_latents)
        return pos, neg, f"参考潜空间（{len(refs)} 张参考{_dup_note(weights)}）"

    if refs:
        notes.append("这个模型的文本编码器不接收参考图，参考图已忽略，按文本生成")
    return pos, neg, "纯文本"


# ── 节点 ────────────────────────────────────────────────────
class NK_AIGC_CharacterStudioModel:
    """南光AIGC-AI角色合成台-模特"""

    @classmethod
    def INPUT_TYPES(cls):
        models = _model_choices()
        clips = _with_none(_first_non_empty("text_encoders", "clip"))
        vaes = _with_none(_safe_list("vae", fallback=()))
        loras = _with_none(_safe_list("loras", fallback=()))

        return {
            "required": {
                # 模型与编码
                "模型文件": (models, {
                    "default": models[0],
                    "tooltip": "models/unet 与 models/diffusion_models 里的扩散模型，与官方 UNET加载器同一份列表",
                }),
                "模型精度": (MODEL_PRECISIONS, {
                    "default": "auto",
                    "tooltip": "auto 交给 ComfyUI 判断；显存吃紧时试 fp8_e4m3fn",
                }),
                "CLIP文件": (clips, {
                    "default": "None",
                    "tooltip": "text_encoders / clip。Flux 选 clip_l，另一份 t5xxl 填到「附加CLIP」",
                }),
                "附加CLIP": (clips, {
                    "default": "None",
                    "tooltip": "第二个文本编码器。Flux 需要 clip_l + t5xxl 两个；Qwen、SD1.5 这类单编码器的留 None",
                }),
                "编码类型": (_clip_types(), {"default": "stable_diffusion"}),
                "VAE文件": (vaes, {
                    "default": "None",
                    "tooltip": "选 None 则沿用主模型自带的 VAE",
                }),
                "LoRA": (loras, {
                    "default": "None",
                    "tooltip": "可留 None；支持同时作用于模型与 CLIP",
                }),
                "LoRA强度": ("FLOAT", {
                    "default": 1.0, "min": -10.0, "max": 10.0, "step": 0.05,
                    "tooltip": "同时作用于模型与 CLIP 两路权重",
                }),
                # 画面
                "尺寸预设": (SIZE_PRESETS, {"default": SIZE_PRESETS[0]}),
                "画风预设": (STYLE_PRESETS, {"default": STYLE_PRESETS[0]}),
                # 正负提示词编辑框：原生多行 STRING，直接在这个节点上写
                "正向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "写主体与画面描述；选了画风预设时，风格串会自动追加到结尾",
                }),
                "负向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "写要排除的东西；原样使用，不做任何自动追加",
                }),
                # 采样
                "采样器": (_samplers(), {"default": "euler"}),
                "调度器": (_schedulers(), {"default": "normal"}),
                "步数": ("INT", {
                    "default": 20, "min": 1, "max": 200, "step": 1,
                    "tooltip": "常规模型 20~30；turbo / lightning 一类 1~8",
                }),
                "CFG": ("FLOAT", {
                    "default": 3.5, "min": 0.0, "max": 100.0, "step": 0.1,
                    "tooltip": "Flux / SD3 一类的蒸馏模型一般用 1.0",
                }),
                "种子": ("INT", {
                    "default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF,
                    "control_after_generate": True,
                }),
                "参考图影响": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 1.0, "step": 0.05,
                    "tooltip": "0 = 多图编辑/参考模式（推荐，三张参考都进条件）；大于 0 = 改用第一张参考做图生图，越大越像原图",
                }),
                # 三枚参考开关（原生 BOOLEAN 复选），关掉的那一路不参与合成
                "启用姿势参考": ("BOOLEAN", {
                    "default": True, "label_on": "启用", "label_off": "停用",
                }),
                "启用服装参考": ("BOOLEAN", {
                    "default": True, "label_on": "启用", "label_off": "停用",
                }),
                "启用人像参考": ("BOOLEAN", {
                    "default": True, "label_on": "启用", "label_off": "停用",
                }),
                # 加在最后：老工作流的 widgets_values 按下标存，插在中间会串位
                "自动图序说明": ("BOOLEAN", {
                    "default": True, "label_on": "自动加", "label_off": "不加",
                    "tooltip": "按三路开关的真实喂图顺序，在正向提示词开头补一行「图1=姿势参考，图2=服装参考…」；关掉某一路会自动重排编号",
                }),
                "肢体完整性加固": ("BOOLEAN", {
                    "default": True, "label_on": "加固", "label_off": "不加",
                    "tooltip": "在提示词末尾补一句「两条手臂两只手完整可见、角度按姿势参考」；自动生成的姿势文字常只写腿和躯干，手臂一缺就容易丢手。你自己写了手臂描述就不重复加",
                }),
                "姿势参考权重": ("INT", {
                    "default": 1, "min": 1, "max": 3, "step": 1,
                    "tooltip": "把图1的参考潜空间多挂几份来抬高它的存在感：1=标准，2~3=加强。这是注意力层面的加码，不是几何约束；姿势细节还得靠提示词写清楚",
                }),
                "提示词合成": (PROMPT_MODES, {
                    "default": PROMPT_MODES[0],
                    "tooltip": "接了「角色提示词」时怎么处理节点上的提示词框：接入优先=忽略框内文字；接入+框内补充=两段拼起来；仅用框内=不看接入的",
                }),
                "尺寸基准": (SIZE_BASES, {
                    "default": SIZE_BASES[0],
                    "tooltip": "Qwen-Image 2.1 的空画布必须和第一张参考图缩放后的尺寸一致，否则编辑会整体偏移、出图直接照抄某一张参考图。选「跟随图1」会自动对齐；选「按尺寸预设」保留你选的尺寸但画质会下降",
                }),
            },
            # 输入端名称与「AI角色合成台」的三个输出完全同名，拖线时一眼能对上
            "optional": {
                "姿势参考": ("IMAGE",),
                "服装参考": ("IMAGE",),
                "人像参考": ("IMAGE",),
                # 接父节点的「角色提示词」：接上就以它为准，节点上的提示词框自动让位。
                # 用一个纯输入口，不靠前端「把控件转成输入」，槽位顺序才是确定的。
                "角色提示词": ("STRING", {
                    "forceInput": True,
                    "tooltip": "接「AI角色合成台」的角色提示词输出。接上后自动替换节点上的正向提示词，换套装不会图和字打架",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    OUTPUT_TOOLTIPS = ("最终生成的图像：模型 + 提示词 + 尺寸在这里一次跑完",)
    FUNCTION = "generate"
    CATEGORY = CATEGORY
    OUTPUT_NODE = False
    DESCRIPTION = (
        "角色合成台·模特：接住姿势/服装/人像三路参考，在本节点内完成模型装载、"
        "提示词编码、采样与解码，直接输出成品图像"
    )

    def generate(
        self,
        模型文件,
        模型精度,
        CLIP文件,
        附加CLIP,
        编码类型,
        VAE文件,
        LoRA,
        LoRA强度,
        尺寸预设,
        画风预设,
        正向提示词="",
        负向提示词="",
        采样器="euler",
        调度器="normal",
        步数=20,
        CFG=3.5,
        种子=0,
        参考图影响=0.0,
        启用姿势参考=True,
        启用服装参考=True,
        启用人像参考=True,
        姿势参考=None,
        服装参考=None,
        人像参考=None,
        角色提示词=None,
        自动图序说明=True,
        肢体完整性加固=True,
        姿势参考权重=1,
        提示词合成=PROMPT_MODES[0],
        尺寸基准=SIZE_BASES[0],
    ):
        notes = []

        try:
            import comfy.sample
            import comfy.sd
            import comfy.utils
        except Exception as e:
            raise RuntimeError(
                f"[{NODE_NAME}] 未检测到 ComfyUI 运行环境：{e}\n"
                f"  该节点需要在 ComfyUI 内运行，不能单独执行。"
            ) from e

        # ── 1. 主模型（只走扩散模型这条路）──
        if not 模型文件 or 模型文件 == "None":
            raise RuntimeError(
                f"[{NODE_NAME}] 没有可用的主模型。\n"
                f"  1) 把扩散模型 .safetensors 放进 ComfyUI/models/unet/ 或 models/diffusion_models/\n"
                f"  2) 回到节点上点「模型文件」重新选择"
            )

        diff_path = _resolve_path(("diffusion_models", "unet"), 模型文件)
        if not diff_path:
            raise RuntimeError(
                f"[{NODE_NAME}] 找不到模型文件：{模型文件}\n"
                f"  已在 models/unet 与 models/diffusion_models 里查找，都没有这个文件。\n"
                f"  可能被改名或移走了，请重新在「模型文件」里选一次。"
            )

        model_options = {}
        dtype = _DTYPE_MAP.get(模型精度)
        if dtype is not None:
            model_options["dtype"] = dtype
        if 模型精度 == "fp8_e4m3fn_fast":
            model_options["fp8_optimizations"] = True

        clip = None
        vae = None
        模型来源 = "扩散模型"
        try:
            model = comfy.sd.load_diffusion_model(diff_path, model_options=model_options)
        except Exception as e:
            raise RuntimeError(
                f"[{NODE_NAME}] 扩散模型加载失败：{模型文件}\n  {e}\n"
                f"  若是 fp8 精度报错，把「模型精度」改回 auto 再试；\n"
                f"  GGUF 格式需要另外安装 GGUF 加载节点，本节点不直接读。"
            ) from e

        if model is None:
            raise RuntimeError(
                f"[{NODE_NAME}] 主模型里没有可用的扩散模型权重：{模型文件}\n"
                f"  这个文件可能是纯 VAE / 纯 LoRA，请换一个完整的扩散模型文件。"
            )

        # ── 2. CLIP / 文本编码器 ──
        clip_paths = []
        for label, name in (("CLIP文件", CLIP文件), ("附加CLIP", 附加CLIP)):
            if not name or name == "None":
                continue
            p = _resolve_path(("text_encoders", "clip"), name)
            if not p:
                notes.append(f"{label} 不存在，已跳过：{name}")
            elif p not in clip_paths:
                clip_paths.append(p)

        if clip_paths:
            try:
                clip_enum = getattr(
                    comfy.sd.CLIPType,
                    str(编码类型).upper(),
                    comfy.sd.CLIPType.STABLE_DIFFUSION,
                )
                clip = comfy.sd.load_clip(
                    ckpt_paths=clip_paths,
                    embedding_directory=_embedding_dirs(),
                    clip_type=clip_enum,
                )
                if len(clip_paths) > 1:
                    notes.append(f"已合并 {len(clip_paths)} 个文本编码器")
            except Exception as e:
                raise RuntimeError(
                    f"[{NODE_NAME}] 文本编码器加载失败：{e}\n"
                    f"  1) 检查「编码类型」是否选对（Flux 要选 flux，Qwen-Image 选 qwen_image）\n"
                    f"  2) Flux 需要两份：clip_l 放「CLIP文件」，t5xxl 放「附加CLIP」\n"
                    f"  3) 编码器要与主模型配套，Flux 的 t5xxl 不能拿去喂 SDXL"
                ) from e

        if clip is None:
            raise RuntimeError(
                f"[{NODE_NAME}] 没有可用的文本编码器：{模型文件}\n"
                f"  扩散模型单文件本身不带 CLIP，请在「CLIP文件」里选一个，并设好「编码类型」。\n"
                f"  models/unet 与 models/diffusion_models 里的模型都是单文件，"
                f"CLIP 与 VAE 必须在这里单独指定。"
            )

        # ── 3. VAE（覆盖主模型自带的那份）──
        if VAE文件 and VAE文件 != "None":
            vae_path = _resolve_path(("vae",), VAE文件)
            if not vae_path:
                notes.append(f"VAE 文件不存在，沿用主模型自带的：{VAE文件}")
            else:
                try:
                    vae = comfy.sd.VAE(sd=comfy.utils.load_torch_file(vae_path))
                except Exception as e:
                    notes.append(f"VAE 加载失败，沿用主模型自带的：{e}")

        if vae is None:
            raise RuntimeError(
                f"[{NODE_NAME}] 没有可用的 VAE：{模型文件}\n"
                f"  扩散模型单文件本身不带 VAE，请在「VAE文件」里选一个。"
            )

        # ── 4. LoRA ──
        if LoRA and LoRA != "None":
            lora_path = _resolve_path(("loras",), LoRA)
            if not lora_path:
                notes.append(f"LoRA 文件不存在，已跳过：{LoRA}")
            else:
                try:
                    lora_sd = comfy.utils.load_torch_file(lora_path, safe_load=True)
                    model, clip = comfy.sd.load_lora_for_models(
                        model, clip, lora_sd, float(LoRA强度), float(LoRA强度)
                    )
                except Exception as e:
                    notes.append(f"LoRA 应用失败，已跳过：{e}")

        # ── 5. 提示词 + 参考图 → 条件 ──
        # 「角色提示词」一旦接上就优先：父节点会按当前选中的姿势/服装/人像重新生成这段文字，
        # 换套装时提示词跟着换，不会出现「图是这套、字是上一套」的打架。
        # 但框里手写的强调（「图2只取服装」这类）往往才是决定成败的那几句，要能选是否带上。
        linked = str(角色提示词 or "").strip()
        box = str(正向提示词 or "").strip()
        mode = str(提示词合成 or PROMPT_MODES[0])

        if mode == "仅用框内":
            pos_raw = box or linked
            if linked and not box:
                notes.append("选了「仅用框内」但框里是空的，退回用接入的角色提示词")
        elif linked:
            pos_raw = linked
            if box and box not in linked:
                if mode == "接入+框内补充":
                    pos_raw = f"{linked}\n{box}"
                    notes.append("已把框内提示词接在角色提示词后面")
                else:
                    notes.append(
                        f"框内的 {len(box)} 字没参与（提示词合成=接入优先）；"
                        f"想让这段话生效，把「提示词合成」改成「接入+框内补充」"
                    )
            notes.append("正向提示词来自父节点「角色提示词」")
        else:
            pos_raw = box
        neg_raw = str(负向提示词 or "").strip()
        style_hint = STYLE_HINTS.get(画风预设, "")
        pos_out, style_added = _append_style(pos_raw, style_hint)
        if style_added:
            notes.append(f"已追加画风提示词（{画风预设}）：{style_added}")

        # ── 6. Latent 尺寸 ──
        width, height = _parse_size(尺寸预设)
        channels, scale, dims = _latent_spec(model)
        if dims != 2:
            raise RuntimeError(
                f"[{NODE_NAME}] 这个模型是 {dims} 维潜空间（视频类），本节点只出图像。"
            )
        width -= width % scale
        height -= height % scale

        toggles = {"姿势": 启用姿势参考, "服装": 启用服装参考, "人像": 启用人像参考}
        incoming = {"姿势": 姿势参考, "服装": 服装参考, "人像": 人像参考}
        refs = {k: (incoming[k] if toggles[k] else None) for k in toggles}
        ready = [k for k, v in refs.items() if v is not None]
        ordered_refs = [refs[k] for k in ("姿势", "服装", "人像") if refs[k] is not None]

        # 画布尺寸：官方 Qwen-Image 2.1 编码器把空 latent 固定成「第一张参考图缩放后的尺寸」，
        # 注释原话 any other size shifts the edit —— 尺寸一偏，编辑就整体错位，
        # 出图会直接照抄某一张参考图（这次就是照抄了无头的服装图）。
        画布来源 = "尺寸预设"
        if str(尺寸基准).startswith("跟随") and ordered_refs:
            area0 = max(256 * 256, int(width) * int(height))
            first_rgb, _ = _resize_ref(ordered_refs[0], area0)
            width = int(first_rgb.shape[2])
            height = int(first_rgb.shape[1])
            width -= width % scale
            height -= height % scale
            画布来源 = f"跟随{ready[0]}"
        elif ordered_refs:
            notes.append(
                "画布用的是尺寸预设，和第一张参考图的原比例不一致；"
                "编辑类模型对尺寸很敏感，出图照抄参考图时先把这个改成「跟随图1」"
            )

        denoise = 1.0
        start_latent = None
        influence = max(0.0, min(1.0, float(参考图影响)))

        # ── 图序说明：告诉模型「第几张图管什么」──
        # 只在参考图真的以 token 形式进模型时才加（Qwen 两族），
        # 图生图模式下参考图是起始潜空间、不进提示词，加了反而添乱。
        if 自动图序说明 and ready and not (influence > 0.0 and ordered_refs):
            try:
                _p = _tok_params(clip)
                vision_ok = ("keep_vision" in _p) or ("llama_template" in _p)
            except Exception:
                vision_ok = False
            if vision_ok:
                # 权重 > 1 时姿势图会以副本形式挂在最后，编号也跟着多出来一位
                extras = max(0, int(姿势参考权重) - 1) if "姿势" in ready else 0
                legend = _ref_legend(ready, extras)
                if legend and not _has_legend(pos_out):
                    body = pos_out
                    pos_out = f"{legend}\n\n{body}" if body else legend
                    notes.append(f"已自动加图序说明：{legend}")
                    # 关掉某一路后编号会重排，正文里超出的「图N」已经没有对应图了
                    total = len(ready) + extras
                    stale = [
                        f"图{i + 1}" for i in range(total, 3) if f"图{i + 1}" in body
                    ]
                    if stale:
                        notes.append(
                            f"提示：当前只有 {len(ready)} 张参考图，正文里的"
                            f"「{'、'.join(stale)}」已没有对应图，请按上图序说明改编号"
                        )

        # ── 完整性加固 ──
        # 自动生成的姿势文字通常只写「双腿微开・膝微屈・躯干侧倾」，手臂一个字没有，
        # 于是参考图里举到头顶的那只手，模型干脆就不画了。
        # 头部同理：服装参考多半是「无头」的商品图，不点名头部就真的给一具无头躯干。
        if 肢体完整性加固 and pos_out:
            need_body = not any(k in pos_out for k in ("手臂", "双手", "两只手", "五指"))
            need_head = not any(k in pos_out for k in ("头部", "面部", "脸"))
            if need_body or need_head:
                pose_hint = (
                    "，抬起或垂落的角度、手腕与手指朝向严格按图1（姿势参考）"
                    if "姿势" in ready
                    else ""
                )
                parts = []
                if need_head:
                    parts.append("人物头部与面部完整在画面之内，头顶不贴边、脖颈与肩线衔接自然")
                if need_body:
                    parts.append(
                        f"两条手臂、两只手都完整可见，十指分开、形态自然{pose_hint}；"
                        f"手臂与手始终在画面之内，与躯干边界清晰，不相互融合"
                    )
                guard = "；".join(parts) + "。"
                tail = "" if pos_out.endswith(("。", "，", ".", ",")) else "。"
                pos_out = f"{pos_out}{tail}{guard}"
                notes.append(
                    "已加完整性加固句（{}{}）".format(
                        "头部" if need_head else "",
                        "、手臂" if need_body else "",
                    )
                )

        # CFG 太低时负向词完全不参与（采样器会跳过无条件分支），先说清楚
        if neg_raw and float(CFG) < 1.5:
            notes.append(
                f"CFG {float(CFG):g} ≤ 1：采样器跳过负向分支，这 {len(neg_raw)} 字负向词不会生效；"
                f"想让负向词起作用，把 CFG 提到 1.5 以上（画质可能变灰）"
            )

        # 图1 的参考潜空间可以多挂几份，提高它在这场混合里的存在感
        ref_weights = [
            max(1, int(姿势参考权重)) if k == "姿势" else 1
            for k in ("姿势", "服装", "人像")
            if refs[k] is not None
        ]

        try:
            if influence > 0.0 and ordered_refs:
                # 图生图：第一张参考图当起始图，denoise = 1 − 影响
                pixels = _fit_image(ordered_refs[0], width, height)
                start_latent = vae.encode(pixels)
                denoise = max(0.05, 1.0 - influence)
                positive = _encode_text(clip, pos_out)
                negative = _encode_text(clip, neg_raw)
                条件模式 = f"图生图（起始图={ready[0]}，去噪 {denoise:.2f}）"
            elif influence > 0.0:
                notes.append("「参考图影响」大于 0，但没接过参考图，按纯文生图处理")
                positive, negative, 条件模式 = _build_conditioning(
                    clip, vae, model, pos_out, neg_raw, [], width, height, notes
                )
            else:
                positive, negative, 条件模式 = _build_conditioning(
                    clip, vae, model, pos_out, neg_raw, ordered_refs, width, height, notes,
                    ref_weights=ref_weights,
                )
        except Exception as e:
            raise RuntimeError(
                f"[{NODE_NAME}] 条件编码失败：{e}\n"
                f"  确认「CLIP文件」「VAE文件」「编码类型」与主模型配套；\n"
                f"  Qwen-Image 2.1 需要 qwen3vl 那一份编码器。"
            ) from e

        if start_latent is None:
            latent_samples = torch.zeros(
                [1, channels, height // scale, width // scale],
                dtype=torch.float32,
            )
        else:
            latent_samples = start_latent

        # ── 7. 采样 ──
        # 注意：prepare_noise 和 sample 的 latent 参数都要 tensor（latent["samples"]），
        # 不是 {"samples": ...} 那个 dict，传错会在采样器内部报 is_nested 之类的错。
        seed = int(种子)
        try:
            noise = comfy.sample.prepare_noise(latent_samples, seed)
            samples = comfy.sample.sample(
                model,
                noise,
                int(步数),
                float(CFG),
                str(采样器),
                str(调度器),
                positive,
                negative,
                latent_samples,
                denoise=denoise,
                seed=seed,
            )
        except Exception as e:
            raise RuntimeError(
                f"[{NODE_NAME}] 采样失败：{e}\n"
                f"  显存不足时先把尺寸调小或把「模型精度」改成 fp8；"
                f"蒸馏模型请把 CFG 调到 1.0。"
            ) from e

        # ── 8. 解码成图像 ──
        try:
            pixels = vae.decode(samples)
            if len(pixels.shape) == 5:
                pixels = pixels.reshape(
                    -1, pixels.shape[2], pixels.shape[3], pixels.shape[4]
                )
            pixels = pixels.clamp(0.0, 1.0).cpu()
        except Exception as e:
            raise RuntimeError(
                f"[{NODE_NAME}] VAE 解码失败：{e}\n"
                f"  确认「VAE文件」与主模型是配套的（SD1.5 的 VAE 不能用给 SDXL）。"
            ) from e

        brief = " ｜ ".join(
            [
                f"{模型来源}:{模型文件}",
                f"{width}x{height}（画布:{画布来源}）",
                f"{采样器}/{调度器} {int(步数)}步 CFG {float(CFG):g}",
                f"条件:{条件模式}",
                f"参考:{'+'.join(ready) if ready else '无'}",
            ]
        )
        print(f"[{NODE_NAME}] {brief}")
        for line in notes:
            print(f"[{NODE_NAME}]   {line}")

        return (pixels,)


NODE_CLASS_MAPPINGS = {
    NODE_ID: NK_AIGC_CharacterStudioModel,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    NODE_ID: NODE_NAME,
}
