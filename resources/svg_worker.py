# NK-AIGC-Comfyui/resources/svg_worker.py
# 南光AIGC-图像转矢量SVG —— 常驻隔离推理进程
#
# 为什么要有这个文件：
#   svg_runner.py 是「一次一个任务，跑完退出」的脚本，每次执行都要重新从磁盘
#   读 6.67GB 权重再过一遍显存，实测冷启动 4 分钟以上（16GB 内存的机器还要走
#   交换区）。节点连跑两次就白等两个 4 分钟。
#
#   这里改成常驻：进程起来后把模型留在显存里，之后每个任务只付推理时间。
#   代价是模型常驻约 6.5GB 显存，可以在节点里用「执行后卸载模型」关掉它。
#
# 协议（不依赖任何第三方 RPC）：
#   父进程 → 本进程 stdin ：每行一个 JSON 任务
#   本进程 → 父进程 stdout：每行一个 JSON 结果（严格一行，日志一律走 stderr）
#
#   任务：{"model_dir": "...", "image": "...", "output": "...", "size": 1024,
#          "max_new_tokens": 30000, "temperature": 0.0, "seed": 0}
#   结束：{"action": "exit"}
#
#   父进程退出时 stdin 关闭，readline 返回空串，本进程自然退出——不需要额外的心跳机制。

import importlib.util
import json
import os
import sys
import time
import traceback
import types
from pathlib import Path

# 协议通道先抢下来：节点模块里到处是 print()，默认都走 stdout，
# 会和「一行一个 JSON 结果」的约定打架（实测进度播报因此全被当成脏数据丢掉）。
# 所以把 stdout 让给协议，剩下的 print 一律改道 stderr（父进程会把 stderr 打进控制台）。
_协议输出 = sys.stdout
sys.stdout = sys.stderr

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


def _回答(载荷: dict) -> None:
    """结果只走协议通道，且必须单行 + 立刻 flush，否则父进程会一直等。"""
    _协议输出.write(json.dumps(载荷, ensure_ascii=False) + "\n")
    _协议输出.flush()


def main() -> int:
    try:
        module = _载入节点模块()
        from PIL import Image
    except Exception as error:
        traceback.print_exc()
        _回答({"ok": False, "fatal": True, "error": f"{type(error).__name__}: {error}"})
        return 1

    try:
        版本 = __import__("transformers").__version__
    except Exception:
        版本 = "未知"
    print(f"[worker] 就绪 | transformers {版本} | pid {os.getpid()}", file=sys.stderr, flush=True)

    引擎 = None
    引擎目录 = None
    引擎文件 = ""

    for 原始行 in sys.stdin:
        行 = (原始行 or "").strip()
        if not 行:
            continue
        try:
            任务 = json.loads(行)
        except Exception:
            _回答({"ok": False, "error": f"任务不是合法 JSON：{行[:120]}"})
            continue

        if 任务.get("action") == "exit":
            print("[worker] 收到退出指令，释放模型", file=sys.stderr, flush=True)
            break

        if 任务.get("action") == "status":
            _回答(
                {
                    "ok": True,
                    "loaded": 引擎 is not None,
                    "model_dir": 引擎目录 or "",
                }
            )
            continue

        if 任务.get("action") == "unload":
            # 先把本地引用断开，否则 _卸载引擎 里的 gc 也回收不掉这 6.5GB
            引擎, 引擎目录, 引擎文件 = None, None, ""
            try:
                module._卸载引擎()
            except Exception:
                traceback.print_exc()
            引擎, 引擎目录, 引擎文件 = None, None, ""
            print("[worker] 已释放权重与显存（进程保留，下次加载更快）", file=sys.stderr, flush=True)
            _回答({"ok": True, "loaded": False})
            continue

        if 任务.get("action") == "load":
            开始 = time.time()
            try:
                目录 = str(任务["model_dir"])
                文件 = str(任务.get("model_file") or "")
                if 引擎 is not None and 引擎目录 == 目录 and 引擎文件 == 文件:
                    print("[worker] 模型已在显存里，无需重复加载", file=sys.stderr, flush=True)
                    秒 = 0.0
                else:
                    引擎 = module._加载引擎(Path(目录), Path(文件) if 文件 else None)
                    引擎目录 = 目录
                    引擎文件 = 文件
                    秒 = time.time() - 开始
                    print(f"[worker] 模型已常驻（加载 {秒:.1f}s）", file=sys.stderr, flush=True)
                _回答(
                    {
                        "ok": True,
                        "loaded": True,
                        "model_dir": 引擎目录,
                        "load_seconds": round(秒, 2),
                    }
                )
            except Exception as error:
                traceback.print_exc()
                引擎, 引擎目录, 引擎文件 = None, None, ""
                print(
                    f"[worker] 加载失败：{type(error).__name__}: {error}",
                    file=sys.stderr,
                    flush=True,
                )
                _回答({"ok": False, "error": f"{type(error).__name__}: {error}"})
            continue

        开始 = time.time()
        try:
            目录 = str(任务["model_dir"])
            文件 = str(任务.get("model_file") or "")
            if 引擎 is None or 引擎目录 != 目录 or 引擎文件 != 文件:
                引擎 = module._加载引擎(Path(目录), Path(文件) if 文件 else None)
                引擎目录 = 目录
                引擎文件 = 文件
                打印 = f"[worker] 模型已常驻（加载 {引擎.get('load_seconds', 0):.1f}s）"
                print(打印, file=sys.stderr, flush=True)
            else:
                print("[worker] 复用显存里的模型，跳过加载", file=sys.stderr, flush=True)

            图 = Image.open(任务["image"]).convert("RGB")
            原文 = module._执行推理(
                引擎,
                图,
                int(任务.get("max_new_tokens", 30000)),
                float(任务.get("temperature", 0.0)),
                int(任务.get("seed", 0)),
                int(任务.get("size", 1024)),
            )

            svg, 树 = module._提取SVG(原文)
            宽, 高 = module._SVG尺寸(树, int(任务.get("size", 1024)))
            元素 = max(0, len(list(树.iter())) - 1)
            统计 = getattr(引擎["model"], "_nk_统计", {}) or {}

            Path(任务["output"]).write_text(svg, encoding="utf-8")
            _回答(
                {
                    "ok": True,
                    "svg_path": 任务["output"],
                    "model_dir": 引擎目录 or 目录,
                    "width": 宽,
                    "height": 高,
                    "elements": 元素,
                    "tokens": int(统计.get("tokens", 0)),
                    "characters": len(svg),
                    "early_stop": bool(统计.get("命中收尾", False)),
                    "generate_seconds": round(float(统计.get("秒", 0.0)), 2),
                    "elapsed": round(time.time() - 开始, 2),
                }
            )
        except Exception as error:
            traceback.print_exc()
            print(
                f"[worker] 任务失败：{type(error).__name__}: {error}",
                file=sys.stderr,
                flush=True,
            )
            _回答({"ok": False, "error": f"{type(error).__name__}: {error}"})

    print("[worker] 退出", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
