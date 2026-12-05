# -*- coding: utf-8 -*-
"""
南光AIGC - 提示词管理库节点
NK-AIGC-Comfyui 插件子节点

功能说明：
    用于提示词的保存与输出，支持正向提示词与负向提示词。
    提示词以 JSON 文件形式持久化保存到插件目录下的 prompts 文件夹。
    支持输入串联，可与其他提示词节点组合使用。
"""

import os
import json
import threading

# 节点类别（严格遵循规范）
CATEGORY = "南光AIGC/提示词"

# 提示词库存储目录：<插件目录>/prompts
_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPT_LIB_DIR = os.path.join(_PLUGIN_DIR, "prompts")
PROMPT_LIB_FILE = os.path.join(PROMPT_LIB_DIR, "prompt_library.json")

# 线程锁，避免并发读写冲突
_LOCK = threading.Lock()


def _ensure_library_file():
    """确保提示词库文件与目录存在，并返回库数据。"""
    os.makedirs(PROMPT_LIB_DIR, exist_ok=True)
    if not os.path.exists(PROMPT_LIB_FILE):
        with open(PROMPT_LIB_FILE, "w", encoding="utf-8") as f:
            json.dump([], f, ensure_ascii=False, indent=2)
        return []
    try:
        with open(PROMPT_LIB_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return data
    except (json.JSONDecodeError, OSError):
        return []


def load_prompt_library():
    """加载提示词库（列表形式）。"""
    with _LOCK:
        return _ensure_library_file()


def save_prompt_library(library):
    """保存提示词库到 JSON 文件。"""
    with _LOCK:
        os.makedirs(PROMPT_LIB_DIR, exist_ok=True)
        with open(PROMPT_LIB_FILE, "w", encoding="utf-8") as f:
            json.dump(library, f, ensure_ascii=False, indent=2)


def add_prompt(name, positive, negative):
    """新增一条提示词记录，返回更新后的库。"""
    with _LOCK:
        library = _ensure_library_file()
        record = {
            "name": name,
            "positive": positive,
            "negative": negative,
        }
        library.append(record)
        save_prompt_library(library)
        return library


def delete_prompt(name):
    """按名称删除提示词记录，返回更新后的库。"""
    with _LOCK:
        library = _ensure_library_file()
        library = [r for r in library if r.get("name") != name]
        save_prompt_library(library)
        return library


class NKAIGCPromptManager:
    """南光AIGC - 提示词管理库节点。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "正向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "placeholder": "输入正向提示词，用于描述画面内容...",
                }),
                "负向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "placeholder": "输入负向提示词，用于排除不想要的内容...",
                }),
                "保存到提示词库": ("BOOLEAN", {
                    "default": False,
                    "label_on": "保存",
                    "label_off": "不保存",
                }),
                "提示词名称": ("STRING", {
                    "default": "",
                    "placeholder": "保存时的名称（留空则自动生成）",
                }),
            },
            "optional": {
                "输入_正向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "forceInput": True,
                }),
                "输入_负向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "forceInput": True,
                }),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("正向提示词", "负向提示词")
    FUNCTION = "process"
    CATEGORY = CATEGORY
    OUTPUT_NODE = False

    def process(self, 正向提示词, 负向提示词, 保存到提示词库, 提示词名称,
                输入_正向提示词="", 输入_负向提示词=""):
        # 输入串联逻辑：若外部输入非空，则优先拼接/覆盖
        positive = 正向提示词
        negative = 负向提示词

        if 输入_正向提示词:
            positive = (输入_正向提示词 + ", " + positive) if positive else 输入_正向提示词
        if 输入_负向提示词:
            negative = (输入_负向提示词 + ", " + negative) if negative else 输入_负向提示词

        # 保存到提示词库
        if 保存到提示词库:
            name = 提示词名称.strip()
            if not name:
                import time
                name = "提示词_" + time.strftime("%Y%m%d_%H%M%S")
            add_prompt(name, positive, negative)

        return (positive, negative)


# 节点类映射（供 __init__.py 注册使用）
NODE_CLASS_MAPPINGS = {
    "NKAIGCPromptManager": NKAIGCPromptManager,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NKAIGCPromptManager": "南光AIGC-提示词管理库",
}
