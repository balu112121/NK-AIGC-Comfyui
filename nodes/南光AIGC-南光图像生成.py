# -*- coding: utf-8 -*-
import os
import random
import torch
import numpy as np
from PIL import Image

import folder_paths
import comfy.sd
import comfy.utils
import comfy.model_management
import comfy.samplers

def _file_list(*folders: str) -> list[str]:
    files: list[str] = []
    for folder in folders:
        try:
            files.extend(folder_paths.get_filename_list(folder))
        except Exception:
            pass
    return sorted(set(files))

_ASPECT_MAP = {
    "1:1":  (1.0, 1.0), "4:3":  (4.0, 3.0), "3:4":  (3.0, 4.0),
    "16:9": (16.0, 9.0), "9:16": (9.0, 16.0), "3:2":  (3.0, 2.0), "2:3":  (2.0, 3.0),
}

_MEGA_MAP = {"0.5MP": 500_000, "1MP": 1_000_000, "1.5MP": 1_500_000, "2MP": 2_000_000, "4MP": 4_000_000}

def _calc_size(aspect_ratio: str, megapixels: str) -> tuple[int, int]:
    rw, rh = _ASPECT_MAP.get(aspect_ratio, (1.0, 1.0))
    total = _MEGA_MAP.get(megapixels, 1_000_000)
    k = (total / (rw * rh)) ** 0.5
    width = max(64, int(round(rw * k / 16.0)) * 16)
    height = max(64, int(round(rh * k / 16.0)) * 16)
    return width, height

class NK_AIGC_NanGuangImageGeneration:
    CATEGORY = "南光AIGC/短剧"
    RETURN_TYPES = ("IMAGE", "LATENT", "STRING", "DICT")
    RETURN_NAMES = ("图像", "Latent", "保存路径", "配置信息")
    FUNCTION = "generate"
    OUTPUT_NODE = False

    def __init__(self):
        self._last_seed: int | None = None

    @classmethod
    def INPUT_TYPES(cls):
        unet_files = _file_list("diffusion_models", "checkpoints") or ["未找到模型文件"]
        clip_files = _file_list("text_encoders", "clip") or ["未找到模型文件"]
        vae_files = _file_list("vae") or ["未找到模型文件"]
        lora_files = ["无"] + _file_list("loras")

        if hasattr(comfy.sd, "CLIPType"):
            clip_types = [member.name.lower() for member in comfy.sd.CLIPType]
        else:
            clip_types = ["stable_diffusion", "stable_cascade", "sd3", "flux"]

        return {
            "required": {
                "unet_name": (unet_files,),
                "clip_name": (clip_files,),
                "clip_type": (clip_types, {"default": "qwen_image" if "qwen_image" in clip_types else clip_types[0]}),
                "vae_name": (vae_files,),
                "latent_dim": (["自动判断", "4维 (标准图像)", "5维 (Krea2/Wan视频)"], {"default": "自动判断"}),
                "lora_name": (lora_files,),
                "lora_strength": ("FLOAT", {"default": 1.0, "min": -10.0, "max": 10.0, "step": 0.01}),
                "steps": ("INT", {"default": 25, "min": 1, "max": 10000, "step": 1}),
                "cfg": ("FLOAT", {"default": 5.0, "min": 0.0, "max": 100.0, "step": 0.1}),
                "sampler_name": (comfy.samplers.KSampler.SAMPLERS,),
                "scheduler": (comfy.samplers.KSampler.SCHEDULERS,),
                "positive": ("STRING", {"multiline": True, "default": "masterpiece, best quality, 8k"}),
                "negative": ("STRING", {"multiline": True, "default": "low quality, worst quality, blurry"}),
                "denoise": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.01}),
                "aspect_ratio": (list(_ASPECT_MAP.keys()),),
                "megapixels": (list(_MEGA_MAP.keys()),),
                "filename_prefix": ("STRING", {"default": "南光AIGC"}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 0xffffffffffffffff, "control_after_generate": True}),
                "seed_control": (["固定", "递增", "递减", "随机"],),
            }
            # 彻底移除 optional，后端不再接收任何图片
        }

    def _load_models(self, unet_name, clip_name, clip_type, vae_name, lora_name, lora_strength):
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

        model = None
        if hasattr(comfy.sd, "load_diffusion_model"):
            try:
                model = comfy.sd.load_diffusion_model(unet_path)
            except Exception:
                model = None
        if model is None:
            model = comfy.sd.load_unet(unet_path)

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

        vae_sd = comfy.utils.load_torch_file(vae_path, safe_load=True)
        vae = comfy.sd.VAE(sd=vae_sd)

        lora_applied = "无"
        if lora_name and lora_name != "无":
            lora_path = folder_paths.get_full_path("loras", lora_name)
            if not lora_path:
                raise RuntimeError(f"[南光AIGC] 找不到 LoRA 文件：{lora_name}")
            lora_sd = comfy.utils.load_torch_file(lora_path, safe_load=True)
            new_model, new_clip = comfy.sd.load_lora_for_models(
                model, clip, lora_sd, lora_strength, lora_strength
            )
            model = new_model if new_model is not None else model
            clip = new_clip if new_clip is not None else clip
            lora_applied = lora_name

        return model, clip, vae, lora_applied

    def _resolve_seed(self, seed: int, seed_control: str) -> int:
        limit = 0xffffffffffffffff
        if self._last_seed is None:
            self._last_seed = seed
        if seed_control == "随机":
            eff = random.randint(0, limit)
        elif seed_control == "递增":
            eff = (self._last_seed + 1) % limit
        elif seed_control == "递减":
            eff = (self._last_seed - 1) % limit
        else:
            eff = seed
        self._last_seed = eff
        return eff

    def generate(self, unet_name, clip_name, clip_type, vae_name, latent_dim,
                 lora_name, lora_strength, steps, cfg,
                 sampler_name, scheduler,
                 positive, negative, denoise,
                 aspect_ratio, megapixels, filename_prefix,
                 seed, seed_control):

        width, height = _calc_size(aspect_ratio, megapixels)
        seed = self._resolve_seed(int(seed), seed_control)
        positive = (positive or "").strip()
        negative = (negative or "").strip()

        model, clip, vae, lora_applied = self._load_models(
            unet_name, clip_name, clip_type, vae_name, lora_name, lora_strength
        )
        comfy.model_management.load_models_gpu([model])

        try:
            if hasattr(clip, "encode_from_tokens_scheduled"):
                pos_tokens = clip.tokenize(positive if positive else "masterpiece, best quality")
                positive_cond = clip.encode_from_tokens_scheduled(pos_tokens)
                neg_tokens = clip.tokenize(negative if negative else "low quality, worst quality")
                negative_cond = clip.encode_from_tokens_scheduled(neg_tokens)
            else:
                positive_cond = clip.encode(positive if positive else "masterpiece, best quality")
                negative_cond = clip.encode(negative if negative else "low quality, worst quality")
        except Exception:
            positive_cond = clip.encode(positive)
            negative_cond = clip.encode(negative)

        # 纯文生图潜空间
        black_img = torch.zeros((1, height, width, 3), dtype=torch.float32, device="cpu")
        raw_latent = vae.encode(black_img)
        actual_denoise = 1.0

        if isinstance(raw_latent, dict):
            raw_latent = raw_latent["samples"]

        if latent_dim == "4维 (标准图像)":
            if raw_latent.ndim == 5:
                raw_latent = raw_latent.squeeze(2)
            latent_image = raw_latent
        elif latent_dim == "5维 (Krea2/Wan视频)":
            if raw_latent.ndim == 4:
                raw_latent = raw_latent.unsqueeze(2)
            latent_image = raw_latent
        else:
            latent_image = raw_latent

        if not hasattr(latent_image, "is_nested"):
            try:
                latent_image.is_nested = False
            except Exception:
                pass

        generator = torch.Generator(device="cpu").manual_seed(seed)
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
            device=model.load_device,
            sampler=sampler_name,
            scheduler=scheduler,
            denoise=actual_denoise
        )
        
        samples = sampler.sample(
            noise, 
            positive_cond, 
            negative_cond, 
            cfg=cfg,
            latent_image=latent_image, 
            seed=seed
        )

        latent_out = {"samples": samples}
        image_tensor = vae.decode(samples)

        if image_tensor.ndim == 5:
            if image_tensor.shape[1] > 3 and image_tensor.shape[2] == 1:
                image_tensor = image_tensor.squeeze(2)
            else:
                image_tensor = image_tensor[:, 0, :, :, :]

        output_dir = folder_paths.get_output_directory()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, output_dir
        )
        img_np = (255.0 * image_tensor[0].cpu().numpy()).clip(0, 255).astype(np.uint8)
        pil_img = Image.fromarray(img_np)
        save_name = f"{filename}_{counter:05}_.png"
        save_path = os.path.join(full_output_folder, save_name)
        pil_img.save(save_path, format="PNG")

        config = {
            "节点": "南光AIGC-南光图像生成",
            "分类": self.CATEGORY,
            "unet_name": unet_name,
            "clip_name": clip_name,
            "clip_type": clip_type,
            "vae_name": vae_name,
            "latent_dim": latent_dim,
            "lora_name": lora_applied,
            "lora_strength": lora_strength if lora_applied != "无" else 0.0,
            "steps": steps,
            "cfg": cfg,
            "sampler_name": sampler_name,
            "scheduler": scheduler,
            "positive": positive,
            "negative": negative,
            "aspect_ratio": aspect_ratio,
            "megapixels": megapixels,
            "width": width,
            "height": height,
            "filename_prefix": filename_prefix,
            "seed": seed,
            "seed_control": seed_control,
            "mode": "文生图",
            "denoise": actual_denoise,
            "save_path": save_path,
        }

        print(f"\033[92m[南光AIGC]\033[0m 南光图像生成完成 → {save_path}（{width}x{height}, seed={seed}）")

        return (image_tensor, latent_out, save_path, config)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_NanGuangImageGeneration": NK_AIGC_NanGuangImageGeneration,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_NanGuangImageGeneration": "南光AIGC-南光图像生成",
}