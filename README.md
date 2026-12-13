# NK-AIGC-Comfyui

NK-AIGC-Comfyui 南光AIGC为设计师开发一款高效办公商业落地变现Comfyui节点插件合集!


## 一、安装

### 1. 放进 custom_nodes

把整个 `NK-AIGC-Comfyui` 文件夹拷贝到 ComfyUI 的 `custom_nodes` 目录：

```
ComfyUI/
└── custom_nodes/
    └── NK-AIGC-Comfyui/


最终路径形如 `H:\ComfyUI-TY-v1.7\ComfyUI\custom_nodes\NK-AIGC-Comfyui\`。

### 2. 安装依赖


# 在 ComfyUI 的 Python 环境里执行（绘世启动器：秋叶包 → 环境维护 → 打开命令行）
python -m pip install -r custom_nodes/NK-AIGC-Comfyui/requirements.txt
```

`南光AIGC-图像对比预览` 只用到 `torch / numpy / Pillow / folder_paths`，**全部是 ComfyUI 自带**，不需要为它额外装任何东西。`requirements.txt` 里的 llama-cpp-python 属于「提示词优化」节点，与对比预览无关，装不上也不影响本节点。

### 3. 重启并验证

完全退出 ComfyUI 后重新启动（不是只刷新网页），启动日志应出现：


## 二、关于南光AIGC

南光AIGC丨AI绘画提示词、模型、图像、音频、视频、工作流定制，节点软件开发服务。

南光AIGC绘画 仙宫云新人注册网址---https://www.xiangongyun.com/register/MJAT43 新人注册仙宫云送5元代金券， 填写邀请码（输入我们的邀请码：MJAT43 ）还额外送3元代金券 完成后可以得到仙宫云8元账户余额，可以免费带你玩转5小时发高配4090 D显卡AIGC绘画。

南光AIGC官网 👉https://nanko.apps.vibex.cn/
南光AIGC绘画工具箱---欢迎您来到南光AGC绘画-Vibex!竭诚为您服务!
👉https://nankoai.apps.vibex.cn/

【TUINDESIGN-AIGC智能包装设计平台】TUIN DESIGN 让包装设计更简单! 通过对话、文生图、图生图、AI 字体、logo、素材分层、AI 改图一站式完成包装设计。
👉 https://tuindesign.apps.vibex.cn/?inviteCode=wmnjnlzr

捌陆设计-AIGC全能方案设计解决专家 VX:nankodesign2001

liblib AI 模型链接地址
https://www.liblib.art/userpage/4d0ddc2c7645454a91039475021a2a5b/publish

光厂 素材模板链接地址
https://www.vjshi.com/handholding/invited/RbaEfAz?utm_source=invite&utm_medium=social&utm_campaign=3928594。注册并领取110元新人现金券

三大自媒体平台
小红书 https://www.xiaohongshu.com/user/profile/5fe63b41000000000100811d?m_source=itab

抖音 https://www.douyin.com/user/self?showTab=post

bilibili（B站） https://space.bilibili.com/404783526

## 三、赞赏打赏
如果您受益于本项目，不妨请作者喝杯咖啡，您的支持是我最大的动力
支付宝收款码 微信收款码
商务合作
如果您有定制工作流/节点的需求，或者想要学习插件制作的相关课程，请联系我 wechat:nankodesign2001
