# NK-AIGC-Comfyui/nodes/print_sharpen.py
# 南光AIGC - 印刷锐化
# 屏幕上看刚好的锐度，印出来一定发软，所以印刷前要补一次 USM。
#
# 内存模型（重点）：
#   IMAGE 是 float32 BHWC，100MP 的图单帧就 1.1GB，600MP 是 6.9GB。
#   所以这里全程「分带流式」：
#     · 只开一块和原图等大的输出，绝不产生整图级临时量（老版本会同时存在
#       blur / diff / gain 三份整图副本，400MP 以上直接 OOM）；
#     · 每一带只把「本带 + 上下 halo」搬进临时的 (band+2r) 行缓冲，
#       水平/垂直两趟高斯都在这个小缓冲里做完，做完立刻写回输出、立刻释放；
#     · 上下左右边界用反射填充，和整图做卷积的结果逐像素一致，
#       带与带之间不会出现横向接缝。
#   因此峰值 ≈ 原图 1 份 + 输出 1 份 + 几百 MB 带宽缓冲。
#   跑之前会先查物理内存，不够就直接给出「差多少、怎么降」的中文提示，
#   而不是丢一句 alloc_cpu.cpp:117。
# 也可以单独拿去给任意 IMAGE 用，不必接在本包的超分后面。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import gc

import torch
import torch.nn.functional as F

CATEGORY = "南光AIGC/图像"

_GiB = 1024.0 ** 3
# 每一带允许占用的临时内存（单个缓冲的上限），再除以行宽得到每带行数
_每带预算字节 = 96 << 20


def _内存():
    """返回 (可用字节, 总字节)；没有 psutil 就返回 (None, None)。"""
    try:
        import psutil
        vm = psutil.virtual_memory()
        return int(vm.available), int(vm.total)
    except Exception:
        return None, None


def _gauss_kernel(radius):
    """一维高斯核。radius 是像素半径，sigma 按经验取 0.45*radius。"""
    r = max(1, int(round(radius)))
    sigma = max(0.3, float(radius) * 0.45)
    xs = torch.arange(-r, r + 1, dtype=torch.float32)
    k = torch.exp(-(xs ** 2) / (2.0 * sigma * sigma))
    return k / k.sum(), r


def _每带行数(w, c, elem, budget, rows_cap):
    """按内存预算算一次能处理多少行，再受用户「分块行数」上限约束。"""
    per_row = max(1, int(w) * int(c) * int(elem))
    allow = max(16, int(budget // per_row))
    return int(max(16, min(int(rows_cap), allow, 4096)))


def _流式USM(src, radius, amount, threshold, protect_highlights, rows):
    """分带流式 USM。src: BHWC float，返回同形状新张量。

    只额外持有「一块等大输出 + 每带几百 MB 缓冲」，不会整图开副本。
    """
    b, h, w, c = src.shape
    out_dtype = src.dtype
    use_f32 = src.dtype != torch.float32

    if radius < 0.5 or amount <= 0:
        return src.clone()

    k, r = _gauss_kernel(radius)
    k = k.to(device=src.device, dtype=torch.float32)
    kh = k.view(1, 1, 1, -1).repeat(c, 1, 1, 1)
    kv = k.view(1, 1, -1, 1).repeat(c, 1, 1, 1)

    out = torch.empty_like(src)

    for y0 in range(0, h, rows):
        y1 = min(h, y0 + rows)
        ya = max(0, y0 - r)          # 本带上边界（含 halo）
        yb = min(h, y1 + r)          # 本带下边界（含 halo）

        # ── 取本带 + halo 的视图，转成 conv 能吃的 float32 ──
        band = src[:, ya:yb].movedim(-1, 1)
        if use_f32 or band.dtype != torch.float32:
            band = band.to(torch.float32)

        # ── 水平方向：只 pad 左右，行数不变 ──
        if w > 1 and r > 0:
            mode = "reflect" if w > r else "replicate"
            band = F.pad(band, (r, r, 0, 0), mode=mode)
        hb = F.conv2d(band, kh, groups=c)
        del band

        # ── 垂直方向：上下各 pad r 行后再卷积，输出行数仍等于带行数 ──
        if r > 0:
            mode = "reflect" if hb.shape[2] > r else "replicate"
            hb = F.pad(hb, (0, 0, r, r), mode=mode)
            blur = F.conv2d(hb, kv, groups=c)
        else:
            blur = hb
        del hb

        # ── 只取属于本带的那几行模糊结果 ──
        shift = y0 - ya
        cur = src[:, y0:y1].movedim(-1, 1)
        if use_f32 or cur.dtype != torch.float32:
            cur = cur.to(torch.float32)
        diff = cur - blur[:, :, shift:shift + (y1 - y0)]
        del blur

        if threshold > 0:
            diff = diff * (diff.abs() > float(threshold))

        if protect_highlights > 0 and c >= 3:
            # 越亮的地方增益越小，压住白衣服 / 高光边缘的过冲白边
            luma = (0.2126 * cur[:, 0:1] + 0.7152 * cur[:, 1:2] + 0.0722 * cur[:, 2:3])
            start = max(0.0, 1.0 - float(protect_highlights))
            gain = ((1.0 - luma) / max(1e-6, 1.0 - start)).clamp_(0.0, 1.0)
            gain.mul_(float(amount))
            del luma
            res = torch.addcmul(cur, diff, gain)
            del gain
        else:
            res = torch.add(cur, diff, alpha=float(amount))
        del diff, cur

        res.clamp_(0.0, 1.0)
        if res.dtype != out_dtype:
            res = res.to(out_dtype)
        out[:, y0:y1] = res.movedim(1, -1)
        del res

    return out


def run_print_sharpen(image, radius=1.2, amount=0.6, threshold=0.0,
                      protect_highlights=0.3, chunk_rows=1024, max_side_gpu=4096):
    if amount <= 0 or radius <= 0:
        return image

    b, h, w, c = image.shape
    elem = image.element_size()
    frame_bytes = int(h) * int(w) * int(c) * int(elem)
    long_side = max(h, w)

    # ── 选设备：小图且显存够才上 GPU，其余一律 CPU 流式 ──
    device = None
    if long_side <= int(max_side_gpu):
        try:
            import comfy.model_management as mm
            dev = mm.get_torch_device()
            if mm.get_free_memory(dev) > frame_bytes * 2.5:
                device = dev
        except Exception:
            device = None
    why = f"GPU({device})" if device is not None else "CPU 流式"

    rows = _每带行数(w, c, elem, _每带预算字节, chunk_rows)
    band_bytes = rows * w * c * 4

    # ── 开算前先算总账：原图 1 份 + 输出 1 份 + 6 个带宽缓冲 ──
    need = frame_bytes * 2 + band_bytes * 6
    avail, total = _内存()
    msg = (f"[南光AIGC-印刷锐化] {w}x{h}（{w * h / 1e6:.1f}MP，"
           f"单帧 {frame_bytes / _GiB:.2f}GiB）| {why} | 每带 {rows} 行 | "
           f"预计峰值 {need / _GiB:.1f}GiB")
    if avail is not None:
        msg += f" | 当前可用 {avail / _GiB:.1f}GiB"
    print(msg)

    if device is None and avail is not None and need > avail * 0.9:
        total_gb = (total or 0) / _GiB
        raise RuntimeError(
            f"内存不够，先别算。这张图 {w}x{h}（{w * h / 1e6:.1f}MP）单帧就要 "
            f"{frame_bytes / _GiB:.2f}GiB，流式锐化最少也要 ≈{need / _GiB:.1f}GiB"
            f"（原图 1 份 + 输出 1 份），本机可用只有 {avail / _GiB:.1f}GiB"
            f"（物理内存 {total_gb:.1f}GiB）。\n"
            f"这不是节点写得不好，是 float32 图像本身就这么大。三条路任选：\n"
            f"  1) 改规格：60cm@300dpi 只需要长边 7087px（约 4x）。把「计算方式」"
            f"改成「按长边厘米」并填 60，「放大倍率」不用管，输出会是 ~5315x7087；\n"
            f"  2) 降倍率：真要 8x（10752x14336）就把「放大倍率」改成 8，"
            f"峰值约 {10752 * 14336 * 3 * 4 * 2 / _GiB:.1f}GiB，本机勉强能跑；\n"
            f"  3) 一定要 16x（616MP）：得 64GB 内存的机器，或分段出图后期拼。"
        )

    frames = []
    for i in range(b):
        frame = image[i:i + 1]
        work = frame.to(device) if device is not None else frame
        out = _流式USM(work, radius, amount, threshold, protect_highlights, rows)
        frames.append(out.cpu() if device is not None else out)
        del work, out, frame
        gc.collect()

    return frames[0] if len(frames) == 1 else torch.cat(frames, dim=0)


class NK_AIGC_PrintSharpen:
    """南光AIGC-印刷锐化"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                "半径": ("FLOAT", {
                    "default": 1.2, "min": 0.2, "max": 8.0, "step": 0.1,
                    "tooltip": "8000px 级建议 1.0~1.6，小图 0.6~1.0",
                }),
                "强度": ("FLOAT", {
                    "default": 0.6, "min": 0.0, "max": 3.0, "step": 0.05,
                    "tooltip": "印刷 0.4~0.8；填 0 等于关闭锐化",
                }),
                "阈值": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 0.2, "step": 0.005,
                    "tooltip": "抬高可只锐化边缘，避开天空/背景噪点",
                }),
                "高光保护": ("FLOAT", {
                    "default": 0.3, "min": 0.0, "max": 1.0, "step": 0.05,
                    "tooltip": "防止白衣服、高光边缘过冲出白边",
                }),
                "分块行数": ("INT", {
                    "default": 1024, "min": 128, "max": 8192, "step": 128,
                    "tooltip": "每带最多处理多少行；内存紧就调小，实际值还会按可用内存自动压",
                }),
                "GPU最大边长": ("INT", {
                    "default": 4096, "min": 512, "max": 16384, "step": 256,
                    "tooltip": "长边不超过该值且显存够时才用 GPU，否则走 CPU 流式",
                }),
            }
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "sharpen"
    CATEGORY = CATEGORY
    DESCRIPTION = "分带流式 USM 锐化，带高光保护，峰值内存只有原图 2 份"

    def sharpen(self, 图像, 半径, 强度, 阈值, 高光保护, 分块行数, GPU最大边长):
        return (run_print_sharpen(图像, 半径, 强度, 阈值, 高光保护,
                                  分块行数, GPU最大边长),)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_PrintSharpen": NK_AIGC_PrintSharpen,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_PrintSharpen": "南光AIGC-印刷锐化",
}
