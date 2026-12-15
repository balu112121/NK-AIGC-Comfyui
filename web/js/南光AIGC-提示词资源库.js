// NK-AIGC-Comfyui / web/js / 南光AIGC-提示词资源库.js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const LIB_BASE = "/nk_aigc/prompt_library";
const LIB_BASE_ALT = "/api/nk_aigc/prompt_library";

// ── 通用请求：先走 /nk_aigc，404 时自动尝试 /api/nk_aigc ──
async function apiFetch(subPath, options = {}) {
    let resp = await fetch(`${LIB_BASE}${subPath}`, options);
    if (resp.status === 404) {
        resp = await fetch(`${LIB_BASE_ALT}${subPath}`, options);
    }
    return resp;
}

async function copyText(text) {
    const str = text || "";
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(str);
            return true;
        }
    } catch (e) { /* 走降级 */ }

    const ta = document.createElement("textarea");
    ta.value = str;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e2) {}
    document.body.removeChild(ta);
    return true;
}

function toast(msg, kind = "info") {
    let el = document.getElementById("nk-pl-toast");
    if (!el) {
        el = document.createElement("div");
        el.id = "nk-pl-toast";
        el.style.cssText = `
            position: fixed; top: 70px; left: 50%; transform: translateX(-50%);
            background: #232323; color: #fff; padding: 10px 22px; border-radius: 8px;
            z-index: 999999; font-size: 13px; line-height: 1.4;
            box-shadow: 0 6px 20px rgba(0,0,0,0.45);
            pointer-events: none; opacity: 0; transition: opacity .25s ease;
            border: 1px solid #3a3a3a; max-width: 65vw; white-space: pre-line;`;
        document.body.appendChild(el);
    }
    if (kind === "success") el.style.borderColor = "#4a7a3a";
    else if (kind === "error") el.style.borderColor = "#a04a4a";
    else el.style.borderColor = "#3a3a3a";

    el.textContent = msg;
    el.style.opacity = "1";
    clearTimeout(el._timer);
    el._timer = setTimeout(() => { el.style.opacity = "0"; }, 3000);
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, m => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[m]);
}

// ── 资源库面板 ────────────────────────────────────────────
function ensureModal() {
    let modal = document.getElementById("nk-pl-modal");
    if (modal) return modal;

    modal = document.createElement("div");
    modal.id = "nk-pl-modal";
    modal.innerHTML = `
        <style>
            #nk-pl-modal { position: fixed; inset: 0; background: rgba(0,0,0,.65); z-index: 999998;
                display: none; align-items: center; justify-content: center; }
            #nk-pl-modal.open { display: flex; }
            #nk-pl-panel { width: 94vw; max-width: 1280px; height: 88vh; background: #1c1c1c; color: #eee;
                border-radius: 12px; display: flex; flex-direction: column; overflow: hidden;
                box-shadow: 0 16px 48px rgba(0,0,0,.6); border: 1px solid #2e2e2e; }
            #nk-pl-header { display: flex; align-items: center; gap: 12px; padding: 14px 18px;
                background: #232323; border-bottom: 1px solid #333; }
            #nk-pl-header h2 { margin: 0; font-size: 16px; font-weight: 600; flex: 0 0 auto; letter-spacing: .3px; }
            #nk-pl-count { font-size: 12px; color: #888; flex: 0 0 auto; }
            #nk-pl-search { flex: 1; min-width: 120px; background: #141414; border: 1px solid #3a3a3a;
                color: #eee; padding: 8px 12px; border-radius: 8px; outline: none; font-size: 13px; }
            #nk-pl-search:focus { border-color: #5b9bd5; }
            #nk-pl-refresh, #nk-pl-close { background: #2e2e2e; border: none; color: #bbb;
                font-size: 13px; cursor: pointer; padding: 8px 12px; border-radius: 8px; }
            #nk-pl-refresh:hover, #nk-pl-close:hover { color: #fff; background: #3a3a3a; }
            #nk-pl-close { font-size: 16px; padding: 8px 11px; }
            #nk-pl-body { flex: 1; overflow: hidden; display: flex; }
            #nk-pl-sidebar { width: 190px; background: #171717; border-right: 1px solid #2e2e2e;
                overflow-y: auto; padding: 8px 0; flex: 0 0 auto; }
            .nk-pl-cat { display: flex; justify-content: space-between; align-items: center;
                width: 100%; text-align: left; background: transparent; border: none; color: #bbb;
                padding: 9px 16px; font-size: 13px; cursor: pointer; }
            .nk-pl-cat:hover { background: #222; color: #fff; }
            .nk-pl-cat.active { background: #2f4a63; color: #fff; }
            .nk-pl-cat .nk-pl-cat-num { font-size: 11px; color: #777; }
            .nk-pl-cat.active .nk-pl-cat-num { color: #cfe4f5; }
            #nk-pl-main { flex: 1; overflow-y: auto; padding: 16px;
                display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
                gap: 16px; align-content: start; }
            .nk-pl-card { background: #262626; border-radius: 10px; overflow: hidden;
                display: flex; flex-direction: column; border: 1px solid #303030;
                transition: transform .12s ease, border-color .12s ease; }
            .nk-pl-card:hover { border-color: #4a7a9a; transform: translateY(-1px); }
            .nk-pl-thumb { width: 100%; height: 170px; background: #141414; display: flex;
                align-items: center; justify-content: center; overflow: hidden; }
            .nk-pl-thumb img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
            .nk-pl-thumb .nk-pl-empty { color: #555; font-size: 12px; }
            .nk-pl-card-body { padding: 10px 12px 6px; flex: 1; display: flex;
                flex-direction: column; gap: 6px; }
            .nk-pl-title { font-size: 13px; font-weight: 600; color: #fff;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
            .nk-pl-meta { font-size: 11px; color: #888; display: flex; gap: 6px;
                align-items: center; flex-wrap: wrap; }
            .nk-pl-badge { background: #34506a; color: #cfe4f5; padding: 1px 7px;
                border-radius: 4px; font-size: 10px; white-space: nowrap; }
            .nk-pl-prompt { font-size: 11.5px; color: #aaa; line-height: 1.45;
                max-height: 52px; overflow: hidden; display: -webkit-box;
                -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
            .nk-pl-actions { display: flex; gap: 6px; padding: 6px 12px 12px; }
            .nk-pl-btn { flex: 1; min-width: 0; background: #353535; border: none; color: #ddd;
                padding: 7px 6px; border-radius: 6px; font-size: 11.5px; cursor: pointer;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
            .nk-pl-btn:hover { background: #464646; color: #fff; }
            .nk-pl-btn.primary { background: #3d6b3a; color: #e8f6e8; }
            .nk-pl-btn.primary:hover { background: #4a7f47; }
            .nk-pl-btn.danger { background: #6b3a3a; color: #f5e4e4; }
            .nk-pl-btn.danger:hover { background: #7f4a4a; }
            .nk-pl-empty-state { grid-column: 1 / -1; text-align: center; color: #666;
                padding: 80px 20px; font-size: 13px; line-height: 1.8; }
        </style>
        <div id="nk-pl-panel">
            <div id="nk-pl-header">
                <h2>📚 南光AIGC 提示词资源库</h2>
                <span id="nk-pl-count"></span>
                <input id="nk-pl-search" type="text" placeholder="搜索提示词 / 名称 / 标签 / 分类..." />
                <button id="nk-pl-refresh" title="刷新">🔄 刷新</button>
                <button id="nk-pl-close" title="关闭">✕</button>
            </div>
            <div id="nk-pl-body">
                <div id="nk-pl-sidebar"></div>
                <div id="nk-pl-main"></div>
            </div>
        </div>
    `;
    document.body.appendChild(modal);

    modal.addEventListener("click", (e) => {
        if (e.target === modal) modal.classList.remove("open");
    });
    modal.querySelector("#nk-pl-close").addEventListener("click", () => modal.classList.remove("open"));
    modal.querySelector("#nk-pl-refresh").addEventListener("click", () => refreshAll());
    modal.querySelector("#nk-pl-search").addEventListener("input", (e) => {
        state.search = e.target.value || "";
        renderList();
    });

    return modal;
}

const state = {
    items: [],
    category: "全部",
    search: "",
};

async function fetchItems() {
    try {
        const res = await apiFetch("/list", { method: "GET" });
        const raw = await res.text();
        let data = {};
        try { data = JSON.parse(raw); } catch (e) { data = {}; }
        state.items = Array.isArray(data.items) ? data.items : [];
    } catch (e) {
        console.error("[NK-AIGC] 提示词资源库拉取失败", e);
        state.items = [];
    }
}

function getCategories() {
    const map = new Map();
    state.items.forEach(it => {
        const cat = it.category || "未分类";
        map.set(cat, (map.get(cat) || 0) + 1);
    });
    const cats = Array.from(map.entries()).sort((a, b) => b[1] - a[1]);
    return [{ name: "全部", count: state.items.length }, ...cats.map(([name, count]) => ({ name, count }))];
}

function renderSidebar() {
    const sidebar = document.querySelector("#nk-pl-sidebar");
    if (!sidebar) return;
    sidebar.innerHTML = "";
    getCategories().forEach(c => {
        const btn = document.createElement("button");
        btn.className = "nk-pl-cat" + (state.category === c.name ? " active" : "");
        btn.innerHTML = `<span>${escapeHtml(c.name)}</span><span class="nk-pl-cat-num">${c.count}</span>`;
        btn.addEventListener("click", () => {
            state.category = c.name;
            renderSidebar();
            renderList();
        });
        sidebar.appendChild(btn);
    });
}

function renderList() {
    const main = document.querySelector("#nk-pl-main");
    const countEl = document.querySelector("#nk-pl-count");
    if (!main) return;

    const q = state.search.trim().toLowerCase();
    const filtered = state.items.filter(it => {
        if (state.category !== "全部" && (it.category || "未分类") !== state.category) return false;
        if (!q) return true;
        const hay = [
            it.name || "",
            it.category || "",
            it.positive || "",
            it.negative || "",
            (it.tags || []).join(" "),
        ].join(" ").toLowerCase();
        return hay.includes(q);
    });

    filtered.sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));

    main.innerHTML = "";
    if (countEl) countEl.textContent = `共 ${filtered.length} / ${state.items.length} 条`;

    if (filtered.length === 0) {
        const empty = document.createElement("div");
        empty.className = "nk-pl-empty-state";
        empty.innerHTML = state.items.length === 0
            ? "📭 资源库还是空的。<br/>在文生图工作流里把提示词与图像接入「南光AIGC-提示词资源库」节点并运行，<br/>就会自动入库到这里。"
            : "🔍 没有匹配的条目，试试换个关键词或分类。";
        main.appendChild(empty);
        return;
    }

    filtered.forEach(it => main.appendChild(createCard(it)));
}

function createCard(it) {
    const card = document.createElement("div");
    card.className = "nk-pl-card";

    const thumb = document.createElement("div");
    thumb.className = "nk-pl-thumb";
    if (it.image) {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = `${LIB_BASE}/image?path=${encodeURIComponent(it.image)}&t=${encodeURIComponent(it.updated_at || "")}`;
        img.onerror = () => { thumb.innerHTML = `<span class="nk-pl-empty">图像加载失败</span>`; };
        thumb.appendChild(img);
    } else {
        thumb.innerHTML = `<span class="nk-pl-empty">无图像</span>`;
    }

    const body = document.createElement("div");
    body.className = "nk-pl-card-body";

    const title = document.createElement("div");
    title.className = "nk-pl-title";
    title.textContent = it.name || "未命名";
    title.title = it.name || "";

    const meta = document.createElement("div");
    meta.className = "nk-pl-meta";
    const catBadge = document.createElement("span");
    catBadge.className = "nk-pl-badge";
    catBadge.textContent = it.category || "未分类";
    meta.appendChild(catBadge);
    if (it.created_at) {
        const dateSpan = document.createElement("span");
        dateSpan.textContent = it.created_at;
        meta.appendChild(dateSpan);
    }

    const prompt = document.createElement("div");
    prompt.className = "nk-pl-prompt";
    prompt.textContent = it.positive || "（无正向提示词）";
    prompt.title = it.positive || "";

    body.append(title, meta, prompt);

    const actions = document.createElement("div");
    actions.className = "nk-pl-actions";

    const btnPos = document.createElement("button");
    btnPos.className = "nk-pl-btn primary";
    btnPos.textContent = "复制正向";
    btnPos.title = "复制正向提示词到剪贴板";
    btnPos.addEventListener("click", async () => {
        if (!it.positive) { toast("⚠️ 该条目没有正向提示词"); return; }
        await copyText(it.positive);
        toast("✅ 已复制正向提示词", "success");
    });

    const btnNeg = document.createElement("button");
    btnNeg.className = "nk-pl-btn";
    btnNeg.textContent = "复制负向";
    btnNeg.title = "复制负向提示词到剪贴板";
    btnNeg.addEventListener("click", async () => {
        if (!it.negative) { toast("⚠️ 该条目没有负向提示词"); return; }
        await copyText(it.negative);
        toast("✅ 已复制负向提示词", "success");
    });

    const btnDel = document.createElement("button");
    btnDel.className = "nk-pl-btn danger";
    btnDel.textContent = "删除";
    btnDel.title = "删除该条目（同时删除图像文件）";
    btnDel.addEventListener("click", async () => {
        if (!confirm(`确定删除「${it.name || "未命名"}」？此操作不可恢复。`)) return;
        try {
            const res = await apiFetch("/delete", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ id: it.id }),
            });
            const raw = await res.text();
            let data = {};
            try { data = JSON.parse(raw); } catch (e) {}
            if (data.ok) {
                toast("🗑️ 已删除", "success");
                await refreshAll();
            } else {
                toast("删除失败: " + (data.error || raw.slice(0, 120)), "error");
            }
        } catch (e) {
            toast("删除失败: " + e, "error");
        }
    });

    actions.append(btnPos, btnNeg, btnDel);
    card.append(thumb, body, actions);
    return card;
}

async function refreshAll() {
    await fetchItems();
    const cats = getCategories().map(c => c.name);
    if (!cats.includes(state.category)) state.category = "全部";
    renderSidebar();
    renderList();
}

async function openPanel() {
    const modal = ensureModal();
    modal.classList.add("open");
    await refreshAll();
}

// ══════════════════════════════════════════════════════════
// 火山方舟 API Key / 可用模型配置
// ══════════════════════════════════════════════════════════
const ARK_KEY_STORAGE = "nk_aigc_ark_api_key";
const ARK_MODEL_STORAGE = "nk_aigc_ark_model_v2";

const arkState = {
    apiKey: "",
    model: "deepseek-v4-1-flash-economy-261017",
    models: [
        "deepseek-v4-1-flash-economy-261017",
    ],
};

try {
    const savedKey = localStorage.getItem(ARK_KEY_STORAGE);
    if (savedKey) arkState.apiKey = savedKey;
    const savedModel = localStorage.getItem(ARK_MODEL_STORAGE);
    if (savedModel && arkState.models.includes(savedModel)) arkState.model = savedModel;
} catch (e) { /* 忽略 */ }

async function syncArkConfigToBackend() {
    if (!arkState.apiKey) return;
    try {
        await apiFetch("/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                api_key: arkState.apiKey,
                model: arkState.model,
            }),
        });
    } catch (e) { /* 忽略 */ }
}

function ensureArkKeyDialog() {
    let dlg = document.getElementById("nk-pl-ark-key-dialog");
    if (dlg) return dlg;

    dlg = document.createElement("div");
    dlg.id = "nk-pl-ark-key-dialog";
    dlg.innerHTML = `
        <style>
            #nk-pl-ark-key-dialog { position: fixed; inset: 0; background: rgba(0,0,0,.6);
                z-index: 1000000; display: none; align-items: center; justify-content: center; }
            #nk-pl-ark-key-dialog.open { display: flex; }
            .nk-ark-box { width: 460px; max-width: 92vw; background: #1e1e1e; color: #eee;
                border-radius: 12px; padding: 22px; border: 1px solid #333;
                box-shadow: 0 12px 36px rgba(0,0,0,.6); }
            .nk-ark-box h3 { margin: 0 0 14px; font-size: 15px; }
            .nk-ark-box label { display: block; font-size: 12px; color: #999; margin: 12px 0 6px; }
            .nk-ark-box input, .nk-ark-box select { width: 100%; box-sizing: border-box;
                background: #141414; border: 1px solid #3a3a3a; color: #eee;
                padding: 9px 11px; border-radius: 7px; outline: none; font-size: 13px; }
            .nk-ark-box input:focus, .nk-ark-box select:focus { border-color: #5b9bd5; }
            .nk-ark-actions { display: flex; gap: 10px; margin-top: 18px; }
            .nk-ark-actions button { flex: 1; padding: 9px; border: none; border-radius: 7px;
                font-size: 13px; cursor: pointer; }
            .nk-ark-save { background: #3d6b3a; color: #e8f6e8; }
            .nk-ark-cancel { background: #333; color: #bbb; }
            .nk-ark-tip { font-size: 11px; color: #777; margin-top: 8px; line-height: 1.5; }
        </style>
        <div class="nk-ark-box">
            <h3>🔑 火山方舟 API Key</h3>
            <label>API Key</label>
            <input id="nk-ark-key-input" type="password" placeholder="粘贴火山方舟 API Key" />
            <label>模型预设</label>
            <select id="nk-ark-model-select"></select>
            <div class="nk-ark-tip">Key 仅保存在本浏览器 localStorage 并同步至本机 ComfyUI 内存，不写入工作流 JSON。</div>
            <div class="nk-ark-actions">
                <button class="nk-ark-cancel" id="nk-ark-cancel">取消</button>
                <button class="nk-ark-save" id="nk-ark-save">保存</button>
            </div>
        </div>
    `;
    document.body.appendChild(dlg);

    const sel = dlg.querySelector("#nk-ark-model-select");
    arkState.models.forEach(m => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        sel.appendChild(opt);
    });
    sel.value = arkState.model;

    dlg.addEventListener("click", (e) => {
        if (e.target === dlg) dlg.classList.remove("open");
    });
    dlg.querySelector("#nk-ark-cancel").addEventListener("click", () => dlg.classList.remove("open"));
    dlg.querySelector("#nk-ark-save").addEventListener("click", async () => {
        const key = dlg.querySelector("#nk-ark-key-input").value.trim();
        const model = sel.value;
        if (!key) { toast("⚠️ API Key 不能为空", "error"); return; }
        arkState.apiKey = key;
        arkState.model = model;
        try {
            localStorage.setItem(ARK_KEY_STORAGE, key);
            localStorage.setItem(ARK_MODEL_STORAGE, model);
        } catch (e) { /* 忽略 */ }
        await syncArkConfigToBackend();
        dlg.classList.remove("open");
        toast("✅ API Key 已保存", "success");
    });

    return dlg;
}

// ══════════════════════════════════════════════════════════
// 图像获取（支持 forceInput 端口追踪上游节点）
// ══════════════════════════════════════════════════════════
const nodeImageCache = new Map(); // nodeId -> dataUrl

async function fetchUrlAsDataUrl(url) {
    try {
        const resp = await fetch(url);
        if (!resp.ok) return "";
        const blob = await resp.blob();
        return await new Promise((resolve) => {
            const fr = new FileReader();
            fr.onload = () => resolve(fr.result);
            fr.readAsDataURL(blob);
        });
    } catch (e) {
        return "";
    }
}

async function fetchViewImageAsDataUrl(filename, subfolder = "", type = "input") {
    const url = `/view?filename=${encodeURIComponent(filename)}&subfolder=${encodeURIComponent(subfolder || "")}&type=${encodeURIComponent(type || "input")}`;
    return await fetchUrlAsDataUrl(url);
}

async function resolveImageValue(val) {
    if (!val) return "";

    if (typeof val === "string" && val.startsWith("data:image")) {
        return val;
    }

    if (typeof val === "string" && /^(https?:|blob:)/i.test(val)) {
        return await fetchUrlAsDataUrl(val);
    }

    if (typeof val === "object" && val.filename) {
        const candidates = [];
        if (val.type) candidates.push(val.type);
        candidates.push("input", "output", "temp");

        for (const t of candidates) {
            const d = await fetchViewImageAsDataUrl(val.filename, val.subfolder || "", t);
            if (d) return d;
        }
        return "";
    }

    if (typeof val === "string" && val.trim()) {
        let raw = val.trim();
        raw = raw.replace(/^\[(input|output|temp)\]\s*/i, "");

        let subfolder = "";
        let filename = raw;
        if (raw.includes("/")) {
            const idx = raw.lastIndexOf("/");
            subfolder = raw.slice(0, idx);
            filename = raw.slice(idx + 1);
        }

        for (const t of ["input", "output", "temp"]) {
            const d = await fetchViewImageAsDataUrl(filename, subfolder, t);
            if (d) return d;
        }
        return "";
    }

    return "";
}

async function resolveUpstreamImageDataUrl(node, depth = 0, visited = new Set()) {
    if (!node || depth > 5) return "";
    if (visited.has(node.id)) return "";
    visited.add(node.id);

    if (Array.isArray(node.imgs) && node.imgs.length > 0) {
        const idx = typeof node.imageIndex === "number" ? node.imageIndex : 0;
        const imgObj = node.imgs[idx] || node.imgs[0];
        const src = imgObj?.src || imgObj?.currentSrc || "";
        if (src) {
            const d = await resolveImageValue(src);
            if (d) return d;
        }
    }

    const candidateWidgets = [
        "image", "filename", "file", "path", "image_path",
        "图像", "图片", "文件", "文件名", "图库目录", "选中图像", "选中图片",
    ];
    if (Array.isArray(node.widgets)) {
        for (const wName of candidateWidgets) {
            const w = node.widgets.find(w => w.name === wName);
            if (w && w.value != null) {
                const d = await resolveImageValue(w.value);
                if (d) return d;
            }
        }
        for (const w of node.widgets) {
            const v = w?.value;
            if (typeof v === "string") {
                if (v.startsWith("data:image") || /\.(png|jpe?g|webp|bmp|gif)(\?|$)/i.test(v)) {
                    const d = await resolveImageValue(v);
                    if (d) return d;
                }
            } else if (v && typeof v === "object" && v.filename) {
                const d = await resolveImageValue(v);
                if (d) return d;
            }
        }
    }

    if (Array.isArray(node.inputs)) {
        for (const inp of node.inputs) {
            if (!inp || inp.link == null) continue;
            const isImageLike = /图像|image|img|mask/i.test(inp.name || inp.type || "");
            if (!isImageLike) continue;

            const link = app.graph?.links?.[inp.link]
                || (app.graph?.links?.get ? app.graph.links.get(inp.link) : null);
            if (!link) continue;

            const upstream = app.graph.getNodeById?.(link.origin_id)
                || app.graph._nodes?.find(n => n.id === link.origin_id);
            if (!upstream) continue;

            const d = await resolveUpstreamImageDataUrl(upstream, depth + 1, visited);
            if (d) return d;
        }
    }

    return "";
}

async function tensorWidgetToDataUrl(node) {
    const input = node.inputs?.find(i => i.name === "图像" || /image/i.test(i.name || ""));
    if (input && input.link != null) {
        const link = app.graph?.links?.[input.link]
            || (app.graph?.links?.get ? app.graph.links.get(input.link) : null);
        if (link) {
            const upstream = app.graph.getNodeById?.(link.origin_id)
                || app.graph._nodes?.find(n => n.id === link.origin_id);
            if (upstream) {
                const d = await resolveUpstreamImageDataUrl(upstream, 0, new Set());
                if (d) return d;
            }
        }
    }

    if (Array.isArray(node.widgets)) {
        const imgWidget = node.widgets.find(w => w.name === "图像" || w.name === "image");
        if (imgWidget) {
            const d = await resolveImageValue(imgWidget.value);
            if (d) return d;
        }
    }

    if (nodeImageCache.has(node.id)) {
        return nodeImageCache.get(node.id) || "";
    }

    return "";
}

// ══════════════════════════════════════════════════════════
// 手动 / 自动图像反推
// ══════════════════════════════════════════════════════════
function applyReversedPromptsToNode(node, positive, negative) {
    const posWidget = node.widgets?.find(w => w.name === "正向提示词");
    const negWidget = node.widgets?.find(w => w.name === "负向提示词");
    if (posWidget) {
        posWidget.value = positive || "";
        try { posWidget.callback?.(posWidget.value); } catch (e) {}
    }
    if (negWidget) {
        negWidget.value = negative || "";
        try { negWidget.callback?.(negWidget.value); } catch (e) {}
    }
    try { node.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.change?.(); } catch (e) {}
}

async function requestReverse(imageDataUrl, extraInstruction = "") {
    const model = arkState.model || "deepseek-v4-1-flash-economy-261017";
    const resp = await apiFetch("/reverse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            image_data_url: imageDataUrl,
            api_key: arkState.apiKey || "",
            model: model,
            extra_instruction: extraInstruction || "",
        }),
    });

    const rawText = await resp.text();
    let data = null;
    try {
        data = JSON.parse(rawText);
    } catch (parseErr) {
        const preview = rawText.slice(0, 200).replace(/\s+/g, " ");
        throw new Error(`后端返回非 JSON (HTTP ${resp.status})：${preview}`);
    }
    if (!data.ok) {
        throw new Error(data.error || "未知错误");
    }
    return data;
}

// 手动点击按钮反推
async function doReversePrompt(node) {
    if (!arkState.apiKey) {
        const dlg = ensureArkKeyDialog();
        dlg.querySelector("#nk-ark-key-input").value = "";
        dlg.querySelector("#nk-ark-model-select").value = arkState.model;
        dlg.classList.add("open");
        toast("请先填写火山方舟 API Key", "info");
        return;
    }

    toast("⏳ 正在读取图像...", "info");
    const dataUrl = await tensorWidgetToDataUrl(node);
    if (!dataUrl) {
        toast("⚠️ 请先把图像接入节点的「图像」端口，再点反推（生成类节点请先运行一次工作流）", "error");
        return;
    }

    const extraWidget = node.widgets?.find(w => w.name === "反推附加要求");
    const extra = (extraWidget?.value || "").trim();

    toast(`⏳ 正在调用火山方舟（${arkState.model}）反推中文提示词（<=1000字）...`, "info");

    try {
        const data = await requestReverse(dataUrl, extra);
        const positive = data.positive || "";
        const negative = data.negative || "";
        applyReversedPromptsToNode(node, positive, negative);

        const posLen = positive.length;
        const negLen = negative.length;
        toast(
            `✅ 反推完成（${data.model || arkState.model}）\n中文正向 ${posLen} 字 / 负向 ${negLen} 字（共 ${posLen + negLen}/1000 字），已自动填入输入框`,
            "success"
        );
    } catch (e) {
        toast("❌ 反推失败：" + e.message, "error");
    }
}

// 自动反推：供 Queue Prompt 前拦截调用
let _autoReverseQueueRunning = false;

async function autoReverseSingleNode(node) {
    const autoWidget = node.widgets?.find(w => w.name === "自动反推");
    if (!autoWidget || !autoWidget.value) return false;
    if (node._nkAutoReversing) return false;

    const dataUrl = await tensorWidgetToDataUrl(node);
    if (!dataUrl) {
        console.warn("[NK-AIGC] 开启了自动反推，但未获取到图像");
        return false;
    }

    if (!arkState.apiKey) {
        toast("⚠️ 开启了自动反推，但未设置火山方舟 API Key", "error");
        return false;
    }

    node._nkAutoReversing = true;
    try {
        toast("⏳ 自动反推中...", "info");
        const extraWidget = node.widgets?.find(w => w.name === "反推附加要求");
        const extra = (extraWidget?.value || "").trim();
        const data = await requestReverse(dataUrl, extra);
        const positive = data.positive || "";
        const negative = data.negative || "";
        applyReversedPromptsToNode(node, positive, negative);
        toast(
            `✅ 自动反推完成（${data.model || arkState.model}）\n正向 ${positive.length} 字 / 负向 ${negative.length} 字`,
            "success"
        );
        return true;
    } catch (e) {
        toast("❌ 自动反推失败：" + (e.message || e), "error");
        return false;
    } finally {
        node._nkAutoReversing = false;
    }
}

async function autoReverseGraphNodes() {
    if (_autoReverseQueueRunning) return;
    const nodes = app.graph?._nodes || [];
    const targets = nodes.filter(n =>
        (n.type === "NK_AIGC_PromptLibrary" || n.comfyClass === "NK_AIGC_PromptLibrary") &&
        n.widgets?.find(w => w.name === "自动反推")?.value === true
    );
    if (targets.length === 0) return;

    _autoReverseQueueRunning = true;
    try {
        for (const node of targets) {
            await autoReverseSingleNode(node);
        }
    } finally {
        _autoReverseQueueRunning = false;
    }
}

// 兜底：若直接走 api.queuePrompt，检查 API prompt 中为空的提示词
async function autoReverseApiPromptObject(prompt) {
    if (!prompt || typeof prompt !== "object") return;
    for (const [nodeId, nodeData] of Object.entries(prompt)) {
        if (!nodeData || nodeData.class_type !== "NK_AIGC_PromptLibrary") continue;
        const inputs = nodeData.inputs || {};
        if (inputs["自动反推"] !== true) continue;
        if ((inputs["正向提示词"] || "").trim()) continue;

        // 从图里找到对应节点并反推
        const graphNode = app.graph?.getNodeById?.(Number(nodeId))
            || app.graph?._nodes?.find(n => String(n.id) === String(nodeId));
        if (!graphNode) continue;

        try {
            const ok = await autoReverseSingleNode(graphNode);
            if (ok) {
                const posW = graphNode.widgets?.find(w => w.name === "正向提示词");
                const negW = graphNode.widgets?.find(w => w.name === "负向提示词");
                inputs["正向提示词"] = posW?.value || "";
                inputs["负向提示词"] = negW?.value || "";
            }
        } catch (e) {
            console.warn("[NK-AIGC] API prompt 自动反推兜底异常", e);
        }
    }
}

// ══════════════════════════════════════════════════════════
// 注册 ComfyUI 扩展
// ══════════════════════════════════════════════════════════
app.registerExtension({
    name: "NK.AIGC.PromptLibrary",

    async setup() {
        // 同步本地保存的 API Key 到后端内存，供自动反推兜底
        await syncArkConfigToBackend();

        // 拦截 app.queuePrompt：在执行工作流前自动反推开启开关的节点
        if (app.queuePrompt && !app.queuePrompt._nkAutoReversePatched) {
            const orig = app.queuePrompt.bind(app);
            const wrapped = async function (...args) {
                try {
                    await autoReverseGraphNodes();
                } catch (e) {
                    console.warn("[NK-AIGC] 自动反推预处理失败", e);
                }
                return orig(...args);
            };
            wrapped._nkAutoReversePatched = true;
            app.queuePrompt = wrapped;
        }

        // 兜底拦截 api.queuePrompt
        if (api?.queuePrompt && !api.queuePrompt._nkAutoReversePatched) {
            const origApi = api.queuePrompt.bind(api);
            const wrappedApi = async function (number, prompt, ...rest) {
                try {
                    await autoReverseApiPromptObject(prompt);
                } catch (e) {
                    console.warn("[NK-AIGC] api.queuePrompt 自动反推兜底失败", e);
                }
                return origApi(number, prompt, ...rest);
            };
            wrappedApi._nkAutoReversePatched = true;
            api.queuePrompt = wrappedApi;
        }
    },

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData?.name !== "NK_AIGC_PromptLibrary") return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;

            this.addWidget("button", "📚 打开提示词资源库", null, () => {
                openPanel();
            });

            this.addWidget("button", "📋 复制正向提示词", null, async () => {
                const w = this.widgets?.find(w => w.name === "正向提示词");
                const val = (w?.value || "").trim();
                if (!val) { toast("⚠️ 正向提示词为空"); return; }
                await copyText(val);
                toast("✅ 已复制正向提示词", "success");
            });

            this.addWidget("button", "📋 复制负向提示词", null, async () => {
                const w = this.widgets?.find(w => w.name === "负向提示词");
                const val = (w?.value || "").trim();
                if (!val) { toast("⚠️ 负向提示词为空"); return; }
                await copyText(val);
                toast("✅ 已复制负向提示词", "success");
            });

            this.addWidget("button", "🔑 设置方舟 API Key", null, () => {
                const dlg = ensureArkKeyDialog();
                dlg.querySelector("#nk-ark-key-input").value = arkState.apiKey || "";
                dlg.querySelector("#nk-ark-model-select").value = arkState.model;
                dlg.classList.add("open");
            });

            this.addWidget("combo", "方舟模型预设", arkState.model, (v) => {
                arkState.model = v;
                try { localStorage.setItem(ARK_MODEL_STORAGE, v); } catch (e) {}
                syncArkConfigToBackend();
            }, {
                values: arkState.models,
            });

            this.addWidget("button", "🔍 图像反推提示词(中文)", null, () => {
                doReversePrompt(this);
            });

            const size = this.computeSize();
            this.setSize([Math.max(size[0], 420), size[1]]);

            return r;
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            if (onExecuted) onExecuted.apply(this, arguments);
            const pl = message?.prompt_library;

            if (pl?.image_base64) {
                nodeImageCache.set(this.id, pl.image_base64);
            }

            if (pl?.saved) {
                const name = pl.entry?.name || "未命名";
                const cat = pl.entry?.category || "";
                toast(`✅ 已入库：「${name}」${cat ? ` · ${cat}` : ""}`, "success");
            } else if (pl?.error) {
                toast(`❌ 入库失败：${pl.error}`, "error");
            }

            if (pl?.auto_reverse_error) {
                toast(`❌ 后端自动反推失败：${pl.auto_reverse_error}`, "error");
            }
        };
    },
});