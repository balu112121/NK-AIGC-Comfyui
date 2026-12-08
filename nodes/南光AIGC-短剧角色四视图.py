# -*- coding: utf-8 -*-
"""
南光AIGC - 短剧角色四视图节点
NK-AIGC-Comfyui 插件子节点

功能说明：
    基于 Qwen-Image 2.1 的多图编辑能力，输入「角色人像图」+「构图/姿势参考图」，
    生成保持角色不变的完整四视图（正面 / 侧面 / 背面 / 头部特写）。

    模型、CLIP、VAE 全部内置在节点内部，通过文件名下拉框选择，
    无需在外部搭建任何节点（无需 CheckpointLoader / UNETLoader / CLIPLoader / VAELoader）。
    另可选配 LoRA 模型与强度，同时作用于 UNet 与 CLIP，便于微调画风与角色特征。

    内部流程（严格对齐官方 TextEncodeQwenImage21 的多图编辑机制）：
        1. 加载角色图与构图参考图；
        2. 内部加载 UNet / CLIP / VAE；
        3. 把两张参考图分别 VAE 编码为 reference_latents；
        4. 参考图同时作为 vision token 喂给 CLIP（多模态文本编码）；
        5. 用空 latent 从零采样生成（不是拼接底图重绘）；
        6. VAE 解码输出四视图。

    针对 Qwen-Image 2.1 Edit（i2i 多图编辑）优化：
        - CLIP 类型 qwen_image
        - CFG 建议 1.0，采样器 euler / simple
"""

import math

import torch
import numpy as np

import comfy.samplers
import comfy.model_management
import comfy.sd
import comfy.utils
import folder_paths
import node_helpers

# 节点类别（严格遵循规范）
CATEGORY = "南光AIGC/短剧"


def _file_list(*folders):
    """列出指定模型目录下的文件名（去重排序）。"""
    files = []
    for folder in folders:
        try:
            files.extend(folder_paths.get_filename_list(folder))
        except Exception:
            pass
    return sorted(set(files))


def _to_tensor(image):
    """将任意输入图像统一转换为 [B, H, W, C] 的 torch.Tensor（float32，0~1）。"""
    if image is None:
        return None
    if isinstance(image, np.ndarray):
        image = torch.from_numpy(image.copy())
    if not isinstance(image, torch.Tensor):
        raise TypeError("输入图像类型不支持，期望 IMAGE / numpy / torch.Tensor")

    if image.dim() == 3:
        image = image.unsqueeze(0)
    elif image.dim() != 4:
        raise ValueError(f"输入图像维度异常：{image.dim()}")

    if image.dtype != torch.float32:
        image = image.float()
    if image.max() > 1.5:
        image = image / 255.0
    image = image.clamp(0.0, 1.0)

    # ComfyUI 的 IMAGE 是 [B, H, W, C]；若传入 [B, C, H, W] 则转回
    if image.shape[1] == 3 or image.shape[1] == 4:
        if image.shape[1] < image.shape[3]:
            image = image.permute(0, 2, 3, 1)

    return image


class NKAIGCCharacterTurnaround:
    """南光AIGC - 短剧角色四视图节点（模型/CLIP/VAE 全内置，多图编辑）。"""

    @classmethod
    def INPUT_TYPES(cls):
        unet_files = _file_list("diffusion_models", "checkpoints") or ["未找到模型文件"]
        clip_files = _file_list("text_encoders", "clip") or ["未找到模型文件"]
        vae_files = _file_list("vae") or ["未找到模型文件"]
        lora_files = _file_list("loras")
        lora_options = ["不加载（无）"] + lora_files

        if hasattr(comfy.sd, "CLIPType"):
            clip_types = [m.name.lower() for m in comfy.sd.CLIPType]
        else:
            clip_types = ["stable_diffusion", "stable_cascade", "sd3", "flux", "qwen_image"]
        default_clip_type = "qwen_image" if "qwen_image" in clip_types else clip_types[0]

        return {
            "required": {
                "unet模型": (unet_files,),
                "clip模型": (clip_files,),
                "clip类型": (clip_types, {"default": default_clip_type}),
                "vae模型": (vae_files,),
                "lora模型": (lora_options,),
                "lora强度": ("FLOAT", {
                    "default": 1.0,
                    "min": -100.0,
                    "max": 100.0,
                    "step": 0.01,
                    "tooltip": "LoRA 应用强度，0 表示不生效，1.0 为原始强度",
                }),
                "角色人像图": ("IMAGE",),
                "构图参考图": ("IMAGE",),
                "构图参考方式": (["仅构图（弱化素体，推荐）", "完整参考（保留构图材质）"], {
                    "default": "仅构图（弱化素体，推荐）",
                }),
                "正向提示词": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "留空则使用内置默认正向提示词",
                }),
                "负向提示词": ("STRING", {
                    "default": "",
                    "multiline": True,
                    "placeholder": "留空则使用内置默认负向提示词",
                }),
                "画布宽度": ("INT", {
                    "default": 1024,
                    "min": 256,
                    "max": 4096,
                    "step": 64,
                }),
                "画布高度": ("INT", {
                    "default": 1024,
                    "min": 256,
                    "max": 4096,
                    "step": 64,
                }),
                "采样步数": ("INT", {
                    "default": 20,
                    "min": 1,
                    "max": 10000,
                    "step": 1,
                }),
                "CFG": ("FLOAT", {
                    "default": 1.0,
                    "min": 0.0,
                    "max": 100.0,
                    "step": 0.1,
                }),
                "采样器": (comfy.samplers.KSampler.SAMPLERS,),
                "调度器": (comfy.samplers.KSampler.SCHEDULERS,),
                "种子": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 0xFFFFFFFFFFFFFFFF,
                }),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("角色四视图",)
    FUNCTION = "generate"
    CATEGORY = CATEGORY
    OUTPUT_NODE = False

    # 内置默认提示词（用户留空时使用）
    # 与构图参考图布局一致：① 头肩特写 ② 全身正面 ③ 全身侧面 ④ 全身背面
    _POSITIVE_DEFAULT = (
        "character turnaround sheet, four panels side by side, same character, "
        "panel 1: head and shoulders close-up bust portrait, face and upper torso only, "
        "panel 2: full body front view, "
        "panel 3: full body side view, "
        "panel 4: full body back view, "
        "consistent face and outfit, clean white background, "
        "high quality, photorealistic"
    )
    _NEGATIVE_DEFAULT = (
        "low quality, blurry, deformed, bad anatomy, extra limbs, "
        "missing limbs, inconsistent character, different faces, watermark"
    )

    # 指令式多图编辑前缀：明确两张参考图的分工
    # 图1 = 角色来源（写实服装/肤色/面部），图2 = 仅构图骨架（忽略其素体材质）
    _INSTRUCTION_PREFIX = (
        "The first reference image is the character: keep its exact face, "
        "hairstyle, outfit, skin tone and clothing. "
        "The second reference image is ONLY a layout guide: use its four-view "
        "composition and poses, but IGNORE its plain gray mannequin material. "
        "CRITICAL layout rule: the FIRST (leftmost) panel is a HEAD AND SHOULDERS "
        "CLOSE-UP portrait (only the head, face and upper torso, NOT a full body); "
        "the OTHER THREE panels are full-body front, side and back views. "
        "Do NOT turn the first panel into another full-body view. "
        "Redraw every view as a photorealistic clothed character matching the "
        "first image, not a gray mannequin. "
    )

    # ------------------------------------------------------------------
    # 模型加载
    # ------------------------------------------------------------------
    def _load_models(self, unet_name, clip_name, clip_type, vae_name):
        unet_path = None
        for folder in ("diffusion_models", "checkpoints"):
            p = folder_paths.get_full_path(folder, unet_name)
            if p:
                unet_path = p
                break
        if not unet_path:
            raise RuntimeError(f"[南光AIGC] 找不到 UNet 模型文件：{unet_name}")

        clip_path = None
        for folder in ("text_encoders", "clip"):
            p = folder_paths.get_full_path(folder, clip_name)
            if p:
                clip_path = p
                break
        if not clip_path:
            raise RuntimeError(f"[南光AIGC] 找不到 CLIP 模型文件：{clip_name}")

        vae_path = folder_paths.get_full_path("vae", vae_name)
        if not vae_path:
            raise RuntimeError(f"[南光AIGC] 找不到 VAE 模型文件：{vae_name}")

        # UNet / diffusion model
        model = None
        if hasattr(comfy.sd, "load_diffusion_model"):
            try:
                model = comfy.sd.load_diffusion_model(unet_path)
            except Exception:
                model = None
        if model is None:
            model = comfy.sd.load_unet(unet_path)

        # CLIP（文本编码器）
        clip_type_enum = comfy.sd.CLIPType.STABLE_DIFFUSION
        if hasattr(comfy.sd, "CLIPType"):
            for member in comfy.sd.CLIPType:
                if member.name.lower() == clip_type.lower():
                    clip_type_enum = member
                    break

        try:
            clip = comfy.sd.load_clip(ckpt_paths=[clip_path], clip_type=clip_type_enum)
        except TypeError:
            try:
                clip = comfy.sd.load_clip([clip_path], type=clip_type_enum)
            except Exception:
                clip = comfy.sd.load_clip([clip_path])

        # VAE
        vae_sd = comfy.utils.load_torch_file(vae_path, safe_load=True)
        vae = comfy.sd.VAE(sd=vae_sd)

        return model, clip, vae

    # ------------------------------------------------------------------
    # LoRA 加载与应用
    # ------------------------------------------------------------------
    def _apply_lora(self, model, clip, lora_name, lora_strength):
        """把选定的 LoRA 应用到 model 与 clip。强度为 0 或未选择时原样返回。"""
        if not lora_name or lora_name in ("不加载（无）", "未找到模型文件"):
            return model, clip
        lora_strength = float(lora_strength)
        if lora_strength == 0.0:
            return model, clip
        lora_path = folder_paths.get_full_path("loras", lora_name)
        if not lora_path:
            raise RuntimeError(f"[南光AIGC] 找不到 LoRA 模型文件：{lora_name}")

        lora_sd = comfy.utils.load_torch_file(lora_path, safe_load=True)
        model_lora, clip_lora = comfy.sd.load_lora_for_models(
            model, clip, lora_sd, lora_strength, lora_strength
        )
        return model_lora, clip_lora

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def generate(self, unet模型, clip模型, clip类型, vae模型, lora模型, lora强度,
                 角色人像图, 构图参考图, 构图参考方式, 正向提示词, 负向提示词,
                 画布宽度, 画布高度,
                 采样步数, CFG, 采样器, 调度器, 种子):
        # 1. 统一输入为 tensor
        portrait = _to_tensor(角色人像图)
        pose = _to_tensor(构图参考图)

        # 2. 加载模型 / CLIP / VAE（全内置）
        model, clip, vae = self._load_models(unet模型, clip模型, clip类型, vae模型)
        # 应用 LoRA（同时作用于 model 与 clip）
        model, clip = self._apply_lora(model, clip, lora模型, lora强度)
        comfy.model_management.load_models_gpu([model])
        device = model.load_device

        # 3. 把两张参考图分别处理为 vision 输入 + reference_latents
        #    对齐官方 TextEncodeQwenImage21 的多图编辑机制
        ref_images = [portrait, pose]
        images_vl = []
        ref_latents = []
        # 「仅构图」模式：构图参考图只做 vision 参考，不注入它的 latent，
        # 避免素体/灰白人偶的材质被 VAE latent 焊进结果
        inject_pose_latent = (构图参考方式 == "完整参考（保留构图材质）")

        target_area = int(画布宽度 * 画布高度)
        latent_w, latent_h = 画布宽度, 画布高度

        for idx, image in enumerate(ref_images):
            if image is None:
                continue
            samples = image[:1].to(device).movedim(-1, 1)  # [1,C,H,W]
            # 按画布面积等比缩放，并对齐到 32 的倍数（vision tower 要求）
            ratio = samples.shape[3] / samples.shape[2]
            w32 = round(math.sqrt(target_area * ratio) / 32) * 32
            h32 = round(math.sqrt(target_area / ratio) / 32) * 32
            w32, h32 = max(32, w32), max(32, h32)

            if (w32, h32) == (samples.shape[3], samples.shape[2]):
                s = image[:1]
            else:
                s = comfy.utils.common_upscale(samples, w32, h32, "lanczos", "disabled").movedim(1, -1)

            # vision tower 输入：RGB（alpha 融合到白底）
            rgb = s[:, :, :, :3]
            if s.shape[-1] > 3:
                rgb = rgb * s[:, :, :, 3:] + (1.0 - s[:, :, :, 3:])
            images_vl.append(rgb)

            # VAE latent：保留四通道
            # idx=0 是角色图（始终注入）；idx=1 是构图图（按模式决定是否注入）
            if idx == 0 or inject_pose_latent:
                ref_latents.append(vae.encode(s))

        if not images_vl:
            raise ValueError("至少需要提供「角色人像图」或「构图参考图」其中一个输入")

        # 4. 文本提示词（用户填写优先，留空则回退内置默认）
        positive_text = (正向提示词 or "").strip() or self._POSITIVE_DEFAULT
        negative_text = (负向提示词 or "").strip() or self._NEGATIVE_DEFAULT

        # 当有两张参考图时，注入「角色分工」指令前缀，弱化构图图的素体材质
        if len(images_vl) >= 2:
            positive_text = self._INSTRUCTION_PREFIX + positive_text

        # 5. 多模态 CLIP 编码（把参考图作为 vision token 喂给文本编码器）
        keep_vision = len(ref_latents) == 0
        positive_cond = clip.encode_from_tokens_scheduled(
            clip.tokenize(positive_text, images=images_vl, keep_vision=keep_vision, prevent_empty_text=True)
        )
        negative_cond = clip.encode_from_tokens_scheduled(
            clip.tokenize(negative_text, images=images_vl, keep_vision=keep_vision, prevent_empty_text=True)
        )
        if len(ref_latents) > 0:
            positive_cond = node_helpers.conditioning_set_values(
                positive_cond, {"reference_latents": ref_latents}, append=True
            )
            negative_cond = node_helpers.conditioning_set_values(
                negative_cond, {"reference_latents": ref_latents}, append=True
            )

        # 6. 空 latent 从零生成（不是拼接底图重绘）
        latent_h = latent_h // 16
        latent_w = latent_w // 16
        latent_image = torch.zeros(
            [1, 64, latent_h, latent_w],
            device=comfy.model_management.intermediate_device(),
        )

        # 7. 采样
        steps = max(1, int(采样步数))
        seed_val = int(种子)

        generator = torch.Generator(device="cpu").manual_seed(seed_val)
        noise = torch.randn(
            latent_image.shape,
            dtype=latent_image.dtype,
            layout=latent_image.layout,
            generator=generator,
            device="cpu",
        ).to(latent_image.device)

        sampler = comfy.samplers.KSampler(
            model,
            steps=steps,
            device=device,
            sampler=采样器,
            scheduler=调度器,
            denoise=1.0,
        )

        samples = sampler.sample(
            noise,
            positive_cond,
            negative_cond,
            cfg=CFG,
            latent_image=latent_image,
            seed=seed_val,
        )

        # 8. VAE 解码
        result = vae.decode(samples)
        if result.ndim == 5:
            result = result[:, 0, :, :, :]
        if result.shape[-1] > 3:
            result = result[..., :3]
        result = result.clamp(0.0, 1.0)

        # 9. 返回
        return (result,)


NODE_CLASS_MAPPINGS = {
    "NKAIGCCharacterTurnaround": NKAIGCCharacterTurnaround,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NKAIGCCharacterTurnaround": "南光AIGC-短剧角色四视图",
}
