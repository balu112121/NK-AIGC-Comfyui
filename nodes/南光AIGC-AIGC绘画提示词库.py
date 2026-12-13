# NK-AIGC-Comfyui/nodes/aigc_prompt_library.py

import os
import json
import folder_paths

class NK_AIGC_PromptLibrary:
    """南光AIGC-AIGC绘画提示词库"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "正向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                }),
                "负向提示词": ("STRING", {
                    "multiline": True,
                    "default": "",
                }),
                "自动保存": ("BOOLEAN", {
                    "default": True,
                }),
            },
            "optional": {
                "文本": ("STRING", {
                    "forceInput": True,
                }),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("文本",)
    FUNCTION = "combine_prompts"
    CATEGORY = "南光AIGC/提示词"
    OUTPUT_NODE = True

    def combine_prompts(self, 正向提示词: str, 负向提示词: str, 自动保存: bool, 文本: str = "") -> tuple[str]:
        pos = (正向提示词 or "").strip()
        neg = (负向提示词 or "").strip()

        if 文本 and not pos:
            pos = 文本.strip()

        if 自动保存 and (pos or neg):
            self._save_to_library(pos, neg)

        parts = []
        if pos:
            parts.append(pos)
        if neg:
            parts.append(f"负向提示词：{neg}")
        return ("\n".join(parts),)

    @staticmethod
    def _save_to_library(positive: str, negative: str) -> None:
        import datetime
        output_dir = folder_paths.get_output_directory()
        library_dir = os.path.join(output_dir, "Prompt_Library")
        os.makedirs(library_dir, exist_ok=True)

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        base = os.path.join(library_dir, f"prompt_{stamp}")

        with open(base + ".txt", "w", encoding="utf-8") as f:
            f.write("[正向提示词]\n")
            f.write(positive + "\n\n")
            f.write("[负向提示词]\n")
            f.write(negative + "\n")

        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump({
                "positive": positive,
                "negative": negative,
                "created_at": stamp,
            }, f, ensure_ascii=False, indent=2)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_PromptLibrary": NK_AIGC_PromptLibrary,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_PromptLibrary": "南光AIGC-AIGC绘画提示词库",
}