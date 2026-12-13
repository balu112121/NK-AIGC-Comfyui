# -*- coding: utf-8 -*-
"""
NK-AIGC-Comfyui / nodes
南光AIGC - 移除背景(RMBG3.0 + 严格键控)

两种抠图方式：
    1. 严格键控（纯色背景）—— 面向线稿/CAD 户型图/图标/logo/白底产品图。
       检测画面主色作为背景色，按「每像素与背景色的最大通道色差」反解 alpha：
           白纸 → 0（完全透明）  中间灰 → 中间 alpha（保留抗锯齿）  墨黑 → 1
       再用 color-to-alpha 反混合还原前景本色，深色/彩色底上不会出现白边。
       纯 CPU 张量运算，秒级完成，不加载任何模型。
    2. RMBG3 模型 —— 面向自然图像（人像/宠物/商品实拍/复杂边缘）。
       管线与 ComfyUI 官方「Remove Background: RMBG 3.0」模板一致：
        TextEncodeFibo2 固定灰度 alpha 指令 + 输入图 vision token
        -> reference_latents 注入正反条件
        -> 空 latent 4 步蒸馏采样（euler / simple，CFG 1.0）
        -> FLUX.2 VAE 解码得到 8bit 灰度软遮罩（白=前景，黑=背景）

    「自动(推荐)」按主色覆盖率与前景细长程度自动选择：
        主色覆盖 ≥78%，或覆盖 ≥55% 且前景是细线 → 严格键控；否则走模型。

输入：图像（IMAGE）
输出：无背景图像（RGBA IMAGE，可直接由 SaveImage 存为透明 PNG）
      遮罩（MASK，白=前景）

注意：
    RMBG 3.0 权重为 CC BY-NC 4.0，商业使用需向 BRIA 取得授权。
"""

import time
import zlib

import numpy as np
import torch
import torch.nn.functional as F

import comfy.model_management
import comfy.samplers
import comfy.sd
import comfy.text_encoders.fibo2
import comfy.utils
import folder_paths
import node_helpers

# 节点类别（严格遵循规范）
CATEGORY = "南光AIGC/电商"

# 官方模板的固定抠图指令：改动后模型可能返回彩色图而不是灰度 alpha matte
DEFAULT_INSTRUCTION = (
    '{"edit_instruction": "Generate a detailed grayscale alpha matte. '
    'Map the opaque foreground to white and the background to black. '
    'Produce soft, anti-aliased grayscale gradients at the edges of the '
    'subject to represent fine details and transparency."}'
)

MODES = ["自动(推荐)", "严格键控(纯色背景)", "RMBG3模型(复杂图像)"]
SCOPES = ["全部背景", "仅画布外部"]

# 主色覆盖率 ≥ 该值：判定为「纯色背景」图
FLAT_COVERAGE = 0.78
# 主色覆盖率 ≥ 该值且前景细长：判定为「线稿类」图
LOOSE_COVERAGE = 0.55
# 前景细长程度（面积 / 5px 膨胀面积）≤ 该值：视为线稿/细线结构
THIN_RATIO = 0.62


# ----------------------------------------------------------------------
# 通用小工具
# ----------------------------------------------------------------------
def _file_list(*folders):
    """列出指定模型目录下的文件名（去重排序）。"""
    files = []
    for folder in folders:
        try:
            files.extend(folder_paths.get_filename_list(folder))
        except Exception:
            pass
    return sorted(set(files))


def _preferred(files, keywords):
    """把 RMBG3 / Qwen3-VL-4B / FLUX.2 VAE 等对应用户首选模型排到前面。"""
    return sorted(
        files,
        key=lambda name: (
            0 if any(k in name.lower() for k in keywords) else 1,
            name,
        ),
    )


def _to_tensor(image):
    """统一输入为 [B, H, W, C] float32 张量（0~1）。"""
    if image is None:
        raise ValueError("请输入图像")
    if not isinstance(image, torch.Tensor):
        image = torch.as_tensor(image)
    if image.dim() == 3:
        image = image.unsqueeze(0)
    elif image.dim() != 4:
        raise ValueError(f"输入图像维度异常：{image.dim()}，期望 [B,H,W,C]")
    if image.dtype != torch.float32:
        image = image.float()
    if image.max() > 1.5:
        image = image / 255.0
    return image.clamp(0.0, 1.0)


def _hex_color(color):
    """[3] 张量 → #RRGGBB 字符串，便于日志核对。"""
    values = (color.reshape(-1, 3)[0].detach().cpu() * 255.0).round().clamp(0, 255)
    return "#" + "".join(f"{int(v):02X}" for v in values)


# ----------------------------------------------------------------------
# 严格键控：背景检测 / alpha 反解 / 反混合
# ----------------------------------------------------------------------
def _background_analysis(rgb):
    """
    找画面主色（纯色背景）并给出每像素与主色的最大通道色差。

    rgb: [1,H,W,3] float 0~1
    返回 (bg [1,1,1,3], coverage float, dist [1,H,W])
    """
    flat = rgb.reshape(-1, 3)
    quant = (flat * 255.0).clamp(0.0, 255.0).to(torch.int32) >> 3  # 32 级量化
    key = (quant[:, 0] * 1024 + quant[:, 1] * 32 + quant[:, 2]).to(torch.int64)
    hist = torch.bincount(key, minlength=32 * 32 * 32)
    top = int(torch.argmax(hist).item())
    selected = flat[key == top]
    if selected.shape[0] == 0:
        selected = flat
    bg = torch.median(selected, dim=0).values.clamp(0.0, 1.0).view(1, 1, 1, 3)
    dist = (rgb - bg).abs().amax(dim=-1)
    coverage = float((dist < 0.02).float().mean().item())
    return bg, coverage, dist


def _key_alpha(rgb, bg, tolerance):
    """
    按色差反解 alpha（color-to-alpha 的归一化版本）。

    白色背景 + 黑色线条时：
        纸面   d≈0.00 → alpha 0
        浅灰线 d≈0.23 → alpha 0.23（保留抗锯齿）
        墨黑线 d≈0.97 → alpha 1
    归一化基准 k 取前景色差的 98 分位，自动适配彩色线稿/非黑前景。
    """
    tol = max(1e-4, float(tolerance))
    dist = (rgb - bg).abs().amax(dim=-1)
    foreground = dist > tol
    if bool(foreground.any()):
        sample = dist[foreground].flatten()
        # quantile 对大张量有限制，超限时降采样估基准
        if sample.numel() > 8_000_000:
            step = max(1, sample.numel() // 8_000_000)
            sample = sample[::step]
        k = float(torch.quantile(sample, 0.98).item())
    else:
        k = 1.0
    k = max(k, tol + 1e-3)
    alpha = ((dist - tol) / (k - tol)).clamp(0.0, 1.0)
    return alpha, dist, k


def _unpremultiply(rgb, alpha, bg, strength=1.0):
    """
    反混合：C = a*F + (1-a)*B  =>  F = (C-(1-a)*B)/a
    把渗进线条边缘的背景色（白雾/灰雾）还原掉，合成到深色或彩色底上不出白边。
    半透明像素才反解；a≈1 时 F≈C，不做改动。
    """
    s = float(strength)
    if s <= 0.0:
        return rgb
    a = alpha.unsqueeze(-1).clamp(0.0, 1.0)
    # 极低 alpha 处反解会放大噪声，抬高下限并只在可观 alpha 处生效
    safe = a.clamp_min(0.08)
    bg3 = bg.view(1, 1, 1, 3).to(rgb.dtype)
    foreground = ((rgb - (1.0 - safe) * bg3) / safe).clamp(0.0, 1.0)
    weight = ((a >= 0.02).to(rgb.dtype)) * s
    return (rgb + (foreground - rgb) * weight).clamp(0.0, 1.0)


# ----------------------------------------------------------------------
# 遮罩几何：连通域 / 碎点 / 收缩羽化
# ----------------------------------------------------------------------
def _foreground_thinness(matte):
    """
    前景细长程度 = 前景面积 / 5px 膨胀后面积。
    1~2px 线稿约 0.45~0.55，实心块（logo 主体/人像）约 0.9 以上。
    matte: [1,H,W] 0/1 量级
    """
    m = (matte > 0.5).float().unsqueeze(1)
    if float(m.sum()) <= 0.0:
        return 1.0
    dilated = F.max_pool2d(m, 5, stride=1, padding=2)
    return float(m.sum() / dilated.sum().clamp_min(1e-6))


def _border_connected(mask):
    """mask: [1,1,H,W] bool；返回与画布边缘连通的区域。"""
    m = mask.to(torch.bool)
    height, width = int(m.shape[-2]), int(m.shape[-1])

    # 首选 OpenCV floodFill（精确、毫秒级）
    try:
        import cv2

        # 背景=0、非背景=255；用 128 回填「与画布边缘连通的背景」，避免与 255 混淆
        arr = (~m[0, 0].cpu().numpy()).astype(np.uint8) * 255
        padded = np.zeros((height + 2, width + 2), np.uint8)
        padded[1:-1, 1:-1] = arr
        cv2.floodFill(padded, np.zeros((height + 4, width + 4), np.uint8), (0, 0), 128)
        out = torch.from_numpy(padded[1:-1, 1:-1] == 128)
        return out.to(m.device).view(1, 1, height, width)
    except Exception:
        pass

    # 次选 scipy 连通域
    try:
        from scipy import ndimage

        labels, count = ndimage.label(m[0, 0].cpu().numpy())
        if count == 0:
            return torch.zeros_like(m)
        border = np.concatenate(
            [labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]]
        )
        keep = np.unique(border[border > 0])
        out = np.isin(labels, keep)
        return torch.from_numpy(out).to(m.device).view(1, 1, height, width)
    except Exception:
        pass

    # 兜底：沿 4 邻域逐圈膨胀（1px/次）
    seed = torch.zeros_like(m)
    seed[..., 0, :] = m[..., 0, :]
    seed[..., -1, :] = m[..., -1, :]
    seed[..., :, 0] = m[..., :, 0]
    seed[..., :, -1] = m[..., :, -1]
    for _ in range(height + width):
        grown = (F.max_pool2d(seed.float(), 3, stride=1, padding=1) > 0.5) & m
        if bool(torch.equal(grown, seed)):
            break
        seed = grown
    return seed


def _remove_specks(matte, min_pixels):
    """去掉面积小于 min_pixels 的孤立前景碎点（纸张噪点/模型毛刺）。"""
    min_pixels = int(min_pixels)
    if min_pixels <= 0:
        return matte
    solid = matte > 0.5
    if not bool(solid.any()):
        return matte
    height, width = int(matte.shape[1]), int(matte.shape[2])
    try:
        import cv2

        num, labels, stats, _ = cv2.connectedComponentsWithStats(
            solid[0].cpu().numpy().astype(np.uint8), 8
        )
        small = [i for i in range(1, num) if stats[i, cv2.CC_STAT_AREA] < min_pixels]
        if small:
            lab = torch.from_numpy(labels).to(matte.device).view(1, height, width)
            kill = torch.zeros_like(solid)
            for i in small:
                kill |= lab == i
            matte = matte.masked_fill(kill, 0.0)
        return matte
    except Exception:
        pass
    try:
        from scipy import ndimage

        labels, count = ndimage.label(solid[0].cpu().numpy())
        if count == 0:
            return matte
        areas = np.bincount(labels.reshape(-1), minlength=count + 1)
        small = [i for i in range(1, count + 1) if areas[i] < min_pixels]
        if small:
            lab = torch.from_numpy(labels).to(matte.device).view(1, height, width)
            kill = torch.zeros_like(solid)
            for i in small:
                kill |= lab == i
            matte = matte.masked_fill(kill, 0.0)
        return matte
    except Exception:
        print("[南光AIGC] 缺少 cv2/scipy，「碎点清理」已跳过")
        return matte


def _parse_background_color(text):
    """解析手动背景色：'自动检测' / '#RRGGBB' / 'r,g,b'（0~1 或 0~255）。"""
    if text is None:
        return None
    value = str(text).strip()
    if not value or value.lower() in ("自动检测", "auto", "none"):
        return None
    try:
        if "," in value:
            parts = [float(x.strip()) for x in value.split(",")[:3]]
        else:
            hex_value = value.lstrip("#")
            if len(hex_value) == 3:
                parts = [int(c * 2, 16) / 255.0 for c in hex_value]
            elif len(hex_value) == 6:
                parts = [int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
            else:
                return None
        if len(parts) != 3 or any(not 0.0 <= p <= 255.0 for p in parts):
            return None
        if max(parts) > 1.0:
            parts = [p / 255.0 for p in parts]
        return torch.tensor(parts, dtype=torch.float32).view(1, 1, 1, 3)
    except Exception:
        return None


def _estimate_background_color(rgb, matte):
    """
    从低 alpha 的边缘像素估计背景色。
    rgb: [1,H,W,3]；matte: [1,H,W]，白=前景。
    """
    height, width = matte.shape[1], matte.shape[2]
    border_width = max(2, int(min(height, width) * 0.03))

    border = torch.zeros_like(matte, dtype=torch.bool)
    border[:, :border_width, :] = True
    border[:, -border_width:, :] = True
    border[:, :, :border_width] = True
    border[:, :, -border_width:] = True

    selected = border & (matte < 0.10)
    if int(selected.sum()) >= 16:
        samples = rgb[selected]
    else:
        # 边缘找不到足够背景时，取全图 alpha 最低的 0.5% 像素
        flat_alpha = matte.reshape(-1)
        count = min(flat_alpha.numel(), max(32, int(flat_alpha.numel() * 0.005)))
        indices = torch.topk(flat_alpha, count, largest=False).indices
        samples = rgb.reshape(-1, 3)[indices]

    color = torch.median(samples, dim=0).values.clamp(0.0, 1.0)
    return color.view(1, 1, 1, 3)


def _decontaminate(rgb, matte, background, strength):
    """
    去除溢色（两阶段）：

    阶段 1 - alpha 反解：C = a*F + (1-a)*B  =>  F = (C-(1-a)*B)/a
        只对半透明像素有效；a≈1 时 F≈C，无法处理不透明边缘的渗色。

    阶段 2 - 边缘 despill（关键）：蓝/绿幕会把背景色渗进不透明边缘像素
        （a≈1），阶段 1 对它们无效。这里沿背景色「主导通道」削掉超出
        其它通道均值的部分，把渗进来的蓝/绿去掉。只作用于 alpha 边界带，
        避免误伤衣服等前景自身的同类颜色。

    rgb: [1,H,W,3]；matte: [1,H,W]；background: [1,1,1,3]
    """
    s = float(strength)
    if s <= 0.0:
        return rgb

    alpha = matte.unsqueeze(-1).clamp(0.0, 1.0)
    bg = background.view(1, 1, 1, 3).to(rgb.dtype)

    # 阶段 1：alpha 反解（半透明像素）
    # 只在低 alpha 时反解，且限制单通道变化幅度，避免过冲成补色
    safe_alpha = alpha.clamp_min(0.10)
    foreground = (rgb - (1.0 - alpha) * bg) / safe_alpha
    foreground = foreground.clamp(0.0, 1.0)
    corrected = (rgb + (foreground - rgb) * s).clamp(0.0, 1.0)
    # 半透明权重：alpha 越接近 1 越不干预（那里交给阶段 2 despill）
    w1 = (1.0 - alpha).clamp(0.0, 1.0) * s
    out = (rgb + (corrected - rgb) * w1).clamp(0.0, 1.0)

    # 阶段 2：边界带 despill
    bg_flat = bg.reshape(-1)
    # 近中性背景（白/灰/黑）没有色偏，跳过 despill
    if float(bg_flat.max() - bg_flat.min()) < 0.10:
        return out

    height, width = matte.shape[1], matte.shape[2]
    radius = max(2, int(min(height, width) * 0.004))
    kernel = 2 * radius + 1
    a4 = matte.unsqueeze(1)  # [1,1,H,W]
    dilated = torch.nn.functional.max_pool2d(a4, kernel, stride=1, padding=radius)
    eroded = 1.0 - torch.nn.functional.max_pool2d(1.0 - a4, kernel, stride=1, padding=radius)
    # 边界环 ∩ 有前景成分（alpha>0.02），不处理纯背景透明像素
    edge = (((dilated - eroded) > 0.0) & (matte > 0.02)).to(rgb.dtype).permute(0, 2, 3, 1)  # [1,H,W,1]

    # 背景色主导通道（蓝幕=B，绿幕=G）
    peak = int(torch.argmax(bg_flat).item())
    others = [i for i in range(3) if i != peak]
    pk = out[..., peak:peak + 1].clone()
    o1 = out[..., others[0]:others[0] + 1].clone()
    o2 = out[..., others[1]:others[1] + 1].clone()
    neutral = (o1 + o2) * 0.5
    spill = (pk - neutral).clamp_min(0.0)  # 主导通道超出其它通道均值的部分
    amount = spill * edge * s

    # 只削减主导通道，不补回其它通道，避免把蓝边变成黄边
    out[..., peak:peak + 1] = (pk - amount).clamp(0.0, 1.0)
    return out.clamp(0.0, 1.0)


def _erode_matte(matte, pixels):
    """向内收缩遮罩若干像素，去掉残留的背景色边。"""
    pixels = int(pixels)
    if pixels <= 0:
        return matte
    inverse = (1.0 - matte).unsqueeze(1)  # [1,1,H,W]
    kernel = 2 * pixels + 1
    dilated = torch.nn.functional.max_pool2d(
        inverse, kernel_size=kernel, stride=1, padding=pixels
    )
    return (1.0 - dilated).squeeze(1).clamp(0.0, 1.0)


def _gaussian_blur_2d(x, radius, sigma):
    """对 [1,1,H,W] 张量做可分离高斯模糊。"""
    radius = int(radius)
    if radius <= 0:
        return x
    sigma = max(0.5, float(sigma))
    coords = torch.arange(-radius, radius + 1, dtype=x.dtype, device=x.device)
    kernel = torch.exp(-(coords ** 2) / (2.0 * sigma ** 2))
    kernel = kernel / kernel.sum()
    # 水平
    kx = kernel.view(1, 1, 1, -1)
    blurred = torch.nn.functional.conv2d(x, kx, padding=(radius, 0))
    # 垂直
    ky = kernel.view(1, 1, -1, 1)
    blurred = torch.nn.functional.conv2d(blurred, ky, padding=(0, radius))
    return blurred


def _feather_inward(matte, radius):
    """
    向内羽化：先高斯模糊让边缘柔和，再用收缩后的遮罩限制范围，
    使羽化只在前景内侧发生，绝不向外扩散到刚切掉的蓝边区域。
    matte: [1,H,W]，白=前景；radius 为羽化半径（像素）。
    """
    radius = int(radius)
    if radius <= 0:
        return matte
    m = matte.unsqueeze(1)  # [1,1,H,W]
    sigma = max(0.5, radius * 0.5)
    blurred = _gaussian_blur_2d(m, radius, sigma)
    # 关键：用原遮罩裁剪，羽化后 alpha 不超过原遮罩，不向外扩散
    return (blurred * m).squeeze(1).clamp(0.0, 1.0)


def _shape_alpha(matte, erode_pixels, feather_pixels):
    """
    边缘收缩 + 向内羽化。细线/线稿自动保护：
    1~2px 的线条被收缩 2px 会直接消失，因此线稿强制忽略收缩、羽化不超过 1。
    """
    erode_pixels = max(0, int(erode_pixels))
    feather_pixels = max(0, int(feather_pixels))
    if erode_pixels == 0 and feather_pixels == 0:
        return matte

    thin = _foreground_thinness(matte)
    if thin <= THIN_RATIO:
        if erode_pixels > 0 or feather_pixels > 0:
            print(
                f"[南光AIGC] 前景为细线结构（细长比 {thin:.2f}），"
                f"已忽略「边缘收缩={erode_pixels} / 边缘羽化={feather_pixels}」："
                "1~2px 的线条会被切没或被羽化冲淡"
            )
        erode_pixels = 0
        feather_pixels = 0

    shaped = _erode_matte(matte, erode_pixels)
    return _feather_inward(shaped, feather_pixels)


class NKAIGCRMBG3RemoveBackground:
    """南光AIGC - 移除背景(RMBG3.0)：图像进，透明 PNG 图像 + 遮罩出。"""

    @classmethod
    def INPUT_TYPES(cls):
        unet_files = _preferred(
            _file_list("diffusion_models", "unet"), ("rmbg3", "rmbg-3")
        ) or ["未找到模型文件"]
        clip_files = _preferred(
            _file_list("text_encoders", "clip"), ("qwen3vl_4b", "rmbg")
        ) or ["未找到模型文件"]
        vae_files = _preferred(
            _file_list("vae"), ("flux2", "flux.2")
        ) or ["未找到模型文件"]

        return {
            "required": {
                "unet模型": (unet_files, {
                    "tooltip": "RMBG-3.0 主扩散模型，放在 models/diffusion_models"
                               "（严格键控模式不加载模型，可不填）",
                }),
                "clip模型": (clip_files, {
                    "tooltip": "Qwen3-VL-4B 文本编码器，放在 models/text_encoders",
                }),
                "vae模型": (vae_files, {
                    "tooltip": "FLUX.2 VAE，放在 models/vae",
                }),
                "图像": ("IMAGE", {
                    "tooltip": "待抠图图像，支持批量；输出白色前景的软 alpha 遮罩",
                }),
                "抠图指令": ("STRING", {
                    "default": DEFAULT_INSTRUCTION,
                    "multiline": True,
                    "tooltip": "留空使用官方固定灰度 matte 指令；改动可能出彩色图",
                }),
                "工作像素上限": ("FLOAT", {
                    "default": 4.0,
                    "min": 0.25,
                    "max": 16.0,
                    "step": 0.25,
                    "tooltip": "模型模式下推理时最多处理的像素数（百万）；大图会先缩小、遮罩再放大回原尺寸",
                }),
                "采样步数": ("INT", {
                    "default": 4,
                    "min": 1,
                    "max": 100,
                    "step": 1,
                    "tooltip": "蒸馏模型推荐 4 步",
                }),
                "CFG": ("FLOAT", {
                    "default": 1.0,
                    "min": 0.0,
                    "max": 10.0,
                    "step": 0.1,
                    "round": 0.01,
                    "tooltip": "模型无引导蒸馏，保持 1.0；过高会损失透明度细节",
                }),
                "种子": ("INT", {
                    "default": 42,
                    "min": 0,
                    "max": 0xFFFFFFFFFFFFFFFF,
                    "control_after_generate": True,
                }),
                "去溢色": ("BOOLEAN", {
                    "default": True,
                    "label_on": "开启",
                    "label_off": "关闭",
                    "tooltip": "键控模式=背景色反混合（去白雾/白边）；模型模式=去蓝绿幕溢色",
                }),
                "溢色强度": ("FLOAT", {
                    "default": 1.0,
                    "min": 0.0,
                    "max": 1.0,
                    "step": 0.05,
                    "tooltip": "1.0 为完全去除；边缘若出现过冲可下调",
                }),
                "背景色": ("STRING", {
                    "default": "自动检测",
                    "tooltip": "自动检测，或手动填写 #RRGGBB / r,g,b（0~1 或 0~255）",
                }),
                "边缘收缩": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 16,
                    "step": 1,
                    "tooltip": "向内收缩遮罩 0~N 像素，把带蓝边的最外圈切掉；细线/线稿会自动忽略收缩",
                }),
                "边缘羽化": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 16,
                    "step": 1,
                    "tooltip": "收缩后对边缘向内羽化 0~N 像素，柔化切边且绝不向外扩散带回蓝边；建议先收缩 2~3 再羽化 2~4",
                }),
                "抠图模式": (MODES, {
                    "default": "自动(推荐)",
                    "tooltip": "自动：主色覆盖≥78%（或≥55% 且前景是细线）走严格键控，否则走 RMBG3 模型。"
                               "线稿/户型图/图标/白底图选「严格键控」，人像实拍选「RMBG3模型」",
                }),
                "背景容差": ("FLOAT", {
                    "default": 0.035,
                    "min": 0.005,
                    "max": 0.30,
                    "step": 0.005,
                    "tooltip": "与背景色差低于此值的像素直接判为背景（=1 全透明）。"
                               "背景有噪点/轻微渐变时调大（0.05~0.08），背景很干净时调小（0.02）",
                }),
                "移除范围": (SCOPES, {
                    "default": "全部背景",
                    "tooltip": "全部背景：画面里所有背景色都变透明（推荐，成品可任意换底）。"
                               "仅画布外部：只删与画布边缘连通的背景，墙体内部仍留白",
                }),
                "碎点清理": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 65536,
                    "step": 1,
                    "tooltip": "删除面积小于 N 像素的孤立前景碎点（背景噪点/模型毛刺）；0=关闭。"
                               "线稿常含细小标记（尺寸斜线/文字点/短撇），建议 0~4，设太大（如 8）会把它们一起删掉",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("无背景图像", "遮罩")
    FUNCTION = "remove_background"
    CATEGORY = CATEGORY
    OUTPUT_NODE = False
    DESCRIPTION = (
        "两种抠图方式：严格键控（纯色背景/线稿/白底图，秒级、背景绝对清零）"
        "与 RMBG3 生成式模型（人像/实拍复杂边缘）。"
        "内部完成背景色检测、alpha 反解与反混合，输出 RGBA 透明图像 + 灰度软遮罩。"
    )

    # ------------------------------------------------------------------
    # 模型装载（与官方 UNETLoader / CLIPLoader / VAELoader 保持一致）
    # ------------------------------------------------------------------
    def _load_models(self, unet_name, clip_name, vae_name):
        placeholder = ("未找到模型文件", "None", "无", "")
        if unet_name in placeholder:
            raise RuntimeError(
                "[南光AIGC] 未找到 RMBG-3.0 UNet，请先把 rmbg3_*.safetensors 放入 models/diffusion_models"
                "；或改用「严格键控(纯色背景)」模式（无需模型）"
            )
        if clip_name in placeholder:
            raise RuntimeError("[南光AIGC] 未找到 Qwen3-VL-4B，请先把 qwen3vl_4b_*.safetensors 放入 models/text_encoders")
        if vae_name in placeholder:
            raise RuntimeError("[南光AIGC] 未找到 FLUX.2 VAE，请先把 flux2-vae.safetensors 放入 models/vae")

        unet_path = None
        for folder in ("diffusion_models", "unet"):
            path = folder_paths.get_full_path(folder, unet_name)
            if path:
                unet_path = path
                break
        if not unet_path:
            raise RuntimeError(f"[南光AIGC] 找不到 UNet 模型文件：{unet_name}")

        clip_path = None
        for folder in ("text_encoders", "clip"):
            path = folder_paths.get_full_path(folder, clip_name)
            if path:
                clip_path = path
                break
        if not clip_path:
            raise RuntimeError(f"[南光AIGC] 找不到 CLIP 模型文件：{clip_name}")

        vae_path = folder_paths.get_full_path("vae", vae_name)
        if not vae_path:
            raise RuntimeError(f"[南光AIGC] 找不到 VAE 模型文件：{vae_name}")

        # UNET：与 UNETLoader 的 weight_dtype=default 等价
        model = comfy.sd.load_diffusion_model(unet_path, model_options={})

        # CLIP：Fibo2 架构，必须用 fibo2 类型
        clip_type = getattr(comfy.sd.CLIPType, "FIBO2", comfy.sd.CLIPType.STABLE_DIFFUSION)
        clip = comfy.sd.load_clip(
            ckpt_paths=[clip_path],
            embedding_directory=folder_paths.get_folder_paths("embeddings"),
            clip_type=clip_type,
            model_options={},
        )

        # VAE：FLUX.2 VAE 负责把 matte latent 解码回图像空间
        # 与官方 VAELoader 一致，保留 safetensors 元数据（VAE 配置可能写在里面）
        vae_sd, vae_metadata = comfy.utils.load_torch_file(vae_path, return_metadata=True)
        vae = comfy.sd.VAE(sd=vae_sd, metadata=vae_metadata)
        vae.throw_exception_if_invalid()

        return model, clip, vae

    # ------------------------------------------------------------------
    # 严格键控（纯色背景）
    # ------------------------------------------------------------------
    def _key_one(self, rgb, tolerance, scope, specks, erode, feather,
                 decontaminate, spill_strength, bg_override):
        """单张键控抠图：返回 (rgba, matte)。"""
        bg, coverage, dist = _background_analysis(rgb)
        if bg_override is not None:
            bg = bg_override.to(bg.device, bg.dtype)

        alpha, dist, _ = _key_alpha(rgb, bg, tolerance)

        if scope == "仅画布外部":
            bg_like = dist < float(tolerance)                      # [1,H,W]
            outer = _border_connected(bg_like.unsqueeze(1)).squeeze(1)  # [1,H,W]
            inside_paper = (~outer) & bg_like
            alpha = torch.where(inside_paper, torch.ones_like(alpha), alpha)

        alpha = _remove_specks(alpha, specks)
        alpha = _shape_alpha(alpha, erode, feather)

        if decontaminate and float(spill_strength) > 0.0:
            rgb = _unpremultiply(rgb, alpha, bg, spill_strength)

        foreground_ratio = float((alpha > 0.5).float().mean().item())
        return rgb, alpha, bg, coverage, foreground_ratio

    # ------------------------------------------------------------------
    # RMBG3 模型
    # ------------------------------------------------------------------
    def _model_one(self, original, model, clip, vae, instruction, steps, cfg, seed,
                   max_pixels, decontaminate, spill_strength, bg_override,
                   erode, feather, specks):
        """单张模型抠图：返回 (rgba, matte)。"""
        h0, w0 = int(original.shape[1]), int(original.shape[2])

        # 1. 工作分辨率：大图等比缩小到像素预算内，并对齐 16 像素（latent 网格）
        scale = min(1.0, (max_pixels / float(h0 * w0)) ** 0.5)
        work_w = max(16, int(round(w0 * scale / 16)) * 16)
        work_h = max(16, int(round(h0 * scale / 16)) * 16)

        if (work_w, work_h) == (w0, h0):
            work = original[..., :3]
        else:
            work = comfy.utils.common_upscale(
                original[..., :3].movedim(-1, 1),
                work_w, work_h, "lanczos", "center",
            ).movedim(1, -1)

        # 2. Fibo2 指令编码：图作为 vision token，同时作为 reference_latents
        tokens = clip.tokenize(instruction, images=[work])
        positive = clip.encode_from_tokens_scheduled(tokens)
        # 空 negative 会被 Fibo2Tokenizer 映射为训练时的 null caption
        negative = clip.encode_from_tokens_scheduled(clip.tokenize(""))

        ref_latents = [vae.encode(work)]
        positive = node_helpers.conditioning_set_values(
            positive, {"reference_latents": ref_latents}, append=True
        )
        negative = node_helpers.conditioning_set_values(
            negative, {"reference_latents": ref_latents}, append=True
        )

        # 3. 空 latent 从零采样：RMBG3 是 4 步蒸馏的 flow-matching DiT
        latent_channels = int(getattr(vae, "latent_channels", 128) or 128)
        latent = torch.zeros(
            [1, latent_channels, work_h // 16, work_w // 16],
            device=comfy.model_management.intermediate_device(),
        )
        generator = torch.Generator(device="cpu").manual_seed(int(seed))
        noise = torch.randn(
            latent.shape,
            dtype=latent.dtype,
            layout=latent.layout,
            generator=generator,
            device="cpu",
        ).to(latent.device)

        sampler = comfy.samplers.KSampler(
            model,
            steps=max(1, int(steps)),
            device=model.load_device,
            sampler="euler",
            scheduler="simple",
            denoise=1.0,
        )
        samples = sampler.sample(
            noise, positive, negative,
            cfg=float(cfg), latent_image=latent, seed=int(seed),
        )

        # 4. VAE 解码灰度 matte，并还原到原图尺寸
        decoded = vae.decode(samples)
        if decoded.ndim == 5:
            decoded = decoded[:, 0, :, :, :]
        matte_work = decoded[..., 0].clamp(0.0, 1.0)  # [1,h,w] 白=前景

        if (w0, h0) == (work_w, work_h):
            matte = matte_work
        else:
            matte = comfy.utils.common_upscale(
                matte_work.unsqueeze(1), w0, h0, "lanczos", "center"
            ).squeeze(1).clamp(0.0, 1.0)

        # 5. 碎点清理 + 边缘收缩 + 向内羽化 + 去溢色
        matte = _remove_specks(matte, specks)
        matte = _shape_alpha(matte, erode, feather)

        rgb = original[..., :3]
        if decontaminate and float(spill_strength) > 0.0:
            background = bg_override
            if background is None:
                background = _estimate_background_color(rgb, matte)
            background = background.to(device=rgb.device, dtype=rgb.dtype)
            rgb = _decontaminate(rgb, matte, background, spill_strength)

        return rgb, matte

    # ------------------------------------------------------------------
    # 推理
    # ------------------------------------------------------------------
    def remove_background(self, unet模型, clip模型, vae模型, 图像,
                          抠图指令=DEFAULT_INSTRUCTION,
                          工作像素上限=4.0,
                          采样步数=4, CFG=1.0, 种子=42,
                          去溢色=True, 溢色强度=1.0,
                          背景色="自动检测", 边缘收缩=0, 边缘羽化=0,
                          抠图模式="自动(推荐)", 背景容差=0.035,
                          移除范围="全部背景", 碎点清理=0):
        images = _to_tensor(图像)
        if images.shape[0] == 0:
            raise ValueError("输入图像批次为空")

        mode = str(抠图模式 or MODES[0])
        if mode not in MODES:
            mode = MODES[0]
        scope = str(移除范围 or SCOPES[0])
        if scope not in SCOPES:
            scope = SCOPES[0]
        tolerance = float(背景容差)
        specks = int(碎点清理)
        instruction = (抠图指令 or "").strip() or DEFAULT_INSTRUCTION
        max_pixels = max(0.25, float(工作像素上限)) * 1_000_000.0

        manual_bg = _parse_background_color(背景色)

        model = clip = vae = None
        out_images = []
        out_masks = []
        started = time.time()

        for index in range(images.shape[0]):
            source = images[index:index + 1]
            original = source[..., :3].clamp(0.0, 1.0)
            input_alpha = source[..., 3] if source.shape[-1] == 4 else None

            # 自动判定：先做背景分析（键控模式也要用，代价极低）
            probe_bg, coverage, probe_dist = _background_analysis(original)
            thin = _foreground_thinness((probe_dist > tolerance).float())

            if mode == MODES[1]:
                use_key = True
            elif mode == MODES[2]:
                use_key = False
            else:
                use_key = coverage >= FLAT_COVERAGE or (
                    coverage >= LOOSE_COVERAGE and thin <= THIN_RATIO
                )

            t0 = time.time()
            if use_key:
                rgb, matte, bg, used_coverage, fg_ratio = self._key_one(
                    original, tolerance, scope, specks, 边缘收缩, 边缘羽化,
                    去溢色, 溢色强度,
                    manual_bg if manual_bg is not None else None,
                )
                print(
                    f"[南光AIGC] 严格键控 · 背景色 {_hex_color(bg)} · "
                    f"主色覆盖 {used_coverage:.1%} · 前景 {fg_ratio:.1%} · "
                    f"{time.time() - t0:.2f}s"
                )
            else:
                if model is None:
                    model, clip, vae = self._load_models(unet模型, clip模型, vae模型)
                    comfy.model_management.load_models_gpu([model])
                rgb, matte = self._model_one(
                    original, model, clip, vae, instruction, 采样步数, CFG,
                    种子 + index, max_pixels, 去溢色, 溢色强度, manual_bg,
                    边缘收缩, 边缘羽化, specks,
                )
                print(
                    f"[南光AIGC] RMBG3 模型 · 主色覆盖 {coverage:.1%} · "
                    f"细长比 {thin:.2f} · {time.time() - t0:.1f}s"
                )
                if coverage >= FLAT_COVERAGE:
                    print(
                        "[南光AIGC] 提示：本图是纯色背景，模型输出可能残留纸面；"
                        "建议把「抠图模式」改为「严格键控(纯色背景)」"
                    )

            if input_alpha is not None:
                matte = (matte * input_alpha).clamp(0.0, 1.0)

            rgba = torch.cat((rgb, matte.unsqueeze(-1)), dim=-1)
            out_images.append(rgba)
            out_masks.append(matte)

        if len(out_images) > 1:
            print(f"[南光AIGC] 移除背景完成 · {len(out_images)} 张 · 总耗时 {time.time() - started:.2f}s")

        return (torch.cat(out_images, dim=0), torch.cat(out_masks, dim=0))


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_RMBG3_RemoveBackground": NKAIGCRMBG3RemoveBackground,
}

print("[南光AIGC] 已加载 移除背景(RMBG3.0) · 严格键控版 v2（参数含「抠图模式」）")

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_RMBG3_RemoveBackground": "南光AIGC-移除背景(RMBG3.0)",
}
