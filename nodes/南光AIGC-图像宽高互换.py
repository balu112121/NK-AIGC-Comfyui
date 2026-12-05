# NK-AIGC-Comfyui/nodes/image_width_height_swap.py
# 南光AIGC-图像宽高互换
# 子节点：输入 width / height，输出 宽度 / 高度
# disable_swap = False（默认）→ 允许互换；True → 禁止互换

class NKImageWidthHeightSwap:
    CATEGORY = "南光AIGC/图像"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "width": ("INT", {
                    "default": 1024,
                    "min": 1,
                    "max": 16384,
                    "step": 1,
                    "display": "number",
                }),
                "height": ("INT", {
                    "default": 1024,
                    "min": 1,
                    "max": 16384,
                    "step": 1,
                    "display": "number",
                }),
                # 允许互换开关：关闭 = 允许互换（默认），打开 = 禁止互换
                "disable_swap": ("BOOLEAN", {
                    "default": False,
                    "label_on": "禁止互换",
                    "label_off": "允许互换",
                }),
            }
        }

    RETURN_TYPES = ("INT", "INT")
    RETURN_NAMES = ("宽度", "高度")
    FUNCTION = "swap"
    OUTPUT_NODE = False

    def swap(self, width, height, disable_swap):
        width = int(width)
        height = int(height)
        if disable_swap:
            # 禁止互换：原样输出
            return (width, height)
        # 允许互换：宽高对调
        return (height, width)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ImageWidthHeightSwap": NKImageWidthHeightSwap,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ImageWidthHeightSwap": "南光AIGC-图像宽高互换",
}