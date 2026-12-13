# NK-AIGC-Comfyui/__init__.py

import os
import sys
import json
import asyncio
import importlib.util
import importlib.metadata
import platform
import re
import subprocess
import urllib.request
from pathlib import Path

from aiohttp import web
from server import PromptServer

current_dir = Path(__file__).parent
nodes_dir = current_dir / "nodes"

# 前端 JS 扩展目录：指向 web/js，ComfyUI 只扫描该目录下一层的 .js 文件
WEB_DIRECTORY = "./web/js"

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

# 保存已加载的模块对象，便于后续复用其内部函数
_loaded_modules = {}

# ── 注册包结构，使节点模块里的 from ..image_workbench / from .xxx 相对导入可解析 ──
# 节点文件（如 南光AIGC-多模态图像工作台.py）里写有 from ..image_workbench.core import ...，
# 这类相对导入要求模块以「nk_aigc.nodes.模块名」的身份、且父包 nk_aigc 已在 sys.modules 中。
# 这里显式搭建 nk_aigc / nk_aigc.nodes / nk_aigc.image_workbench / nk_aigc.api 包结构。
def _register_nk_package(pkg_name, dir_path):
    import types as _types
    parts = pkg_name.split(".")
    for i in range(1, len(parts) + 1):
        sub_name = ".".join(parts[:i])
        if sub_name in sys.modules:
            continue
        sub_dir = dir_path if i == len(parts) else None
        pkg = _types.ModuleType(sub_name)
        pkg.__path__ = [sub_dir] if sub_dir else []
        pkg.__package__ = sub_name
        pkg.__file__ = os.path.join(sub_dir, "__init__.py") if sub_dir else None
        sys.modules[sub_name] = pkg
    return sys.modules[pkg_name]


_register_nk_package("nk_aigc", str(current_dir))
_register_nk_package("nk_aigc.nodes", str(nodes_dir))
_register_nk_package("nk_aigc.image_workbench", str(current_dir / "image_workbench"))
_register_nk_package("nk_aigc.api", str(current_dir / "api"))

# ── 动态加载 nodes 目录下的所有 Python 节点文件 ─────────────
for file_path in sorted(nodes_dir.glob("*.py")):
    if file_path.name == "__init__.py":
        continue

    module_name = file_path.stem
    spec = importlib.util.spec_from_file_location(
        f"nk_aigc.nodes.{module_name}", file_path
    )
    module = importlib.util.module_from_spec(spec)
    # 关键：显式设置 __package__，使 from ..image_workbench 等相对导入能找到父包
    module.__package__ = "nk_aigc.nodes"

    try:
        spec.loader.exec_module(module)
        _loaded_modules[module_name] = module
        # 关键：把模块对象也注册进 sys.modules，供 assets._pending_helpers()
        # 这类「按 nk_aigc.nodes.<模块名> 从 sys.modules 查找」的逻辑命中。
        sys.modules[f"nk_aigc.nodes.{module_name}"] = module

        if hasattr(module, "NODE_CLASS_MAPPINGS"):
            NODE_CLASS_MAPPINGS.update(module.NODE_CLASS_MAPPINGS)

        if hasattr(module, "NODE_DISPLAY_NAME_MAPPINGS"):
            NODE_DISPLAY_NAME_MAPPINGS.update(module.NODE_DISPLAY_NAME_MAPPINGS)

    except Exception as e:
        print(f"[NK-AIGC] 加载节点模块 {module_name} 失败: {e}")
        continue


# ── 加载支撑模块（素材库 / 提示词优化 / 剪贴板 / 监控等），触发其路由注册 ──
# 这些模块（尤其 image_workbench/assets.py）通过 import 时的 register_routes() 注册
# /nanko/asset/* 等 HTTP 路由，若不显式 import，图库前端将拿不到任何接口 → 405/空图库。
def _load_support_module(pkg_name, rel_path):
    full = os.path.join(current_dir, rel_path.replace("/", os.sep))
    module_name = pkg_name + "." + os.path.splitext(os.path.basename(rel_path))[0]
    spec = importlib.util.spec_from_file_location(module_name, full)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = pkg_name
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


_SUPPORT_MODULES = [
    ("nk_aigc.image_workbench", "image_workbench/assets.py"),
    ("nk_aigc.image_workbench", "image_workbench/prompt_optimizer.py"),
    ("nk_aigc.image_workbench", "image_workbench/shop_presets.py"),
    ("nk_aigc.image_workbench", "image_workbench/file_clipboard.py"),
    ("nk_aigc.image_workbench", "image_workbench/monitor.py"),
]
for _pkg, _rel in _SUPPORT_MODULES:
    try:
        _load_support_module(_pkg, _rel)
    except Exception as e:
        print(f"[NK-AIGC] 支撑模块加载失败 {_rel}: {e}")

# 模型管理器后台（server.py 注册 /nanko/api/* 与后台页面 /Manager）
try:
    _server_mod = _load_support_module("nk_aigc", "server.py")
    sys.modules["nk_aigc.server"] = _server_mod
except Exception as e:
    print(f"[NK-AIGC] 模型管理器后台加载失败: {e}")


# ── 关键节点自检：漏了就在启动日志里直说，不等到前端显示 UNKNOWN ──
_必须注册的节点 = {
    "NK_AIGC_GalleryLoader": "南光AIGC-自定义加载图库",
    "NK_AIGC_LoadImagePixelScale": "南光AIGC-加载图像(像素缩放）",
    "NK_AIGC_PersistentImage": "南光AIGC-持久显示图像",
    "NK_AIGC_ImageCompare": "南光AIGC-图像对比预览",
    "NK_AIGC_RMBG3_RemoveBackground": "南光AIGC-移除背景(RMBG3.0)",
    "NK_AIGC_ImageToVectorSVG": "南光AIGC-图像转矢量SVG",
    "NK_AIGC_SaveSVG": "南光AIGC-保存SVG",
    "NK_AIGC_DoubaoImageParser": "南光AIGC-豆包解析图片(API)",
}
for _node_id, _node_name in _必须注册的节点.items():
    if _node_id not in NODE_CLASS_MAPPINGS:
        print(
            f"[NK-AIGC] \033[91m警告\033[0m 节点「{_node_name}」未注册："
            f"请确认 nodes/ 下对应 .py 文件存在且未被改名"
        )


# ── 从前端路由复用 text_prompt_node 的反推函数 ───────────────
_text_prompt_module = _loaded_modules.get("text_prompt_node")
_auto_negative_from_positive = getattr(
    _text_prompt_module, "_auto_negative_from_positive", None
)


# ── HTTP 路由：前端「自动反推负面提示词」按钮调用 ────────────
@PromptServer.instance.routes.post("/nk_aigc/auto_negative")
async def nk_aigc_auto_negative(request):
    """接收 JSON: { "positive_prompt": "..." } 返回反推的负向提示词。"""
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "无效的 JSON"}, status=400)

    positive = (data.get("positive_prompt") or "").strip()
    if not positive:
        return web.json_response({"negative_prompt": ""})

    if _auto_negative_from_positive is None:
        return web.json_response({"error": "反推函数未加载"}, status=500)

    negative = _auto_negative_from_positive(positive)
    return web.json_response({"negative_prompt": negative})


# ══════════════════════════════════════════════════════════════
# ── 自动安装 llama-cpp-python 相关路由与逻辑 ──────────────────
# ══════════════════════════════════════════════════════════════

_LLAMA_CPP_MIN_VERSION = (0, 3, 48)
_LLAMA_CPP_RELEASES_URL = "https://github.com/JamePeng/llama-cpp-python/releases"
_LLAMA_CPP_API_URL = "https://api.github.com/repos/JamePeng/llama-cpp-python/releases?per_page=100"
_LLAMA_CPP_INSTALL_LOCK = asyncio.Lock()


def _version_tuple(value: str) -> tuple[int, int, int]:
    match = re.match(r"\s*(\d+)\.(\d+)\.(\d+)", str(value or ""))
    return tuple(map(int, match.groups())) if match else (0, 0, 0)


def _llama_install_target() -> dict[str, str | bool]:
    system = platform.system()
    machine = platform.machine().casefold()
    python_tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    result: dict[str, str | bool] = {
        "supported": False,
        "system": system,
        "machine": platform.machine(),
        "python_tag": python_tag,
        "release_url": _LLAMA_CPP_RELEASES_URL,
    }
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        result.update({
            "supported": True,
            "backend": "metal",
            "tag_marker": "-metal-macos-",
            "wheel_suffix": f"-{python_tag}-{python_tag}-macosx_11_0_arm64.whl",
        })
        return result
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        os_marker, wheel_platform = "-win-", "win_amd64"
    elif system == "Linux" and machine in {"amd64", "x86_64"}:
        os_marker, wheel_platform = "-linux-", "linux_x86_64"
    else:
        result["reason"] = "当前系统或 CPU 架构没有可自动选择的官方 wheel。"
        return result
    try:
        import torch
        cuda_version = str(torch.version.cuda or "")
    except Exception:
        cuda_version = ""
    cuda_match = re.match(r"(\d+)\.(\d+)", cuda_version)
    if not cuda_match:
        result["reason"] = "未检测到 PyTorch CUDA 环境，无法安全选择 GPU wheel。"
        return result
    backend = f"cu{cuda_match.group(1)}{cuda_match.group(2)}"
    result.update({
        "supported": True,
        "backend": backend,
        "cuda": cuda_version,
        "tag_marker": f"-{backend}{os_marker}",
        "wheel_suffix": f"-{python_tag}-{python_tag}-{wheel_platform}.whl",
    })
    return result


def _llama_dependency_status() -> dict[str, object]:
    target = _llama_install_target()
    try:
        installed_version = importlib.metadata.version("llama-cpp-python")
    except importlib.metadata.PackageNotFoundError:
        installed_version = ""
    reasons: list[str] = []
    if not installed_version:
        reasons.append("当前未安装 llama-cpp-python")
    elif _version_tuple(installed_version) < _LLAMA_CPP_MIN_VERSION:
        reasons.append(f"当前 llama-cpp-python 版本：{installed_version}")
    if importlib.util.find_spec("diskcache") is None:
        reasons.append("缺少运行依赖：diskcache")
    return {
        **target,
        "installed_version": installed_version or None,
        "needs_install": bool(reasons),
        "reason": "；".join(reasons) or "依赖可用",
        "minimum_version": "0.3.48",
    }


def _find_llama_wheel(target: dict[str, object]) -> tuple[str, str]:
    request = urllib.request.Request(
        _LLAMA_CPP_API_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "NK-AIGC-Comfyui"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        releases = json.load(response)
    marker = str(target["tag_marker"]).casefold()
    suffix = str(target["wheel_suffix"]).casefold()
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name", ""))
        if marker not in tag.casefold():
            continue
        for asset in release.get("assets", []):
            name = str(asset.get("name", ""))
            url = str(asset.get("browser_download_url", ""))
            if name.casefold().endswith(suffix) and url.startswith(
                "https://github.com/JamePeng/llama-cpp-python/releases/download/"
            ):
                return url, name
    raise RuntimeError("官方发布页没有找到与当前系统、Python 和 CUDA 完全匹配的 wheel。")


def _install_llama_cpp() -> dict[str, object]:
    target = _llama_install_target()
    if not target.get("supported"):
        raise RuntimeError(str(target.get("reason") or "当前环境不支持自动安装。"))
    wheel_url, wheel_name = _find_llama_wheel(target)
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--force-reinstall",
        "--no-deps",
        "--disable-pip-version-check",
        "--no-input",
        "diskcache",
        wheel_url,
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )
    output = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part.strip())
    if completed.returncode != 0:
        raise RuntimeError(f"pip 安装失败（退出码 {completed.returncode}）：\n{output[-4000:]}")
    return {
        "success": True,
        "wheel": wheel_name,
        "message": "llama-cpp-python 安装完成。请完全重启 ComfyUI 后再使用该节点。",
    }


@PromptServer.instance.routes.get("/goohai/qwen_image_prompt_optimizer/llama_status")
async def qwen_image_llama_status(_request):
    return web.json_response(_llama_dependency_status())


@PromptServer.instance.routes.post("/goohai/qwen_image_prompt_optimizer/install_llama")
async def qwen_image_install_llama(request):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if payload.get("confirm") is not True:
        return web.json_response({"success": False, "message": "安装请求缺少用户确认。"}, status=400)
    if _LLAMA_CPP_INSTALL_LOCK.locked():
        return web.json_response({"success": False, "message": "安装任务正在运行。"}, status=409)
    async with _LLAMA_CPP_INSTALL_LOCK:
        try:
            result = await asyncio.to_thread(_install_llama_cpp)
            return web.json_response(result)
        except Exception as error:
            return web.json_response({
                "success": False,
                "message": str(error),
                "release_url": _LLAMA_CPP_RELEASES_URL,
            }, status=500)


# ══════════════════════════════════════════════════════════════
# ── 火山方舟 API Key 测试路由（供「🔌 测试 Key」按钮调用）─────
# ── 服务于「南光AIGC-豆包解析图片(API)」节点前端 ─────────────
# ══════════════════════════════════════════════════════════════

@PromptServer.instance.routes.post("/nk_aigc/doubao/test_key")
async def nk_aigc_doubao_test_key(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    api_key = (payload.get("api_key") or "").strip()
    if not api_key:
        return web.json_response({"ok": False, "error": "API Key 为空"}, status=400)

    import urllib.error as _ure

    body = {
        "model": "doubao-seed-2-1-lite-260915",
        "messages": [{"role": "user", "content": "只回复 OK"}],
        "max_tokens": 8,
        "thinking": {"type": "disabled"},
    }
    req = urllib.request.Request(
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return web.json_response({
            "ok": True,
            "sample_model": data.get("model", "doubao-seed-2-1-lite-260915"),
        })
    except _ure.HTTPError as error:
        body_text = error.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(body_text).get("error", {}).get("message") or body_text
        except Exception:
            msg = body_text
        return web.json_response(
            {"ok": False, "error": f"HTTP {error.code}: {msg}"}, status=200
        )
    except Exception as error:
        return web.json_response({"ok": False, "error": str(error)}, status=200)


# ── 导出与启动日志 ─────────────
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

print(
    f"\033[92m[NK-AIGC]\033[0m "
    f"\033[93m{len(NODE_CLASS_MAPPINGS)} 个节点\033[0m 已加载 | "
    f"\033[94m前端扩展已启用\033[0m"
)