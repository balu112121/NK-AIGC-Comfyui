# NK-AIGC-Comfyui/nodes/upscale_model_loader.py
# 南光AIGC - 超分模型加载
# 从 ComfyUI/models/upscale_models/ 选择超分模型，输出标准 UPSCALE_MODEL。
# 与 ComfyUI 自带的「放大模型加载器」等价，两者可以互换接线。
#
# 为什么不直接调用官方加载器：ComfyUI 0.46.x 起官方加载器搬迁到
# comfy_extras/nodes_upscale_model.py，并改写为 V3（io.ComfyNode）形式，
# 类名不再出现在 nodes 模块上，`getattr(nodes, "UpscaleModelLoader")` 会拿到 None。
# 所以这里直接复刻官方那几行加载逻辑（spandrel + patcher），不依赖类的位置。
#
# 注意：本文件必须自包含，不能用 from ..xxx 相对导入——
#       根 __init__.py 是用 spec_from_file_location 逐个加载的，没有包上下文。

import os

import folder_paths

CATEGORY = "南光AIGC/图像"

_MODEL_EXTS = (".pth", ".pt", ".safetensors", ".ckpt", ".bin")
_EMPTY = "（models/upscale_models 为空）"
# 小于这个体积的一定不是模型权重，多半是 git-lfs 指针或占位文件
_MIN_BYTES = 1024


def _is_lfs_pointer(path):
    """识别 git-lfs 指针文件：只有 130 字节左右，第一行是 version https://git-lfs..."""
    try:
        if os.path.getsize(path) >= _MIN_BYTES:
            return False
        with open(path, "rb") as file:
            head = file.read(64)
        return head.startswith(b"version https://git-lfs")
    except Exception:
        return False


def list_upscale_models():
    """扫描模型列表；读不到就返回空列表，不抛异常，避免整个模块加载失败。

    同时过滤掉 git-lfs 指针这类假模型：选中它会得到
    「无法识别的模型格式」这种看不懂的报错，不如一开始就不列出来。
    """
    try:
        files = folder_paths.get_filename_list("upscale_models")
    except Exception as error:
        print(f"[南光AIGC-超分模型加载] 读取模型列表失败：{error}")
        return []

    models, skipped = [], []
    for name in files:
        if os.path.splitext(str(name))[1].lower() not in _MODEL_EXTS:
            continue
        path = _try_full_path(name)
        if path and _is_lfs_pointer(path):
            skipped.append(name)
            continue
        models.append(name)

    if skipped:
        print(f"[南光AIGC-超分模型加载] 已跳过 {len(skipped)} 个无效文件"
              f"（git-lfs 指针，不是真实权重）：{', '.join(map(str, skipped))}")
    return models


def _try_full_path(模型名):
    """取模型绝对路径。兼容新旧版本的 folder_paths 接口。"""
    getter = getattr(folder_paths, "get_full_path", None)
    if getter is None:
        return None
    try:
        return getter("upscale_models", 模型名)
    except Exception:
        return None


def _model_path(模型名):
    """取模型绝对路径并做体积校验（体积检查必须无条件执行，别被早退绕过）。"""
    path = None
    getter = getattr(folder_paths, "get_full_path_or_raise", None)
    if getter is not None:
        try:
            path = getter("upscale_models", 模型名)
        except Exception:
            path = None
    if not path:
        path = _try_full_path(模型名)

    if not path:
        raise RuntimeError(
            f"找不到模型文件：{模型名}。"
            "请确认它真的在 ComfyUI/models/upscale_models/ 下（有可能是子目录里的）"
        )

    size = os.path.getsize(path)
    if size < _MIN_BYTES:
        raise RuntimeError(
            f"{模型名} 只有 {size} 字节，是 git-lfs 指针而不是模型权重。"
            f"{_suggest_instead(模型名)}请重新下载真实文件（或用 git lfs pull 拉取）"
        )
    return path


def _suggest_instead(模型名):
    """同名模型通常还有一份带哈希后缀的真文件，直接把它指出来。"""
    stem = os.path.splitext(str(模型名))[0].lower()
    if not stem:
        return ""
    try:
        candidates = [m for m in list_upscale_models() if m != 模型名]
    except Exception:
        return ""
    # 优先找「前缀完全一致」的（4x-UltraSharp -> 4x-UltraSharp-4d5867d89e4a）
    hits = [m for m in candidates if str(m).lower().startswith(stem)]
    if not hits:
        return ""
    return f"看起来同名的真文件是「{hits[0]}」，请改选它。"


def _attach_patcher(model, state_dict):
    """给模型挂 CoreModelPatcher。

    新版 ComfyUI 的「用模型放大」节点会直接读 upscale_model.patcher 取设备，
    不挂就会 AttributeError；老版本没有这个类，跳过即可，直接推理照常工作。
    """
    try:
        import comfy.model_management as mm
        import comfy.model_patcher as model_patcher

        patcher_cls = getattr(model_patcher, "CoreModelPatcher", None) \
            or getattr(model_patcher, "ModelPatcher", None)
        if patcher_cls is None:
            return False

        fast_disk = False
        try:
            import comfy.storage
            fast_disk = comfy.storage.state_dict_fast_disk(state_dict)
        except Exception:
            fast_disk = False

        model.patcher = patcher_cls(
            model.model,
            load_device=mm.get_torch_device(),
            offload_device=mm.unet_offload_device(),
            fast_disk=fast_disk,
        )
        return True
    except Exception as error:
        print(f"[南光AIGC-超分模型加载] 未附加 patcher（{error}），按旧版方式直接推理")
        return False


def load_upscale_model(模型名):
    """按官方逻辑加载超分模型：folder_paths → load_torch_file → spandrel → patcher。"""
    path = _model_path(模型名)
    print(f"[南光AIGC-超分模型加载] 读取 {path}")

    import comfy.utils

    state_dict = comfy.utils.load_torch_file(path, safe_load=True)
    # 部分旧模型的权重带 "module." 前缀（DataParallel 存下来的）
    if "module.layers.0.residual_group.blocks.0.norm1.weight" in state_dict:
        state_dict = comfy.utils.state_dict_prefix_replace(state_dict, {"module.": ""})

    try:
        from spandrel import ModelLoader, ImageModelDescriptor
    except Exception as error:
        raise RuntimeError(
            f"缺少 spandrel 依赖（{error}），无法解析超分模型权重。"
            "请先执行：python -m pip install spandrel"
        ) from error

    try:
        out = ModelLoader().load_from_state_dict(state_dict).eval()
    except Exception as error:
        raise RuntimeError(
            f"无法解析 {模型名} 的网络结构：{error}。"
            "请确认它是 ESRGAN / RealESRGAN / SwinIR 这类超分模型，"
            "而不是 SD 大模型或 VAE"
        ) from error

    if not isinstance(out, ImageModelDescriptor):
        raise RuntimeError(
            f"{模型名} 不是单图超分模型（载入结果是 {type(out).__name__}）。"
            "分块超分只支持单图超分模型"
        )

    _attach_patcher(out, state_dict)
    return out


class NK_AIGC_UpScaleModelLoader:
    """南光AIGC-超分模型加载"""

    @classmethod
    def INPUT_TYPES(cls):
        models = list_upscale_models()
        return {
            "required": {
                "超分模型": (models or [_EMPTY], {
                    "tooltip": "放在 ComfyUI/models/upscale_models/ 下；"
                               "点节点上的「刷新模型列表」可重新扫描，不用重启",
                }),
            },
        }

    RETURN_TYPES = ("UPSCALE_MODEL",)
    RETURN_NAMES = ("超分模型",)
    FUNCTION = "load_model"
    CATEGORY = CATEGORY
    DESCRIPTION = "加载超分模型，输出标准 UPSCALE_MODEL（可替代官方「放大模型加载器」）"

    def load_model(self, 超分模型):
        if not 超分模型 or 超分模型 == _EMPTY:
            raise RuntimeError(
                "models/upscale_models 目录下没有可用模型。"
                "请先放入 4x-UltraSharp.pth 这类模型，再点「刷新模型列表」"
            )
        out = load_upscale_model(超分模型)
        scale = float(getattr(out, "scale", 4.0) or 4.0)
        patched = "已挂载 patcher" if getattr(out, "patcher", None) is not None else "无 patcher"
        print(f"[南光AIGC-超分模型加载] {超分模型}  原生倍率 {scale:g}x  {patched}")
        return (out,)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_UpScaleModelLoader": NK_AIGC_UpScaleModelLoader,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_UpScaleModelLoader": "南光AIGC-超分模型加载",
}
