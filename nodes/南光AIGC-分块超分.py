# NK-AIGC-Comfyui/nodes/tiled_upscale.py
# 南光AIGC - 分块超分
# 8x/16x 印刷级输出的真实瓶颈是显存，不是算法：
#   · 瓦片按剩余显存自动选（256~1024px），OOM 自动折半重试；
#   · 复用 ComfyUI 自带的 comfy.utils.tiled_scale，它是带羽化权重的累加融合，
#     不是硬拼接，所以重叠区是渐变过渡而不是网格线；
#   · 可精确重采样到目标像素（接「南光AIGC-超分规格计算」的目标宽/高）。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import math

import torch
import torch.nn.functional as F

import comfy.model_management as mm
import comfy.utils

CATEGORY = "南光AIGC/图像"

重采样列表 = ["bicubic", "bilinear"]


def _resize_bhwc(img, width, height, method="bicubic"):
    """BHWC 缩放。缩小自动开 antialias，避免摩尔纹。"""
    width = max(1, int(width))
    height = max(1, int(height))
    if img.shape[2] == width and img.shape[1] == height:
        return img
    mode = method if method in ("bicubic", "bilinear", "area") else "bicubic"
    kwargs = {"antialias": True} if mode in ("bicubic", "bilinear") else {}
    x = F.interpolate(img.movedim(-1, 1), size=(height, width), mode=mode, **kwargs)
    return x.movedim(1, -1).clamp(0.0, 1.0)


def _瓦片数(w, h, tile, overlap):
    """自己算瓦片数，避免依赖 comfy.utils.get_tiled_scale_steps 的版本差异。"""
    span = max(1, tile - overlap)
    return (math.ceil(max(1, w - overlap) / span)
            * math.ceil(max(1, h - overlap) / span))


def _自动瓦片(device):
    """按当前剩余显存给一个保守的瓦片尺寸，外层 OOM 还会继续折半。"""
    try:
        free = mm.get_free_memory(device)
    except Exception:
        return 512
    gb = free / (1024 ** 3)
    if gb >= 16:
        return 1024
    if gb >= 10:
        return 768
    if gb >= 6:
        return 512
    if gb >= 3:
        return 384
    return 256


def run_tiled_upscale(upscale_model, image, auto_tile=True, tile_size=768, overlap=32,
                      target_width=0, target_height=0, resample="bicubic"):
    """执行分块超分，返回 BHWC float32 张量。"""
    # 新版 ComfyUI 的 UPSCALE_MODEL 带一个 patcher（CoreModelPatcher），
    # 显存归它管；老版本没有，退回直接 .to(device) 的写法。两条路都支持。
    patcher = getattr(upscale_model, "patcher", None)
    device = getattr(patcher, "load_device", None) or mm.get_torch_device()

    scale = float(getattr(upscale_model, "scale", 4.0))
    tile = _自动瓦片(device) if auto_tile else int(tile_size)
    overlap = max(1, min(int(overlap), tile // 2))

    try:
        need = mm.module_size(upscale_model.model)
    except Exception:
        need = 0
    need += image.nelement() * image.element_size() * 1.5
    # 单张瓦片的激活占用，按瓦片面积估（系数故意保守，OOM 还有折半重试兜底）
    need += int(tile * tile * 3 * 4 * max(scale, 1.0) * 6)

    if patcher is not None:
        mm.load_models_gpu([patcher], memory_required=need, force_full_load=True)
    else:
        try:
            mm.free_memory(need, device)
        except Exception:
            pass
        upscale_model.to(device)

    print(f"[南光AIGC-分块超分] 模型 {scale:g}x，瓦片 {tile}px，"
          f"重叠 {overlap}px，批次 {image.shape[0]}")

    frames = []
    try:
        for i in range(image.shape[0]):
            single = image[i:i + 1]
            in_bchw = single.movedim(-1, -3).to(device)
            cur_tile = tile
            result = None

            while result is None:
                try:
                    steps = _瓦片数(in_bchw.shape[3], in_bchw.shape[2], cur_tile, overlap)
                    pbar = comfy.utils.ProgressBar(max(1, steps))

                    def _run(a, _m=upscale_model):
                        mm.throw_exception_if_processing_interrupted()
                        with torch.no_grad():
                            return _m(a)

                    result = comfy.utils.tiled_scale(
                        in_bchw, _run,
                        tile_x=cur_tile, tile_y=cur_tile,
                        overlap=overlap,
                        upscale_amount=scale,
                        output_device="cpu",
                        pbar=pbar,
                    )
                except mm.OOM_EXCEPTION:
                    cur_tile //= 2
                    mm.soft_empty_cache()
                    if cur_tile < 128:
                        raise
                    print(f"[南光AIGC-分块超分] 显存不足，瓦片降到 {cur_tile}px 重试")

            out = result.movedim(-3, -1).clamp(0.0, 1.0)

            tw, th = int(target_width), int(target_height)
            if tw > 0 and th > 0 and (out.shape[2] != tw or out.shape[1] != th):
                # 目标比模型输出还大很多时，多出来的部分全靠插值，只是把文件变大
                extra = tw / max(1, out.shape[2])
                if extra > 1.6:
                    print(f"[南光AIGC-分块超分] 注意：目标是模型输出的 {extra:.1f} 倍，"
                          f"这部分是 {resample} 插值补的，细节不会增加。"
                          f"要真实倍率请再接一个「分块超分」。")
                need_gb = tw * th * 3 * 4 * 2 / (1024 ** 3)
                avail_gb = 0.0
                try:
                    import psutil
                    avail_gb = psutil.virtual_memory().available / (1024 ** 3)
                except Exception:
                    avail_gb = 0.0
                if avail_gb and need_gb > avail_gb * 0.9:
                    print(f"[南光AIGC-分块超分] 警告：重采样到 {tw}x{th} 需要约 "
                          f"{need_gb:.1f}GiB 内存，当前可用只有 {avail_gb:.1f}GiB，"
                          f"很可能失败。请把「放大倍率 / 成品长边」调小，或接 16GB 以上的内存。")
                # 中小图放 GPU 上重采样快很多；超大图留 CPU，免得刚腾出的显存又被吃掉
                if tw * th <= 40_000_000:
                    out = _resize_bhwc(out.to(device), tw, th, resample).cpu()
                else:
                    out = _resize_bhwc(out, tw, th, resample)
                print(f"[南光AIGC-分块超分] 第 {i + 1} 帧重采样到 {tw}x{th}")

            frames.append(out.contiguous())
            del in_bchw, result
            mm.soft_empty_cache()
    finally:
        if patcher is None:
            # 老版本没有 patcher 管显存，自己归还
            upscale_model.cpu()
        mm.soft_empty_cache()

    return torch.cat(frames, dim=0)


class NK_AIGC_TiledUpScale:
    """南光AIGC-分块超分"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "超分模型": ("UPSCALE_MODEL",),
                "图像": ("IMAGE",),
                "自动瓦片": ("BOOLEAN", {"default": True,
                                     "tooltip": "按剩余显存自动选择瓦片大小，建议保持开启"}),
                "瓦片大小": ("INT", {
                    "default": 768, "min": 128, "max": 2048, "step": 64,
                    "tooltip": "关闭自动时生效。越大越快，越容易爆显存",
                }),
                "重叠像素": ("INT", {
                    "default": 32, "min": 8, "max": 256, "step": 8,
                    "tooltip": "接缝有网格纹就加到 64 / 96",
                }),
                "目标宽": ("INT", {
                    "default": 0, "min": 0, "max": 32768, "step": 8,
                    "tooltip": "0 = 用模型原生倍率；接「规格计算」的目标宽更准",
                }),
                "目标高": ("INT", {"default": 0, "min": 0, "max": 32768, "step": 8}),
                "重采样方式": (重采样列表, {"default": "bicubic"}),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "upscale"
    CATEGORY = CATEGORY
    DESCRIPTION = "分块运行超分模型，显存友好，可精确缩放到目标像素"

    def upscale(self, 超分模型, 图像, 自动瓦片, 瓦片大小, 重叠像素,
                目标宽, 目标高, 重采样方式):
        out = run_tiled_upscale(超分模型, 图像, 自动瓦片, 瓦片大小, 重叠像素,
                                目标宽, 目标高, 重采样方式)
        return (out,)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_TiledUpScale": NK_AIGC_TiledUpScale,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_TiledUpScale": "南光AIGC-分块超分",
}
