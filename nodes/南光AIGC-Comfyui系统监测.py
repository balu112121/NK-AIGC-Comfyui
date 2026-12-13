"""
南光AIGC-Comfyui系统监测 子节点
================================

对运行 ComfyUI 的本地电脑进行只读系统监测：
  - CPU 使用率
  - 内存使用率
  - 显卡 (GPU) 使用率
  - 显存 (VRAM) 使用率

监测数据每 2 秒刷新一次，前端曲线展示最近 2 分钟（约 60 个采样点）。

设计原则：
  - 只读取系统信息，绝不修改任何系统设置。
  - 依赖可选：优先使用 psutil（CPU/内存）；GPU/显存优先使用
    pynvml（NVIDIA 官方 NVML），若不可用则回退到 torch / 硬件探测。
  - 通过 ComfyUI 内置的 PromptServer 向前端推送实时数据
    （事件：nk_aigc_system_monitor）。
"""

import os
import threading
import time
import asyncio

# 严格遵循插件合集要求的节点分类
CATEGORY = "南光AIGC/监测"


class _SystemMonitorEngine:
    """负责采集系统指标的后台引擎（单例），不依赖节点实例生命周期。"""

    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._running = False
        self._thread = None
        self._interval = 2.0  # 每 2 秒刷新一次
        self._history_length = 60  # 最近 2 分钟 = 120s / 2s = 60 点

        # 依赖探测
        self._psutil = None
        self._pynvml = None
        self._nvml_handle = None
        self._torch = None

        self._init_dependencies()

    # ------------------------------------------------------------------ #
    # 依赖初始化
    # ------------------------------------------------------------------ #
    def _init_dependencies(self):
        # psutil：CPU / 内存
        try:
            import psutil
            self._psutil = psutil
        except Exception:
            self._psutil = None

        # pynvml：GPU / 显存（NVIDIA）
        try:
            import pynvml
            self._pynvml = pynvml
            pynvml.nvmlInit()
            self._nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            self._pynvml = None
            self._nvml_handle = None

        # torch（回退方案，用于获取显存占用）
        try:
            import torch
            self._torch = torch
        except Exception:
            self._torch = None

    # ------------------------------------------------------------------ #
    # 指标采集（全部只读）
    # ------------------------------------------------------------------ #
    def _read_cpu_percent(self):
        if self._psutil is None:
            return None
        try:
            # 无阻塞方式返回瞬时 CPU 使用率
            return self._psutil.cpu_percent(interval=None)
        except Exception:
            return None

    def _read_memory_percent(self):
        if self._psutil is None:
            return None
        try:
            return self._psutil.virtual_memory().percent
        except Exception:
            return None

    def _read_gpu_percent(self):
        # 优先 NVML
        if self._pynvml is not None and self._nvml_handle is not None:
            try:
                return self._pynvml.nvmlDeviceGetUtilizationRates(
                    self._nvml_handle
                ).gpu
            except Exception:
                return None
        return None

    def _read_vram_percent(self):
        # 优先 NVML 显存占用百分比
        if self._pynvml is not None and self._nvml_handle is not None:
            try:
                mem = self._pynvml.nvmlDeviceGetMemoryInfo(self._nvml_handle)
                if mem.total > 0:
                    return round(mem.used / mem.total * 100.0, 2)
            except Exception:
                pass
        # 回退 torch
        if self._torch is not None:
            try:
                if self._torch.cuda.is_available():
                    total = self._torch.cuda.get_device_properties(0).total_memory
                    used = self._torch.cuda.memory_allocated(0)
                    if total > 0:
                        return round(used / total * 100.0, 2)
            except Exception:
                pass
        return None

    def _collect(self):
        """采集一次完整指标，返回 dict（不可采集项为 None）。"""
        return {
            "ts": time.time(),
            "cpu": self._read_cpu_percent(),
            "memory": self._read_memory_percent(),
            "gpu": self._read_gpu_percent(),
            "vram": self._read_vram_percent(),
        }

    # ------------------------------------------------------------------ #
    # 后台推送线程
    # ------------------------------------------------------------------ #
    def _run(self):
        while self._running:
            sample = self._collect()
            self._push(sample)
            time.sleep(self._interval)

    def _push(self, sample):
        """通过 ComfyUI PromptServer 推送实时数据（若可用）。"""
        try:
            from server import PromptServer

            server = PromptServer.instance
            if server is None:
                return

            payload = {
                "event": "nk_aigc_system_monitor",
                "data": sample,
            }

            # 优先使用 send_sync（在服务端事件循环内同步广播给所有 socket）
            send_sync = getattr(server, "send_sync", None)
            if send_sync is not None:
                send_sync("nk_aigc_system_monitor", payload)
                return

            # 回退：通过事件循环异步广播
            loop = getattr(server, "loop", None)
            if loop is None or loop.is_closed():
                return

            async def _broadcast():
                await server.send_json("nk_aigc_system_monitor", payload)

            asyncio.run_coroutine_threadsafe(_broadcast(), loop)
        except Exception:
            # 推送失败不影响节点本身运行
            pass

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._run, name="NK-AIGC-SystemMonitor", daemon=True
            )
            self._thread.start()

    def stop(self):
        with self._lock:
            self._running = False

    @classmethod
    def get_instance(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance


class NkAigcSystemMonitor:
    """
    南光AIGC-Comfyui系统监测

    输出：
      - cpu (FLOAT)      : 当前 CPU 使用率 (0-100 %)，不可用时为 -1
      - memory (FLOAT)   : 当前内存使用率 (0-100 %)，不可用时为 -1
      - gpu (FLOAT)      : 当前显卡使用率 (0-100 %)，不可用时为 -1
      - vram (FLOAT)     : 当前显存使用率 (0-100 %)，不可用时为 -1

    说明：
      该节点为只读监测节点，实时曲线通过前端面板展示（最近 2 分钟、
      每 2 秒刷新一次）。节点本身不修改任何系统设置。
    """

    @classmethod
    def INPUT_TYPES(cls):
        # 无输入，仅作为监测数据源
        return {"required": {}}

    RETURN_TYPES = ("FLOAT", "FLOAT", "FLOAT", "FLOAT")
    RETURN_NAMES = ("cpu", "memory", "gpu", "vram")
    FUNCTION = "monitor"
    CATEGORY = CATEGORY

    def __init__(self):
        self._engine = _SystemMonitorEngine.get_instance()
        # 启动后台采集线程（首次实例化即开始推送）
        self._engine.start()

    def monitor(self):
        sample = self._engine._collect()
        cpu = sample["cpu"] if sample["cpu"] is not None else -1.0
        memory = sample["memory"] if sample["memory"] is not None else -1.0
        gpu = sample["gpu"] if sample["gpu"] is not None else -1.0
        vram = sample["vram"] if sample["vram"] is not None else -1.0
        return (float(cpu), float(memory), float(gpu), float(vram))


# ---------------------------------------------------------------------- #
# 节点注册映射（ComfyUI 通过此映射加载节点）
# ---------------------------------------------------------------------- #
NODE_CLASS_MAPPINGS = {
    "NkAigcSystemMonitor": NkAigcSystemMonitor,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NkAigcSystemMonitor": "南光AIGC-Comfyui系统监测",
}

# ---------------------------------------------------------------------- #
# 注册自定义 HTTP 路由：提供实时监测数据的拉取端点（最可靠方案）
# 前端每 2 秒轮询此端点，不依赖节点执行队列、不依赖 WebSocket 推送，
# 只要 ComfyUI 启动即可工作。
# ---------------------------------------------------------------------- #
def _register_monitor_route():
    try:
        from server import PromptServer
        from aiohttp import web

        server = PromptServer.instance
        if server is None:
            return

        routes = getattr(server, "routes", None)
        if routes is None:
            return

        engine = _SystemMonitorEngine.get_instance()
        # 模块加载即启动后台采集线程，确保数据持续可用
        engine.start()

        @routes.get("/nk_aigc/system_monitor")
        async def nk_aigc_system_monitor(request):
            sample = engine._collect()
            return web.json_response(sample)
    except Exception:
        # 路由注册失败不影响节点本身
        pass


_register_monitor_route()


__all__ = [
    "NkAigcSystemMonitor",
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "CATEGORY",
]
