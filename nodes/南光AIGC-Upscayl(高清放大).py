# NK-AIGC-Comfyui/nodes/upscayl_node.py

import os
import sys
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageEnhance, ImageFilter

# ── 引擎路径 ──────────────────────────────────────────────
_PLUGIN_ROOT = Path(__file__).parent.parent
_ENGINE_DIR = _PLUGIN_ROOT / "resources" / "realesrgan-ncnn-vulkan"
_ENGINE_EXE = _ENGINE_DIR / ("realesrgan-ncnn-vulkan.exe" if sys.platform == "win32" else "realesrgan-ncnn-vulkan")
_MODELS_DIR = _ENGINE_DIR / "models"

# ── 模型映射：UI 显示名 → ncnn 模型名 ─────────────────────
_MODEL_MAP = {
    "realesrgan-x4plus（通用照片）": "realesrgan-x4plus",
    "realesrgan-x4plus-anime（动漫）": "realesrgan-x4plus-anime",
    "animevideov3（动漫视频）": "realesr-animevideov3-x4",   # ← 加 -x4 后缀
}


def _tensor_to_temp_png(image: torch.Tensor) -> str:
    """ComfyUI IMAGE [1,H,W,C] float 0-1 → 临时 PNG 路径。"""
    arr = (image[0].cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    pil = Image.fromarray(arr, mode="RGB")
    fd, path = tempfile.mkstemp(suffix=".png", prefix="nk_upscayl_in_")
    os.close(fd)
    pil.save(path, "PNG")
    return path


def _pre_repair(pil: Image.Image, is_video: bool = False) -> Image.Image:
    """轻量预处理。视频场景使用固定参数，避免帧间闪烁。"""
    if is_video:
        pil = ImageEnhance.Contrast(pil).enhance(1.08)
        pil = pil.filter(ImageFilter.UnsharpMask(radius=1.0, percent=100, threshold=3))
        return pil

    gray = pil.convert("L")
    std = float(np.array(gray).std())
    contrast_factor = 1.0 + min(0.25, std / 255.0 * 0.6)
    pil = ImageEnhance.Contrast(pil).enhance(contrast_factor)
    pil = pil.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=2))
    return pil


def _run_engine(input_path: str, output_path: str, model_name: str) -> None:
    """调用 realesrgan-ncnn-vulkan 执行 4× 放大。"""
    if not _ENGINE_EXE.exists():
        raise FileNotFoundError(
            f"❌ 找不到引擎可执行文件：{_ENGINE_EXE}\n"
            f"📥 请从以下地址下载 Windows 便携包：\n"
            f"   https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip\n"
            f"📂 解压后将 realesrgan-ncnn-vulkan.exe 和 models/ 文件夹放入：\n"
            f"   {_ENGINE_DIR}\n"
            f"💡 确保 models/ 与 exe 位于同一层目录。"
        )

    model_param = _MODELS_DIR / f"{model_name}.param"
    model_bin = _MODELS_DIR / f"{model_name}.bin"
    if not model_param.exists() or not model_bin.exists():
        raise FileNotFoundError(
            f"❌ 找不到模型文件：{model_name}\n"
            f"   需要：{model_param}\n"
            f"   需要：{model_bin}\n"
            f"📂 请确认 models/ 文件夹中包含上述 .param 和 .bin 文件（二者必须成对存在）。"
        )

    cmd = [
        str(_ENGINE_EXE),
        "-i", input_path,
        "-o", output_path,
        "-n", model_name,
        "-s", "4",
        "-m", str(_MODELS_DIR),
        "-t", "200",
        "-g", "0",
    ]
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"放大引擎执行失败（退出码 {completed.returncode}）：\n"
            f"STDOUT:\n{completed.stdout[-1500:]}\n"
            f"STDERR:\n{completed.stderr[-1500:]}"
        )


def _png_to_tensor(path: str) -> torch.Tensor:
    """PNG 路径 → ComfyUI IMAGE 张量 [1,H,W,3] float 0-1。"""
    pil = Image.open(path).convert("RGB")
    arr = np.array(pil).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


class NKUpscaylNode:
    """
    南光AIGC-Upscayl(高清放大)
    支持图像与视频（IMAGE 批次）双通道：模糊修复 + 4× 超高清放大。
    """

    CATEGORY = "南光AIGC/放大"
    FUNCTION = "upscale"
    RETURN_TYPES = ("IMAGE", "IMAGE")
    RETURN_NAMES = ("图像", "视频")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "提示词": (
                    "STRING",
                    {
                        "default": "high quality, sharp details, realistic texture",
                        "multiline": True,
                        "placeholder": "可选的语义描述，用于未来语义引导放大（当前版本不参与计算）",
                    },
                ),
                "模型": (list(_MODEL_MAP.keys()), {"default": "realesrgan-x4plus（通用照片）"}),
            },
            "optional": {
                "图像": ("IMAGE",),
                "视频": ("IMAGE",),
            },
        }

    def upscale(self, 提示词, 模型, 图像=None, 视频=None):
        model_name = _MODEL_MAP.get(模型, "realesrgan-x4plus")

        if 图像 is None and 视频 is None:
            raise ValueError("请至少连接「图像」或「视频」输入之一。")

        out_image = self._process_batch(图像, model_name, "图像") if 图像 is not None else None
        out_video = self._process_batch(视频, model_name, "视频") if 视频 is not None else None

        # 未连接的输出端返回占位张量，避免下游节点因 None 报错
        if out_image is None:
            out_image = torch.zeros((1, 64, 64, 3))
        if out_video is None:
            out_video = torch.zeros((1, 64, 64, 3))

        return (out_image, out_video)

    def _process_batch(self, batch: torch.Tensor, model_name: str, label: str) -> torch.Tensor:
        """逐帧处理一个 IMAGE 批次（图像 [1,H,W,C] 或视频 [N,H,W,C]）。"""
        total = int(batch.shape[0])
        is_video = total > 1 or label == "视频"
        frames = []
        for i in range(total):
            frame = batch[i:i + 1]
            frames.append(self._process_single(frame, model_name, is_video))
            if is_video:
                print(f"\r[NK-AIGC] {label} 放大进度：{i + 1}/{total}", end="", flush=True)
        if is_video and total > 0:
            print()  # 换行
        return torch.cat(frames, dim=0) if frames else torch.zeros((1, 64, 64, 3))

    def _process_single(self, image: torch.Tensor, model_name: str, is_video: bool) -> torch.Tensor:
        tmp_in = _tensor_to_temp_png(image)
        tmp_out = tempfile.mktemp(suffix=".png", prefix="nk_upscayl_out_")
        try:
            pil = Image.open(tmp_in).convert("RGB")
            pil = _pre_repair(pil, is_video=is_video)
            pil.save(tmp_in, "PNG")

            _run_engine(tmp_in, tmp_out, model_name)
            return _png_to_tensor(tmp_out)
        finally:
            for p in (tmp_in, tmp_out):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass


NODE_CLASS_MAPPINGS = {
    "NK_Upscayl": NKUpscaylNode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_Upscayl": "南光AIGC-Upscayl(高清放大)",
}