"""南光AIGC 资源监控

三条路由：
    GET   /nanko_monitor/status   实时快照
    PATCH /nanko_monitor/config   刷新间隔
    POST  /nanko_monitor/free     三种清理动作
"""

import gc
import json
import logging
import os
import sys
import threading
import time

import psutil

from server import PromptServer
from aiohttp import web

EVENT_NAME = "nanko.monitor"
DEFAULT_RATE = 1.0

log = logging.getLogger("NankoMonitor")


class GPUCollector:
    def __init__(self):
        self.available = False
        self.pynvml = None
        self.handles = []
        self.names = []
        try:
            import pynvml

            pynvml.nvmlInit()
            self.pynvml = pynvml
            count = pynvml.nvmlDeviceGetCount()
            for i in range(count):
                handle = pynvml.nvmlDeviceGetHandleByIndex(i)
                name = pynvml.nvmlDeviceGetName(handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")
                self.handles.append(handle)
                self.names.append(name)
            self.available = count > 0
        except Exception as e:
            log.info("南光AIGC 监控：NVML 不可用，显卡监测已关闭（%s）", e)

    def sample(self):
        gpus = []
        if not self.available:
            return gpus
        nv = self.pynvml
        for i, handle in enumerate(self.handles):
            entry = {
                "index": i,
                "name": self.names[i],
                "utilization": -1,
                "temperature": -1,
                "vram_used": 0,
                "vram_total": 0,
                "vram_percent": -1,
            }
            try:
                entry["utilization"] = nv.nvmlDeviceGetUtilizationRates(handle).gpu
            except Exception:
                pass
            try:
                mem = nv.nvmlDeviceGetMemoryInfo(handle)
                entry["vram_used"] = mem.used
                entry["vram_total"] = mem.total
                if mem.total:
                    entry["vram_percent"] = mem.used / mem.total * 100
            except Exception:
                pass
            try:
                entry["temperature"] = nv.nvmlDeviceGetTemperature(
                    handle, nv.NVML_TEMPERATURE_GPU
                )
            except Exception:
                pass
            gpus.append(entry)
        return gpus


def loaded_models():
    mm = sys.modules.get("comfy.model_management")
    if mm is None:
        try:
            import comfy.model_management as mm  # noqa: F401
        except Exception:
            return []

    out = []
    for item in getattr(mm, "current_loaded_models", None) or []:
        model = getattr(item, "model", None)
        name = None
        model_type = getattr(model, "model_type", None)
        if model_type is not None:
            name = getattr(model_type, "name", None)
        if not name:
            name = type(model).__name__ if model is not None else "unknown"
        vram = 0
        for attr in ("model_loaded_memory", "model_memory"):
            fn = getattr(item, attr, None)
            if not callable(fn):
                continue
            try:
                vram = int(fn() or 0)
                break
            except Exception:
                continue
        out.append({"name": str(name), "vram": vram})
    return out


class Monitor:
    def __init__(self):
        self.rate = DEFAULT_RATE
        self.gpu = GPUCollector()
        self.disk_path = os.path.dirname(os.path.abspath(__file__))
        self._thread = None
        psutil.cpu_percent(interval=None)

    def snapshot(self):
        vm = psutil.virtual_memory()
        data = {
            "cpu": psutil.cpu_percent(interval=None),
            "ram": {
                "percent": vm.percent,
                "used": vm.total - vm.available,
                "total": vm.total,
            },
            "gpus": self.gpu.sample(),
            "models": loaded_models(),
        }
        try:
            disk = psutil.disk_usage(self.disk_path)
            data["hdd"] = {
                "percent": disk.percent,
                "used": disk.used,
                "total": disk.total,
            }
        except Exception:
            data["hdd"] = None
        return data

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._loop, name="NankoMonitor", daemon=True
        )
        self._thread.start()

    def _loop(self):
        while True:
            rate = self.rate
            if rate <= 0:
                time.sleep(0.5)
                continue
            try:
                sockets = getattr(PromptServer.instance, "sockets", None)
                if sockets is not None and len(sockets) == 0:
                    time.sleep(0.5)
                    continue
                PromptServer.instance.send_sync(EVENT_NAME, self.snapshot())
            except Exception as e:
                log.warning("南光AIGC 监控：采样失败（%s）", e)
                time.sleep(2.0)
            time.sleep(rate)


monitor = Monitor()

UNLOAD_FLAG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unload.on")


def _unload_flag_on() -> bool:
    return os.path.exists(UNLOAD_FLAG)


def _register_routes() -> None:
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return
    routes = instance.routes

    @routes.get("/nanko_monitor/status")
    async def get_status(request):
        return web.json_response(
            {
                "rate": monitor.rate,
                "gpu_available": monitor.gpu.available,
                "gpu_names": monitor.gpu.names,
                "snapshot": monitor.snapshot(),
            }
        )

    @routes.patch("/nanko_monitor/config")
    async def patch_config(request):
        try:
            body = json.loads(await request.text())
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        rate = body.get("rate")
        if rate is not None:
            try:
                monitor.rate = max(0.0, min(30.0, float(rate)))
            except (TypeError, ValueError):
                return web.json_response({"error": "invalid rate"}, status=400)
        return web.json_response({"rate": monitor.rate})

    @routes.post("/nanko_monitor/free")
    async def post_free(request):
        try:
            body = json.loads(await request.text())
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        action = body.get("action")

        if action == "unload_models":
            PromptServer.instance.prompt_queue.set_flag("unload_models", True)
        elif action == "purge_ram":
            PromptServer.instance.prompt_queue.set_flag("unload_models", True)
            PromptServer.instance.prompt_queue.set_flag("free_memory", True)
        elif action == "purge_vram":
            try:
                import comfy.model_management as mm

                gc.collect()
                mm.soft_empty_cache()
            except Exception as e:
                log.warning("南光AIGC 监控：显存清理失败（%s）", e)
                return web.json_response({"error": str(e)}, status=500)
        else:
            return web.json_response({"error": "unknown action"}, status=400)
        return web.json_response({"ok": True, "action": action})

    @routes.get("/nanko_monitor/auto")
    async def get_auto(request):
        return web.json_response({"vram": _unload_flag_on()})

    @routes.post("/nanko_monitor/auto")
    async def post_auto(request):
        try:
            body = json.loads(await request.text())
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)
        vram = body.get("vram")
        if not isinstance(vram, bool):
            return web.json_response({"error": "missing vram"}, status=400)
        try:
            if vram:
                if not os.path.exists(UNLOAD_FLAG):
                    with open(UNLOAD_FLAG, "a", encoding="utf-8"):
                        pass
            else:
                if os.path.exists(UNLOAD_FLAG):
                    os.remove(UNLOAD_FLAG)
        except Exception as e:
            log.warning("南光AIGC：切换「开跑前卸显存」失败（%s）", e)
            return web.json_response({"error": str(e)}, status=500)
        log.info("南光AIGC：「开跑前卸显存」已%s", "开启" if _unload_flag_on() else "关闭")
        return web.json_response({"ok": True, "vram": _unload_flag_on()})


def _purge_vram_before_task() -> None:
    mm = sys.modules.get("comfy.model_management")
    if mm is None:
        import comfy.model_management as mm

    models = loaded_models()
    if not models:
        return

    total = sum(int(m.get("vram") or 0) for m in models)
    names = ", ".join(str(m.get("name")) for m in models)

    mm.unload_all_models()
    gc.collect()
    mm.soft_empty_cache()

    log.info(
        "南光AIGC：开跑前卸显存 → %d 个 / %.1f GB（%s）",
        len(models),
        total / (1024 ** 3),
        names,
    )


def _install_unload_hook() -> None:
    execution = sys.modules.get("execution")
    if execution is None:
        try:
            import execution  # noqa: F401
        except Exception as e:
            log.warning("南光AIGC：拿不到 execution 模块，开跑前卸载钩子没挂上（%s）", e)
            return

    cls = getattr(execution, "PromptExecutor", None)
    if cls is None:
        log.warning("南光AIGC：没找到 PromptExecutor，开跑前卸载钩子没挂上")
        return
    if getattr(cls, "_nanko_unload_patched", False):
        return

    orig = cls.execute

    def execute(self, *args, **kwargs):
        if _unload_flag_on():
            try:
                _purge_vram_before_task()
            except Exception as e:
                log.warning("南光AIGC：开跑前卸显存失败（%s）", e)
        return orig(self, *args, **kwargs)

    cls.execute = execute
    cls._nanko_unload_patched = True


_register_routes()
monitor.start()
_install_unload_hook()
