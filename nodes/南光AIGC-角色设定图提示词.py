# NK-AIGC-Comfyui/nodes/character_sheet_prompt.py
# 南光AIGC-角色设定图提示词（子节点）

import json

# ── 正向字段：维度 + 填写提示 + 默认值 ─────────────────────
POSITIVE_FIELDS = [
    (
        "画面属性",
        "角色回转设定稿、画面版式、分区结构",
        "角色回转设定稿（turnaround sheet），古风 OC 人设参考图，横向版式，四格分区："
        "左侧超大脸部特写、右侧依次是正面全身、90° 侧面全身、背面全身，"
        "同一个人物，五官、发型、服饰完全统一，用于 3D 建模、汉服打版、cos 参考",
    ),
    (
        "画面比例",
        "如：16:9 / 9:16 / 4:3 / 21:9",
        "16:9 横向版式，四格等分，人物纵向居中",
    ),
    (
        "人物基础特征",
        "性别、年龄、身形、面部轮廓",
        "年轻东亚少女，20 岁左右，古典温婉长相，鹅蛋脸，柔和面部轮廓，"
        "脸型对称，原生柔和骨相，写实真人摄影质感",
    ),
    (
        "妆容细节",
        "妆容类型、眼妆、唇妆、底妆、腮红",
        "古风淡妆，浅灰色柳叶眉，自然卧蚕，清透哑光底妆，淡粉橘调唇色，"
        "细内眼线，低饱和腮红，妆面干净素雅，无浓妆",
    ),
    (
        "皮肤质感",
        "细腻度、光泽、纹理、白里透红",
        "白皙通透肤质，皮肤纹理细腻自然，毛孔柔和，面部光影均匀，肤质轻薄不假面",
    ),
    (
        "发型结构",
        "发型、长度、层次、刘海、蓬松度",
        "唐代风格高盘发髻，乌黑亮泽黑发，发丝顺滑有光泽，发丝分层清晰，"
        "发缝工整，无碎发乱飞，发髻饱满圆润",
    ),
    (
        "发饰细节",
        "发簪、发带、发冠、发钗、头纱",
        "金色镂空花枝发簪，淡蓝色布艺花朵发饰，金属细流苏步摇，"
        "流苏长短错落，光泽细腻，金属质感柔和不刺眼",
    ),
    (
        "首饰配饰",
        "耳环、项链、手镯、戒指、戒指套组",
        "长款耳坠：金色托底 + 绿松石圆珠，垂坠细链；"
        "颈饰：细金链，搭配绿松石圆珠 + 水滴形淡绿玉吊坠，吊坠垂在锁骨中间",
    ),
    (
        "服装制式",
        "汉服 / 和服 / 西式礼服 / 制服 / 战甲",
        "唐制齐胸襦裙，套装结构：抹胸襦裙 + 外层透纱大袖衫 + 披帛",
    ),
    (
        "服装配色",
        "主色、辅色、渐变、撞色",
        "抹胸底色米白，裙身主色深藏青，外层大袖衫浅天蓝色，披帛米白，"
        "刺绣纹样为烫金质感，整体配色低饱和、清雅和谐",
    ),
    (
        "纹样工艺",
        "刺绣、印花、编织、缂丝、云纹",
        "裙身、抹胸、大袖衫后背布满金色花鸟缠枝刺绣，纹样连续精致，"
        "线条细腻，金色带有微光质感，刺绣贴合面料，不浮于表面",
    ),
    (
        "面料质感",
        "丝绸、棉麻、皮革、薄纱、金属",
        "外层大袖衫：高透雪纺薄纱，半透明，轻薄飘逸，自带柔和柔光；"
        "内衬、裙身：垂感好的古风缎面，有柔和哑光光泽；披帛为同质感柔纱，自然垂坠",
    ),
    (
        "服装结构细节",
        "领口、袖型、腰线、裙摆、开衩",
        "抹胸边缘有浅蓝包边，胸前系蓝色蝴蝶结系带；大袖袖口宽大；"
        "披帛绕手臂自然垂落，背面披帛交叉打结；裙摆多层，层次分明，垂顺不扭曲",
    ),
    (
        "人物姿态",
        "站姿、坐姿、手势、动作、眼神",
        "正面：站姿挺拔，双手轻轻交叠放在腹前；侧面：身体侧向镜头，手臂自然搭住披帛；"
        "背面：端正站立，展现后背纹样；特写：正对镜头，目光柔和直视镜头",
    ),
    (
        "背景环境",
        "室内、室外、建筑、道具、氛围",
        "纯白色纯色背景，无场景、无道具、无花草建筑，干净无杂物，无渐变，无底色杂色",
    ),
    (
        "布光光影",
        "主光、辅光、光位、阴影、逆光",
        "专业影棚柔光，四面均匀漫射光，软光，明暗反差极低，几乎没有硬阴影，"
        "服装褶皱、刺绣、发丝细节完整显露，轮廓干净，无强烈逆光",
    ),
    (
        "镜头与画质",
        "焦段、景深、分辨率、清晰度、胶片感",
        "写实人像摄影，8K 超高清，RAW 质感，高细节，对焦清晰，发丝根根分明，"
        "刺绣纹理清晰，边缘干净，无畸变，色彩还原准确，构图规整，画面干净高级",
    ),
    (
        "风格调性",
        "写实、电影、国风、赛博朋克、蒸汽波",
        "国风，仙气，清雅，端庄，古典，柔和，写实写真，不二次元、不卡通",
    ),
]

# ── 反向字段：维度 + 填写提示 + 默认值 ─────────────────────
NEGATIVE_FIELDS = [
    (
        "人物崩坏",
        "面部扭曲、多手多脚、五官错位",
        "五官扭曲、脸部不对称、多个不同脸型、同图人物长相不一致、畸形五官、"
        "歪脸、大小眼、嘴巴畸形",
    ),
    (
        "肢体缺陷",
        "六指、缺指、畸形、短肢、断手",
        "畸形四肢、多指、少指、手指粘连、扭曲手部、断肢、身体结构错位、站姿怪异",
    ),
    (
        "发型发饰问题",
        "发丝穿模、发饰错位、发丝杂乱",
        "发丝杂乱飞毛、发髻变形、发饰穿插错乱、流苏扭曲、金属发饰糊成一团、发饰数量错乱",
    ),
    (
        "服装崩坏",
        "服装穿模、结构混乱、皱褶错误",
        "面料扭曲、裙摆粘连、褶皱错乱、刺绣模糊变形、纹样断裂、穿模、面料穿插、"
        "服装版型错乱、颜色溢出、飘带扭曲打结",
    ),
    (
        "背景干扰",
        "背景杂乱、元素冲突、主体与背景混淆",
        "风景、花草、古风建筑、家具、阴影斑块、渐变背景、水印、文字、logo、"
        "签名、边框、杂物、灰尘噪点",
    ),
    (
        "光影问题",
        "光影矛盾、阴影过重、光源方向错误",
        "硬阴影、强烈明暗对比、刺眼强光、死黑区域、逆光过曝、面部光斑、反光杂乱",
    ),
    (
        "画质与风格",
        "模糊、噪点、低分辨率、过曝",
        "模糊、低分辨率、噪点重、油画风、二次元、动漫、卡通、手绘、厚涂、"
        "畸形透视、鱼眼畸变、色彩脏灰、偏色严重",
    ),
    (
        "其他负面",
        "其他需要排除的内容",
        "多余配饰、额外道具、纹身、夸张美瞳、浓烟熏妆、网红过重滤镜、塑料假人质感",
    ),
]


class NKCharacterSheetPrompt:
    """南光AIGC-角色设定图提示词子节点。"""

    @classmethod
    def INPUT_TYPES(cls):
        required = {}
        for name, hint, default in POSITIVE_FIELDS:
            required[name] = (
                "STRING",
                {
                    "default": default,
                    "multiline": False,
                    "tooltip": f"正向-{name}：{hint}",
                },
            )
        for name, hint, default in NEGATIVE_FIELDS:
            required[name] = (
                "STRING",
                {
                    "default": default,
                    "multiline": False,
                    "tooltip": f"反向-{name}：{hint}",
                },
            )
        return {"required": required}

    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("正向提示词", "负向提示词", "JSON")
    FUNCTION = "generate"
    CATEGORY = "南光AIGC/短剧"
    OUTPUT_NODE = False
    DESCRIPTION = "角色设定图各维度一键生成正向/负向提示词与 JSON（内置案例默认值）"

    def generate(self, **kwargs):
        pos_values = {}
        for name, _hint, _default in POSITIVE_FIELDS:
            pos_values[name] = str(kwargs.get(name, "") or "").strip()

        neg_values = {}
        for name, _hint, _default in NEGATIVE_FIELDS:
            neg_values[name] = str(kwargs.get(name, "") or "").strip()

        pos_parts = [f"{name}｜{val}" for name, val in pos_values.items() if val]
        neg_parts = [f"{name}｜{val}" for name, val in neg_values.items() if val]

        positive_prompt = "，".join(pos_parts)
        negative_prompt = "，".join(neg_parts)

        payload = {
            "node": "NK-AIGC-角色设定图提示词",
            "positive": pos_values,
            "negative": neg_values,
            "positive_prompt": positive_prompt,
            "negative_prompt": negative_prompt,
        }
        json_str = json.dumps(payload, ensure_ascii=False, indent=2)

        return (positive_prompt, negative_prompt, json_str)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_CharacterSheetPrompt": NKCharacterSheetPrompt,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_CharacterSheetPrompt": "南光AIGC-角色设定图提示词",
}