# NK-AIGC-Comfyui/nodes/memory_cleanup.py
# 南光AIGC - 清理占用内存
#
# 能做什么：
#   · 卸载 ComfyUI 已加载的模型，释放其占用的 VRAM（模型可能转回 RAM）。
#   · 释放 PyTorch 已缓存、但当前没有被张量引用的 CUDA 显存块。
#   · 回收 Python 无用对象，并修剪当前进程工作集/分配器缓存。
#   · 在整批 prompt 结束后，让 ComfyUI 清空本次执行缓存。
#
# 不能做什么：
#   · 不能清理其他进程占用的内存或显存。
#   · 不能释放仍被工作流、模型或自定义节点引用的张量。
#   · 不存在需要手动清空的“CPU 缓存”；该开关只执行 Python 垃圾回收。
#   · Windows 工作集修剪不等于物理内存全部立即释放，也不等于修复内存泄漏。
#
# 为兼容旧工作流，保留原类名、五个开关和第一个任意类型输出。

import ctypes
from ctypes import wintypes
import gc
import os
import platform
import time

import psutil
import torch

import comfy.model_management as model_management


class AnyType(str):
    def __ne__(self, __value: object) -> bool:
        return False


any_type = AnyType("*")


def _mb(value):
    return f"{int(value) / (1024 ** 2):.0f} MB"


def _delta(before, after):
    change = int(after) - int(before)
    sign = "+" if change > 0 else ""
    return f"{sign}{change / (1024 ** 2):.0f} MB"


def _ram_snapshot():
    process = psutil.Process(os.getpid())
    return {
        "process": int(process.memory_info().rss),
        "available": int(psutil.virtual_memory().available),
    }


def _gpu_snapshot():
    """记录 CUDA 指标；单张卡读取失败不影响其他卡。"""
    snapshots = []
    if not torch.cuda.is_available():
        return snapshots
    for index in range(torch.cuda.device_count()):
        try:
            free, total = torch.cuda.mem_get_info(index)
            snapshots.append({
                "index": index,
                "name": torch.cuda.get_device_name(index),
                "free": int(free),
                "total": int(total),
                "allocated": int(torch.cuda.memory_allocated(index)),
                "reserved": int(torch.cuda.memory_reserved(index)),
            })
        except Exception as e:
            snapshots.append({"index": index, "error": str(e)})
    return snapshots


def _sync_cuda():
    if not torch.cuda.is_available():
        return
    for index in range(torch.cuda.device_count()):
        torch.cuda.synchronize(index)


def _trim_process_memory():
    """只处理当前 ComfyUI 进程，不清系统缓存，也不需要管理员权限。"""
    system = platform.system()
    if system == "Windows":
        # use_last_error=True 才能通过 ctypes.get_last_error() 读到真实 Win32 错误码
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        get_process = kernel32.GetCurrentProcess
        get_process.argtypes = []
        get_process.restype = wintypes.HANDLE
        empty_working_set = psapi.EmptyWorkingSet
        empty_working_set.argtypes = [wintypes.HANDLE]
        empty_working_set.restype = wintypes.BOOL
        handle = get_process()
        ctypes.set_last_error(0)
        if not empty_working_set(handle):
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)
            raise OSError("Windows EmptyWorkingSet 调用失败")
        return "已修剪当前进程工作集（RAM 可能不会同额立即下降）"

    if system == "Linux":
        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim.argtypes = [ctypes.c_size_t]
        libc.malloc_trim.restype = ctypes.c_int
        libc.malloc_trim(0)
        return "已执行 malloc_trim，归还可释放的分配器缓存"

    return "当前系统不支持进程工作集修剪，仅执行 Python 垃圾回收"


def _loaded_model_count():
    try:
        return len(getattr(model_management, "current_loaded_models", []))
    except Exception:
        return -1


def _queue():
    from server import PromptServer
    instance = getattr(PromptServer, "instance", None)
    queue = getattr(instance, "prompt_queue", None) if instance is not None else None
    if queue is None:
        raise RuntimeError("PromptServer.prompt_queue 不可用")
    return queue


class NK_AIGC_MemoryCleanup:
    """南光AIGC-清理占用内存：清理当前 ComfyUI 进程的 RAM 与 VRAM。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                # 保留原顺序，旧工作流的 widgets_values 不会串位。
                "清理CPU": ("BOOLEAN", {
                    "default": True, "label_on": "开启", "label_off": "关闭",
                    "tooltip": "CPU 缓存由硬件管理，不能手动清空；此处执行 Python 垃圾回收",
                }),
                "清理RAM": ("BOOLEAN", {
                    "default": True, "label_on": "开启", "label_off": "关闭",
                    "tooltip": "回收无用对象，并修剪当前 ComfyUI 进程工作集；不清其他进程或整个系统",
                }),
                "清理GPU": ("BOOLEAN", {
                    "default": True, "label_on": "开启", "label_off": "关闭",
                    "tooltip": "卸载 ComfyUI 模型，并安排整批任务结束后再卸载一次；后续节点可能重新加载模型",
                }),
                "清理VRAM": ("BOOLEAN", {
                    "default": True, "label_on": "开启", "label_off": "关闭",
                    "tooltip": "释放 PyTorch 空闲 CUDA 缓存；仍被引用的显存无法释放",
                }),
                "清理临时缓存": ("BOOLEAN", {
                    "default": True, "label_on": "开启", "label_off": "关闭",
                    "tooltip": "整批任务结束后清空 ComfyUI 执行缓存；ComfyUI 核心会同时卸载全部模型",
                }),
            },
            "optional": {
                "任意内容": (any_type, {}),
            },
            "hidden": {
                "unique_id": "UNIQUE_ID",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = (any_type, "STRING")
    RETURN_NAMES = ("输出", "清理报告")
    OUTPUT_NODE = True
    FUNCTION = "cleanup_memory"
    CATEGORY = "南光AIGC/清理"
    DESCRIPTION = "卸载模型、释放空闲显存、回收当前进程内存，并显示前后变化；不能清理其他进程或仍被引用的数据"

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # 清理是主动作，每次点击运行都必须执行。
        return time.time()

    def cleanup_memory(
        self,
        清理CPU,
        清理RAM,
        清理GPU,
        清理VRAM,
        清理临时缓存,
        任意内容=None,
        unique_id=None,
        extra_pnginfo=None,
    ):
        lines = ["[南光AIGC-清理] 开始（仅作用于当前 ComfyUI 进程）"]
        ram_before = _ram_snapshot()
        gpu_before = _gpu_snapshot()
        models_before = _loaded_model_count()
        collected = 0

        if not any((清理CPU, 清理RAM, 清理GPU, 清理VRAM, 清理临时缓存)):
            report = "[南光AIGC-清理] 所有开关均关闭，未执行清理。"
            print(report)
            return (任意内容, report)

        # GPU 卸载必须先于 GC 和 empty_cache，模型引用才可能真正消失。
        if 清理GPU:
            try:
                _sync_cuda()
                model_management.unload_all_models()
                cleanup_models = getattr(model_management, "cleanup_models", None)
                if callable(cleanup_models):
                    cleanup_models()
                models_after = _loaded_model_count()
                if models_before >= 0 and models_after >= 0:
                    lines.append(f"GPU：模型已卸载，模型管理列表 {models_before} → {models_after}")
                else:
                    lines.append("GPU：已调用 ComfyUI unload_all_models")
            except Exception as e:
                lines.append(f"GPU：卸载失败：{type(e).__name__}: {e}")

        # CPU 没有可由用户节点安全清空的缓存；GC 对 RAM 和被引用的临时对象更实际。
        if 清理CPU or 清理RAM or 清理GPU or 清理临时缓存:
            try:
                collected = gc.collect()
            except Exception as e:
                lines.append(f"Python GC：失败：{type(e).__name__}: {e}")
        if 清理CPU:
            lines.append(f"CPU：不清硬件缓存；Python GC 回收 {collected} 个不可达对象")

        if 清理RAM:
            try:
                lines.append(f"RAM：{_trim_process_memory()}")
            except Exception as e:
                lines.append(f"RAM：工作集修剪跳过：{type(e).__name__}: {e}")

        if 清理VRAM:
            try:
                if torch.cuda.is_available():
                    _sync_cuda()
                    for index in range(torch.cuda.device_count()):
                        with torch.cuda.device(index):
                            torch.cuda.empty_cache()
                    # CUDA IPC 在 Windows 不受支持；非 Windows 单独尝试，失败不影响缓存清理。
                    if platform.system() != "Windows":
                        try:
                            torch.cuda.ipc_collect()
                        except Exception as e:
                            lines.append(f"VRAM：IPC 回收跳过：{type(e).__name__}: {e}")
                    lines.append("VRAM：已释放所有 CUDA 设备上的空闲 PyTorch 缓存块")
                else:
                    soft_empty = getattr(model_management, "soft_empty_cache", None)
                    if callable(soft_empty):
                        try:
                            soft_empty(force=True)
                        except TypeError:
                            # 旧版 ComfyUI 的 soft_empty_cache 没有 force 参数
                            soft_empty()
                        lines.append("VRAM：已调用 ComfyUI soft_empty_cache（当前无 CUDA 设备）")
                    else:
                        lines.append("VRAM：跳过（当前无 CUDA 设备）")
            except Exception as e:
                lines.append(f"VRAM：缓存清理失败：{type(e).__name__}: {e}")

        # 这些 flag 由 ComfyUI 在整批 prompt 完成后处理。
        # free_memory 会 e.reset()，且当前核心会同时 unload_all_models。
        if 清理GPU or 清理临时缓存:
            try:
                queue = _queue()
                if 清理GPU:
                    queue.set_flag("unload_models", True)
                    lines.append("GPU：已安排整批任务结束后再次卸载模型")
                if 清理临时缓存:
                    queue.set_flag("free_memory", True)
                    lines.append("临时缓存：已安排整批任务结束后清空执行缓存（核心会同时卸载模型）")
            except Exception as e:
                lines.append(f"任务后清理：安排失败：{type(e).__name__}: {e}")

        ram_after = _ram_snapshot()
        gpu_after = _gpu_snapshot()
        lines.append(
            f"本进程 RAM：{_mb(ram_before['process'])} → {_mb(ram_after['process'])}"
            f"（{_delta(ram_before['process'], ram_after['process'])}）"
        )
        lines.append(
            f"系统可用 RAM：{_mb(ram_before['available'])} → {_mb(ram_after['available'])}"
            f"（{_delta(ram_before['available'], ram_after['available'])}，受其他进程影响）"
        )

        after_by_index = {item["index"]: item for item in gpu_after}
        for before in gpu_before:
            index = before["index"]
            after = after_by_index.get(index)
            if "error" in before:
                lines.append(f"GPU {index}：清理前读取失败：{before['error']}")
                continue
            lines.append(f"GPU {index} {before['name']}：")
            if after is None or "error" in after:
                error = "没有清理后数据" if after is None else after["error"]
                lines.append(f"  清理后读取失败：{error}")
                continue
            lines.append(
                f"  驱动可用显存：{_mb(before['free'])} → {_mb(after['free'])}"
                f"（{_delta(before['free'], after['free'])}）"
            )
            lines.append(
                f"  PyTorch 缓存预留：{_mb(before['reserved'])} → {_mb(after['reserved'])}"
                f"（{_delta(before['reserved'], after['reserved'])}）"
            )
        if 清理VRAM and not gpu_before and torch.cuda.is_available():
            lines.append("VRAM：无法读取清理前的 CUDA 指标")

        lines.append("提示：仍被模型、IMAGE/LATENT 或自定义节点引用的内存无法强制释放。")
        report = "\n".join(lines)
        print(report)
        return (任意内容, report)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_MemoryCleanup": NK_AIGC_MemoryCleanup,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_MemoryCleanup": "南光AIGC-清理占用内存",
}
