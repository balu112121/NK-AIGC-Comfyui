# NK-AIGC-Comfyui/nodes/upscale_plan.py
# 南光AIGC - 超分规格计算
# 把「成品印 60cm / 300dpi」翻译成「输出多少像素、要放大几倍」。
# 输出的目标宽/目标高直接接到「南光AIGC-分块超分」，最终像素是算出来的，不用手填。
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import math

CATEGORY = "南光AIGC/图像"

计算方式列表 = ["按长边厘米", "按长边像素", "按倍率"]


def compute_target(src_h, src_w, mode, long_edge_cm, dpi, long_edge_px, scale,
                   max_pass_scale=4.0):
    """纯计算，返回 dict。"""
    src_h, src_w = int(src_h), int(src_w)
    src_long = max(src_h, src_w)

    if mode == "按倍率":
        total = float(scale)
        basis = f"{scale:g}x"
    elif mode == "按长边像素":
        total = float(long_edge_px) / max(1, src_long)
        basis = f"长边 {long_edge_px}px"
    else:
        target_px = float(long_edge_cm) / 2.54 * float(dpi)
        total = target_px / max(1, src_long)
        basis = f"{long_edge_cm:g}cm @ {dpi}dpi"

    out_w = max(1, int(round(src_w * total)))
    out_h = max(1, int(round(src_h * total)))

    passes = 1
    if max_pass_scale > 1.0 and total > max_pass_scale:
        passes = int(math.ceil(math.log(total) / math.log(max_pass_scale)))

    info = (f"{src_w}x{src_h} -> {out_w}x{out_h}（{basis}，总 {total:.2f}x，"
            f"约 {out_w * out_h / 1e6:.1f}MP，建议 {passes} 级）")
    return {
        "width": out_w,
        "height": out_h,
        "total": round(total, 4),
        "passes": passes,
        "info": info,
    }


class NK_AIGC_UpScalePlan:
    """南光AIGC-超分规格计算"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE",),
                "计算方式": (计算方式列表, {
                    "default": "按长边厘米",
                    "tooltip": "厘米+DPI 适合印刷交付；倍率适合严格 8x/16x",
                }),
                "成品长边": ("FLOAT", {
                    "default": 60.0, "min": 1.0, "max": 500.0, "step": 0.5,
                    "tooltip": "成品长边尺寸（厘米）",
                }),
                "输出DPI": ("INT", {
                    "default": 300, "min": 72, "max": 1200, "step": 1,
                    "tooltip": "画册 300，大幅写真 240",
                }),
                "长边像素": ("INT", {
                    "default": 8000, "min": 512, "max": 32768, "step": 128,
                    "tooltip": "计算方式选「按长边像素」时生效",
                }),
                "放大倍率": ("FLOAT", {
                    "default": 8.0, "min": 1.0, "max": 16.0, "step": 0.5,
                    "tooltip": "计算方式选「按倍率」时生效",
                }),
                "单级倍率": ("FLOAT", {
                    "default": 4.0, "min": 1.0, "max": 8.0, "step": 0.5,
                    "tooltip": "超分模型的原生倍率（4x 模型填 4），用于估算要串几级",
                }),
            }
        }

    RETURN_TYPES = ("INT", "INT", "FLOAT", "INT", "STRING")
    RETURN_NAMES = ("目标宽", "目标高", "总倍率", "建议级数", "规格说明")
    FUNCTION = "plan"
    CATEGORY = CATEGORY
    DESCRIPTION = "计算印刷级超分的目标像素与所需倍率"

    def plan(self, 图像, 计算方式, 成品长边, 输出DPI, 长边像素, 放大倍率, 单级倍率):
        r = compute_target(图像.shape[1], 图像.shape[2], 计算方式, 成品长边, 输出DPI,
                           长边像素, 放大倍率, 单级倍率)
        print(f"[南光AIGC-超分规格计算] {r['info']}")
        return (r["width"], r["height"], r["total"], r["passes"], r["info"])


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_UpScalePlan": NK_AIGC_UpScalePlan,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_UpScalePlan": "南光AIGC-超分规格计算",
}
