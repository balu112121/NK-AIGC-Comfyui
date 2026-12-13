# nodes/南光AIGC-豆包视频生成(API).py

import os
import io
import json
import time
import base64
import requests
import numpy as np
import folder_paths
from PIL import Image


def _tensor_to_pil(tensor):
    if tensor.ndim == 4:
        tensor = tensor[0]
    arr = (tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr)


def _file_to_data_url(filepath, default_mime):
    with open(filepath, "rb") as f:
        raw = f.read()
    b64 = base64.b64encode(raw).decode("utf-8")
    ext = os.path.splitext(filepath)[1].lower()
    mime_map = {
        ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac",
        ".m4a": "audio/mp4", ".ogg": "audio/ogg",
    }
    return f"data:{mime_map.get(ext, default_mime)};base64,{b64}"


# 10 个图像槽位名称（后端按此顺序读取）
_IMAGE_SLOT_NAMES = ["图像", "图像1", "图像2", "图像3", "图像4",
                     "图像5", "图像6", "图像7", "图像8", "图像9"]


class NK_AIGC_DoubaoVideoGen:
    CATEGORY = "南光AIGC/豆包"

    @classmethod
    def INPUT_TYPES(cls):
        optional = {}
        # 10 个图像输入槽，前端 JS 负责动态折叠（初始只显示第 1 个）
        for name in _IMAGE_SLOT_NAMES:
            optional[name] = ("IMAGE",)
        # 视频 / 音频参考（本地文件路径，可多路）
        for i in range(1, 4):
            optional[f"视频_{i}"] = ("STRING", {"default": ""})
        for i in range(1, 4):
            optional[f"音频_{i}"] = ("STRING", {"default": ""})

        return {
            "required": {
                "正向提示词": ("STRING", {"multiline": True, "default": ""}),
                "负向提示词": ("STRING", {"multiline": True, "default": ""}),
                "API_Key": ("STRING", {"default": ""}),
                "模型预设": ([
                    "doubao-seedance-2-5-260628",
                    "doubao-seedance-2-5-flash-261115",
                    "doubao-seedance-2-0-260128",
                    "doubao-seedance-2-0-fast-260128",
                    "doubao-seedance-2-0-mini-260615",
                ], {"default": "doubao-seedance-2-5-260628"}),
                "宽高比": (["16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"],
                            {"default": "16:9"}),
                "像素": (["480p", "720p", "1080p"], {"default": "720p"}),
                "图像数量": ("INT", {"default": 1, "min": 1, "max": 10, "step": 1}),
            },
            "optional": optional,
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("视频路径",)
    FUNCTION = "generate"

    def generate(self, 正向提示词, 负向提示词, API_Key, 模型预设,
                 宽高比, 像素, 图像数量, **kwargs):
        content = []

        full_prompt = 正向提示词.strip()
        if 负向提示词.strip():
            full_prompt += f"\nNegative prompt: {负向提示词.strip()}"
        if full_prompt:
            content.append({"type": "text", "text": full_prompt})

        # 收集所有实际连入的图像槽（按槽名顺序）
        valid_images = []
        for name in _IMAGE_SLOT_NAMES:
            img = kwargs.get(name)
            if img is not None:
                valid_images.append(img)

        # 依据“图像数量”限制实际发送的参考图张数
        for img_tensor in valid_images[:图像数量]:
            pil = _tensor_to_pil(img_tensor)
            buf = io.BytesIO()
            pil.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
                "role": "reference_image",
            })

        for i in range(1, 4):
            path = (kwargs.get(f"视频_{i}") or "").strip()
            if path and os.path.isfile(path):
                content.append({
                    "type": "video_url",
                    "video_url": {"url": _file_to_data_url(path, "video/mp4")},
                    "role": "reference_video",
                })

        for i in range(1, 4):
            path = (kwargs.get(f"音频_{i}") or "").strip()
            if path and os.path.isfile(path):
                content.append({
                    "type": "audio_url",
                    "audio_url": {"url": _file_to_data_url(path, "audio/mpeg")},
                    "role": "reference_audio",
                })

        payload = {
            "model": 模型预设,
            "content": content,
            "ratio": 宽高比,
            "resolution": 像素,
            "duration": 5,
            "watermark": False,
        }
        headers = {
            "Authorization": f"Bearer {API_Key.strip()}",
            "Content-Type": "application/json",
        }
        create_url = "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks"

        try:
            resp = requests.post(create_url, headers=headers, json=payload, timeout=60)
        except requests.RequestException as e:
            raise RuntimeError(f"创建视频任务网络异常：{e}") from e

        if resp.status_code != 200:
            raise RuntimeError(f"创建视频任务失败（HTTP {resp.status_code}）：{resp.text[:800]}")

        task_data = resp.json()
        task_id = task_data.get("id")
        if not task_id:
            raise RuntimeError(
                f"创建任务成功但未返回 id：{json.dumps(task_data, ensure_ascii=False)[:800]}")

        # 轮询任务结果
        query_url = f"{create_url}/{task_id}"
        auth_headers = {"Authorization": f"Bearer {API_Key.strip()}"}
        deadline = time.time() + 900
        last_status = "queued"

        while time.time() < deadline:
            time.sleep(5)
            try:
                q = requests.get(query_url, headers=auth_headers, timeout=30)
            except requests.RequestException:
                continue
            if q.status_code != 200:
                continue

            data = q.json()
            last_status = data.get("status", "")

            if last_status == "succeeded":
                video_url = (data.get("content") or {}).get("video_url")
                if not video_url:
                    raise RuntimeError(
                        f"任务成功但未找到 video_url："
                        f"{json.dumps(data, ensure_ascii=False)[:800]}")

                out_dir = os.path.join(
                    folder_paths.get_output_directory(), "南光AIGC", "豆包视频")
                os.makedirs(out_dir, exist_ok=True)
                filename = f"doubao_seedance_{int(time.time())}.mp4"
                out_path = os.path.join(out_dir, filename)

                v = requests.get(video_url, timeout=180)
                v.raise_for_status()
                with open(out_path, "wb") as f:
                    f.write(v.content)
                return (out_path,)

            if last_status == "failed":
                err = data.get("error") or {}
                msg = err.get("message") or json.dumps(err, ensure_ascii=False)
                raise RuntimeError(f"视频生成失败：{msg}")

        raise RuntimeError(
            f"视频生成超时（最后状态：{last_status}），"
            f"请稍后到火山方舟控制台查看任务 {task_id}")


NODE_CLASS_MAPPINGS = {"NK_AIGC_DoubaoVideoGen": NK_AIGC_DoubaoVideoGen}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_AIGC_DoubaoVideoGen": "南光AIGC-豆包视频生成(API)"}