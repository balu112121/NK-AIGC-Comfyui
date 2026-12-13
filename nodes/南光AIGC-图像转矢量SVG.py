# NK-AIGC-Comfyui/nodes/南光AIGC-图像转矢量SVG.py
# 南光AIGC - 图像转矢量SVG（子节点）
#
# 需求：图像 + 遮罩 进，出 SVG 源码；用百度 ERNIE 多模态团队开源的
#       Unlimited-SVG（baidu/Unlimited-SVG，MIT，3.34B MoE，BF16 约 6.67GB）本地推理。
#
# 设计要点：
#   1. 权重默认放 ComfyUI/models/Unlimited-SVG；缺失时可自动从 ModelScope 拉取
#      （国内直连 Hugging Face 基本不可达，所以默认源是 ModelScope，可用环境变量覆盖）；
#   2. 模型只在第一次执行时加载，之后常驻；勾「执行后卸载模型」可在出图后释放显存；
#   3. 遮罩语义是「遮罩内填白」：遮住的部分统一刷白，让模型只重绘遮罩以外的画面，
#      用于去掉画面里的干扰元素（模型本身不吃透明像素，透明会被合成成白底）；
#   4. 预处理严格照官方 infer_hf.py：长边缩到 2048、等比居中贴到 2048×2048 画布，
#      crop_mode=False（不切片），提示词固定为 "<image> SVG:"；
#   5. 输出 STRING（SVG 源码）+ 落盘 output/svg/*.svg + 节点内矢量预览。
#
# 兼容性：官方锁定 transformers 4.46.3，而 ComfyUI 常见环境已是 5.x。
#       实测 5.24 下模型代码只缺 transformers.utils.import_utils.is_torch_fx_available
#       一个符号，Cache 的 seen_tokens / get_max_length 也被移除，
#       本文件在加载前补齐这几个符号，避免为了一个节点去降级整个环境。
#
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入。

import gc
import json
import os
import queue
import subprocess
import sys
import re
import shutil
import struct
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import numpy as np
import torch
from PIL import Image, ImageFilter, ImageOps

import folder_paths

CATEGORY = "南光AIGC/矢量"

_节点名 = "南光AIGC-图像转矢量SVG"
_提示词 = "<image> SVG:"
_画布边长 = 2048
_仓库名 = "baidu/Unlimited-SVG"

# 官方默认下载源：ModelScope（HF 在国内多数网络不可达）
_下载源 = os.environ.get(
    "NK_SVG_DOWNLOAD_BASE",
    "https://modelscope.cn/models/baidu/Unlimited-SVG/resolve/master",
).rstrip("/")

# 模型仓库里除权重外必须齐的文件（缺一个 trust_remote_code 就加载不了）
_模型小文件 = [
    "config.json",
    "configuration.json",
    "configuration_deepseek_v2.py",
    "configuration_deepseekv2.py",
    "conversation.py",
    "deepencoder.py",
    "modeling_deepseekv2.py",
    "modeling_unlimitedsvg.py",
    "model.safetensors.index.json",
    "processor_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
]
_权重文件名 = "model-00001-of-000001.safetensors"
_权重最小体积 = 6_000_000_000  # 6.0GB，低于这个视为没下完

# 图像类型 → 采样温度（官方建议：图表/CAD 0–0.3 保几何与文字，照片 0.5–0.8 防重复循环）
_温度表 = {
    "图标/Logo": 0.0,
    "线稿/简笔画": 0.0,
    "图表/CAD": 0.15,
    "插画/海报": 0.45,
    "照片/实景": 0.7,
}
_自定义 = "自定义"

# 模型来源下拉的第一项：沿用原有的优先级探测（环境变量 → models/Unlimited-SVG → 插件内）
_自动模型 = "自动探测（models/Unlimited-SVG）"

_引擎锁 = threading.RLock()
_引擎 = {"model": None, "tokenizer": None, "path": None, "load_seconds": 0.0}
_下载锁 = threading.Lock()
_兼容补丁已打 = False

# config.json 没写、但模型代码会直接读的字段（值取自官方 configuration_deepseek_v2.py 的默认参数）
_配置缺省 = {
    "attention_dropout": 0.0,
    "attention_bias": False,
    "pretraining_tp": 1,
    "use_cache": True,
    "hidden_act": "silu",
    "initializer_range": 0.02,
    "rms_norm_eps": 1e-6,
    "ep_size": 1,
    "moe_layer_freq": 1,
    "norm_topk_prob": True,
    "scoring_func": "softmax",
    "aux_loss_alpha": 0.001,
    "seq_aux": True,
    "use_mla": True,
    "tie_word_embeddings": False,
    "routed_scaling_factor": 1.0,
    "rope_theta": 10000.0,
    "rope_scaling": None,
}

# 回写配置时要跳过的元信息字段（见 _修复配置 里的说明）
_配置跳过 = {
    "_name_or_path",
    "transformers_version",
    "torch_dtype",
    "dtype",
    "model_type",
    "auto_map",
}


# ══════════════════════════════════════════════════════════════
# 一、transformers 5.x 兼容补丁
# ══════════════════════════════════════════════════════════════


def _打兼容补丁() -> None:
    """补齐模型远程代码在 transformers 5.x 下缺失的符号。

    只补确实缺失的，不覆盖已有实现；补丁失败不抛错，交给后续加载报真实原因。
    """
    global _兼容补丁已打
    if _兼容补丁已打:
        return

    try:
        import transformers.utils.import_utils as import_utils

        if not hasattr(import_utils, "is_torch_fx_available"):

            def is_torch_fx_available():
                try:
                    import torch.fx  # noqa: F401

                    return True
                except Exception:
                    return False

            import_utils.is_torch_fx_available = is_torch_fx_available
            print(f"[{_节点名}] 已为 transformers 5.x 补上 is_torch_fx_available")
    except Exception as error:
        print(f"[{_节点名}] 兼容补丁（import_utils）跳过：{error}")

    try:
        from transformers.configuration_utils import PretrainedConfig

        # 5.x 把 pad_token_id / bos_token_id / eos_token_id 从基类里摘掉了，
        # 而这个模型的自定义 Config 没在自己的 __init__ 里补，from_pretrained 一读就 AttributeError
        补上的 = []
        for 属性 in ("pad_token_id", "bos_token_id", "eos_token_id", "decoder_start_token_id"):
            if not hasattr(PretrainedConfig, 属性):
                setattr(PretrainedConfig, 属性, None)
                补上的.append(属性)
        if 补上的:
            print(f"[{_节点名}] 已为 transformers 5.x 补上 Config 属性：{'、'.join(补上的)}")
    except Exception as error:
        print(f"[{_节点名}] 兼容补丁（PretrainedConfig）跳过：{error}")

    try:
        from transformers.cache_utils import Cache, DynamicCache

        # 4.4x 的 Cache 有 seen_tokens / get_max_length，5.x 已删除；
        # 模型的 prepare_inputs_for_generation 仍在读这两个接口，缺了会在第 2 个 token 崩溃
        if not hasattr(Cache, "seen_tokens"):
            Cache.seen_tokens = property(lambda self: self.get_seq_length())
            print(f"[{_节点名}] 已为 transformers 5.x 补上 Cache.seen_tokens")
        if not hasattr(Cache, "get_max_length"):
            Cache.get_max_length = lambda self: None
            print(f"[{_节点名}] 已为 transformers 5.x 补上 Cache.get_max_length")
        if not hasattr(Cache, "get_usable_length"):
            # 模型 forward 用它算已缓存长度；DynamicCache 语义上就等于当前序列长度
            Cache.get_usable_length = (
                lambda self, new_seq_length=None, max_cache_length=None: self.get_seq_length()
            )
            print(f"[{_节点名}] 已为 transformers 5.x 补上 Cache.get_usable_length")

        # 5.x 删掉了 legacy 缓存的互转接口，模型 forward 里仍在用（第 1555 / 1636 行）
        if not hasattr(DynamicCache, "from_legacy_cache"):

            @classmethod
            def from_legacy_cache(cls, past_key_values=None):
                cache = cls()
                if past_key_values is not None:
                    for layer_idx, layer in enumerate(past_key_values):
                        cache.update(layer[0], layer[1], layer_idx)
                return cache

            DynamicCache.from_legacy_cache = from_legacy_cache
            print(f"[{_节点名}] 已为 transformers 5.x 补上 DynamicCache.from_legacy_cache")

        if not hasattr(DynamicCache, "to_legacy_cache"):

            def to_legacy_cache(self):
                out = []
                for layer in getattr(self, "layers", []):
                    keys = getattr(layer, "keys", None)
                    values = getattr(layer, "values", None)
                    if keys is None:
                        keys, values = layer[0], layer[1]
                    out.append((keys, values))
                return tuple(out)

            DynamicCache.to_legacy_cache = to_legacy_cache
            print(f"[{_节点名}] 已为 transformers 5.x 补上 DynamicCache.to_legacy_cache")
    except Exception as error:
        print(f"[{_节点名}] 兼容补丁（cache_utils）跳过：{error}")

    try:
        import transformers

        _主版本 = int(str(transformers.__version__).split(".")[0])
        if _主版本 < 5:
            import transformers.modeling_utils as modeling_utils

            if not getattr(modeling_utils.load_state_dict, "_nk_兼容", False):
                _原始加载权重 = modeling_utils.load_state_dict
                _安全读取 = getattr(modeling_utils, "safe_load_file", None)

                def _兼容加载权重(checkpoint_file, *args, **kwargs):
                    # 官方这份权重是单分片、且 safetensors 头里没有 metadata，
                    # 4.46 的加载器会对 metadata 调 .get() 直接 AttributeError。
                    # 这里跳过格式校验直接读张量，等价于官方 infer_hf.py 的手动 load_file。
                    if str(checkpoint_file).endswith(".safetensors"):
                        if _安全读取 is not None:
                            return _安全读取(checkpoint_file)
                        from safetensors.torch import load_file

                        return load_file(checkpoint_file)
                    return _原始加载权重(checkpoint_file, *args, **kwargs)

                _兼容加载权重._nk_兼容 = True
                modeling_utils.load_state_dict = _兼容加载权重
                print(f"[{_节点名}] 已为无 metadata 的 safetensors 打上加载补丁")
    except Exception as error:
        print(f"[{_节点名}] 兼容补丁（权重加载）跳过：{error}")

    _兼容补丁已打 = True


def _修复配置(config, 模型目录: Path):
    """把 config.json 里的字段与官方默认值强制写回配置对象。

    transformers 5.x 的 PretrainedConfig 会按自己的字段表过滤属性，
    模型自带的 UnlimitedSVGConfig 在 super().__init__() 之后会丢掉
    attention_dropout / vocab_size 这类字段，模型构造时直接 AttributeError。
    这里用 object.__setattr__ 绕开过滤，按 config.json 原样补回。
    """
    try:
        with open(模型目录 / "config.json", "r", encoding="utf-8") as handle:
            原始 = json.load(handle)
    except Exception:
        原始 = {}

    for 字段, 值 in 原始.items():
        # 元信息不能回写：_name_or_path 会被 AutoModel 当成仓库名去联网，
        # torch_dtype 是字符串而 4.x 期望 torch.dtype，auto_map 保留原样即可
        if 字段 in _配置跳过 or 字段.startswith("_"):
            continue
        try:
            object.__setattr__(config, 字段, 值)
        except Exception:
            continue

    for 字段, 值 in _配置缺省.items():
        if not hasattr(config, 字段):
            try:
                object.__setattr__(config, 字段, 值)
            except Exception:
                continue

    # pad_token_id 为空会让 generate 一路刷警告，这里对齐到 eos（单条输入用不到 padding）
    if getattr(config, "pad_token_id", None) is None:
        try:
            object.__setattr__(config, "pad_token_id", getattr(config, "eos_token_id", None))
        except Exception:
            pass

    return config


# ══════════════════════════════════════════════════════════════
# 二、模型目录定位与权重下载
# ══════════════════════════════════════════════════════════════


def _模型根目录() -> Path:
    try:
        return Path(folder_paths.models_dir)
    except Exception:
        return Path(__file__).resolve().parents[1] / "models"


def _候选模型目录() -> list[Path]:
    """按优先级列出可能存放权重的目录。"""
    cands: list[Path] = []
    env_dir = os.environ.get("NK_SVG_MODEL_DIR")
    if env_dir:
        cands.append(Path(env_dir))
    cands.append(_模型根目录() / "Unlimited-SVG")
    # 插件目录内（便携包场景，模型跟插件一起拷）
    cands.append(Path(__file__).resolve().parents[1] / "models" / "Unlimited-SVG")
    cands.append(Path(__file__).resolve().parents[1] / "resources" / "Unlimited-SVG")
    return cands


def _权重就绪(目录: Path) -> bool:
    """config + 主权重都在、且体积正常，才算一份可用权重。

    ComfyUI 量化导出的 xx-int8-convrot.safetensors 也算可用：它自带 config/tokenizer
    内嵌副本，缺的建模代码会在加载前从 ModelScope 补齐（见 _准备量化目录）。
    """
    if _量化权重文件(目录) is not None:
        return True
    if not (目录 / "config.json").exists():
        return False
    weights = list(目录.glob("model*.safetensors"))
    if not weights:
        return False
    try:
        total = sum(f.stat().st_size for f in weights)
    except OSError:
        return False
    return total >= _权重最小体积


def _查找模型目录() -> Path | None:
    for path in _候选模型目录():
        try:
            if _权重就绪(path):
                return path
        except Exception:
            continue
    return None


def _是SVG模型(目录: Path) -> bool:
    """确认这个目录真是 Unlimited-SVG，而不是 models 里其他 6GB 级的大模型。

    只看体积会把 molmo、Qwen3-VL 之类的目录一起列进下拉 —— 那些目录同样有
    config.json 和 6GB 级权重，但根本不是 SVG 模型。这里按架构名和远程代码
    文件名双重判定。
    """
    try:
        config = json.loads((目录 / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return False
    架构 = config.get("architectures") or []
    if isinstance(架构, str):
        架构 = [架构]
    标识 = " ".join(str(x) for x in 架构) + " " + str(config.get("model_type") or "")
    if "svg" in 标识.lower():
        return True
    return (目录 / "modeling_unlimitedsvg.py").exists()


_扫描缓存 = {"时间": 0.0, "结果": []}
_扫描缓存秒 = 15.0


def _枚举模型目录(强制: bool = False) -> list[tuple[str, Path]]:
    """扫描 models 目录，列出所有可用的 Unlimited-SVG 权重目录。

    返回 [(显示名, 路径)]，显示名是相对 models 的路径，例如 "Unlimited-SVG"。
    只认「config.json + 权重体积达标」的目录，避免把半成品列进下拉。

    注意：这个函数会被 /object_info 反复调用，必须带缓存——models 目录里
    常有几十上百个子目录，每次都全量 os.walk 会把界面拖慢。
    """
    现在 = time.time()
    if not 强制 and _扫描缓存["结果"] and 现在 - _扫描缓存["时间"] < _扫描缓存秒:
        return _扫描缓存["结果"]

    根 = _模型根目录()
    结果: list[tuple[str, Path]] = []
    已见: set[str] = set()

    if 根.exists():
        try:
            for 当前, 子目录, _文件 in os.walk(根):
                路径 = Path(当前)
                try:
                    深度 = len(路径.relative_to(根).parts)
                except ValueError:
                    continue
                if 深度 >= 3:
                    子目录[:] = []  # 再往下翻收益很低，且大树会拖慢扫描
                else:
                    子目录[:] = [d for d in 子目录 if not d.startswith(".")]
                if 深度 == 0:
                    continue
                try:
                    if not (_是SVG模型(路径) and _权重就绪(路径)):
                        continue
                except Exception:
                    continue
                名称 = 路径.relative_to(根).as_posix()
                if 名称 in 已见:
                    continue
                已见.add(名称)
                结果.append((名称, 路径))
        except Exception:
            pass

    # 环境变量指定的目录、插件内自带的目录也允许被选中
    for 路径 in _候选模型目录():
        try:
            if not (_是SVG模型(路径) and _权重就绪(路径)):
                continue
        except Exception:
            continue
        名称 = 路径.name or str(路径)
        if 名称 in 已见:
            continue
        已见.add(名称)
        结果.append((名称, 路径))

    # 官方目录排最前，其余按名字排
    结果.sort(key=lambda 项: (项[0] != "Unlimited-SVG", 项[0].lower()))
    _扫描缓存["时间"] = 现在
    _扫描缓存["结果"] = 结果
    return 结果


def _模型选项() -> list[str]:
    """给下拉控件用的选项：自动 + 扫到的每个目录 + 目录里的量化权重文件。

    同一个目录里可能既有官方 bf16 分片、又有 xx-int8-convrot.safetensors，
    两者加载路径完全不同（后者要反量化），所以文件级单独列一项，
    形如 "Unlimited-SVG/unlimited-svg-int8-convrot.safetensors"。
    """
    选项 = [_自动模型]
    for 名称, 路径 in _枚举模型目录():
        if 名称 not in 选项:
            选项.append(名称)
        try:
            文件列表 = sorted(路径.glob("*.safetensors"))
        except OSError:
            continue
        for 文件 in 文件列表:
            if not _是量化权重(文件):
                continue
            项 = f"{名称}/{文件.name}"
            if 项 not in 选项:
                选项.append(项)
    return 选项


def _解析模型目录(选择: str = "") -> tuple[Path | None, Path | None]:
    """把下拉里的选项翻成 (模型目录, 量化权重文件|None)。

    选了具体文件时返回文件，加载器会走反量化直读；选目录或自动则返回 None，
    按官方 bf16 权重的老路径走。
    """
    选择 = (选择 or "").strip()
    if 选择 and not 选择.startswith("自动"):
        for 名称, 路径 in _枚举模型目录():
            if 选择 == 名称:
                return 路径, _量化权重文件(路径)
            if 选择.startswith(名称 + "/"):
                文件 = 路径 / 选择[len(名称) + 1 :]
                try:
                    if 文件.is_file() and _是量化权重(文件):
                        return 路径, 文件
                except OSError:
                    pass
        直填 = Path(选择)
        try:
            if 直填.is_dir():
                return 直填, _量化权重文件(直填)
            if 直填.is_file() and _是量化权重(直填):
                return 直填.parent, 直填
        except OSError:
            pass
        print(f"[{_节点名}] 模型来源「{选择}」不存在或权重不完整，回退到自动探测", flush=True)
    目录 = _查找模型目录()
    return 目录, _量化权重文件(目录)


def _人类体积(num: float) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}GB"


def _下载单文件(url: str, 目标: Path) -> None:
    """带断点续传与进度打印的单文件下载。"""
    临时 = 目标.with_suffix(目标.suffix + ".part")
    已有 = 临时.stat().st_size if 临时.exists() else 0

    headers = {"User-Agent": "NK-AIGC-Comfyui/1.0"}
    if 已有:
        headers["Range"] = f"bytes={已有}-"

    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as error:
        if error.code == 416 and 已有:  # 已经下完，Range 越界
            临时.replace(目标)
            return
        raise

    status = getattr(response, "status", 200)
    if 已有 and status != 206:  # 服务端不认断点，从头来
        已有 = 0
    mode = "ab" if 已有 else "wb"

    总长度 = int(response.headers.get("Content-Length") or 0) + 已有
    已写 = 已有
    上次 = time.time()
    with open(临时, mode) as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
            已写 += len(chunk)
            now = time.time()
            if now - 上次 >= 3.0:
                上次 = now
                if 总长度:
                    百分比 = 已写 / 总长度 * 100
                    print(
                        f"[{_节点名}] 下载 {目标.name} "
                        f"{百分比:5.1f}% ({_人类体积(已写)}/{_人类体积(总长度)})"
                    )
                else:
                    print(f"[{_节点名}] 下载 {目标.name} {_人类体积(已写)}")
    response.close()

    if 总长度 and 已写 < 总长度:
        raise RuntimeError(
            f"下载不完整：{目标.name} 只拿到 {_人类体积(已写)}/{_人类体积(总长度)}，"
            "已保留 .part 文件，重新执行会接着下。"
        )
    临时.replace(目标)


def _确保模型目录(允许下载: bool) -> Path:
    """返回可用模型目录；不存在且允许下载时从 ModelScope 拉全量文件。"""
    found = _查找模型目录()
    if found:
        return found

    目标 = _模型根目录() / "Unlimited-SVG"
    if not 允许下载:
        raise RuntimeError(
            f"没有找到 Unlimited-SVG 权重，已停止执行。\n"
            f"请把权重放到：{目标}\n"
            f"或把节点里的「自动下载权重」打开（约 6.7GB，默认从 ModelScope 下载）。"
        )

    with _下载锁:
        found = _查找模型目录()
        if found:
            return found
        目标.mkdir(parents=True, exist_ok=True)
        print(f"[{_节点名}] 权重缺失，开始下载到 {目标}（约 6.7GB，只需一次）")

        for name in _模型小文件:
            path = 目标 / name
            if path.exists() and path.stat().st_size > 0:
                continue
            try:
                _下载单文件(f"{_下载源}/{name}", path)
            except Exception as error:
                # 小文件缺失不致命（例如 configuration.json 仓库里未必有），交给加载阶段判断
                print(f"[{_节点名}] 跳过 {name}：{error}")

        权重 = 目标 / _权重文件名
        if not _权重就绪(目标):
            if 权重.exists() and 权重.stat().st_size >= _权重最小体积:
                pass
            else:
                _下载单文件(f"{_下载源}/{_权重文件名}", 权重)

        if not _权重就绪(目标):
            raise RuntimeError(
                f"权重下载后仍不完整，请检查磁盘空间（需 ≥ 8GB）或网络后重试：{目标}"
            )
        print(f"[{_节点名}] 权重就绪：{目标}")
        return 目标


# ══════════════════════════════════════════════════════════════
# 三、运行环境：主环境（transformers < 5）或隔离运行时（4.46.3）
# ══════════════════════════════════════════════════════════════

# 官方锁定的版本；隔离运行时只装这几个包，torch 复用主环境（--system-site-packages）
_隔离依赖 = [
    "transformers==4.46.3",
    "tokenizers==0.20.3",
    "huggingface_hub<1.0",
    "sentencepiece",
]


def _transformers主版本() -> int:
    try:
        import transformers

        return int(str(transformers.__version__).split(".")[0])
    except Exception:
        return 0


def _决定运行方式(选择: str) -> str:
    """把三档「运行方式」翻成真正要走的通道。

    「当前环境」是用户显式选项，但主环境 transformers 5.x 下模型远程代码的
    LlamaAttention 签名已变，走到 _加载引擎 必然抛错。与其让整条工作流报错终止，
    不如就地改走隔离运行时并把原因打进控制台——用户要的是出图，不是记住版本号。
    实测这条路径是最常见的踩坑点：模型已经下载好、权重就绪，只因为下拉停在
    「当前环境」就白等十分钟然后报错。
    """
    选择 = (选择 or "").strip()
    主版本 = _transformers主版本()
    if 选择.startswith("隔离"):
        return "隔离环境"
    if 选择.startswith("当前"):
        if 主版本 >= 5:
            print(
                f"[{_节点名}] 主环境 transformers {主版本}.x 无法加载该模型的远程代码，"
                "本次自动改用隔离运行时（transformers 4.46.3）",
                flush=True,
            )
            return "隔离环境"
        return "当前环境"
    # 自动：4.x 直接跑主环境最省事，5.x 才需要隔离运行时
    return "隔离环境" if 主版本 >= 5 else "当前环境"


def _隔离目录() -> Path:
    return Path(__file__).resolve().parents[1] / "resources" / "svg_runtime"


def _隔离解释器() -> Path | None:
    """优先用环境变量指定的解释器，其次用插件自带的隔离运行时。"""
    指定 = os.environ.get("NK_SVG_PYTHON")
    if 指定 and Path(指定).exists():
        return Path(指定)
    目录 = _隔离目录()
    for 候选 in (目录 / "Scripts" / "python.exe", 目录 / "bin" / "python"):
        if 候选.exists():
            return 候选
    return None


def _干净的环境变量() -> dict:
    """pip 配置里可能有主环境专用的私有选项，子进程里要清掉。"""
    环境 = os.environ.copy()
    环境.pop("PIP_USE_FEATURE", None)
    环境["PIP_CONFIG_FILE"] = os.devnull
    环境["PYTHONIOENCODING"] = "utf-8"
    环境["PYTHONUTF8"] = "1"
    return 环境


_自检缓存 = {"键": "", "可用": False, "详情": ""}


def _隔离可用(解释器: Path | None) -> bool:
    """确认解释器能同时 import transformers 与 torch。

    实测踩到的坑：resources/svg_runtime 里留着一个 include-system-site-packages=false
    的旧 venv，文件齐全、transformers 也在，但没有 torch。直接拿它启 worker 只会得到
    ModuleNotFoundError，然后被当成「常驻进程不可用」回退一次性执行，再失败一次，
    用户看到的是与真实原因无关的一串报错。这里先花几秒自检，坏的就当没有。
    """
    if 解释器 is None:
        return False
    try:
        键 = f"{解释器}|{解释器.stat().st_mtime_ns}"
    except OSError:
        return False
    if _自检缓存["键"] == 键:
        return bool(_自检缓存["可用"])
    try:
        结果 = subprocess.run(
            [str(解释器), "-c", "import transformers, torch; print(transformers.__version__)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_干净的环境变量(),
            timeout=300,
        )
        可用 = 结果.returncode == 0
        行 = (结果.stdout or 结果.stderr or "").strip().splitlines()
        详情 = 行[-1] if 行 else ""
    except Exception as error:
        可用, 详情 = False, f"{type(error).__name__}: {error}"
    if not 可用:
        print(f"[{_节点名}] 隔离运行时自检不通过（{解释器}）：{详情}", flush=True)
    _自检缓存.update({"键": 键, "可用": 可用, "详情": 详情})
    return 可用


def _安装隔离环境(重建: bool = False) -> Path:
    """建一个复用主环境 torch 的 venv，只装 4.46.3 这套推理依赖。"""
    目录 = _隔离目录()
    if 重建 and 目录.exists():
        # 坏掉的残留在原地「叠着装」只会越装越乱（--system-site-packages 会被
        # 继承成 false），直接清掉重来最省事；这个目录是插件自己生成的缓存，不含用户数据
        print(f"[{_节点名}] 清掉不可用的隔离运行时后重装：{目录}", flush=True)
        shutil.rmtree(目录, ignore_errors=True)
        _自检缓存.update({"键": "", "可用": False, "详情": "已重建"})
    目录.parent.mkdir(parents=True, exist_ok=True)
    print(f"[{_节点名}] 创建隔离运行时：{目录}（复用主环境 torch，只补 transformers 4.46.3）")

    结果 = subprocess.run(
        [sys.executable, "-m", "venv", "--system-site-packages", str(目录)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_干净的环境变量(),
        timeout=600,
    )
    if 结果.returncode != 0:
        raise RuntimeError(
            "创建隔离运行时失败：\n" + (结果.stderr or 结果.stdout or "")[-1200:]
        )

    解释器 = _隔离解释器()
    if 解释器 is None:
        raise RuntimeError(f"隔离运行时创建后找不到解释器：{目录}")

    print(f"[{_节点名}] 安装隔离依赖（约 40MB，只需一次，请稍候）")
    结果 = subprocess.run(
        [str(解释器), "-m", "pip", "install", "--disable-pip-version-check", "-q", *_隔离依赖],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_干净的环境变量(),
        timeout=1800,
    )
    if 结果.returncode != 0:
        raise RuntimeError(
            "隔离依赖安装失败（检查网络或换 pip 源）：\n"
            + (结果.stderr or 结果.stdout or "")[-1500:]
        )

    # 装完必须真的验证一次：pip 返回 0 只代表包装进了 site-packages，
    # 不代表 transformers 能 import（hub 版本不匹配、venv 没继承主环境 torch 都可能）
    _自检缓存.update({"键": "", "可用": False, "详情": ""})
    if not _隔离可用(解释器):
        raise RuntimeError(
            "隔离运行时装好了但自检不通过（transformers 或 torch 导入失败）。\n"
            f"自检输出：{_自检缓存['详情'] or '（无）'}\n"
            f"可手动执行：\"{解释器}\" -c \"import transformers, torch\" 排查；\n"
            f"或删除目录 {目录} 后重跑，让插件重建。"
        )
    print(f"[{_节点名}] 隔离运行时就绪，transformers {_自检缓存['详情'] or '未知'}")
    return 解释器


class _隔离故障(RuntimeError):
    """常驻进程死了（不是推理出错），调用方据此决定是否回退一次性执行。"""


# 4.46.3 的依赖链会刷一堆与推理无关的告警，过滤掉噪音，只留加载/生成/报错
_噪音 = (
    "absl::InitializeLog",
    "oneDNN custom operations",
    "FutureWarning",
    "warnings.warn",
    "google.api_core",
    "You are using a model of type",
    "Some weights of",
    "You should probably TRAIN",
    "The attention mask and the pad token",
    "Setting `pad_token_id`",
    "seen_tokens",
    "get_max_cache",
    "position_ids",
)

_隔离锁 = threading.RLock()
_隔离 = {
    "proc": None,
    "解释器": None,
    "队列": None,
    "日志": [],
    # 面板要显示「模型在不在显存里」，但向常驻进程问状态会和推理抢同一条 stdin，
    # 所以加载结果由父进程记一份，查询永远不碰子进程
    "已加载目录": "",
    "忙": False,
}


def _插件根() -> Path:
    return Path(__file__).resolve().parents[1]


def _被中断() -> bool:
    """ComfyUI 的取消按钮只置标志位，不会帮我们杀子进程，得自己轮询。"""
    try:
        import comfy.model_management as manager

        return bool(manager.processing_interrupted())
    except Exception:
        return False


def _抛出中断():
    try:
        from comfy.model_management import InterruptProcessingException

        return InterruptProcessingException()
    except Exception:
        return KeyboardInterrupt()


def _杀掉隔离进程(等待: bool = True) -> None:
    """结束常驻进程并释放它占的显存。"""
    with _隔离锁:
        进程 = _隔离.get("proc")
        _隔离.update({"proc": None, "队列": None, "解释器": None, "已加载目录": ""})
    if 进程 is None:
        return
    try:
        if 进程.poll() is None:
            try:
                if 进程.stdin:
                    进程.stdin.write(json.dumps({"action": "exit"}) + "\n")
                    进程.stdin.flush()
            except Exception:
                pass
            try:
                进程.wait(timeout=8 if 等待 else 1)
            except Exception:
                try:
                    进程.kill()
                except Exception:
                    pass
    except Exception:
        pass


def _启动隔离进程(解释器: Path) -> dict:
    with _隔离锁:
        进程 = _隔离.get("proc")
        if 进程 is not None and 进程.poll() is None and _隔离.get("解释器") == str(解释器):
            return _隔离

    _杀掉隔离进程()

    with _隔离锁:
        脚本 = _插件根() / "resources" / "svg_worker.py"
        if not 脚本.exists():
            raise RuntimeError(f"缺少常驻推理脚本：{脚本}")

        日志表: list[str] = []
        _隔离["日志"] = 日志表

        print(f"[{_节点名}] 启动常驻推理进程（模型只在首次加载）", flush=True)
        try:
            进程 = subprocess.Popen(
                [str(解释器), str(脚本)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                cwd=str(_插件根()),
                env=_干净的环境变量(),
            )
        except Exception as error:
            raise _隔离故障(f"无法启动常驻进程：{type(error).__name__}: {error}") from error

        队列: queue.Queue = queue.Queue()

        def 泵日志():
            try:
                for 行 in 进程.stderr:
                    行 = (行 or "").rstrip()
                    if not 行 or any(标记 in 行 for 标记 in _噪音):
                        continue
                    日志表.append(行)
                    if len(日志表) > 80:
                        日志表.pop(0)
                    print(f"[{_节点名}] {行}", flush=True)
            except Exception:
                pass

        def 泵结果():
            try:
                for 行 in 进程.stdout:
                    队列.put(行)
            except Exception:
                pass
            finally:
                队列.put(None)  # 结束哨兵

        threading.Thread(target=泵日志, daemon=True, name="nk-svg-stderr").start()
        threading.Thread(target=泵结果, daemon=True, name="nk-svg-stdout").start()

        _隔离.update({"proc": 进程, "解释器": str(解释器), "队列": 队列})
        return _隔离


def _等结果(队列: queue.Queue, 超时秒: float) -> dict:
    截止 = time.time() + 超时秒
    while True:
        剩余 = 截止 - time.time()
        if 剩余 <= 0:
            raise RuntimeError(f"推理超过 {超时秒 / 60:.0f} 分钟仍未结束，已放弃等待。")

        try:
            行 = 队列.get(timeout=min(0.5, 剩余))
        except queue.Empty:
            if _被中断():
                _杀掉隔离进程()
                raise _抛出中断() from None
            进程 = _隔离.get("proc")
            if 进程 is None or 进程.poll() is not None:
                尾 = "\n".join(_隔离.get("日志", [])[-12:])
                raise _隔离故障(f"常驻推理进程意外退出。\n{尾 or '（无输出）'}")
            continue

        if 行 is None:
            尾 = "\n".join(_隔离.get("日志", [])[-12:])
            raise _隔离故障(f"常驻推理进程已关闭输出。\n{尾 or '（无输出）'}")

        行 = (行 or "").strip()
        if not 行.startswith("{"):
            continue
        try:
            载荷 = json.loads(行)
        except json.JSONDecodeError:
            continue
        if 载荷.get("fatal"):
            raise _隔离故障(f"常驻进程初始化失败：{载荷.get('error')}")
        return 载荷


def _运行常驻(
    解释器: Path,
    模型目录: Path,
    权重文件: Path | None,
    图: Image.Image,
    边长: int,
    最大长度: int,
    温度: float,
    种子: int,
) -> tuple[str, dict]:
    with _隔离锁:
        常驻 = _启动隔离进程(解释器)
        进程 = 常驻["proc"]
        队列 = 常驻["队列"]
        _隔离["忙"] = True

    with TemporaryDirectory(prefix="nk_svg_job_") as 临时:
        图路径 = os.path.join(临时, "input.png")
        输出路径 = os.path.join(临时, "output.svg")
        图.save(图路径, "PNG")
        任务 = {
            "model_dir": str(模型目录),
            "model_file": str(权重文件) if 权重文件 else "",
            "image": 图路径,
            "output": 输出路径,
            "size": int(边长),
            "max_new_tokens": int(最大长度),
            "temperature": float(温度),
            "seed": int(种子),
        }
        try:
            进程.stdin.write(json.dumps(任务, ensure_ascii=False) + "\n")
            进程.stdin.flush()
        except Exception as error:
            with _隔离锁:
                _隔离["忙"] = False
            raise _隔离故障(f"任务提交失败：{type(error).__name__}: {error}") from error

        try:
            载荷 = _等结果(队列, 超时秒=5400)
        finally:
            with _隔离锁:
                _隔离["忙"] = False

        if not 载荷.get("ok"):
            raise RuntimeError(f"隔离运行时推理失败：{载荷.get('error')}")
        if not os.path.exists(输出路径):
            raise RuntimeError("隔离运行时返回成功，但没有写出 SVG 文件。")

        with _隔离锁:
            _隔离["已加载目录"] = str(载荷.get("model_dir") or 模型目录)

        with open(输出路径, "r", encoding="utf-8") as handle:
            return handle.read(), 载荷


def _模型状态() -> dict:
    """面板用的实时状态：常驻进程在不在、模型驻留没有、显存余量多少。

    刻意不去问子进程 —— 状态轮询和推理共用同一条 stdin，问一次就可能把
    推理结果抢走。显存直接从父进程读，读到的本来就是整卡的余量。
    """
    with _隔离锁:
        进程 = _隔离.get("proc")
        已加载 = _隔离.get("已加载目录") or ""
        解释器 = _隔离.get("解释器") or ""
        忙 = bool(_隔离.get("忙"))
    在 = 进程 is not None and 进程.poll() is None

    空闲 = 总量 = 0.0
    try:
        空闲, 总量 = _显存余量()
    except Exception:
        pass

    return {
        "worker": 在,
        "busy": 忙,
        "loaded": bool(在 and 已加载),
        "model_dir": 已加载,
        "interpreter": 解释器,
        "vram_free": round(空闲, 2),
        "vram_total": round(总量, 2),
        "options": _模型选项(),
    }


def _预加载模型(模型目录: Path, 权重文件: Path | None, 允许安装: bool) -> dict:
    """把权重提前灌进显存并留在常驻进程里，供面板的「加载模型」按钮使用。"""
    with _隔离锁:
        if _隔离.get("忙"):
            return {"ok": False, "error": "节点正在推理，等这次跑完再加载模型"}

    解释器 = _隔离解释器()
    if not _隔离可用(解释器):
        if not 允许安装:
            raise RuntimeError(
                "主环境 transformers 不是 4.46.x，且「自动安装隔离环境」是关闭的。\n"
                "把节点里的「自动安装隔离环境」打开，或手动设置 NK_SVG_PYTHON。"
            )
        解释器 = _安装隔离环境(重建=解释器 is not None)

    with _隔离锁:
        常驻 = _启动隔离进程(解释器)
        进程 = 常驻["proc"]
        队列 = 常驻["队列"]
        _隔离["忙"] = True

    try:
        进程.stdin.write(
            json.dumps(
                {
                    "action": "load",
                    "model_dir": str(模型目录),
                    "model_file": str(权重文件) if 权重文件 else "",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        进程.stdin.flush()
        载荷 = _等结果(队列, 超时秒=1800)
    finally:
        with _隔离锁:
            _隔离["忙"] = False

    if not 载荷.get("ok"):
        raise RuntimeError(载荷.get("error") or "加载模型失败（未见具体错误）")

    with _隔离锁:
        _隔离["已加载目录"] = str(载荷.get("model_dir") or 模型目录)

    状态 = _模型状态()
    状态.update({"ok": True, "load_seconds": round(float(载荷.get("load_seconds") or 0.0), 2)})
    return 状态


def _卸载模型() -> dict:
    """让常驻进程释放权重与显存，但保留进程本身（下次加载更快）。"""
    with _隔离锁:
        if _隔离.get("忙"):
            return {"ok": False, "error": "节点正在推理，等这次跑完再卸载"}
        进程 = _隔离.get("proc")
        队列 = _隔离.get("队列")
        在 = 进程 is not None and 进程.poll() is None
        if not 在:
            _隔离["已加载目录"] = ""
            return {"ok": True, "loaded": False, **_模型状态()}
        _隔离["忙"] = True

    try:
        # 清掉可能残留的结果，否则会把旧的 JSON 当成本次回执
        if 队列 is not None:
            while True:
                try:
                    队列.get_nowait()
                except queue.Empty:
                    break
        进程.stdin.write(json.dumps({"action": "unload"}) + "\n")
        进程.stdin.flush()
        _等结果(队列, 超时秒=180)
    except Exception:
        # 子进程没响应就直接结束它，显存一样能释放
        _杀掉隔离进程()
        return {"ok": True, "loaded": False, "killed": True, **_模型状态()}
    finally:
        with _隔离锁:
            _隔离["忙"] = False

    with _隔离锁:
        _隔离["已加载目录"] = ""
    return {"ok": True, "loaded": False, **_模型状态()}


_接口已注册 = False


def _注册模型接口() -> bool:
    """给节点面板注册 /nk_aigc/svg/model/* 三个接口。

    只在 ComfyUI 主进程里生效：隔离运行时（独立 venv）导入本模块时拿不到
    server / aiohttp，静默跳过，不影响推理。
    """
    global _接口已注册
    if _接口已注册:
        return True
    try:
        import asyncio

        from aiohttp import web
        from server import PromptServer

        路由 = PromptServer.instance.routes
    except Exception:
        return False

    @路由.get("/nk_aigc/svg/model/status")
    async def _状态接口(request):
        try:
            return web.json_response(_模型状态())
        except Exception as error:
            return web.json_response(
                {"ok": False, "error": f"{type(error).__name__}: {error}"}, status=500
            )

    @路由.post("/nk_aigc/svg/model/load")
    async def _加载接口(request):
        try:
            数据 = await request.json()
        except Exception:
            数据 = {}
        try:
            目录, 权重文件 = _解析模型目录(str(数据.get("model") or ""))
            if 目录 is None:
                return web.json_response(
                    {
                        "ok": False,
                        "error": "没找到可用的 Unlimited-SVG 权重。"
                                 "可先把「自动下载权重」打开跑一次，或手动放到 models/Unlimited-SVG。",
                    },
                    status=400,
                )
            结果 = await asyncio.to_thread(
                _预加载模型, 目录, 权重文件, bool(数据.get("install", True))
            )
            return web.json_response(结果)
        except Exception as error:
            return web.json_response(
                {"ok": False, "error": f"{type(error).__name__}: {error}"}, status=500
            )

    @路由.post("/nk_aigc/svg/model/unload")
    async def _卸载接口(request):
        try:
            return web.json_response(await asyncio.to_thread(_卸载模型))
        except Exception as error:
            return web.json_response(
                {"ok": False, "error": f"{type(error).__name__}: {error}"}, status=500
            )

    _接口已注册 = True
    print(f"[{_节点名}] 模型接口已注册（status / load / unload）", flush=True)
    return True


def _运行一次性(
    解释器: Path,
    模型目录: Path,
    权重文件: Path | None,
    图: Image.Image,
    边长: int,
    最大长度: int,
    温度: float,
    种子: int,
) -> tuple[str, dict]:
    """兜底：起一个一次性进程跑完就退（常驻进程起不来时使用）。"""
    脚本 = _插件根() / "resources" / "svg_runner.py"
    if not 脚本.exists():
        raise RuntimeError(f"缺少隔离执行脚本：{脚本}")

    print(f"[{_节点名}] 改用一次性进程执行（每次都要重新加载模型）", flush=True)

    with TemporaryDirectory(prefix="nk_svg_job_") as 临时:
        图路径 = os.path.join(临时, "input.png")
        输出路径 = os.path.join(临时, "output.svg")
        任务路径 = os.path.join(临时, "job.json")
        图.save(图路径, "PNG")
        with open(任务路径, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "model_dir": str(模型目录),
                    "model_file": str(权重文件) if 权重文件 else "",
                    "image": 图路径,
                    "output": 输出路径,
                    "size": int(边长),
                    "max_new_tokens": int(最大长度),
                    "temperature": float(温度),
                    "seed": int(种子),
                },
                handle,
                ensure_ascii=False,
            )

        # 一次性 capture 会让用户在几分钟里看不到任何进度，这里边跑边把 stderr 打出来
        try:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

        进程 = subprocess.Popen(
            [str(解释器), str(脚本), 任务路径],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_干净的环境变量(),
        )

        日志尾: list[str] = []

        def _泵日志():
            try:
                for 行 in 进程.stderr:
                    行 = (行 or "").rstrip()
                    if not 行 or any(标记 in 行 for 标记 in _噪音):
                        continue
                    日志尾.append(行)
                    if len(日志尾) > 60:
                        日志尾.pop(0)
                    print(f"[{_节点名}] {行}", flush=True)
            except Exception:
                pass

        泵线程 = threading.Thread(target=_泵日志, daemon=True)
        泵线程.start()
        标准输出 = 进程.stdout.read() if 进程.stdout else ""
        进程.wait(timeout=5400)
        泵线程.join(timeout=10)

        载荷 = None
        for 行 in (标准输出 or "").strip().splitlines():
            if 行.strip().startswith("{"):
                try:
                    载荷 = json.loads(行)
                    break
                except json.JSONDecodeError:
                    continue

        if not 载荷 or not 载荷.get("ok"):
            细节 = (载荷 or {}).get("error") or "\n".join(日志尾[-15:]) or "（无输出）"
            raise RuntimeError(
                "隔离运行时推理失败：\n"
                f"{细节}\n"
                f"（解释器：{解释器}）"
            )

        if not os.path.exists(输出路径):
            raise RuntimeError("隔离运行时返回成功，但没有写出 SVG 文件。")

        with open(输出路径, "r", encoding="utf-8") as handle:
            return handle.read(), 载荷


def _运行隔离(
    模型目录: Path,
    权重文件: Path | None,
    图: Image.Image,
    边长: int,
    最大长度: int,
    温度: float,
    种子: int,
    允许安装: bool,
) -> tuple[str, dict]:
    """把预处理好的画布交给隔离运行时，返回 (SVG 源码, 元信息)。

    优先走常驻进程：模型加载一次（约 40–260 秒）之后，后续任务不再付这份开销。
    常驻进程起不来（缺脚本、venv 坏掉等）才回退一次性执行，保证不彻底跑不动。
    """
    解释器 = _隔离解释器()
    if not _隔离可用(解释器):
        if not 允许安装:
            raise RuntimeError(
                "当前 ComfyUI 的 transformers 是 5.x，模型远程代码需要 4.46.x 才能跑。\n"
                "可以这样处理：\n"
                "  1. 把节点里的「自动安装隔离环境」打开，首次执行会自动建一个只装 4.46.3 的\n"
                f"     隔离运行时（{_隔离目录()}），不动主环境；\n"
                "  2. 或手动指定解释器：设置环境变量 NK_SVG_PYTHON=某套 4.46.x 环境的 python。"
            )
        解释器 = _安装隔离环境(重建=解释器 is not None)

    try:
        return _运行常驻(解释器, 模型目录, 权重文件, 图, 边长, 最大长度, 温度, 种子)
    except _隔离故障 as 故障:
        print(f"[{_节点名}] 常驻进程不可用（{故障}），本次回退一次性执行", flush=True)
        _杀掉隔离进程()
        return _运行一次性(
            解释器, 模型目录, 权重文件, 图, 边长, 最大长度, 温度, 种子
        )


# ══════════════════════════════════════════════════════════════
# 四、模型加载与推理（主环境直跑，transformers < 5 时使用）
# ══════════════════════════════════════════════════════════════


def _卸载引擎() -> None:
    with _引擎锁:
        if _引擎["model"] is not None:
            _引擎["model"] = None
            _引擎["tokenizer"] = None
            _引擎["path"] = None
            _引擎["load_seconds"] = 0.0
            # 必须显式 gc：_挂生成参数 把原始 generate 的绑定方法存回了 model 上，
            # 形成 model → 绑定方法 → model 的引用环，只置空 dict 是释放不掉的
            # （实测显存只退 0.5GB，剩下 6.5GB 全被这个环扣着）
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                try:
                    torch.cuda.ipc_collect()
                except Exception:
                    pass
            print(f"[{_节点名}] 已卸载模型并释放显存")


# ══════════════════════════════════════════════════════════════
# 四之二、ComfyUI 原生量化权重直读（int8_tensorwise + convrot）
#
# 背景：models/Unlimited-SVG 里可能只有一份 xx-int8-convrot.safetensors（3.5GB，
# 比官方 bf16 的 6.7GB 省一半磁盘）。这是 ComfyUI 自己的量化导出格式：
#   <模块>.weight        I8
#   <模块>.weight_scale  F32（逐行，2D 是 [N,1]，MoE 是 [E,N,1]）
#   <模块>.comfy_quant   JSON 头，例如 {"format":"int8_tensorwise","convrot":true,
#                        "convrot_groupsize":256}
# 参数本身没变，只是 q/k/v 融合成 qkv_proj、gate/up 融合成 gate_up_proj、
# MoE 专家堆到第 0 维，并且权重先做了分组正则 Hadamard 旋转再量化。
#
# 下面这套映射是逐张量与官方 bf16 权重比对出来的（q/k/v、gate/up、o_proj、
# down_proj、MoE 专家、视觉塔全部 cos≈0.99997、缩放系数 1.000），所以反量化后
# 与 bf16 等价，不需要再下载 6.7GB 官方权重。
# ══════════════════════════════════════════════════════════════

_量化权重缓存: dict[tuple[str, float, int], bool] = {}
_哈达玛缓存: dict[int, torch.Tensor] = {}
_专家键 = re.compile(
    r"^(?P<前缀>.+\.mlp\.experts)\.(?P<号>\d+)\.(?P<名>down_proj|gate_proj|up_proj)\.weight$"
)


def _读权重头(文件: Path) -> dict:
    """只读 safetensors 的 JSON 头（几 KB～几百 KB），不碰权重本体。"""
    with open(文件, "rb") as handle:
        长度 = struct.unpack("<Q", handle.read(8))[0]
        return json.loads(handle.read(长度).decode("utf-8"))


def _是量化权重(文件: Path) -> bool:
    """判断是不是 ComfyUI 量化导出：存在 <模块>.weight_scale 或 .comfy_quant。"""
    try:
        键 = (str(文件), 文件.stat().st_mtime, 文件.stat().st_size)
    except OSError:
        return False
    if 键 in _量化权重缓存:
        return _量化权重缓存[键]
    结果 = False
    try:
        头 = _读权重头(文件)
        结果 = any(
            k.endswith(".comfy_quant") or k.endswith(".weight_scale") for k in 头
        )
    except Exception:
        结果 = False
    _量化权重缓存[键] = 结果
    return 结果


def _量化权重文件(目录: Path | None) -> Path | None:
    """目录里第一份可用的量化权重（找不到返回 None）。"""
    if 目录 is None:
        return None
    try:
        文件列表 = sorted(目录.glob("*.safetensors"))
    except OSError:
        return None
    for 文件 in 文件列表:
        if _是量化权重(文件):
            return 文件
    return None


def _正则哈达玛(组: int) -> torch.Tensor:
    """comfy_kitchen 里 convrot 用的归一化「正则 Hadamard」矩阵（4 阶 kron 展开）。

    注意不是常见的 Sylvester/Walsh 构造：4×4 基块是 [[1,1,1,-1],[1,1,-1,1],
    [1,-1,1,1],[-1,1,1,1]]，用它 kron 出来的矩阵才是导出时用的那个。用错构造
    做反旋转，余弦相似度只有 0.004（实测），等于把权重彻底打乱。
    """
    if 组 in _哈达玛缓存:
        return _哈达玛缓存[组]
    基 = torch.tensor(
        [[1, 1, 1, -1], [1, 1, -1, 1], [1, -1, 1, 1], [-1, 1, 1, 1]],
        dtype=torch.float32,
    )
    矩阵, 当前 = 基, 4
    while 当前 < 组:
        矩阵 = torch.kron(矩阵, 基)
        当前 *= 4
    矩阵 = (矩阵 / (组 ** 0.5)).contiguous()
    _哈达玛缓存[组] = 矩阵
    return 矩阵


def _量化配置(句柄, 模块: str, 键集: set[str]) -> dict:
    键 = f"{模块}.comfy_quant"
    if 键 not in 键集:
        return {}
    try:
        return json.loads(bytes(句柄.get_tensor(键).tolist()).decode("utf-8"))
    except Exception:
        return {}


def _反量化(句柄, 模块: str, 键集: set[str], 专家: int | None = None) -> torch.Tensor:
    """把 int8 + 逐行 scale（+可选 convrot 反旋转）还原成 float32 权重。"""
    q = 句柄.get_tensor(f"{模块}.weight")
    尺度 = 句柄.get_tensor(f"{模块}.weight_scale").float()
    if 专家 is not None:
        q = q[专家]
        尺度 = 尺度[专家]

    w = q.float() * 尺度.reshape(*尺度.shape, *([1] * (q.ndim - 尺度.ndim)))

    配置 = _量化配置(句柄, 模块, 键集)
    if 配置.get("convrot"):
        组 = int(配置.get("convrot_groupsize", 256) or 256)
        if 组 > 1 and w.shape[-1] % 组 == 0:
            矩阵 = _正则哈达玛(组)
            形状 = w.shape
            w = (w.reshape(-1, 形状[-1] // 组, 组) @ 矩阵).reshape(形状)
    return w


def _拆段规则(键: str) -> tuple[str, int, int] | None:
    """把官方的 q/k/v、gate/up 键反推回量化文件里的融合模块。"""
    for 后缀, 序号 in ((".q_proj.weight", 0), (".k_proj.weight", 1), (".v_proj.weight", 2)):
        if 键.endswith(后缀):
            return 键[: -len(后缀)] + ".qkv_proj", 序号, 3
    for 后缀, 序号 in ((".gate_proj.weight", 0), (".up_proj.weight", 1)):
        if 键.endswith(后缀):
            return 键[: -len(后缀)] + ".gate_up_proj", 序号, 2
    return None


def _官方偏移(目录: Path) -> dict:
    """取官方 bf16 权重的 safetensors 文件头，得到每个张量的字节区间。

    用途只有一个：量化导出时漏掉的个别张量（实测漏了视觉塔的 4D 卷积
    patch_embedding.weight，1.2MB）按字节区间单独补下来，而不是为此重下 6.2GB。
    """
    缓存 = 目录 / "_nksvg_official_offsets.json"
    if 缓存.exists():
        try:
            return json.loads(缓存.read_text(encoding="utf-8"))
        except Exception:
            pass

    import struct as _struct

    地址 = f"{_下载源}/model-00001-of-000001.safetensors"
    头长度 = _struct.unpack(
        "<Q", _取字节区间(地址, 0, 7)
    )[0]
    头部 = json.loads(_取字节区间(地址, 8, 8 + 头长度 - 1).decode("utf-8"))
    头部.pop("__metadata__", None)
    表 = {
        "头部长度": 头长度,
        **{键: 值["data_offsets"] for 键, 值 in 头部.items() if "data_offsets" in 值},
    }
    缓存.write_text(json.dumps(表), encoding="utf-8")
    return 表


def _取字节区间(地址: str, 起: int, 止: int) -> bytes:
    """HTTP Range 只取需要的字节。"""
    请求 = urllib.request.Request(
        地址,
        headers={"Range": f"bytes={起}-{止}", "User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(请求, timeout=300) as 响应:
        return 响应.read()


def _补官方张量(目录: Path, 缺失: list[str], 目标) -> list[str]:
    """把量化文件里缺的张量从官方仓库补齐（通常只有一两个小张量）。"""
    表 = _官方偏移(目录)
    头长度 = int(表.get("头部长度", 0))
    基址 = 8 + 头长度
    地址 = f"{_下载源}/model-00001-of-000001.safetensors"

    补到 = 0
    字节数 = 0
    跳过: list[str] = []
    仍缺: list[str] = []
    for 键 in 缺失:
        区间 = 表.get(键)
        参数 = 目标.get(键)
        if 参数 is None:
            仍缺.append(键)
            continue
        if not 区间:
            # 官方权重里也没有这个键：是 HF 运行时自己生成的缓冲
            # （实测只有 model.vision_model.embeddings.position_ids），保持默认值即可
            跳过.append(键)
            continue
        起, 止 = int(区间[0]), int(区间[1])
        原始 = _取字节区间(地址, 基址 + 起, 基址 + 止 - 1)
        字节数 += len(原始)
        try:
            张量 = torch.frombuffer(bytearray(原始), dtype=torch.bfloat16).reshape(参数.shape)
        except Exception:
            仍缺.append(键)
            continue
        参数.copy_(张量.to(device=参数.device, dtype=参数.dtype))
        补到 += 1

    if 补到:
        print(
            f"[{_节点名}] 量化文件缺 {补到} 个张量，已从官方仓库按区间补齐"
            f"（共 {字节数 / 1024 / 1024:.1f}MB，不涉及 6.2GB 主权重）",
            flush=True,
        )
    if 跳过:
        print(
            f"[{_节点名}] 另有 {len(跳过)} 个运行时缓冲不由权重提供，保持默认："
            + "、".join(跳过[:3]),
            flush=True,
        )
    return 仍缺


def _量化装载(model, 文件: Path) -> dict:
    """把量化文件反量化后逐张量灌进已建好的模型，返回装载统计。"""
    from safetensors import safe_open

    头 = _读权重头(文件)
    键集 = set(头)
    目标 = model.state_dict()
    已装: set[str] = set()
    反量化数 = 0

    def 写(键: str, 张量) -> bool:
        参数 = 目标.get(键)
        if 参数 is None:
            return False
        形状 = tuple(参数.shape)
        if tuple(张量.shape) != 形状:
            # 量化时 in_features 会补零到分组整数倍（如专家 896 → 1024），取前 N 列即可
            if (
                len(形状) == 张量.ndim
                and tuple(张量.shape[:-1]) == 形状[:-1]
                and 张量.shape[-1] >= 形状[-1]
            ):
                张量 = 张量[..., : 形状[-1]]
            else:
                return False
        参数.copy_(张量.to(device=参数.device, dtype=参数.dtype))
        已装.add(键)
        return True

    with safe_open(str(文件), framework="pt", device="cpu") as 句柄:
        # ① 同名张量：非量化权重、bias、norm、视觉塔 qkv 等直接搬
        for 键 in list(目标.keys()):
            模块 = 键[: -len(".weight")] if 键.endswith(".weight") else ""
            if 模块 and f"{模块}.weight_scale" in 键集:
                if 写(键, _反量化(句柄, 模块, 键集)):
                    反量化数 += 1
            elif 键 in 键集:
                写(键, 句柄.get_tensor(键))

        # ② 融合投影拆分：qkv_proj → q/k/v，gate_up_proj → gate/up（含 shared_experts）
        for 键 in list(目标.keys()):
            if 键 in 已装:
                continue
            规则 = _拆段规则(键)
            if 规则 is None:
                continue
            源模块, 序号, 份数 = 规则
            if f"{源模块}.weight" not in 键集:
                continue
            w = _反量化(句柄, 源模块, 键集)
            行 = w.shape[0] // 份数
            写(键, w[序号 * 行 : (序号 + 1) * 行])

        # ③ MoE 专家：逐个专家反量化，避免 64×1792×1280 的 float32 峰值（约 590MB）
        for 键 in list(目标.keys()):
            if 键 in 已装:
                continue
            匹配 = _专家键.match(键)
            if 匹配 is None:
                continue
            前缀 = 匹配.group("前缀")
            号 = int(匹配.group("号"))
            名 = 匹配.group("名")
            源模块 = f"{前缀}.gate_up_proj" if 名 in ("gate_proj", "up_proj") else f"{前缀}.down_proj"
            if f"{源模块}.weight" not in 键集:
                continue
            w = _反量化(句柄, 源模块, 键集, 专家=号)
            if 名 in ("gate_proj", "up_proj"):
                半 = w.shape[0] // 2
                w = w[:半] if 名 == "gate_proj" else w[半:]
            写(键, w)

    缺失 = [键 for 键 in 目标.keys() if 键 not in 已装]
    if 缺失:
        缺失 = _补官方张量(文件.parent, 缺失, 目标)
    已装.update(键 for 键 in 目标.keys() if 键 not in 缺失)
    return {
        "已装": len(已装),
        "总数": len(目标),
        "反量化": 反量化数,
        "缺失": 缺失,
    }


def _从量化权重建模型(config, 文件: Path):
    """按配置建空模型，再把反量化权重逐张量灌进去（峰值内存远低于 load_state_dict）。"""
    from transformers import AutoModel

    print(f"[{_节点名}] 量化权重直读：{文件.name}（int8 + convrot 反量化）", flush=True)
    model = AutoModel.from_config(
        config,
        trust_remote_code=True,
        torch_dtype=torch.bfloat16,
        attn_implementation="eager",
    )
    model = model.eval()
    if not torch.cuda.is_available():
        raise RuntimeError("量化权重直读需要 CUDA（该模型的推理代码固定 .cuda()）")
    # 先占住显存再逐张量覆盖：CPU 侧只留一个张量的反量化结果
    model = model.to("cuda")
    统计 = _量化装载(model, 文件)
    print(
        f"[{_节点名}] 量化装载：{统计['已装']}/{统计['总数']} 个张量"
        f"（反量化 {统计['反量化']} 个，缺失 {len(统计['缺失'])} 个）",
        flush=True,
    )
    if 统计["缺失"]:
        raise RuntimeError(
            "这份量化权重缺少以下张量，无法加载（确认文件是否下载完整）：\n  "
            + "\n  ".join(统计["缺失"][:8])
        )
    return model


_量化配套 = (
    "config.json",
    "configuration_deepseek_v2.py",
    "conversation.py",
    "deepencoder.py",
    "modeling_deepseekv2.py",
    "modeling_unlimitedsvg.py",
    "processor_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
)


def _嵌入写出(文件: Path, 键: str, 目标: Path) -> bool:
    """量化文件里内嵌了 config_json / tokenizer_json，网络不通时可以用它兜底。"""
    from safetensors import safe_open

    try:
        with safe_open(str(文件), framework="pt", device="cpu") as 句柄:
            if 键 not in 句柄.keys():
                return False
            文本 = bytes(句柄.get_tensor(键).tolist()).decode("utf-8")
        json.loads(文本)
    except Exception:
        return False
    目标.write_text(文本, encoding="utf-8")
    return True


def _准备量化目录(目录: Path, 文件: Path) -> None:
    """量化文件本身不含建模代码和 tokenizer 文本文件，缺什么补什么（合计约 1MB）。"""
    缺 = [名 for 名 in _量化配套 if not (目录 / 名).exists()]
    if not 缺:
        return
    print(
        f"[{_节点名}] 量化权重缺少 {len(缺)} 个配套文件，从 ModelScope 补齐（合计约 1MB）："
        + "、".join(缺),
        flush=True,
    )
    失败: list[str] = []
    for 名 in 缺:
        try:
            _下载单文件(f"{_下载源}/{名}", 目录 / 名)
        except Exception as error:
            失败.append(f"{名}: {error}")

    # config / tokenizer 还能从权重里内嵌的副本恢复，避免网络不通时彻底卡死
    if not (目录 / "config.json").exists():
        _嵌入写出(文件, "config_json", 目录 / "config.json")
    if not (目录 / "tokenizer.json").exists():
        _嵌入写出(文件, "tokenizer_json", 目录 / "tokenizer.json")

    still = [名 for 名 in _量化配套 if not (目录 / 名).exists()]
    if still:
        raise RuntimeError(
            "量化权重配套文件补齐失败（检查网络后重试，或手动把这些文件放进 "
            f"{目录}）：\n  " + "\n  ".join(still) + ("\n" + "\n".join(失败) if 失败 else "")
        )

    # 下载中断留下的 .part 会在下次续传时把新内容接在旧字节后面，必须清掉
    for 名 in _量化配套:
        残留 = 目录 / (名 + ".part")
        if 残留.exists():
            try:
                残留.unlink()
            except OSError:
                pass


def _加载引擎(模型目录: Path, 权重文件: Path | None = None) -> dict:
    """加载 tokenizer + 模型，返回引擎字典（进程内常驻）。"""
    if _transformers主版本() >= 5:
        # 正常流程走不到这里：_决定运行方式 已把 5.x 改派到隔离运行时。
        # 保留这道闸门是为了万一有人直接调 _加载引擎（或用旧代码路径）时给个明白话。
        raise RuntimeError(
            "当前环境的 transformers 是 5.x，模型远程代码里的 LlamaAttention 签名已改变，"
            "无法在主环境加载（上游不兼容，不是配置问题）。\n"
            "把「运行方式」改成「自动（推荐）」或「隔离环境」，"
            "由插件内的 4.46.3 运行时执行即可。"
        )

    with _引擎锁:
        缓存键 = f"{模型目录}|{权重文件.name if 权重文件 else ''}"
        if _引擎["model"] is not None and _引擎["path"] == 缓存键:
            return _引擎

        _打兼容补丁()
        from transformers import AutoConfig, AutoModel, AutoTokenizer

        if not torch.cuda.is_available():
            raise RuntimeError(
                "Unlimited-SVG 的推理代码固定走 CUDA（内部使用 .cuda() 与 autocast），"
                "当前环境没有可用显卡，节点无法执行。"
            )

        开始 = time.time()
        print(f"[{_节点名}] 正在加载模型：{模型目录}")

        tokenizer = AutoTokenizer.from_pretrained(str(模型目录), trust_remote_code=True)
        config = _修复配置(
            AutoConfig.from_pretrained(str(模型目录), trust_remote_code=True),
            模型目录,
        )

        基础参数 = {
            "config": config,
            "trust_remote_code": True,
            "use_safetensors": True,
            "torch_dtype": torch.bfloat16,
            # 官方要求 eager：Windows 没有 flash-attn，也不该悄悄换实现
            "attn_implementation": "eager",
        }

        # 选中量化权重时走专线：先按 config 建空模型，再逐张量灌入反量化结果
        量化模型 = None
        if 权重文件 is not None and _是量化权重(权重文件):
            量化模型 = _从量化权重建模型(config, 权重文件)

        weights = sorted(模型目录.glob("model*.safetensors"))
        model = 量化模型
        失败记录: list[str] = []

        # 加载顺序按「内存占用从低到高」排：
        #   16GB 内存的机器上，官方 infer_hf.py 的全量 state_dict 方式会在内存里
        #   同时放两份 6.7GB 权重，直接进交换区，几分钟都加载不完。
        #   所以先试低内存 + 直接铺到显卡，失败再逐级回退。
        #   量化权重已在上面单独建好（model 非 None），这里就跳过官方权重方案。
        方案表 = () if 量化模型 is not None else (
            ("低内存直载显卡", {**基础参数, "low_cpu_mem_usage": True, "device_map": "cuda:0"}),
            ("低内存先建后搬", {**基础参数, "low_cpu_mem_usage": True}),
        )
        for 方案, 参数 in 方案表:
            try:
                print(f"[{_节点名}] 加载方案：{方案}")
                model = AutoModel.from_pretrained(str(模型目录), **参数)
                break
            except Exception as error:
                失败记录.append(f"{方案}: {type(error).__name__}: {error}")
                print(f"[{_节点名}] 方案「{方案}」不可用：{error}")
                model = None
                gc.collect()
                torch.cuda.empty_cache()

        if model is None:
            # 兜底：先按配置建空模型，再灌权重。
            # transformers 5.x 起 from_pretrained 不再允许同时传 state_dict，
            # 只能走 from_config + load_state_dict（内存峰值最高，仅当前两条路都不通时使用）。
            from safetensors.torch import load_file

            print(f"[{_节点名}] 回退到「先建后灌」加载（内存占用高，需要 ≥14GB 可用内存）")
            try:
                model = AutoModel.from_config(
                    config,
                    trust_remote_code=True,
                    torch_dtype=torch.bfloat16,
                    attn_implementation="eager",
                )
                model.load_state_dict(load_file(str(weights[0])), strict=False)
            except Exception as error:
                失败记录.append(f"先建后灌: {type(error).__name__}: {error}")
                raise RuntimeError(
                    "Unlimited-SVG 模型加载失败，已尝试所有方案：\n" + "\n".join(失败记录)
                ) from error

        model = model.eval()
        if next(model.parameters()).device.type != "cuda":
            model = model.cuda()

        显存 = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        if 显存 < 10:
            print(
                f"[{_节点名}] 提示：当前显卡约 {显存:.1f}GB，2048 分辨率推理可能显存不足，"
                "建议关闭其他常驻模型或勾选「执行后卸载模型」。"
            )

        _引擎.update(
            {
                "model": model,
                "tokenizer": tokenizer,
                "path": 缓存键,
                "load_seconds": time.time() - 开始,
            }
        )
        print(f"[{_节点名}] 模型加载完成，用时 {_引擎['load_seconds']:.1f}s")
        return _引擎


_收尾模式 = re.compile(r"</\s*svg\s*>")


class _SVG收尾判据:
    """提前收手的判据：模型吐完 </svg> 就停，不等它把 max_new_tokens 跑满。

    为什么必须有这个：模型的收尾标记是 </svg>，但它并不总会吐 EOS。户型图、
    表格这类密集画面很容易一路生成到上限——跑到 3 万 token 在 12GB 卡上就是
    十几分钟，用户看到的只有「一直在转」。这里每步只解码输出尾部 32 个 token
    （开销约 1ms），命中收尾就立刻停，同时每 10 秒往控制台播报一次进度。
    """

    def __init__(self, tokenizer, 提示长度: int, 统计: dict):
        self.tokenizer = tokenizer
        self.提示长度 = int(提示长度)
        self.统计 = 统计
        self.开始 = time.time()
        self.上次播报 = 0.0

    def __call__(self, input_ids, scores, **kwargs):
        长度 = int(input_ids.shape[1])
        已生成 = max(0, 长度 - self.提示长度)
        self.统计["tokens"] = 已生成

        尾部 = input_ids[0, max(self.提示长度, 长度 - 32) :].tolist()
        try:
            文本 = self.tokenizer.decode(尾部, skip_special_tokens=False)
        except Exception:
            文本 = ""
        if 文本 and _收尾模式.search(文本):
            self.统计["命中收尾"] = True
            return True

        现在 = time.time()
        if 现在 - self.上次播报 >= 10.0:
            self.上次播报 = 现在
            用时 = 现在 - self.开始
            速度 = 已生成 / 用时 if 用时 > 0 else 0.0
            print(
                f"[{_节点名}] 已生成 {已生成} token（{速度:.1f} token/s，已用 {用时:.0f}s）",
                flush=True,
            )
        return False


def _挂生成参数(model, tokenizer, 最大长度: int, 温度: float, 种子: int) -> None:
    """为本次执行改写 generate 参数。

    模型 infer() 内部把 max_new_tokens 写死成 8192、no_repeat_ngram_size 写死成 35，
    复杂图很容易被截断；官方的做法就是包一层 generate 强制放宽，这里照做，
    同时挂上 </svg> 早停判据。
    """
    if getattr(model, "_nk_原始generate", None) is None:
        原始生成 = getattr(model, "generate", None)
        if 原始生成 is None:
            # 没有 generate 的实现（例如自定义模型），不强行改写，交给 infer 自己处理
            torch.manual_seed(int(种子))
            return
        model._nk_原始generate = 原始生成

    def 受控生成(*args, **kwargs):
        from transformers import StoppingCriteriaList

        输入 = args[0] if args else kwargs.get("input_ids")
        提示长度 = int(输入.shape[-1]) if hasattr(输入, "shape") else 0

        统计 = {"tokens": 0, "命中收尾": False, "秒": 0.0}
        判据 = _SVG收尾判据(tokenizer, 提示长度, 统计)

        kwargs.pop("temperature", None)
        kwargs.update(
            max_new_tokens=int(最大长度),
            # 官方 infer_hf.py：no_repeat_ngram_size=0 + repetition_penalty=1，
            # SVG 里大量重复的路径片段是正常现象，禁重复反而会画坏
            no_repeat_ngram_size=0,
            repetition_penalty=1.0,
            use_cache=True,
        )
        if 温度 > 0:
            kwargs.update(do_sample=True, temperature=float(温度), top_p=0.9, top_k=50)
        else:
            kwargs.update(do_sample=False)
        kwargs["stopping_criteria"] = StoppingCriteriaList([判据])

        开始 = time.time()
        try:
            return model._nk_原始generate(*args, **kwargs)
        finally:
            统计["秒"] = time.time() - 开始
            model._nk_统计 = dict(统计)

    model.generate = 受控生成
    torch.manual_seed(int(种子))


def _执行推理(
    引擎: dict, 图: Image.Image, 最大长度: int, 温度: float, 种子: int, 边长: int = _画布边长
) -> str:
    model = 引擎["model"]
    tokenizer = 引擎["tokenizer"]
    _挂生成参数(model, tokenizer, 最大长度, 温度, 种子)

    with TemporaryDirectory(prefix="nk_svg_") as 临时:
        输入路径 = os.path.join(临时, "input.png")
        图.save(输入路径, "PNG")

        with torch.inference_mode():
            原文 = model.infer(
                tokenizer=tokenizer,
                prompt=_提示词,
                image_file=输入路径,
                output_path=临时,
                base_size=边长,
                image_size=边长,
                crop_mode=False,
                eval_mode=True,
            )

    return (原文 or "").strip()


# ══════════════════════════════════════════════════════════════
# 五、图像与遮罩预处理
# ══════════════════════════════════════════════════════════════


def _取帧(images, 序号: int) -> Image.Image:
    """IMAGE（[批次,高,宽,通道]）→ 指定帧的 PIL 图。"""
    if images is None:
        raise ValueError("「图像」没有接入，请把要矢量化的图像连到该输入端。")
    if not hasattr(images, "shape") or len(images.shape) != 4:
        raise ValueError(
            f"「图像」的数据格式不对：期望 [批次, 高, 宽, 通道]，"
            f"实际是 {getattr(images, 'shape', type(images))}"
        )

    总数 = int(images.shape[0])
    if 总数 <= 0:
        raise ValueError("「图像」是空批次，没有可处理的内容。")
    索引 = max(1, min(int(序号), 总数)) - 1

    arr = images[索引].detach().to(torch.float32).cpu().numpy()
    arr = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)

    if arr.ndim == 2:
        return Image.fromarray(arr, "L").convert("RGB")
    if arr.shape[2] == 1:
        return Image.fromarray(arr[..., 0], "L").convert("RGB")
    if arr.shape[2] >= 4:
        rgba = Image.fromarray(arr[..., :4], "RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.split()[-1])
        return white
    return Image.fromarray(arr[..., :3], "RGB")


def _遮罩转图(mask, 目标尺寸: tuple[int, int]) -> Image.Image | None:
    """MASK（[批次,H,W] / [H,W]）→ 与目标同尺寸的 L 通道遮罩。"""
    if mask is None:
        return None

    if isinstance(mask, torch.Tensor):
        arr = mask.detach().to(torch.float32).cpu().numpy()
    else:
        arr = np.asarray(mask, dtype=np.float32)

    arr = np.squeeze(arr)
    if arr.ndim == 3:  # 批次里取第一张
        arr = arr[0]
    if arr.ndim != 2:
        raise ValueError(f"「遮罩」的维度不对：期望 [高, 宽]，实际是 {arr.shape}")

    arr = np.clip(arr, 0.0, 1.0)
    gray = Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), "L")
    if gray.size != 目标尺寸:
        gray = gray.resize(目标尺寸, Image.BILINEAR)
    return gray


def _遮罩内填白(图: Image.Image, 遮罩: Image.Image | None, 阈值: float, 羽化: int) -> Image.Image:
    """遮罩命中区域刷成白色，其余保持原样（节点约定的遮罩语义）。"""
    if 遮罩 is None:
        return 图

    binary = 遮罩.point(lambda v: 255 if v >= int(阈值 * 255) else 0)
    if 羽化 > 0:
        binary = binary.filter(ImageFilter.GaussianBlur(radius=float(羽化)))

    white = Image.new("RGB", 图.size, (255, 255, 255))
    return Image.composite(white, 图, binary)


def _贴到画布(图: Image.Image, 填充色: tuple[int, int, int], 边长: int = _画布边长) -> Image.Image:
    """长边缩放到边长后等比居中贴到方形画布（与官方 infer_hf.py 的 2048 做法一致）。"""
    return ImageOps.pad(
        图,
        (边长, 边长),
        method=Image.Resampling.BICUBIC,
        color=填充色,
    )


# ══════════════════════════════════════════════════════════════
# 六、SVG 提取、校验与落盘
# ══════════════════════════════════════════════════════════════


def _提取SVG(原文: str) -> tuple[str, ElementTree.Element]:
    """从模型输出里抠出 <svg>…</svg>，补 xmlns，并做 XML 合法性校验。"""
    text = (原文 or "").strip()
    if not text:
        raise RuntimeError(
            f"「{_节点名}」模型没有返回任何内容。可能是显存不足导致生成中断，"
            "或提示词/输入图像异常，请重试。"
        )

    text = re.sub(r"^```(?:svg|xml)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    match = re.search(r"<svg\b.*?</svg>", text, flags=re.DOTALL | re.IGNORECASE)
    if match is None:
        raise RuntimeError(
            f"「{_节点名}」输出里没有完整的 <svg> 标签，说明生成被截断或跑偏。\n"
            f"可尝试：把「最大生成长度」调到 30000、图像类型按内容选择、换一张更简单的图。\n"
            f"输出片段：{text[:300]}"
        )

    svg = match.group(0)

    # 模型偶尔省略 xmlns：浏览器容错，但单独打开 .svg 文件时必须要有
    head = svg[: svg.find(">") + 1]
    if "xmlns=" not in head:
        svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)

    try:
        树 = ElementTree.fromstring(svg)
    except ElementTree.ParseError as error:
        raise RuntimeError(
            f"「{_节点名}」生成的 SVG 不是合法 XML：{error}\n"
            "通常是复杂图触发了重复循环导致标签闭合错误。"
            "建议降低「温度」或改用更简单的源图后重试。\n"
            f"输出片段：{svg[:300]}"
        ) from error

    return svg, 树


def _显存余量() -> tuple[float, float]:
    """返回 (空闲GB, 总量GB)。

    优先问 nvidia-smi：Windows 下 `torch.cuda.mem_get_info()` 给的是本进程视角的
    余量，常驻推理进程占的那 6~7GB 在父进程里读不到 —— 实测父进程报「10.7GB 空闲」
    而 nvidia-smi 显示只剩 4.7GB。用错这个数会让「自动」误判成能跑 2048。
    """
    try:
        结果 = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if 结果.returncode == 0 and (结果.stdout or "").strip():
            行 = 结果.stdout.strip().splitlines()[0]
            空闲, 总量 = [float(x) for x in 行.split(",")[:2]]
            return 空闲 / 1024.0, 总量 / 1024.0
    except Exception:
        pass
    try:
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            return free / 1024**3, total / 1024**3
    except Exception:
        pass
    return 0.0, 0.0


def _选择边长(选择: str) -> int:
    """按显存选推理边长。

    官方口径是 2048×2048 整图推理，实测 12GB 显卡跑 2048 会在视觉编码器阶段
    把显存打满（驱动直接报 Failed to create GPU mapping），1024 可以稳定跑。
    所以「自动」按当前空闲显存判断，够就 2048，不够就退 1024。

    显式选了更小的边长就照办：输出 token 数与画面细节强相关，768/512 生成量
    大约是 1024 的 40%/20%，用来快速试构图很划算。
    """
    for 边长 in (2048, 1024, 768, 512):
        if 选择.startswith(str(边长)):
            return 边长

    try:
        空闲, _总量 = _显存余量()
        # 实测 2048：权重 6.53GB 常驻 + 视觉编码器单次激活约 6.0GB ≈ 12.5GB 峰值，
        # 12GB 显卡必然 OOM，所以阈值取 12.0GB（含安全余量），不够就退 1024。
        if 空闲 >= 12.0:
            return 2048
        print(
            f"[{_节点名}] 空闲显存 {空闲:.1f}GB，跑 2048 需要约 12.5GB，本次自动使用 1024"
        )
        return 1024
    except Exception:
        return 1024


def _SVG尺寸(树: ElementTree.Element, 默认边长: int = _画布边长) -> tuple[int, int]:
    """优先读 width/height，读不到就退回 viewBox，再不行按 2048 处理。"""
    def _数值(raw: str | None) -> float | None:
        if not raw:
            return None
        命中 = re.match(r"\s*([0-9.]+)", str(raw))
        return float(命中.group(1)) if 命中 else None

    宽 = _数值(树.get("width"))
    高 = _数值(树.get("height"))
    if 宽 and 高:
        return int(round(宽)), int(round(高))

    viewbox = 树.get("viewBox") or 树.get("viewbox")
    if viewbox:
        片段 = re.split(r"[,\s]+", viewbox.strip())
        if len(片段) == 4:
            try:
                return int(round(float(片段[2]))), int(round(float(片段[3])))
            except ValueError:
                pass
    return 默认边长, 默认边长


def _保存SVG(
    svg: str, 前缀: str, 目录: str, 宽: int, 高: int, 根: str | None = None
) -> dict:
    """按 ComfyUI 的编号规则写盘，返回 /view 需要的描述。

    注意 subfolder 的语义：`get_save_image_path` 返回的是相对「传入目录」的路径，
    而 /view 只接受相对 output/ 或 temp/ **根目录** 的路径。我们写的是
    output/svg/，若直接把空串交给前端，浏览器会去 output/ 下找同名文件而拿到
    404 —— 表现就是节点里的预览框一片空白。所以按 根 重新算一次相对路径。
    """
    完整目录, 文件名, 序号, 子目录, _ = folder_paths.get_save_image_path(
        前缀 or "NK_SVG", 目录, 宽, 高
    )
    os.makedirs(完整目录, exist_ok=True)
    名称 = f"{文件名}_{序号:05}_.svg"
    # newline="\n" 是必须的：Windows 文本模式会把 \n 翻成 \r\n，
    # 这样同一个 SVG 在「保存SVG」节点里存出来会差 N 个字节，两份文件校验对不上
    with open(os.path.join(完整目录, 名称), "w", encoding="utf-8", newline="\n") as handle:
        handle.write('<?xml version="1.0" encoding="UTF-8"?>\n' + svg)

    视图子目录 = 子目录 or ""
    if 根:
        try:
            相对 = os.path.relpath(完整目录, 根).replace("\\", "/")
            视图子目录 = "" if 相对 in (".", "") else 相对
        except ValueError:
            # 不同盘符等情况算不出相对路径，保留原值
            视图子目录 = 子目录 or ""
    return {"filename": 名称, "subfolder": 视图子目录, "type": "output"}


# ══════════════════════════════════════════════════════════════
# 七、节点本体
# ══════════════════════════════════════════════════════════════


class NK_AIGC_ImageToVectorSVG:
    """南光AIGC-图像转矢量SVG"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "图像": ("IMAGE", {
                    "tooltip": "要矢量化的位图。批次输入时按「批次取帧」选其中一帧",
                }),
                "图像类型": (list(_温度表.keys()) + [_自定义], {
                    "default": "图标/Logo",
                    "tooltip": "按内容选：图形越规整温度越低（保几何与文字），"
                               "照片类温度高一些可避免重复循环。切换后会自动同步「温度」",
                }),
                "温度": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 1.0, "step": 0.05,
                    "tooltip": "0 = 严格贪心解码，结果稳定可复现；"
                               "大于 0 走随机采样，配合「随机种子」可复现",
                }),
                "最大生成长度": ("INT", {
                    "default": 30000, "min": 2048, "max": 32000, "step": 512,
                    "tooltip": "复杂图的 SVG 常超过 1 万 token，默认 30000；"
                               "被截断时可再放宽，但会更慢",
                }),
                "画布填充": (["灰底(官方)", "白底"], {
                    "default": "灰底(官方)",
                    "tooltip": "等比缩放后补齐到方形画布的空白区颜色。"
                               "官方用中性灰；白底素材可试白底，减少灰色边框被重绘",
                }),
                "推理分辨率": (["自动（按显存选择）", "2048（官方精度）", "1024（低显存）"], {
                    "default": "自动（按显存选择）",
                    "tooltip": "官方按 2048 整图推理，实测峰值约 12.5GB（权重 6.5GB + 激活 6GB）；"
                               "12GB 及以下显卡建议「自动」，会按空闲显存退到 1024 稳定出图。"
                               "实测降分辨率不会变快：768 下画面细节变少，模型反而生成更多冗余路径",
                }),
                "遮罩阈值": ("FLOAT", {
                    "default": 0.5, "min": 0.0, "max": 1.0, "step": 0.05,
                    "tooltip": "遮罩值大于该阈值视为命中，命中区域会被刷白（不参与矢量化）",
                }),
                "遮罩羽化": ("INT", {
                    "default": 0, "min": 0, "max": 64, "step": 2,
                    "tooltip": "对遮罩边缘做高斯羽化（像素），避免填白边界出现硬切口",
                }),
                "批次取帧": ("INT", {
                    "default": 1, "min": 1, "max": 256, "step": 1,
                    "tooltip": "图像是批次时取第几帧（超出自动取最后一帧）",
                }),
                "随机种子": ("INT", {
                    "default": 0, "min": 0, "max": 0xFFFFFFFF, "step": 1,
                    "tooltip": "仅「温度」大于 0 时生效；固定种子可复现同一张结果",
                }),
                "文件前缀": ("STRING", {
                    "default": "NK_SVG", "multiline": False,
                    "tooltip": "保存到 output/svg 时的文件名前缀，建议用英文避免路径编码问题",
                }),
                "保存文件": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "把 SVG 写进 ComfyUI/output/svg；关闭则只在 temp 里留一份预览",
                }),
                "自动下载权重": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "找不到 models/Unlimited-SVG 时自动从 ModelScope 下载约 6.7GB 权重",
                }),
                "运行方式": (["自动（推荐）", "隔离环境", "当前环境"], {
                    "default": "自动（推荐）",
                    "tooltip": "自动：transformers 4.x 直接在当前环境跑，5.x 走隔离运行时。"
                               "隔离环境：固定用插件内的 4.46.3 运行时（首次自动安装，约 40MB）；"
                               "当前环境：直接用 ComfyUI 的 transformers——实测 5.x 无法加载该模型，"
                               "选它也会自动改走隔离运行时，不必手动改",
                }),
                "自动安装隔离环境": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "首次使用隔离环境时自动建 venv 并装 transformers 4.46.3（约 40MB，"
                               "复用主环境 torch，不动 ComfyUI 现有依赖）",
                }),
                "执行后卸载模型": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "勾上则在出图后释放约 7GB 显存并结束常驻进程，后续采样不会抢显存；"
                               "代价是下次执行要重新加载模型（约 40–260 秒）。"
                               "连跑多张时保持关闭最省时间",
                }),
                "模型来源": (_模型选项(), {
                    "default": _自动模型,
                    "tooltip": "扫描 models 目录下所有权重完整的 Unlimited-SVG 目录，可放多份切换。"
                               "新增或删除模型目录后，刷新浏览器页面即可看到新选项",
                }),
                "强制重载模型": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "勾上则本次执行前结束常驻进程并重新加载权重；"
                               "换过权重文件、或怀疑显存里残留旧模型时用",
                }),
            },
            "optional": {
                "遮罩": ("MASK", {
                    "tooltip": "可选。遮罩命中区域会刷成白色，用于去掉画面里的干扰元素；"
                               "不接则整图参与矢量化",
                }),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("SVG",)
    FUNCTION = "转SVG"
    CATEGORY = CATEGORY
    # 输出端不接东西时普通节点会被跳过，那样节点内就不会出预览；设成输出节点保证执行
    OUTPUT_NODE = True
    DESCRIPTION = (
        "把位图重绘成可编辑的矢量 SVG：百度 ERNIE 多模态团队开源的 Unlimited-SVG 本地推理，"
        "输出 SVG 源码并保存文件，节点内直接矢量预览"
    )

    @classmethod
    def VALIDATE_INPUTS(cls, 模型来源=None, 运行方式=None):
        """接管这两个动态下拉的校验。

        ComfyUI 会拿 INPUT_TYPES 里当场扫出来的列表去卡工作流里的旧值：模型目录
        被移走/权重没下完时列表会缩水，旧工作流里的 "Unlimited-SVG" 就不在列表里，
        整个 prompt 直接被判 value_not_in_list 丢弃（连下游保存节点一起失效）。
        参数名出现在 VALIDATE_INPUTS 里即跳过名单校验，真正取值在转SVG 里做，
        拿不到目标目录会打日志并回退到自动探测，不会中断。
        """
        return True

    def 转SVG(
        self,
        图像,
        图像类型,
        温度,
        最大生成长度,
        画布填充,
        推理分辨率,
        遮罩阈值,
        遮罩羽化,
        批次取帧,
        随机种子,
        文件前缀,
        保存文件,
        自动下载权重,
        运行方式,
        自动安装隔离环境,
        执行后卸载模型,
        模型来源=_自动模型,
        强制重载模型=False,
        遮罩=None,
    ):
        开始 = time.time()

        # ── 1. 实际采样温度：选了预设类型就以预设为准，避免 UI 值被旧工作流带偏 ──
        实际温度 = float(温度)
        if 图像类型 != _自定义:
            实际温度 = float(_温度表.get(图像类型, 实际温度))

        # ── 2. 取图 + 遮罩填白 + 贴画布 ──
        原图 = _取帧(图像, 批次取帧)
        原宽, 原高 = 原图.size

        遮罩图 = _遮罩转图(遮罩, 原图.size)
        处理图 = _遮罩内填白(原图, 遮罩图, float(遮罩阈值), int(遮罩羽化))

        填充色 = (127, 127, 127) if 画布填充.startswith("灰底") else (255, 255, 255)
        边长 = _选择边长(推理分辨率)
        画布图 = _贴到画布(处理图, 填充色, 边长)

        print(
            f"[{_节点名}] 输入 {原宽}×{原高} → 画布 {边长}×{边长} | "
            f"类型 {图像类型} | 温度 {实际温度:.2f} | "
            f"遮罩 {'有' if 遮罩图 is not None else '无'}"
        )

        # ── 3. 权重 ──
        模型目录, 权重文件 = _解析模型目录(模型来源)
        if 模型目录 is not None:
            print(
                f"[{_节点名}] 模型目录：{模型目录}"
                + (f" | 权重文件：{权重文件.name}（量化直读）" if 权重文件 else ""),
                flush=True,
            )
        else:
            模型目录 = _确保模型目录(bool(自动下载权重))
            权重文件 = _量化权重文件(模型目录)

        if 权重文件 is not None:
            _准备量化目录(模型目录, 权重文件)

        # ── 4. 选运行环境：主环境 5.x 与模型远程代码不兼容，必须落到隔离运行时 ──
        实际方式 = _决定运行方式(运行方式)
        print(
            f"[{_节点名}] 运行方式：{实际方式}"
            f"（主环境 transformers {_transformers主版本() or '未安装'}）"
        )

        if 强制重载模型:
            print(f"[{_节点名}] 按「强制重载模型」结束常驻进程，本次重新加载权重", flush=True)
            _杀掉隔离进程()

        推理开始 = time.time()
        生成统计 = {"tokens": 0, "early_stop": False, "generate_seconds": 0.0}
        try:
            if 实际方式 == "隔离环境":
                svg, 载荷 = _运行隔离(
                    模型目录, 权重文件, 画布图, 边长, int(最大生成长度), 实际温度,
                    int(随机种子), bool(自动安装隔离环境),
                )
                宽 = int(载荷.get("width") or 边长)
                高 = int(载荷.get("height") or 边长)
                元素数 = int(载荷.get("elements") or 0)
                生成统计 = {
                    "tokens": int(载荷.get("tokens") or 0),
                    "early_stop": bool(载荷.get("early_stop")),
                    "generate_seconds": float(载荷.get("generate_seconds") or 0.0),
                }
            else:
                引擎 = _加载引擎(模型目录, 权重文件)
                原文 = _执行推理(
                    引擎, 画布图, int(最大生成长度), 实际温度, int(随机种子), 边长
                )
                svg, 树 = _提取SVG(原文)
                宽, 高 = _SVG尺寸(树, 边长)
                元素数 = max(0, len(list(树.iter())) - 1)
                统计 = getattr(引擎["model"], "_nk_统计", {}) or {}
                生成统计 = {
                    "tokens": int(统计.get("tokens", 0)),
                    "early_stop": bool(统计.get("命中收尾")),
                    "generate_seconds": float(统计.get("秒", 0.0)),
                }
                if 执行后卸载模型:
                    _卸载引擎()
        except torch.cuda.OutOfMemoryError as error:
            _卸载引擎()
            _杀掉隔离进程()
            raise RuntimeError(
                "显存不足。实测 Unlimited-SVG 在 2048 整图推理下峰值约 12.5GB，"
                "12GB 显卡跑不动。\n"
                "可以这样处理：\n"
                "  1. 把「推理分辨率」改成「1024（低显存）」，12GB 显卡可稳定跑；\n"
                "  2. 勾选「执行后卸载模型」，确保前面的流程不占着显存；\n"
                "  3. 关闭其他常驻显存的节点（大模型加载器、视频模型等）。"
            ) from error
        except RuntimeError as error:
            # 隔离模式下显存不足发生在子进程里，只能靠错误文本识别
            if "out of memory" in str(error).lower() or "GPU mapping" in str(error):
                _杀掉隔离进程()
                raise RuntimeError(
                    "显存不足（隔离运行时内部报错）。\n"
                    "把「推理分辨率」改成「1024（低显存）」；或关闭占用显存的节点后重试。\n"
                    f"原始信息：{error}"
                ) from error
            raise
        finally:
            if 执行后卸载模型:
                if 实际方式 == "隔离环境":
                    _杀掉隔离进程()
                else:
                    _卸载引擎()

        推理秒 = time.time() - 推理开始

        # ── 5. 落盘 ──
        字节数 = len(svg.encode("utf-8"))

        if 保存文件:
            输出目录 = os.path.join(folder_paths.get_output_directory(), "svg")
            预览 = _保存SVG(
                svg, 文件前缀, 输出目录, 宽, 高, folder_paths.get_output_directory()
            )
            文件路径 = os.path.join(
                "output", 预览["subfolder"] or "", 预览["filename"]
            ).replace("\\", "/")
        else:
            预览 = _保存SVG(
                svg,
                "NK_SVG_preview",
                folder_paths.get_temp_directory(),
                宽,
                高,
                folder_paths.get_temp_directory(),
            )
            预览["type"] = "temp"
            文件路径 = ""

        总秒 = time.time() - 开始

        token数 = int(生成统计["tokens"])
        生成秒 = float(生成统计["generate_seconds"]) or 推理秒
        速度 = token数 / 生成秒 if 生成秒 > 0 and token数 else 0.0
        收尾说明 = "命中 </svg> 提前收尾" if 生成统计["early_stop"] else "跑到长度上限"
        print(
            f"[{_节点名}] 完成 {宽}×{高} · {元素数} 个元素 · {字节数 / 1024:.1f}KB · "
            f"生成 {token数} token（{速度:.1f} token/s，{收尾说明}）· "
            f"推理 {推理秒:.1f}s · 总 {总秒:.1f}s"
            + (f" → {文件路径}" if 文件路径 else "（未保存文件）")
        )

        state = {
            "preview": 预览,
            "filepath": 文件路径,
            "width": 宽,
            "height": 高,
            "elements": 元素数,
            "bytes": 字节数,
            "elapsed": round(推理秒, 2),
            "tokens": token数,
            "speed": round(速度, 1),
            "early_stop": bool(生成统计["early_stop"]),
            "saved": bool(保存文件),
            "time": int(time.time() * 1000),
        }

        # 新版 ComfyUI 会把 ui 里的 dict 压成键名列表，所以用「列表 + JSON 字符串」传
        return {
            "ui": {"nk_svg": [json.dumps(state, ensure_ascii=False)]},
            "result": (svg,),
        }


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ImageToVectorSVG": NK_AIGC_ImageToVectorSVG,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ImageToVectorSVG": "南光AIGC-图像转矢量SVG",
}

# 节点内的「模型」面板要能主动加载/卸载，靠这三个接口；注册失败不影响出图
_注册模型接口()
