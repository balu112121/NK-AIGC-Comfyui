# nodes/glm_assistant_node.py
import torch
import numpy as np
from PIL import Image
import io
import base64
import aiohttp
import traceback
import json
import re

# 提取模型返回中的 JSON 块
def extract_json(text):
    try:
        return json.loads(text)
    except:
        match = re.search(r'```(?:json)?\s*(.*?)\s*```', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except:
                pass
        match = re.search(r'(\{.*\})', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except:
                pass
    return None

class NK_AIGC_GLM_Assistant:
    CATEGORY = "南光AIGC/智谱"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "提示词": ("STRING", {
                    "multiline": True, 
                    "default": ""
                }),
                "API密钥": ("STRING", {
                    "default": "", 
                    "password": True
                }),
                "模型": ("STRING", {
                    "default": "glm-5.3-flashx"
                }),
            },
            "optional": {}
        }

    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("文本", "英文提示词", "中文提示词", "JSON")
    FUNCTION = "execute"
    OUTPUT_NODE = True

    async def execute(self, **kwargs):
        prompt = kwargs.get("提示词", "")
        api_key = kwargs.get("API密钥", "").strip()
        model = kwargs.get("模型", "glm-5.3-flashx").strip()

        content = []

        # 1. 添加文本
        if prompt.strip():
            content.append({"type": "text", "text": prompt.strip()})

        # 2. 添加图像 (image, image_1 ~ image_10)
        image_keys = ["image"] + [f"image_{i}" for i in range(1, 11)]
        for key in image_keys:
            img_tensor = kwargs.get(key)
            if img_tensor is None:
                continue
            if isinstance(img_tensor, torch.Tensor):
                if img_tensor.dim() == 4:
                    img_tensor = img_tensor[0]
                img_np = (img_tensor.cpu().numpy() * 255).astype(np.uint8)
                pil_img = Image.fromarray(img_np)
                buffered = io.BytesIO()
                pil_img.save(buffered, format="PNG")
                b64 = base64.b64encode(buffered.getvalue()).decode("utf-8")
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"}
                })

        # 3. 添加视频 (video, video_1 ~ video_5)
        video_keys = ["video"] + [f"video_{i}" for i in range(1, 6)]
        for key in video_keys:
            video_val = kwargs.get(key)
            if isinstance(video_val, str) and video_val.strip().startswith(("http://", "https://")):
                content.append({
                    "type": "video_url",
                    "video_url": {"url": video_val.strip()}
                })

        # 4. 添加文件 (file, file_1 ~ file_5)
        file_keys = ["file"] + [f"file_{i}" for i in range(1, 6)]
        for key in file_keys:
            file_val = kwargs.get(key)
            if isinstance(file_val, str) and file_val.strip().startswith(("http://", "https://")):
                content.append({
                    "type": "document",
                    "document": {"url": file_val.strip()}
                })

        if not content:
            return ("无输入内容", "", "", "")

        # ── 核心系统指令注入：强制模型输出结构化提示词 ──
        system_prompt = """你是一个专业的AI绘画提示词生成专家。请根据用户的输入要求（如果有图像，请结合图像内容），生成多维度的AI绘画提示词。
你必须并且只能输出一个合法的JSON对象，不要包含任何Markdown代码块标记或额外的解释文字。
JSON对象的字段要求如下：
{
  "english_prompt": "英文提示词，逗号分隔的Tag词，包含画质、光影、细节等",
  "chinese_prompt": "中文提示词，与英文对应的逗号分隔词",
  "json_prompt": {
    "subject": "画面主体",
    "style": "艺术风格",
    "lighting": "光影效果",
    "composition": "构图方式",
    "details": "画质与细节描述"
  }
}"""

        # 官方智谱 API 端点
        url = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content}
            ],
            "stream": False,
            "temperature": 0.8,
            "top_p": 0.95,
            "reasoning_effort": "max",
            "thinking": {
                "type": "enabled",
                "clear_thinking": False
            }
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, headers=headers, json=payload, timeout=120) as resp:
                    if resp.status != 200:
                        error_text = await resp.text()
                        return (f"智谱 API 请求失败 ({resp.status}): {error_text}", "", "", "")
                    
                    result = await resp.json()
                    choices = result.get("choices", [])
                    if choices:
                        content_text = choices[0].get("message", {}).get("content", "")
                        
                        # 解析模型返回的 JSON
                        parsed = extract_json(content_text)
                        if parsed and isinstance(parsed, dict):
                            english = parsed.get("english_prompt", "")
                            chinese = parsed.get("chinese_prompt", "")
                            json_obj = parsed.get("json_prompt", {})
                            
                            if isinstance(json_obj, (dict, list)):
                                json_str = json.dumps(json_obj, ensure_ascii=False, indent=2)
                            else:
                                json_str = str(json_obj)
                                
                            return (content_text, english, chinese, json_str)
                        
                        # 如果解析失败，直接输出原文，防止工作流中断
                        return (content_text, content_text, content_text, content_text)
                    
                    return ("API 返回格式异常", "", "", "")
                    
        except Exception as e:
            return (f"请求发生异常: {str(e)}\n{traceback.format_exc()}", "", "", "")

# 节点注册映射
NODE_CLASS_MAPPINGS = {
    "NK_AIGC_GLM_Assistant": NK_AIGC_GLM_Assistant
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_GLM_Assistant": "南光AIGC-GLM智能助手"
}