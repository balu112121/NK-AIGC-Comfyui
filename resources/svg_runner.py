# NK-AIGC-Comfyui/resources/svg_runner.py
# 南光AIGC-图像转矢量SVG —— 隔离运行时执行脚本
#
# 为什么要有这个文件：
#   模型的官方环境是 transformers 4.46.3，而 ComfyUI 常见环境已经是 5.x，
#   5.x 把 Config / Cache / LlamaAttention 的若干接口换了签名，逐个打补丁既脆又难维护。
#   所以节点默认把推理交给一个独立的 venv（resources/svg_runtime，只装 4.46.3，
#   复用主环境的 torch），主环境一个包都不动。
#
# 用法（由节点自动调用，不需要手动执行）：
#   <隔离运行时>/python svg_runner.py <job.json>
#
# job.json：
#   {"model_dir": "...", "image": "...", "output": "...", "size": 1024,
#    "max_new_tokens": 30000, "temperature": 0.0, "seed": 0}
#
# 约定：日志走 stderr，结果只往 stdout 打一行 JSON，方便主进程稳定解析。

import importlib.util
import json
import os
import sys
import traceback
import types
from pathlib import Path

插件根 = Path(__file__).resolve().parents[1]
节点文件 = 插件根 / "nodes" / "南光AIGC-图像转矢量SVG.py"


def _装文件夹桩():
    """节点模块 import folder_paths（ComfyUI 内置模块），独立进程里需要给个桩。"""
    if "folder_paths" in sys.modules:
        return
    桩 = types.ModuleType("folder_paths")
    桩.models_dir = str(插件根 / "models")
    桩.get_output_directory = lambda: str(插件根 / "output")
    桩.get_temp_directory = lambda: str(插件根 / "temp")
    桩.get_save_image_path = lambda 前缀, 目录, 宽, 高, **kw: (目录, 前缀 or "NK_SVG", 1, "", ".svg")
    sys.modules["folder_paths"] = 桩


def _载入节点模块():
    _装文件夹桩()
    spec = importlib.util.spec_from_file_location("nk_svg_node", str(节点文件))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    if len(sys.argv) < 2:
        print("缺少 job.json 参数", file=sys.stderr)
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as handle:
        job = json.load(handle)

    try:
        print(f"[runner] transformers {__import__('transformers').__version__}", file=sys.stderr)
    except Exception:
        pass

    try:
        module = _载入节点模块()

        from PIL import Image

        文件 = str(job.get("model_file") or "")
        引擎 = module._加载引擎(Path(job["model_dir"]), Path(文件) if 文件 else None)
        图 = Image.open(job["image"]).convert("RGB")

        原文 = module._执行推理(
            引擎,
            图,
            int(job.get("max_new_tokens", 30000)),
            float(job.get("temperature", 0.0)),
            int(job.get("seed", 0)),
            int(job.get("size", 1024)),
        )
        svg, 树 = module._提取SVG(原文)
        宽, 高 = module._SVG尺寸(树, int(job.get("size", 1024)))
        元素 = max(0, len(list(树.iter())) - 1)

        Path(job["output"]).write_text(svg, encoding="utf-8")
        print(
            json.dumps(
                {"ok": True, "svg_path": job["output"], "width": 宽, "height": 高, "elements": 元素},
                ensure_ascii=False,
            )
        )
        return 0
    except Exception as error:
        traceback.print_exc()
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
