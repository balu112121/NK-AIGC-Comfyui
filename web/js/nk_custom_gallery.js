// NK-AIGC-Comfyui/web/js/nk_custom_gallery.js
// 南光AIGC-自定义加载图库 · 前端扩展
//
// 这个文件只做三件事：
//   1) 节点里挂一块预览区（选中哪张就显示哪张，带文件名与尺寸）；
//   2) 「🔄 刷新图库列表」——把前端下拉框的选项换成后端扫描到的最新文件；
//   3) 「🖼 浏览图库」——缩略图九宫格弹窗，点图即选中，可就地换目录 / 搜索。
//
// 后端接口（见 nodes/南光AIGC-自定义加载图库.py）：
//   GET /nk_aigc/local_gallery/list?folder=&recursive=&sort=
//   GET /nk_aigc/local_gallery/thumb?folder=&name=&w=
//
// 兼容性：优先用 addDOMWidget 放预览；老版本没有该方法时退回画布绘制。

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_GalleryLoader";
const API = "/nk_aigc/local_gallery";
const PLACEHOLDER = "（当前文件夹没有可用图像）";
const PREVIEW_H = 240;                                   // 画布降级模式下的预览高度
const STAGE_H = 220;                                     // 面板内预览区高度
const ROW_H = 26;                                        // 按钮行高度
const ROW_GAP = 6;                                       // 行间距
const PANEL_H = STAGE_H + ROW_H * 2 + ROW_GAP * 2 + 2;   // DOM 控件总高度（预览 + 两行按钮）
const STATE = new WeakMap();
const STYLE_ID = "nk-custom-gallery-style";

// ── 小工具 ────────────────────────────────────────────────
function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
}

function routeUrl(path, params) {
    let query = "";
    if (params) {
        const search = new URLSearchParams();
        Object.keys(params).forEach((key) => {
            const value = params[key];
            if (value === undefined || value === null || value === "") return;
            search.append(key, String(value));
        });
        query = search.toString();
    }
    return query ? `${path}?${query}` : path;
}

// 给 <img src> 用：需要带上 ComfyUI 的 base path
function apiUrl(path, params) {
    const full = routeUrl(path, params);
    try {
        return api.apiURL ? api.apiURL(full) : full;
    } catch (error) {
        return full;
    }
}

// 给 fetch 用：api.fetchApi 内部会自己拼 base path，不能再套一层 apiURL
async function getJson(path, params) {
    const route = routeUrl(path, params);
    const response = api.fetchApi
        ? await api.fetchApi(route, { cache: "no-store" })
        : await fetch(apiUrl(path, params), { cache: "no-store" });
    if (!response || !response.ok) {
        throw new Error(`接口返回 ${response ? response.status : "无响应"}`);
    }
    return response.json();
}

function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
.nk-gal-mask{position:fixed;inset:0;z-index:99998;background:rgba(0,0,0,.58);display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box;}
.nk-gal-panel{width:min(1180px,96vw);height:min(780px,90vh);display:flex;flex-direction:column;border-radius:14px;overflow:hidden;background:var(--comfy-menu-bg,#232323);color:var(--fg-color,#e8e8e8);border:1px solid var(--border-color,#3d3d3d);box-shadow:0 24px 70px rgba(0,0,0,.55);font:13px/1.6 system-ui,-apple-system,"Microsoft YaHei",sans-serif;}
.nk-gal-head{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--border-color,#3a3a3a);background:var(--comfy-input-bg,#1c1c1c);}
.nk-gal-title{font-weight:600;font-size:14px;white-space:nowrap;}
.nk-gal-close{margin-left:auto;padding:5px 14px;border-radius:7px;cursor:pointer;border:1px solid var(--border-color,#4a4a4a);background:transparent;color:inherit;font-size:13px;}
.nk-gal-close:hover{background:rgba(255,255,255,.1);}
.nk-gal-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 16px;border-bottom:1px solid var(--border-color,#3a3a3a);}
.nk-gal-btn{padding:5px 12px;border-radius:7px;cursor:pointer;border:1px solid var(--border-color,#4a4a4a);background:transparent;color:inherit;font-size:12px;white-space:nowrap;}
.nk-gal-btn:hover{background:rgba(255,255,255,.09);}
.nk-gal-path{flex:1;min-width:180px;padding:6px 10px;border-radius:7px;border:1px solid var(--border-color,#4a4a4a);background:var(--comfy-input-bg,#151515);color:inherit;font-size:12px;font-family:Consolas,Menlo,monospace;}
.nk-gal-search{width:200px;padding:6px 10px;border-radius:7px;border:1px solid var(--border-color,#4a4a4a);background:var(--comfy-input-bg,#151515);color:inherit;font-size:12px;}
.nk-gal-count{font-size:12px;opacity:.72;white-space:nowrap;}
.nk-gal-dirs{display:flex;flex-wrap:wrap;gap:6px;padding:8px 16px;border-bottom:1px solid var(--border-color,#3a3a3a);max-height:88px;overflow:auto;}
.nk-gal-dir{padding:3px 10px;border-radius:12px;cursor:pointer;border:1px dashed var(--border-color,#4a4a4a);background:transparent;color:inherit;font-size:12px;}
.nk-gal-dir:hover{background:rgba(120,170,255,.18);}
.nk-gal-body{flex:1;overflow:auto;padding:14px 16px;}
.nk-gal-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(122px,1fr));gap:10px;}
.nk-gal-tile{display:flex;flex-direction:column;padding:0;border-radius:9px;overflow:hidden;cursor:pointer;border:1px solid var(--border-color,#3d3d3d);background:var(--comfy-input-bg,#181818);color:inherit;text-align:left;}
.nk-gal-tile:hover{border-color:#6ea8ff;box-shadow:0 0 0 1px #6ea8ff inset;}
.nk-gal-tile.is-active{border-color:#39c07a;box-shadow:0 0 0 1px #39c07a inset;}
/* 竖版画框 + contain：整张图完整显示，不裁切（横图/方图自动留边） */
.nk-gal-thumb{display:block;width:100%;aspect-ratio:2/3;object-fit:contain;object-position:center;background:#0e0e0e;}
.nk-gal-name{display:block;padding:5px 7px;font-size:11px;line-height:1.4;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.nk-gal-empty{grid-column:1/-1;padding:42px 12px;text-align:center;opacity:.7;line-height:2;}
.nk-gal-foot{padding:8px 16px;border-top:1px solid var(--border-color,#3a3a3a);font-size:12px;opacity:.72;}
/* 节点内面板：预览 + 两行按钮全部装进同一个 DOM 控件，
   这样不会再和原生按钮抢同一块高度，也不会出现预览压住按钮 */
.nk-gp{display:flex;flex-direction:column;gap:6px;width:100%;height:100%;box-sizing:border-box;padding:0 0 2px;}
.nk-gp-stage{position:relative;flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;border-radius:8px;overflow:hidden;background:var(--comfy-input-bg,#141414);border:1px solid var(--border-color,#3a3a3a);}
.nk-gp-img{display:none;max-width:100%;max-height:100%;object-fit:contain;}
.nk-gp-hint{position:absolute;inset:8px;display:flex;align-items:center;justify-content:center;text-align:center;font-size:12px;line-height:1.9;padding:6px;white-space:pre-line;color:var(--fg-color,#cfcfcf);opacity:.72;pointer-events:none;}
.nk-gp-bar{position:absolute;left:0;right:0;bottom:0;padding:4px 8px;font-size:11px;line-height:1.5;color:#fff;background:linear-gradient(to top,rgba(0,0,0,.68),rgba(0,0,0,0));white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none;display:none;}
.nk-gp-row{display:flex;align-items:stretch;gap:6px;flex:0 0 auto;height:26px;}
.nk-gp-btn{flex:1 1 auto;min-width:0;height:26px;display:flex;align-items:center;justify-content:center;gap:4px;padding:0 6px;border-radius:6px;cursor:pointer;border:1px solid var(--border-color,#4a4a4a);background:var(--comfy-input-bg,#1c1c1c);color:var(--input-text,#e0e0e0);font:12px/1 system-ui,-apple-system,"Microsoft YaHei",sans-serif;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;box-sizing:border-box;}
.nk-gp-btn:hover{background:rgba(120,170,255,.18);border-color:#6ea8ff;}
.nk-gp-btn:active{transform:translateY(1px);}
.nk-gp-btn:disabled{opacity:.4;cursor:default;transform:none;background:var(--comfy-input-bg,#1c1c1c);border-color:var(--border-color,#3d3d3d);}
.nk-gp-nav{flex:0 0 40px;font-size:13px;padding:0;}
.nk-gp-index{flex:1 1 auto;font-size:12px;font-variant-numeric:tabular-nums;}
`;
    document.head.appendChild(style);
}

// ── 预览面板（预览区 + 两行按钮，同一个 DOM 控件） ──────────
function buildPanel(node) {
    const root = el("div", "nk-gp");

    // 1) 预览区
    const stage = el("div", "nk-gp-stage");
    const image = document.createElement("img");
    image.className = "nk-gp-img";
    image.alt = "选中图像预览";
    const hint = el("div", "nk-gp-hint", "正在读取图库…");
    const bar = el("div", "nk-gp-bar");
    stage.append(image, hint, bar);

    // 2) 第一行：刷新 / 浏览
    const row1 = el("div", "nk-gp-row");
    const refreshBtn = el("button", "nk-gp-btn", "🔄 刷新图库列表");
    refreshBtn.type = "button";
    refreshBtn.title = "重新扫描当前文件夹，更新下拉框与预览";
    const browseBtn = el("button", "nk-gp-btn", "🖼 浏览图库（缩略图选择）");
    browseBtn.type = "button";
    browseBtn.title = "打开缩略图九宫格，点图直接选中";
    row1.append(refreshBtn, browseBtn);

    // 3) 第二行：◀ 上一张 / 索引 / 下一张 ▶
    const row2 = el("div", "nk-gp-row");
    const prevBtn = el("button", "nk-gp-btn nk-gp-nav", "◀");
    prevBtn.type = "button";
    prevBtn.title = "上一张（到头自动回到最后一张）";
    const indexBtn = el("button", "nk-gp-btn nk-gp-index", "暂无图像");
    indexBtn.type = "button";
    indexBtn.title = "点击打开缩略图浏览";
    const nextBtn = el("button", "nk-gp-btn nk-gp-nav", "▶");
    nextBtn.type = "button";
    nextBtn.title = "下一张（到底自动回到第一张）";
    row2.append(prevBtn, indexBtn, nextBtn);

    root.append(stage, row1, row2);
    // 面板高度写死，不再依赖父容器（height:100% 在自适应父级里会塌成内容高度，
    // 之前就是被量出了几十像素，才误判「不够高」把节点越撑越长）
    root.style.height = PANEL_H + "px";

    if (typeof node.addDOMWidget !== "function") return null;

    const widget = node.addDOMWidget("图库面板", "nk_gallery_panel", root, {
        serialize: false,
        hideOnZoom: false,
        getValue: () => null,
        setValue: () => {},
        getMinHeight: () => PANEL_H,
        getMaxHeight: () => PANEL_H,
    });
    if (!widget) {
        root.remove();
        return null;
    }
    widget.computeSize = (width) => [width, PANEL_H];
    widget.serialize = false;

    // 滚轮别传给画布（否则在面板上滚一下就缩放整个节点）
    root.addEventListener("wheel", (event) => event.stopPropagation(), { passive: true });

    return {
        root, stage, image, hint, bar,
        refreshBtn, browseBtn, prevBtn, indexBtn, nextBtn,
        widget, useDom: true,
    };
}

function buildCanvasPreview(node) {
    const image = new Image();
    const dom = { image, hint: null, bar: null, useDom: false, loaded: false };
    image.onload = () => {
        dom.loaded = true;
        node.setDirtyCanvas?.(true, true);
    };
    image.onerror = () => {
        dom.loaded = false;
        node.setDirtyCanvas?.(true, true);
    };

    const onDrawForeground = node.onDrawForeground;
    node.onDrawForeground = function (ctx) {
        onDrawForeground?.apply(this, arguments);
        const state = STATE.get(this);
        if (!state || this.flags?.collapsed) return;
        const width = this.size[0];
        const top = this.size[1] - PREVIEW_H - 6;
        ctx.save();
        ctx.fillStyle = "rgba(0,0,0,0.35)";
        ctx.fillRect(8, top, width - 16, PREVIEW_H);
        if (dom.loaded) {
            const ratio = Math.min((width - 24) / image.naturalWidth, (PREVIEW_H - 24) / image.naturalHeight);
            const w = image.naturalWidth * ratio;
            const h = image.naturalHeight * ratio;
            ctx.drawImage(image, 8 + (width - 16 - w) / 2, top + (PREVIEW_H - h) / 2, w, h);
        } else {
            ctx.fillStyle = "#bbb";
            ctx.font = "12px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(state.error || "无预览", width / 2, top + PREVIEW_H / 2);
        }
        ctx.restore();
    };
    return dom;
}

// ── 控件挂钩 ──────────────────────────────────────────────
function hookWidget(node, widget, handler) {
    if (!widget) return;
    const original = widget.callback;
    widget.callback = function () {
        const result = original?.apply(this, arguments);
        try {
            handler(widget.value);
        } catch (error) {
            console.warn("[南光AIGC-自定义加载图库] 控件回调异常：", error);
        }
        return result;
    };
}

function applyImageOptions(node, names) {
    const state = STATE.get(node);
    if (!state) return;
    const widget = state.widgets.image;
    if (!widget) return;
    const values = names && names.length ? names.slice() : [PLACEHOLDER];
    widget.options = widget.options || {};
    widget.options.values = values;
    const current = String(widget.value ?? "");
    if (!values.includes(current)) widget.value = values[0];
    node.setDirtyCanvas?.(true, true);
    app.graph?.setDirtyCanvas?.(true, true);
}

// ── 上一张 / 下一张 ───────────────────────────────────────
function updateIndex(node) {
    const state = STATE.get(node);
    if (!state || !state.dom || !state.dom.indexBtn) return;
    const names = (state.list || []).map((item) => item.name);
    const total = names.length;
    const current = String(state.widgets.image?.value || "");
    const index = names.indexOf(current);
    const { indexBtn, prevBtn, nextBtn } = state.dom;

    if (!total) {
        indexBtn.textContent = "暂无图像";
        indexBtn.title = "当前文件夹没有可用图像";
    } else if (index < 0) {
        indexBtn.textContent = `未选中 · 共 ${total} 张`;
        indexBtn.title = "点击打开缩略图浏览";
    } else {
        indexBtn.textContent = `第 ${index + 1} / ${total} 张`;
        indexBtn.title = `${current}\n点击打开缩略图浏览`;
    }

    const disabled = total <= 1;
    prevBtn.disabled = disabled;
    nextBtn.disabled = disabled;
}

// 在扫描到的图库列表里前后翻一张；到头自动循环
function stepImage(node, delta, options = {}) {
    const state = STATE.get(node);
    if (!state) return;
    const widget = state.widgets.image;
    if (!widget) return;

    const names = (state.list || []).map((item) => item.name);
    if (!names.length) {
        // 列表还没扫到（刚建节点 / 刚改目录）：先扫一遍，再走这一步
        if (options.retried) return;
        refreshList(node, { silent: true }).then(() => stepImage(node, delta, { retried: true }));
        return;
    }

    let index = names.indexOf(String(widget.value || ""));
    if (index < 0) index = delta > 0 ? -1 : 0;
    const next = ((index + delta) % names.length + names.length) % names.length;
    if (next === index) return;

    widget.value = names[next];
    state.error = "";
    updatePreview(node);
    updateIndex(node);
    app.graph?.setDirtyCanvas?.(true, true);
    app.graph?.change?.();
}

// ── 扫描 / 刷新 ───────────────────────────────────────────
function setHint(node, text) {
    const state = STATE.get(node);
    if (!state || !state.dom) return;
    if (state.dom.useDom) {
        state.dom.hint.textContent = text;
    } else {
        node.setDirtyCanvas?.(true, true);
    }
}

function updatePreview(node) {
    const state = STATE.get(node);
    if (!state || !state.dom) return;
    const folder = String(state.widgets.folder?.value || "").trim();
    const name = String(state.widgets.image?.value || "");
    updateIndex(node);

    if (!state.dom.useDom) {
        // 画布降级模式：直接换图，由 onDrawForeground 负责绘制
        if (!folder || !name || name.startsWith("（")) {
            state.dom.loaded = false;
            node.setDirtyCanvas?.(true, true);
            return;
        }
        state.dom.image.src = apiUrl(`${API}/thumb`, { folder, name, w: 1024, v: Date.now() });
        return;
    }

    const { image, hint, bar } = state.dom;
    if (!folder || !name || name.startsWith("（")) {
        image.removeAttribute("src");
        image.style.display = "none";
        bar.style.display = "none";
        hint.style.display = "flex";
        hint.textContent = state.error
            || (name.startsWith("（") ? "该文件夹里没有可用图像\n换个目录后点「🔄 刷新图库列表」" : "正在读取图库…");
        return;
    }

    const entry = (state.list || []).find((item) => item.name === name);
    const version = entry ? entry.mtime : Date.now();
    hint.style.display = "flex";
    hint.textContent = "正在加载预览…";
    image.onload = () => {
        image.style.display = "block";
        hint.style.display = "none";
        bar.textContent = `${name} · ${image.naturalWidth}×${image.naturalHeight}`;
        bar.style.display = "block";
    };
    image.onerror = () => {
        image.style.display = "none";
        hint.style.display = "flex";
        hint.textContent = "预览加载失败（节点本身仍可正常输出图像）";
        bar.style.display = "none";
    };
    image.src = apiUrl(`${API}/thumb`, { folder, name, w: 1024, v: version });
}

async function refreshList(node, options = {}) {
    const state = STATE.get(node);
    if (!state) return;
    const folder = String(state.widgets.folder?.value || "").trim();
    const recursive = !!state.widgets.recursive?.value;
    const sort = String(state.widgets.sort?.value || "名称升序");

    // 每次请求带一个令牌：晚到的旧响应一律丢弃，
    // 不然「打开工作流」时先发出的默认目录扫描会回来覆盖已保存的选择。
    state.token = (state.token || 0) + 1;
    const token = state.token;

    state.error = "";
    setHint(node, "正在扫描图库…");

    try {
        const data = await getJson(`${API}/list`, { folder, recursive: recursive ? 1 : 0, sort });
        if (token !== state.token) return;
        if (folder !== String(state.widgets.folder?.value || "").trim()) return;
        if (!data.ok) {
            state.list = [];
            state.error = data.error || "读取图库失败";
            applyImageOptions(node, []);
            setHint(node, `${state.error}\n请检查「图库文件夹」是否填写正确`);
            updatePreview(node);
            return;
        }
        state.list = data.images || [];
        state.resolvedFolder = data.folder || folder;
        state.parentFolder = data.parent || "";
        state.subDirs = data.dirs || [];
        applyImageOptions(node, state.list.map((item) => item.name));
        if (!state.list.length) {
            setHint(node, "这个文件夹里没有可用图像\n支持 png / jpg / webp / bmp / tif / gif / avif");
        }
        updatePreview(node);
    } catch (error) {
        if (token !== state.token) return;
        state.error = `无法连接后端图库接口：${error.message || error}`;
        applyImageOptions(node, []);
        setHint(node, `${state.error}\n请重启 ComfyUI 后再试`);
        updatePreview(node);
        if (!options.silent) console.warn("[南光AIGC-自定义加载图库]", error);
    }
}

function debounceRefresh(node) {
    const state = STATE.get(node);
    if (!state) return;
    clearTimeout(state.timer);
    state.timer = setTimeout(() => refreshList(node, { silent: true }), 420);
}

// ── 浏览弹窗 ──────────────────────────────────────────────
function closeDialog(state) {
    if (!state.dialog) return;
    state.dialog.root.remove();
    state.dialog = null;
}

function openBrowser(node) {
    const state = STATE.get(node);
    if (!state) return;
    ensureStyle();
    if (state.dialog) return;

    const root = el("div", "nk-gal-mask");
    const panel = el("div", "nk-gal-panel");

    // 标题栏
    const head = el("div", "nk-gal-head");
    const title = el("div", "nk-gal-title", "🖼 南光AIGC · 自定义加载图库");
    const closeBtn = el("button", "nk-gal-close", "关闭");
    closeBtn.type = "button";
    closeBtn.onclick = () => closeDialog(state);
    head.append(title, closeBtn);

    // 工具条
    const bar = el("div", "nk-gal-bar");
    const upBtn = el("button", "nk-gal-btn", "⬆ 上一级");
    upBtn.type = "button";
    const refreshBtn = el("button", "nk-gal-btn", "🔄 刷新");
    refreshBtn.type = "button";
    const pathInput = el("input", "nk-gal-path");
    pathInput.type = "text";
    pathInput.spellcheck = false;
    pathInput.placeholder = "图库文件夹绝对路径，例如 D:\\图库\\人物";
    pathInput.value = String(state.widgets.folder?.value || "").trim();
    const searchInput = el("input", "nk-gal-search");
    searchInput.type = "search";
    searchInput.placeholder = "搜索文件名…";
    const countEl = el("span", "nk-gal-count", "");
    bar.append(upBtn, refreshBtn, pathInput, searchInput, countEl);

    // 子文件夹
    const dirBar = el("div", "nk-gal-dirs");

    // 图墙
    const body = el("div", "nk-gal-body");
    const grid = el("div", "nk-gal-grid");
    body.append(grid);

    const foot = el("div", "nk-gal-foot", "单击缩略图即可选中；双击直接选中并关闭。选中后「图库文件夹」会自动切到当前目录。");

    panel.append(head, bar, dirBar, body, foot);
    root.append(panel);
    document.body.append(root);

    state.dialog = { root, grid, dirBar, countEl, pathInput, searchInput, folder: pathInput.value, images: [], dirs: [] };

    const go = (folder) => loadDialogFolder(node, String(folder || "").trim());
    upBtn.onclick = () => state.dialog && go(state.dialog.parent || "");
    refreshBtn.onclick = () => state.dialog && go(state.dialog.folder);
    pathInput.onkeydown = (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            go(pathInput.value);
        }
    };
    searchInput.oninput = () => renderGrid(node);

    root.onclick = (event) => {
        if (event.target === root) closeDialog(state);
    };
    root.onkeydown = (event) => {
        if (event.key === "Escape") closeDialog(state);
    };

    go(pathInput.value);
}

async function loadDialogFolder(node, folder) {
    const state = STATE.get(node);
    if (!state || !state.dialog) return;
    const dialog = state.dialog;
    const recursive = !!state.widgets.recursive?.value;
    const sort = String(state.widgets.sort?.value || "名称升序");

    dialog.countEl.textContent = "正在扫描…";
    dialog.grid.replaceChildren(el("div", "nk-gal-empty", "正在扫描图库…"));

    try {
        const data = await getJson(`${API}/list`, { folder, recursive: recursive ? 1 : 0, sort });
        if (!data.ok) {
            dialog.grid.replaceChildren(el("div", "nk-gal-empty", data.error || "读取图库失败"));
            dialog.countEl.textContent = "0 张";
            return;
        }
        dialog.folder = data.folder || folder;
        dialog.parent = data.parent || "";
        dialog.images = data.images || [];
        dialog.dirs = data.dirs || [];
        dialog.pathInput.value = dialog.folder;
        renderDirBar(node);
        renderGrid(node);
    } catch (error) {
        dialog.grid.replaceChildren(el("div", "nk-gal-empty", `无法连接后端接口：${error.message || error}`));
        dialog.countEl.textContent = "0 张";
    }
}

function renderDirBar(node) {
    const state = STATE.get(node);
    if (!state || !state.dialog) return;
    const dialog = state.dialog;
    dialog.dirBar.replaceChildren();
    if (!dialog.dirs.length) {
        dialog.dirBar.style.display = "none";
        return;
    }
    dialog.dirBar.style.display = "flex";
    dialog.dirs.slice(0, 60).forEach((name) => {
        const chip = el("button", "nk-gal-dir", `📁 ${name}`);
        chip.type = "button";
        chip.onclick = () => {
            const base = dialog.folder.replace(/[\\/]+$/, "");
            loadDialogFolder(node, `${base}/${name}`);
        };
        dialog.dirBar.append(chip);
    });
}

function renderGrid(node) {
    const state = STATE.get(node);
    if (!state || !state.dialog) return;
    const dialog = state.dialog;
    const keyword = dialog.searchInput.value.trim().toLowerCase();
    const items = dialog.images.filter((item) => !keyword || item.name.toLowerCase().includes(keyword));
    const current = String(state.widgets.image?.value || "");

    dialog.grid.replaceChildren();
    dialog.countEl.textContent = `共 ${dialog.images.length} 张${keyword ? ` · 匹配 ${items.length} 张` : ""}`;

    if (!items.length) {
        dialog.grid.append(el("div", "nk-gal-empty",
            keyword ? "没有匹配的图像，换个关键词试试" : "这个文件夹里没有可用图像\n支持 png / jpg / webp / bmp / tif / gif / avif"));
        return;
    }

    const fragment = document.createDocumentFragment();
    items.forEach((item) => {
        const tile = el("button", "nk-gal-tile");
        tile.type = "button";
        if (item.name === current && dialog.folder === String(state.widgets.folder?.value || "").trim()) {
            tile.classList.add("is-active");
        }
        const thumb = document.createElement("img");
        thumb.className = "nk-gal-thumb";
        thumb.loading = "lazy";
        thumb.alt = item.name;
        thumb.src = apiUrl(`${API}/thumb`, { folder: dialog.folder, name: item.name, w: 480, v: item.mtime });
        const label = el("span", "nk-gal-name", item.name);
        label.title = item.name;
        tile.append(thumb, label);
        tile.onclick = () => pickImage(node, dialog.folder, item.name);
        tile.ondblclick = () => pickImage(node, dialog.folder, item.name);
        fragment.append(tile);
    });
    dialog.grid.append(fragment);
}

async function pickImage(node, folder, name) {
    const state = STATE.get(node);
    if (!state) return;
    closeDialog(state);

    if (state.widgets.folder) state.widgets.folder.value = folder;
    if (state.widgets.image) state.widgets.image.value = name;

    await refreshList(node, { silent: true });
    if (state.widgets.image && state.widgets.image.value !== name) {
        // 极端情况下（大小写/路径分隔符差异）兜底，确保选中的就是点的那张
        state.widgets.image.value = name;
    }
    updatePreview(node);
    app.graph?.setDirtyCanvas?.(true, true);
    app.graph?.change?.();
    node.setDirtyCanvas?.(true, true);
}

// ── 节点装配 ──────────────────────────────────────────────
// 让节点高度正好等于内容高度（标题 + 各控件 + 面板），不留下大面积空白。
// 只做一次「对齐」：够高就缩回去，不够高就撑起来；不再反复量 DOM 高度累加。
function fitToContent(node) {
    try {
        const size = node.computeSize?.();
        if (!size || !node.size) return;
        const target = Math.max(Math.ceil(size[1]) + 4, 240);
        if (Math.abs((node.size[1] || 0) - target) > 2) {
            node.setSize([Math.max(node.size[0] || 0, 420), target]);
        }
    } catch (error) {
        /* 老版本没有 computeSize，保持原高度即可 */
    }
}

function setup(node) {
    const find = (name) => node.widgets?.find((widget) => widget.name === name);
    const widgets = {
        folder: find("图库文件夹"),
        image: find("选择图像"),
        sort: find("排序方式"),
        recursive: find("递归子文件夹"),
    };

    if (!widgets.folder || !widgets.image) {
        console.warn("[南光AIGC-自定义加载图库] 节点控件缺失，前端增强已跳过");
        return;
    }

    const state = { widgets, list: [], error: "", timer: null, dialog: null, dom: null };
    STATE.set(node, state);

    if (Array.isArray(node.size) && node.size[0] < 420) node.size[0] = 420;

    ensureStyle();

    const panel = buildPanel(node);
    if (panel) {
        state.dom = panel;
        panel.refreshBtn.onclick = () => refreshList(node);
        panel.browseBtn.onclick = () => openBrowser(node);
        panel.prevBtn.onclick = () => stepImage(node, -1);
        panel.nextBtn.onclick = () => stepImage(node, 1);
        panel.indexBtn.onclick = () => openBrowser(node);
    } else {
        // 极老的前端没有 addDOMWidget：退回画布绘制 + 原生按钮
        state.dom = buildCanvasPreview(node);
        node.addWidget("button", "🔄 刷新图库列表", null, () => refreshList(node));
        node.addWidget("button", "🖼 浏览图库（缩略图选择）", null, () => openBrowser(node));
        node.addWidget("button", "◀ 上一张", null, () => stepImage(node, -1));
        node.addWidget("button", "下一张 ▶", null, () => stepImage(node, 1));
        (node.widgets?.slice(-4) || []).forEach((widget) => {
            widget.serialize = false;
        });
    }

    hookWidget(node, widgets.folder, () => debounceRefresh(node));
    hookWidget(node, widgets.sort, () => refreshList(node));
    hookWidget(node, widgets.recursive, () => refreshList(node));
    hookWidget(node, widgets.image, () => updatePreview(node));

    const onRemoved = node.onRemoved;
    node.onRemoved = function () {
        clearTimeout(state.timer);
        closeDialog(state);
        return onRemoved?.apply(this, arguments);
    };

    refreshList(node, { silent: true });

    // 控件全部加完后让节点正好等于内容高度（预览不压控件、下面也不留大片空白）
    setTimeout(() => fitToContent(node), 30);
    setTimeout(() => fitToContent(node), 300);
}

app.registerExtension({
    name: "NK.AIGC.CustomGallery",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;
        const proto = nodeType.prototype;

        const onNodeCreated = proto.onNodeCreated;
        proto.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            setup(this);
            return result;
        };

        const onConfigure = proto.onConfigure;
        proto.onConfigure = function (info) {
            const result = onConfigure?.apply(this, arguments);
            const node = this;
            const state = STATE.get(node);
            // 先作废 onNodeCreated 时发出的那次扫描，避免它回来覆盖刚恢复的控件值
            if (state) state.token = (state.token || 0) + 1;
            // 打开已有工作流：控件值恢复后再扫一遍图库，保证下拉框与预览是当前磁盘状态；
            // 同时把节点高度对齐到内容（老工作流存的高度往往偏大，留着就是一片空白）
            setTimeout(() => {
                if (STATE.get(node)) refreshList(node, { silent: true });
                fitToContent(node);
            }, 150);
            return result;
        };
    },

    async setup() {
        // 画布右键菜单快捷入口
        try {
            const original = LGraphCanvas.prototype.getExtraMenuOptions;
            LGraphCanvas.prototype.getExtraMenuOptions = function (canvas, options) {
                const result = original?.apply(this, arguments);
                options.push(null, {
                    content: "南光AIGC · 添加自定义加载图库节点",
                    callback: () => {
                        const node = LiteGraph.createNode(NODE_ID);
                        if (!node) return;
                        node.pos = [
                            this.graph_mouse?.[0] ?? 0,
                            this.graph_mouse?.[1] ?? 0,
                        ];
                        app.graph.add(node);
                        app.graph.setDirtyCanvas(true, true);
                    },
                });
                return result;
            };
        } catch (error) {
            console.warn("[南光AIGC-自定义加载图库] 右键菜单注册跳过：", error);
        }
        console.log("[南光AIGC-自定义加载图库] 前端扩展已加载");
    },
});
