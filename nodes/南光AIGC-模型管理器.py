"""南光AIGC-模型管理器：没有输入口，只输出 模型 + 触发词。
大模型卡片就是模型加载器；CLIP / VAE 在工作流里另外接，和本节点无关。
选择状态由前端写进隐藏的 state（JSON）。"""
import json
import os

import torch
import folder_paths
import comfy.sd
import comfy.utils

DTYPES = ["default", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"]
_lora_cache = {}


def _load_lora(path):
    mtime = os.path.getmtime(path)
    hit = _lora_cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    data = comfy.utils.load_torch_file(path, safe_load=True)
    _lora_cache.clear()
    _lora_cache[path] = (mtime, data)
    return data


def _triggers(full_path):
    meta = os.path.splitext(full_path)[0] + ".metadata.json"
    try:
        with open(meta, encoding="utf-8") as f:
            return [w.strip() for w in (json.load(f).get("civitai") or {}).get("trainedWords") or [] if w.strip()]
    except Exception:
        return []


def _loose(s):
    """宽松归一化：忽略大小写与下划线/连字符/空格，用于文件名兜底匹配。"""
    return "".join(ch for ch in str(s).lower() if ch not in "_- .")


def _resolve_model_path(key, name):
    """按 key(如 diffusion_models/loras) 解析模型文件真实路径。

    先精确匹配 get_full_path；找不到时按文件名（忽略目录名、大小写、连字符等）
    在该 key 的目录树里宽松匹配，兼容模型被搬进子目录/重命名目录的情况。
    """
    path = folder_paths.get_full_path(key, name)
    if path:
        return path

    want = _loose(os.path.basename(str(name).replace("\\", "/")))
    if not want:
        return None
    try:
        files = folder_paths.get_filename_list(key)
    except Exception:
        return None
    best = None
    for f in files:
        if _loose(os.path.basename(str(f).replace("\\", "/"))) == want:
            best = f
            break
    if not best:
        return None
    try:
        path = folder_paths.get_full_path(key, best)
    except Exception:
        path = None
    if path:
        print(f"[NK-AIGC MM] 文件名宽松匹配：{name} -> {best}")
    return path


def _load_model(m):
    key, name = m.get("key", "diffusion_models"), m["name"]
    path = _resolve_model_path(key, name)
    if not path:
        raise FileNotFoundError(f"南光AIGC模型管理器：找不到大模型 {name}")
    if key == "checkpoints":
        return comfy.sd.load_checkpoint_guess_config(
            path, output_vae=False, output_clip=False,
            embedding_directory=folder_paths.get_folder_paths("embeddings"))[0]
    opts, dtype = {}, m.get("dtype", "default")
    if dtype == "fp8_e4m3fn":
        opts["dtype"] = torch.float8_e4m3fn
    elif dtype == "fp8_e4m3fn_fast":
        opts["dtype"] = torch.float8_e4m3fn
        opts["fp8_optimizations"] = True
    elif dtype == "fp8_e5m2":
        opts["dtype"] = torch.float8_e5m2
    return comfy.sd.load_diffusion_model(path, model_options=opts)


class NK_ModelManager:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"state": ("STRING", {"default": "{}"})}}

    RETURN_TYPES = ("MODEL", "STRING")
    RETURN_NAMES = ("模型", "触发词")
    OUTPUT_IS_LIST = (True, True)
    FUNCTION = "run"
    CATEGORY = "南光AIGC/工作台"

    @classmethod
    def IS_CHANGED(cls, state):
        return state

    def run(self, state):
        st = json.loads(state or "{}")
        multi = st.get("multi", {})
        models = st.get("models", [])
        loras = st.get("loras", [])
        if not models:
            raise ValueError("南光AIGC模型管理器：请先选择一个大模型卡片")
        if not multi.get("model"):
            models = models[-1:]
        if not multi.get("lora"):
            loras = loras[-1:]

        patches, words = [], []
        for l in loras:
            w = float(l.get("w", 1.0))
            path = _resolve_model_path("loras", l["name"])
            if not path:
                raise FileNotFoundError(f"南光AIGC模型管理器：找不到 LoRA {l['name']}")
            for t in _triggers(path):
                if t not in words:
                    words.append(t)
            if w != 0:
                patches.append((_load_lora(path), w))
        trigger = ", ".join(words)

        outs = []
        for m in models:
            model = _load_model(m)
            for data, w in patches:
                model = comfy.sd.load_lora_for_models(model, None, data, w, 0)[0]
            outs.append(model)
        return (outs, [trigger] * len(outs))


NODE_CLASS_MAPPINGS = {"NK_ModelManager": NK_ModelManager}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_ModelManager": "南光AIGC-模型管理器"}
