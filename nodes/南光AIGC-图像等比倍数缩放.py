import torch
import torch.nn.functional as F

class NK_AIGC_ImageScale:
    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "image": ("IMAGE",),
                "scale": ("FLOAT", {"default": 1.0, "min": 0.01, "max": 10.0, "step": 0.01, "display": "number"}),
                "enable_upscale": (["启用", "禁用"], {"default": "禁用"}),
                "enable_downscale": (["启用", "禁用"], {"default": "禁用"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "INT", "INT")
    RETURN_NAMES = ("图像", "宽度", "高度")
    FUNCTION = "scale_image"
    CATEGORY = "南光AIGC/图像"

    def scale_image(self, image, scale, enable_upscale, enable_downscale):
        B, H, W, C = image.shape

        actual_scale = 1.0
        # 判断放大逻辑
        if scale > 1.0 and enable_upscale == "启用":
            actual_scale = scale
        # 判断缩小逻辑
        elif scale < 1.0 and enable_downscale == "启用":
            actual_scale = scale

        new_W = max(1, int(W * actual_scale))
        new_H = max(1, int(H * actual_scale))

        # 如果尺寸未改变，直接返回原图
        if new_W == W and new_H == H:
            return (image, W, H)

        # ComfyUI 图像张量是 [B, H, W, C]，需要转换为 [B, C, H, W] 进行插值
        img_permuted = image.permute(0, 3, 1, 2)
        # 使用双线性插值进行缩放
        img_resized = F.interpolate(img_permuted, size=(new_H, new_W), mode="bilinear", align_corners=False)
        # 转换回 [B, H, W, C]
        img_resized = img_resized.permute(0, 2, 3, 1)

        return (img_resized, new_W, new_H)

NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ImageScale": NK_AIGC_ImageScale
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ImageScale": "南光AIGC-图像等比倍数缩放"
}