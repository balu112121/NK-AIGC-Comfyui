"""南光AIGC-文生图/图生图(切换) 节点

一个「workbench 开关」：
  - 开关开（图生图）：把上游「多模态图像工作台」的工作台数据包原样透传给下游「文本编码」，
    保留提示词 / 画布尺寸 / 参考图，走图生图（精确复刻参考图）。
  - 开关关（文生图）：输出一个空的工作台数据包（无提示词、无参考图），
    下游「文本编码」会自动走纯文生图兜底（workbench 无 prompt 时取模型管理器最新样本）。

连线：输入 工作台 ← 南光AIGC-多模态图像工作台.工作台
      输出 workbench → 南光AIGC-文本编码.workbench
"""
from __future__ import annotations

NODE_CATEGORY = "南光AIGC/工作台"
WORKBENCH_TYPE = "NK_WORKBENCH"


class NK_T2I_I2I_Switch:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "mode": ("BOOLEAN", {
                    "default": True,
                    "label_on": "图生图",
                    "label_off": "文生图",
                }),
            },
            "optional": {
                "workbench": (WORKBENCH_TYPE,),
            },
        }

    RETURN_TYPES = (WORKBENCH_TYPE,)
    RETURN_NAMES = ("workbench",)
    FUNCTION = "execute"
    CATEGORY = NODE_CATEGORY
    OUTPUT_NODE = False

    def execute(self, mode=True, workbench=None):
        # 开关开（图生图）：透传上游工作台数据包
        if mode and isinstance(workbench, dict):
            return (workbench,)
        # 开关关（文生图）：输出「无尺寸」的空数据包。
        # 不写 width/height，让下游文本编码 data.get("width", 样本尺寸) 正确回退到样本尺寸，
        # 否则会误用硬编码的 1024×1024 覆盖样本画幅。
        return ({"prompt": "", "load": None},)


NODE_CLASS_MAPPINGS = {"NK_T2I_I2I_Switch": NK_T2I_I2I_Switch}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_T2I_I2I_Switch": "南光AIGC-文生图/图生图(切换)"}
