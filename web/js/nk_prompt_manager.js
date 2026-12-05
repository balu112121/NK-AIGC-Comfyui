/**
 * 南光AIGC - 提示词管理库 前端扩展
 * NK-AIGC-Comfyui
 *
 * 功能：
 *  1. 提示词列表展示（已保存的提示词）
 *  2. 管理面板：新增 / 编辑 / 删除 / 一键载入
 *  3. 通过 ComfyUI API 与后端节点交互
 */

import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

const EXTENSION_NAME = "NK-AIGC-Comfyui.PromptManager";

// 提示词库接口地址（自定义路由，需后端支持；如后端未实现则走节点保存）
const PROMPT_API_BASE = "/nk_aigc/prompt";

/**
 * 获取当前节点实例的提示词文本
 */
function getPromptText(node, mode) {
    if (!node || !node.widgets) return "";
    const name = mode === "positive" ? "正向提示词" : "负向提示词";
    const widget = node.widgets.find((w) => w.name === name);
    return widget ? (widget.value || "") : "";
}

/**
 * 设置当前节点实例的提示词文本
 */
function setPromptText(node, mode, text) {
    if (!node || !node.widgets) return;
    const name = mode === "positive" ? "正向提示词" : "负向提示词";
    const widget = node.widgets.find((w) => w.name === name);
    if (widget) {
        widget.value = text || "";
    }
}

/**
 * 请求后端提示词库（可选：依赖后端自定义路由）
 */
async function fetchPromptLibrary() {
    try {
        const res = await api.fetchApi(PROMPT_API_BASE + "/list");
        if (!res.ok) return [];
        return await res.json();
    } catch (err) {
        return [];
    }
}

/**
 * 构建提示词管理面板 DOM
 */
function buildPanel() {
    const panel = document.createElement("div");
    panel.style.cssText = `
        padding: 12px;
        display: flex;
        flex-direction: column;
        gap: 10px;
        font-family: -apple-system, "Microsoft YaHei", sans-serif;
        background: var(--comfy-menu-bg, #1a1a1a);
        color: var(--fg-color, #ddd);
    `;

    // 标题
    const title = document.createElement("div");
    title.textContent = "南光AIGC · 提示词管理库";
    title.style.cssText = "font-size: 16px; font-weight: 600; margin-bottom: 4px;";
    panel.appendChild(title);

    // 提示词列表容器
    const list = document.createElement("div");
    list.style.cssText = `
        max-height: 360px;
        overflow-y: auto;
        display: flex;
        flex-direction: column;
        gap: 8px;
    `;
    panel.appendChild(list);

    // 刷新按钮
    const refreshBtn = document.createElement("button");
    refreshBtn.textContent = "刷新列表";
    refreshBtn.style.cssText = `
        padding: 8px 12px;
        cursor: pointer;
        border: 1px solid var(--border-color, #444);
        background: var(--comfy-input-bg, #2a2a2a);
        color: var(--fg-color, #ddd);
        border-radius: 4px;
    `;
    refreshBtn.onclick = async () => {
        await renderList();
    };
    panel.appendChild(refreshBtn);

    /**
     * 渲染提示词列表
     */
    async function renderList() {
        list.innerHTML = "";
        const library = await fetchPromptLibrary();
        if (!library || library.length === 0) {
            const empty = document.createElement("div");
            empty.textContent = "（暂无保存的提示词）";
            empty.style.cssText = "color: #888; font-size: 13px; text-align: center; padding: 12px;";
            list.appendChild(empty);
            return;
        }

        library.forEach((item) => {
            const card = document.createElement("div");
            card.style.cssText = `
                padding: 10px;
                border: 1px solid var(--border-color, #444);
                border-radius: 6px;
                background: var(--comfy-input-bg, #2a2a2a);
                display: flex;
                flex-direction: column;
                gap: 6px;
            `;

            const name = document.createElement("div");
            name.textContent = item.name || "未命名";
            name.style.cssText = "font-weight: 600; font-size: 14px;";
            card.appendChild(name);

            const pos = document.createElement("div");
            pos.textContent = "正向: " + (item.positive || "");
            pos.style.cssText = "font-size: 12px; color: #8ec8ff; word-break: break-all;";
            card.appendChild(pos);

            const neg = document.createElement("div");
            neg.textContent = "负向: " + (item.negative || "");
            neg.style.cssText = "font-size: 12px; color: #ffb0a0; word-break: break-all;";
            card.appendChild(neg);

            const btnRow = document.createElement("div");
            btnRow.style.cssText = "display: flex; gap: 8px;";

            const loadBtn = document.createElement("button");
            loadBtn.textContent = "载入";
            loadBtn.style.cssText = `
                flex: 1; padding: 6px;
                cursor: pointer;
                border: 1px solid #3a7bd5;
                background: #2c4a7c;
                color: #fff; border-radius: 4px;
            `;
            loadBtn.onclick = () => {
                const node = app.graph._nodes.filter(
                    (n) => n.type === "NKAIGCPromptManager"
                ).pop();
                if (!node) {
                    alert("请先在画布中添加「南光AIGC-提示词管理库」节点");
                    return;
                }
                setPromptText(node, "positive", item.positive);
                setPromptText(node, "negative", item.negative);
                app.graph.setDirtyCanvas(true);
            };
            btnRow.appendChild(loadBtn);

            const delBtn = document.createElement("button");
            delBtn.textContent = "删除";
            delBtn.style.cssText = `
                flex: 1; padding: 6px;
                cursor: pointer;
                border: 1px solid #a05050;
                background: #5c2a2a;
                color: #fff; border-radius: 4px;
            `;
            delBtn.onclick = async () => {
                if (!confirm(`确认删除提示词「${item.name}」？`)) return;
                try {
                    await api.fetchApi(
                        PROMPT_API_BASE + "/delete?name=" + encodeURIComponent(item.name),
                        { method: "POST" }
                    );
                    await renderList();
                } catch (err) {
                    alert("删除失败，请检查后端路由支持");
                }
            };
            btnRow.appendChild(delBtn);

            card.appendChild(btnRow);
            list.appendChild(card);
        });
    }

    renderList();
    return panel;
}

// 注册扩展
app.registerExtension({
    name: EXTENSION_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "NKAIGCPromptManager") return;
    },

    async setup() {
        // 添加上下文菜单入口：右键菜单打开提示词管理面板
        const originalGetExtraMenuOptions =
            LGraphCanvas.prototype.getExtraMenuOptions;

        LGraphCanvas.prototype.getExtraMenuOptions = function (canvas, options) {
            originalGetExtraMenuOptions?.call(this, canvas, options);

            options.push({
                content: "打开提示词管理库",
                callback: () => {
                    const panel = buildPanel();
                    // 使用对话框展示
                    if (typeof app.extensionManager !== "undefined" && window.dialog) {
                        dialog.show(panel);
                    } else {
                        // 降级：直接插入到页面
                        const container = document.createElement("div");
                        container.style.cssText = `
                            position: fixed; top: 60px; right: 16px; z-index: 9999;
                            width: 320px;
                            background: var(--comfy-menu-bg, #1a1a1a);
                            border: 1px solid var(--border-color, #444);
                            border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.4);
                        `;
                        container.appendChild(panel);
                        document.body.appendChild(container);
                        const close = document.createElement("button");
                        close.textContent = "关闭";
                        close.style.cssText = "width: 100%; padding: 8px; cursor: pointer; border: none; background: #333; color: #ddd; border-radius: 0 0 8px 8px;";
                        close.onclick = () => container.remove();
                        container.appendChild(close);
                    }
                },
            });
        };
    },
});

console.log("[南光AIGC] 提示词管理库前端扩展已加载");
