# NK-AIGC-Comfyui/nodes/image_resolution_calculator.py
# 南光AIGC - 图像分辨率计算节点
# 输入：比例 + 计算方式 + 自定义尺寸
# 前端「开始计算」按钮触发预览；Python 执行时按相同参数重算。
# 输出端：文本、宽度、高度

RATIO_OPTIONS = ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9", "9:21", "3:2", "2:3"]
CALC_MODES = ["由宽求高", "由高求宽"]

# 比例 -> (宽比, 高比)
RATIO_MAP = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "4:3":  (4, 3),
    "3:4":  (3, 4),
    "1:1":  (1, 1),
    "21:9": (21, 9),
    "9:21": (9, 21),
    "3:2":  (3, 2),
    "2:3":  (2, 3),
}


class NK_AIGC_ImageResolutionCalculator:
    """南光AIGC-图像分辨率计算"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "比例选择": (RATIO_OPTIONS, {"default": "16:9"}),
                "计算方式": (CALC_MODES,   {"default": "由宽求高"}),
                "自定义尺寸": ("INT", {
                    "default": 1536,
                    "min": 1,
                    "max": 16384,
                    "step": 1,
                    "display": "number",
                }),
            }
        }

    RETURN_TYPES = ("STRING", "INT", "INT")
    RETURN_NAMES = ("文本", "宽度", "高度")
    FUNCTION = "calculate"
    CATEGORY = "南光AIGC/Latent"
    OUTPUT_NODE = False

    def calculate(self, 比例选择, 计算方式, 自定义尺寸):
        rw, rh = RATIO_MAP.get(比例选择, (1, 1))
        size = int(自定义尺寸)

        if 计算方式 == "由宽求高":
            final_w = size
            final_h = max(1, round(size * rh / rw))
            text_val = final_h
        else:  # 由高求宽
            final_h = size
            final_w = max(1, round(size * rw / rh))
            text_val = final_w

        return (str(text_val), int(final_w), int(final_h))


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ImageResolutionCalculator": NK_AIGC_ImageResolutionCalculator,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ImageResolutionCalculator": "南光AIGC-图像分辨率计算",
}