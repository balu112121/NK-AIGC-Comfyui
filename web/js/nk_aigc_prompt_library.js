// H:\ComfyUI-TY-v1.7\ComfyUI\custom_nodes\NK-AIGC-Comfyui\web\js\nk_aigc_prompt_library.js
import { app } from "../../scripts/app.js";

const LIB_BASE = "/nk_aigc/prompt_library";
const LIB_BASE_ALT = "/api/nk_aigc/prompt_library";

console.log("[NK-AIGC] PromptLibrary UI v4.5 (一键导入卡片提示词) loaded");

function toStringSafe(v) {
    if (v === null || v === undefined) return "";
    if (typeof v === "string") return v;
    if (typeof v === "number" || typeof v === "boolean") return String(v);
    if (Array.isArray(v)) return v.map(toStringSafe).join(",");
    if (typeof v === "object") {
        if ("value" in v) return toStringSafe(v.value);
        return "";
    }
    return String(v);
}

async function apiFetch(subPath, options = {}) {
    let resp = await fetch(`${LIB_BASE}${subPath}`, options);
    if (resp.status === 404) {
        resp = await fetch(`${LIB_BASE_ALT}${subPath}`, options);
    }
    return resp;
}

async function copyText(text) {
    const str = toStringSafe(text);
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(str);
            return true;
        }
    } catch (e) {}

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

    el.textContent = toStringSafe(msg);
    el.style.opacity = "1";
    clearTimeout(el._timer);
    el._timer = setTimeout(() => { el.style.opacity = "0"; }, 3000);
}

function escapeHtml(s) {
    return toStringSafe(s).replace(/[&<>"']/g, m => ({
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
                display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
                gap: 16px; align-content: start; }
            .nk-pl-card { background: #262626; border-radius: 10px; overflow: hidden;
                display: flex; flex-direction: column; border: 1px solid #303030; position: relative; }
            .nk-pl-card:hover { border-color: #4a7a9a; }
            .nk-pl-thumb { width: 100%; height: 170px; background: #141414; display: flex;
                align-items: center; justify-content: center; overflow: hidden; position: relative; cursor: pointer; }
            .nk-pl-thumb img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
            .nk-pl-thumb .nk-pl-empty { color: #555; font-size: 12px; }
            .nk-pl-thumb-edit { position: absolute; top: 6px; right: 6px; background: rgba(0,0,0,.65);
                color: #fff; border: 1px solid rgba(255,255,255,.25); border-radius: 5px;
                padding: 3px 7px; font-size: 11px; cursor: pointer; display: none; }
            .nk-pl-card:hover .nk-pl-thumb-edit { display: block; }
            .nk-pl-card-body { padding: 10px 12px 6px; flex: 1; display: flex; flex-direction: column; gap: 6px; cursor: pointer; }
            .nk-pl-title { font-size: 13px; font-weight: 600; color: #fff;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
            .nk-pl-meta { font-size: 11px; color: #888; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
            .nk-pl-badge { background: #34506a; color: #cfe4f5; padding: 1px 7px; border-radius: 4px; font-size: 10px; }
            .nk-pl-prompt { font-size: 11.5px; color: #aaa; line-height: 1.45;
                max-height: 52px; overflow: hidden; display: -webkit-box;
                -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
            .nk-pl-neg-preview { font-size: 10.5px; color: #777; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
            .nk-pl-actions { display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 12px 12px; }
            .nk-pl-btn { flex: 1 1 40%; min-width: 0; background: #353535; border: none; color: #ddd;
                padding: 7px 6px; border-radius: 6px; font-size: 11.5px; cursor: pointer; }
            .nk-pl-btn:hover { background: #464646; color: #fff; }
            .nk-pl-btn.primary { background: #3d6b3a; color: #e8f6e8; }
            .nk-pl-btn.primary:hover { background: #4a7f47; }
            .nk-pl-btn.import { flex: 1 1 100%; background: #2563eb; color: #fff; font-weight: 600; padding: 8px 6px; }
            .nk-pl-btn.import:hover { background: #3b82f6; }
            .nk-pl-btn.edit { background: #36557a; color: #e2f0ff; }
            .nk-pl-btn.edit:hover { background: #436a98; }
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
                <button id="nk-pl-refresh">🔄 刷新</button>
                <button id="nk-pl-close">✕</button>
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
        state.search = toStringSafe(e.target.value);
        renderList();
    });
    return modal;
}

// ══════════════════════════════════════════════════════════
// 卡片编辑弹窗
// ══════════════════════════════════════════════════════════
const editState = {
    item: null,
    newImageDataUrl: null,
    removeImage: false,
};

function ensureEditModal() {
    let dlg = document.getElementById("nk-pl-edit-modal");
    if (dlg) return dlg;

    dlg = document.createElement("div");
    dlg.id = "nk-pl-edit-modal";
    dlg.innerHTML = `
        <style>
            #nk-pl-edit-modal { position: fixed; inset: 0; background: rgba(0,0,0,.7);
                z-index: 1000001; display: none; align-items: center; justify-content: center; }
            #nk-pl-edit-modal.open { display: flex; }
            .nk-edit-box { width: 720px; max-width: 94vw; max-height: 90vh; overflow-y: auto;
                background: #1e1e1e; color: #eee; border-radius: 12px; padding: 20px 22px;
                border: 1px solid #333; box-shadow: 0 16px 48px rgba(0,0,0,.7); }
            .nk-edit-box h3 { margin: 0 0 14px; font-size: 15px; display: flex; justify-content: space-between; align-items: center; }
            .nk-edit-close { background: #333; border: none; color: #bbb; border-radius: 6px; padding: 4px 9px; cursor: pointer; }
            .nk-edit-close:hover { color: #fff; background: #444; }
            .nk-edit-row { display: flex; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
            .nk-edit-col { flex: 1; min-width: 180px; }
            .nk-edit-box label { display: block; font-size: 12px; color: #999; margin-bottom: 5px; }
            .nk-edit-box input[type="text"], .nk-edit-box textarea {
                width: 100%; box-sizing: border-box; background: #141414; border: 1px solid #3a3a3a;
                color: #eee; padding: 8px 10px; border-radius: 7px; outline: none; font-size: 13px;
                font-family: inherit; }
            .nk-edit-box textarea { resize: vertical; min-height: 80px; line-height: 1.45; }
            .nk-edit-box input:focus, .nk-edit-box textarea:focus { border-color: #5b9bd5; }
            .nk-edit-img-area { display: flex; gap: 14px; align-items: center; margin-bottom: 12px;
                background: #171717; padding: 10px; border-radius: 8px; border: 1px solid #2c2c2c; }
            .nk-edit-img-preview { width: 150px; height: 110px; background: #111; border-radius: 6px;
                display: flex; align-items: center; justify-content: center; overflow: hidden;
                border: 1px solid #333; flex: 0 0 auto; color: #666; font-size: 12px; }
            .nk-edit-img-preview img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
            .nk-edit-img-btns { display: flex; gap: 8px; flex-wrap: wrap; }
            .nk-edit-img-btns button { background: #2e2e2e; border: none; color: #ddd; padding: 7px 12px;
                border-radius: 6px; font-size: 12px; cursor: pointer; }
            .nk-edit-img-btns button:hover { background: #3d3d3d; color: #fff; }
            .nk-edit-img-tip { font-size: 11px; color: #777; margin-top: 6px; }
            .nk-edit-footer { display: flex; justify-content: flex-end; gap: 10px; margin-top: 16px; }
            .nk-edit-footer button { padding: 9px 18px; border: none; border-radius: 7px; font-size: 13px; cursor: pointer; }
            .nk-edit-cancel { background: #333; color: #bbb; }
            .nk-edit-save { background: #3d6b3a; color: #e8f6e8; }
            .nk-edit-save:hover { background: #4a7f47; }
        </style>
        <div class="nk-edit-box">
            <h3>
                <span>✏️ 编辑提示词与图像</span>
                <button class="nk-edit-close" id="nk-edit-close">✕</button>
            </h3>

            <div class="nk-edit-img-area">
                <div class="nk-edit-img-preview" id="nk-edit-img-preview">无图像</div>
                <div>
                    <div class="nk-edit-img-btns">
                        <button type="button" id="nk-edit-pick-img">🖼️ 更换图像</button>
                        <button type="button" id="nk-edit-clear-img">🗑️ 清除图像</button>
                    </div>
                    <div class="nk-edit-img-tip" id="nk-edit-img-tip">支持 PNG / JPG / WEBP，保存后自动更新</div>
                    <input type="file" id="nk-edit-file-input" accept="image/*" style="display:none;" />
                </div>
            </div>

            <div class="nk-edit-row">
                <div class="nk-edit-col">
                    <label>提示词命名</label>
                    <input type="text" id="nk-edit-name" placeholder="留空将自动命名" />
                </div>
                <div class="nk-edit-col">
                    <label>分类</label>
                    <input type="text" id="nk-edit-category" placeholder="如：人物肖像 / 产品电商 / 未分类" />
                </div>
                <div class="nk-edit-col">
                    <label>标签（逗号分隔）</label>
                    <input type="text" id="nk-edit-tags" placeholder="如：商业,人像,4K" />
                </div>
            </div>

            <div class="nk-edit-row">
                <div class="nk-edit-col">
                    <label>正向提示词</label>
                    <textarea id="nk-edit-positive" rows="5" placeholder="正向提示词"></textarea>
                </div>
            </div>

            <div class="nk-edit-row">
                <div class="nk-edit-col">
                    <label>负向提示词</label>
                    <textarea id="nk-edit-negative" rows="4" placeholder="负向提示词"></textarea>
                </div>
            </div>

            <div class="nk-edit-footer">
                <button class="nk-edit-cancel" id="nk-edit-cancel">取消</button>
                <button class="nk-edit-save" id="nk-edit-save">💾 保存修改</button>
            </div>
        </div>
    `;
    document.body.appendChild(dlg);

    const preview = dlg.querySelector("#nk-edit-img-preview");
    const tip = dlg.querySelector("#nk-edit-img-tip");
    const fileInput = dlg.querySelector("#nk-edit-file-input");

    dlg.addEventListener("click", (e) => {
        if (e.target === dlg) dlg.classList.remove("open");
    });
    dlg.querySelector("#nk-edit-close").addEventListener("click", () => dlg.classList.remove("open"));
    dlg.querySelector("#nk-edit-cancel").addEventListener("click", () => dlg.classList.remove("open"));

    dlg.querySelector("#nk-edit-pick-img").addEventListener("click", () => {
        fileInput.value = "";
        fileInput.click();
    });

    fileInput.addEventListener("change", async () => {
        const file = fileInput.files?.[0];
        if (!file) return;
        try {
            const dataUrl = await new Promise((resolve, reject) => {
                const fr = new FileReader();
                fr.onload = () => resolve(toStringSafe(fr.result));
                fr.onerror = () => reject(new Error("读取失败"));
                fr.readAsDataURL(file);
            });
            editState.newImageDataUrl = dataUrl;
            editState.removeImage = false;
            preview.innerHTML = "";
            const img = document.createElement("img");
            img.src = dataUrl;
            preview.appendChild(img);
            tip.textContent = "已选择新图像，点击「保存修改」后生效";
        } catch (e) {
            toast("❌ 读取图片失败: " + e, "error");
        }
    });

    dlg.querySelector("#nk-edit-clear-img").addEventListener("click", () => {
        editState.newImageDataUrl = null;
        editState.removeImage = true;
        preview.innerHTML = "无图像";
        tip.textContent = "已标记清除图像，点击「保存修改」后生效";
    });

    dlg.querySelector("#nk-edit-save").addEventListener("click", async () => {
        if (!editState.item) return;
        const id = toStringSafe(editState.item.id);
        const payload = {
            id,
            name: toStringSafe(dlg.querySelector("#nk-edit-name").value).trim(),
            category: toStringSafe(dlg.querySelector("#nk-edit-category").value).trim() || "自动",
            tags: toStringSafe(dlg.querySelector("#nk-edit-tags").value).trim(),
            positive: toStringSafe(dlg.querySelector("#nk-edit-positive").value),
            negative: toStringSafe(dlg.querySelector("#nk-edit-negative").value),
        };
        if (editState.newImageDataUrl) {
            payload.image_data_url = editState.newImageDataUrl;
        } else if (editState.removeImage) {
            payload.remove_image = true;
        }

        try {
            const resp = await apiFetch("/update", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const raw = await resp.text();
            let data = {};
            try { data = JSON.parse(raw); } catch (e) {}
            if (!resp.ok || !data.ok) {
                toast("❌ 保存修改失败：" + (toStringSafe(data.error) || raw.slice(0, 120)), "error");
                return;
            }
            dlg.classList.remove("open");
            toast("✅ 已保存修改", "success");
            await refreshAll();
        } catch (e) {
            toast("❌ 保存修改异常：" + e, "error");
        }
    });

    return dlg;
}

function openEditModal(it) {
    const dlg = ensureEditModal();
    editState.item = it;
    editState.newImageDataUrl = null;
    editState.removeImage = false;

    dlg.querySelector("#nk-edit-name").value = toStringSafe(it.name);
    dlg.querySelector("#nk-edit-category").value = toStringSafe(it.category) || "未分类";
    const tagsStr = Array.isArray(it.tags) ? it.tags.map(toStringSafe).join(",") : toStringSafe(it.tags);
    dlg.querySelector("#nk-edit-tags").value = tagsStr;
    dlg.querySelector("#nk-edit-positive").value = toStringSafe(it.positive);
    dlg.querySelector("#nk-edit-negative").value = toStringSafe(it.negative);

    const preview = dlg.querySelector("#nk-edit-img-preview");
    const tip = dlg.querySelector("#nk-edit-img-tip");
    tip.textContent = "支持 PNG / JPG / WEBP，保存后自动更新";

    const imgRel = toStringSafe(it.image);
    if (imgRel) {
        preview.innerHTML = "";
        const img = document.createElement("img");
        img.src = `${LIB_BASE}/image?path=${encodeURIComponent(imgRel)}&t=${Date.now()}`;
        img.onerror = () => { preview.textContent = "图像加载失败"; };
        preview.appendChild(img);
    } else {
        preview.textContent = "无图像";
    }

    dlg.classList.add("open");
}

const state = { items: [], category: "全部", search: "", activeNode: null };

async function fetchItems() {
    try {
        const res = await apiFetch("/list", { method: "GET" });
        const raw = await res.text();
        let data = {};
        try { data = JSON.parse(raw); } catch (e) {}
        state.items = Array.isArray(data.items) ? data.items : [];
    } catch (e) {
        state.items = [];
    }
}

function getCategories() {
    const map = new Map();
    state.items.forEach(it => {
        const cat = toStringSafe(it.category) || "未分类";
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

    const q = toStringSafe(state.search).trim().toLowerCase();
    const filtered = state.items.filter(it => {
        const itCat = toStringSafe(it.category) || "未分类";
        if (state.category !== "全部" && itCat !== state.category) return false;
        if (!q) return true;
        const tags = Array.isArray(it.tags) ? it.tags.map(toStringSafe).join(" ") : toStringSafe(it.tags);
        const hay = [it.name, it.category, it.positive, it.negative, tags].map(toStringSafe).join(" ").toLowerCase();
        return hay.includes(q);
    });

    filtered.sort((a, b) => toStringSafe(b.created_at).localeCompare(toStringSafe(a.created_at)));
    main.innerHTML = "";
    if (countEl) countEl.textContent = `共 ${filtered.length} / ${state.items.length} 条`;

    if (filtered.length === 0) {
        const empty = document.createElement("div");
        empty.className = "nk-pl-empty-state";
        empty.innerHTML = state.items.length === 0
            ? "📭 资源库还是空的。<br/>把提示词与图像接入「南光AIGC-提示词资源库」并运行或点保存，就会入库到这里。"
            : "🔍 没有匹配的条目，试试换个关键词或分类。";
        main.appendChild(empty);
        return;
    }
    filtered.forEach(it => main.appendChild(createCard(it)));
}

// 查找当前要导入的目标节点
function findTargetNode() {
    if (state.activeNode) return state.activeNode;

    const selected = app.canvas?.selected_nodes;
    if (selected) {
        for (const id of Object.keys(selected)) {
            const n = selected[id];
            if (n?.type === "NK_AIGC_PromptLibrary" || n?.comfyClass === "NK_AIGC_PromptLibrary") {
                return n;
            }
        }
    }

    const nodes = app.graph?._nodes || [];
    return nodes.find(n =>
        n.type === "NK_AIGC_PromptLibrary" || n.comfyClass === "NK_AIGC_PromptLibrary"
    ) || null;
}

// ⭐ 一键导入：把卡片的正向/负向提示词导入节点编辑框，直接输出给输出端
function doImportToNode(it) {
    const node = findTargetNode();
    if (!node) {
        toast("⚠️ 未找到「南光AIGC-提示词资源库」节点", "error");
        return;
    }

    const positive = toStringSafe(it.positive);
    const negative = toStringSafe(it.negative);

    applyReversedPromptsToNode(node, positive, negative);

    try { app.graph?.change?.(); } catch (e) {}
    try { node.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.setDirtyCanvas?.(true, true); } catch (e) {}

    // 自动关闭资源库面板，方便立即看到节点编辑框已被填入
    const modal = document.getElementById("nk-pl-modal");
    if (modal) modal.classList.remove("open");

    toast(
        `⚡ 已一键导入「${toStringSafe(it.name) || "未命名"}」到节点\n正向 ${positive.length} 字 / 负向 ${negative.length} 字`,
        "success"
    );
}

function createCard(it) {
    const card = document.createElement("div");
    card.className = "nk-pl-card";

    const thumb = document.createElement("div");
    thumb.className = "nk-pl-thumb";
    thumb.title = "双击或点右上角编辑图像与提示词";
    thumb.addEventListener("dblclick", () => openEditModal(it));

    const imgRel = toStringSafe(it.image);
    if (imgRel) {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = `${LIB_BASE}/image?path=${encodeURIComponent(imgRel)}&t=${encodeURIComponent(toStringSafe(it.updated_at))}`;
        img.onerror = () => { thumb.innerHTML = `<span class="nk-pl-empty">图像加载失败</span>`; };
        thumb.appendChild(img);
    } else {
        thumb.innerHTML = `<span class="nk-pl-empty">无图像（双击编辑）</span>`;
    }

    const thumbEditBtn = document.createElement("button");
    thumbEditBtn.type = "button";
    thumbEditBtn.className = "nk-pl-thumb-edit";
    thumbEditBtn.textContent = "✏️ 换图/编辑";
    thumbEditBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openEditModal(it);
    });
    thumb.appendChild(thumbEditBtn);

    const body = document.createElement("div");
    body.className = "nk-pl-card-body";
    body.title = "双击编辑提示词命名与提示词";
    body.addEventListener("dblclick", () => openEditModal(it));

    const title = document.createElement("div");
    title.className = "nk-pl-title";
    title.textContent = toStringSafe(it.name) || "未命名";

    const meta = document.createElement("div");
    meta.className = "nk-pl-meta";
    const catBadge = document.createElement("span");
    catBadge.className = "nk-pl-badge";
    catBadge.textContent = toStringSafe(it.category) || "未分类";
    meta.appendChild(catBadge);
    if (it.created_at) {
        const dateSpan = document.createElement("span");
        dateSpan.textContent = toStringSafe(it.created_at);
        meta.appendChild(dateSpan);
    }

    const prompt = document.createElement("div");
    prompt.className = "nk-pl-prompt";
    prompt.textContent = toStringSafe(it.positive) || "（无正向提示词）";

    const negPreview = document.createElement("div");
    negPreview.className = "nk-pl-neg-preview";
    negPreview.textContent = "负向：" + (toStringSafe(it.negative) || "（无）");

    body.append(title, meta, prompt, negPreview);

    const actions = document.createElement("div");
    actions.className = "nk-pl-actions";

    // ⭐ 新增：一键导入按钮（整行主按钮）
    const btnImport = document.createElement("button");
    btnImport.className = "nk-pl-btn import";
    btnImport.textContent = "⚡ 一键导入";
    btnImport.title = "把正向和负向提示词一键导入到节点的正向/负向提示词编辑框，直接由输出端输出";
    btnImport.addEventListener("click", () => doImportToNode(it));

    const btnPos = document.createElement("button");
    btnPos.className = "nk-pl-btn primary";
    btnPos.textContent = "复制正向";
    btnPos.addEventListener("click", async () => {
        const pos = toStringSafe(it.positive);
        if (!pos) { toast("⚠️ 没有正向提示词"); return; }
        await copyText(pos);
        toast("✅ 已复制正向提示词", "success");
    });

    const btnNeg = document.createElement("button");
    btnNeg.className = "nk-pl-btn";
    btnNeg.textContent = "复制负向";
    btnNeg.addEventListener("click", async () => {
        const neg = toStringSafe(it.negative);
        if (!neg) { toast("⚠️ 没有负向提示词"); return; }
        await copyText(neg);
        toast("✅ 已复制负向提示词", "success");
    });

    const btnEdit = document.createElement("button");
    btnEdit.className = "nk-pl-btn edit";
    btnEdit.textContent = "✏️ 编辑";
    btnEdit.addEventListener("click", () => openEditModal(it));

    const btnDel = document.createElement("button");
    btnDel.className = "nk-pl-btn danger";
    btnDel.textContent = "删除";
    btnDel.addEventListener("click", async () => {
        if (!confirm(`确定删除「${toStringSafe(it.name) || "未命名"}」？`)) return;
        try {
            const res = await apiFetch("/delete", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ id: toStringSafe(it.id) }),
            });
            const raw = await res.text();
            let data = {};
            try { data = JSON.parse(raw); } catch (e) {}
            if (data.ok) { toast("🗑️ 已删除", "success"); await refreshAll(); }
            else toast("删除失败: " + (toStringSafe(data.error) || raw.slice(0, 120)), "error");
        } catch (e) { toast("删除失败: " + e, "error"); }
    });

    actions.append(btnImport, btnPos, btnNeg, btnEdit, btnDel);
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

async function openPanel(node = null) {
    if (node) state.activeNode = node;
    else if (!state.activeNode) state.activeNode = findTargetNode();

    const modal = ensureModal();
    modal.classList.add("open");
    await refreshAll();
}

// ══════════════════════════════════════════════════════════
// 火山方舟配置
// ══════════════════════════════════════════════════════════
const ARK_KEY_STORAGE = "nk_aigc_ark_api_key";
const ARK_MODEL_STORAGE = "nk_aigc_ark_model_v4";

const arkState = {
    apiKey: "",
    model: "deepseek-v4-1-flash-economy-261017",
    models: ["deepseek-v4-1-flash-economy-261017"],
};

try {
    const savedKey = localStorage.getItem(ARK_KEY_STORAGE);
    if (savedKey) arkState.apiKey = toStringSafe(savedKey);
    const savedModel = localStorage.getItem(ARK_MODEL_STORAGE);
    if (savedModel && arkState.models.includes(savedModel)) arkState.model = savedModel;
} catch (e) {}

async function syncArkConfigToBackend(silent = true) {
    try {
        if (!arkState.apiKey) {
            const resp = await apiFetch("/config", { method: "GET" });
            const raw = await resp.text();
            const data = JSON.parse(raw);
            if (data?.model && arkState.models.includes(data.model)) arkState.model = data.model;
            return;
        }
        const resp = await apiFetch("/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ api_key: arkState.apiKey, model: arkState.model }),
        });
        if (!resp.ok && !silent) toast("⚠️ 同步 API Key 到后端失败", "error");
    } catch (e) {
        if (!silent) toast("⚠️ 同步异常: " + e, "error");
    }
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
                border-radius: 12px; padding: 22px; border: 1px solid #333; }
            .nk-ark-box h3 { margin: 0 0 14px; font-size: 15px; }
            .nk-ark-box label { display: block; font-size: 12px; color: #999; margin: 12px 0 6px; }
            .nk-ark-box input, .nk-ark-box select { width: 100%; box-sizing: border-box;
                background: #141414; border: 1px solid #3a3a3a; color: #eee;
                padding: 9px 11px; border-radius: 7px; outline: none; font-size: 13px; }
            .nk-ark-actions { display: flex; gap: 10px; margin-top: 18px; }
            .nk-ark-actions button { flex: 1; padding: 9px; border: none; border-radius: 7px; cursor: pointer; }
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
            <div class="nk-ark-tip">Key 会保存到浏览器并同步到 resources/prompt_library/ark_config.json</div>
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

    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.classList.remove("open"); });
    dlg.querySelector("#nk-ark-cancel").addEventListener("click", () => dlg.classList.remove("open"));
    dlg.querySelector("#nk-ark-save").addEventListener("click", async () => {
        const key = toStringSafe(dlg.querySelector("#nk-ark-key-input").value).trim();
        const model = sel.value;
        if (!key) { toast("⚠️ API Key 不能为空", "error"); return; }
        arkState.apiKey = key;
        arkState.model = model;
        try {
            localStorage.setItem(ARK_KEY_STORAGE, key);
            localStorage.setItem(ARK_MODEL_STORAGE, model);
        } catch (e) {}
        await syncArkConfigToBackend(false);
        dlg.classList.remove("open");
        toast("✅ API Key 已保存", "success");
    });
    return dlg;
}

// ══════════════════════════════════════════════════════════
// 宣传图
// ══════════════════════════════════════════════════════════
const PROMO_HEIGHT = 230;

function attachPromoWidgetSafe(node) {
    try {
        if (typeof node.addDOMWidget !== "function") return;

        if (node._nkPromoWrap && node._nkPromoWrap.parentNode) {
            try { node._nkPromoWrap.parentNode.removeChild(node._nkPromoWrap); } catch (e) {}
        }

        const wrap = document.createElement("div");
        wrap.style.cssText = `
            width: 100%; height: ${PROMO_HEIGHT}px; box-sizing: border-box;
            padding: 4px 6px; display: flex; align-items: center; justify-content: center;
            background: #181818; border-radius: 6px; overflow: hidden;
        `;
        node._nkPromoWrap = wrap;

        const img = document.createElement("img");
        img.alt = "南光AI绘画 接单中";
        img.style.cssText = `
            max-width: 100%; max-height: 100%; width: auto; height: auto;
            object-fit: contain; border-radius: 6px; display: none; cursor: pointer;
        `;
        img.title = "南光AIGC 接单中 | 点击复制微信号：nankodesign2001";

        const placeholder = document.createElement("div");
        placeholder.style.cssText = `
            width: 100%; height: 100%; border-radius: 6px; border: 1px dashed #4a7a9a;
            background: linear-gradient(135deg, #1b2330 0%, #241b33 100%);
            display: flex; flex-direction: column; align-items: center; justify-content: center;
            gap: 4px; cursor: pointer; color: #cfe4f5; font-size: 12px; text-align: center;
        `;
        placeholder.innerHTML = `
            <div style="font-size:13px;font-weight:600;color:#fff;">南光AI绘画 · 接单中</div>
            <div style="font-size:11px;color:#9fc0dc;">未检测到宣传图，点击此处选择图片</div>
            <div style="font-size:10px;color:#777;">或保存为 resources/nanko_promo.png</div>
        `;

        const fileInput = document.createElement("input");
        fileInput.type = "file";
        fileInput.accept = "image/*";
        fileInput.style.display = "none";

        const loadPromo = async () => {
            const ts = Date.now();
            const urls = [
                `${LIB_BASE}/promo?t=${ts}`,
                `${LIB_BASE_ALT}/promo?t=${ts}`,
            ];
            for (const url of urls) {
                const ok = await new Promise((resolve) => {
                    const tester = new Image();
                    tester.onload = () => { img.src = url; resolve(true); };
                    tester.onerror = () => resolve(false);
                    tester.src = url;
                });
                if (ok) {
                    img.style.display = "block";
                    placeholder.style.display = "none";
                    return true;
                }
            }
            img.style.display = "none";
            placeholder.style.display = "flex";
            return false;
        };

        img.addEventListener("click", async () => {
            await copyText("nankodesign2001");
            toast("📋 已复制微信号：nankodesign2001", "success");
        });
        placeholder.addEventListener("click", () => fileInput.click());

        fileInput.addEventListener("change", async () => {
            const file = fileInput.files?.[0];
            if (!file) return;
            try {
                const dataUrl = await new Promise((resolve, reject) => {
                    const fr = new FileReader();
                    fr.onload = () => resolve(toStringSafe(fr.result));
                    fr.onerror = () => reject(new Error("读取失败"));
                    fr.readAsDataURL(file);
                });
                const resp = await apiFetch("/promo/upload", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ image_data_url: dataUrl }),
                });
                const raw = await resp.text();
                let data = {};
                try { data = JSON.parse(raw); } catch (e) {}
                if (!resp.ok || !data.ok) {
                    toast("❌ 上传宣传图失败", "error");
                    return;
                }
                await loadPromo();
                toast("✅ 宣传图已保存", "success");
            } catch (e) {
                toast("❌ 上传异常: " + e, "error");
            } finally {
                fileInput.value = "";
            }
        });

        wrap.append(img, placeholder, fileInput);

        const widget = node.addDOMWidget("南光AIGC宣传图", "promo", wrap, {
            serialize: false,
            hideOnZoom: false,
            getValue: () => "",
            setValue: () => {},
            getMinHeight: () => PROMO_HEIGHT + 8,
            getMaxHeight: () => PROMO_HEIGHT + 8,
            getHeight: () => PROMO_HEIGHT + 8,
        });
        if (widget) {
            widget.computeSize = () => [420, PROMO_HEIGHT + 8];
        }

        loadPromo().catch(() => {});
    } catch (e) {
        console.warn("[NK-AIGC] 宣传图挂载跳过（不影响其他组件）", e);
    }
}

// ══════════════════════════════════════════════════════════
// 图像获取（上游连线追踪）
// ══════════════════════════════════════════════════════════
const nodeImageCache = new Map();

async function fetchUrlAsDataUrl(url) {
    try {
        const resp = await fetch(url);
        if (!resp.ok) return "";
        const blob = await resp.blob();
        return await new Promise((resolve) => {
            const fr = new FileReader();
            fr.onload = () => resolve(toStringSafe(fr.result));
            fr.readAsDataURL(blob);
        });
    } catch (e) { return ""; }
}

async function fetchViewImageAsDataUrl(filename, subfolder = "", type = "input") {
    const url = `/view?filename=${encodeURIComponent(filename)}&subfolder=${encodeURIComponent(subfolder || "")}&type=${encodeURIComponent(type || "input")}`;
    return await fetchUrlAsDataUrl(url);
}

async function resolveImageValue(val) {
    if (!val) return "";
    if (typeof val === "string" && val.startsWith("data:image")) return val;
    if (typeof val === "string" && /^(https?:|blob:)/i.test(val)) return await fetchUrlAsDataUrl(val);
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
        let raw = val.trim().replace(/^\[(input|output|temp)\]\s*/i, "");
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
        "图像", "图片", "文件", "文件名", "选中图像", "选中图片",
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
            if (typeof v === "string" && (v.startsWith("data:image") || /\.(png|jpe?g|webp|bmp|gif)(\?|$)/i.test(v))) {
                const d = await resolveImageValue(v);
                if (d) return d;
            } else if (v && typeof v === "object" && v.filename) {
                const d = await resolveImageValue(v);
                if (d) return d;
            }
        }
    }

    if (Array.isArray(node.inputs)) {
        for (const inp of node.inputs) {
            if (!inp || inp.link == null) continue;
            if (!/图像|image|img|mask/i.test(inp.name || inp.type || "")) continue;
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
    if (nodeImageCache.has(node.id)) return toStringSafe(nodeImageCache.get(node.id));
    return "";
}

// ══════════════════════════════════════════════════════════
// 反推 / 保存 / 清空 / 自动反推
// ══════════════════════════════════════════════════════════
function applyReversedPromptsToNode(node, positive, negative) {
    const posWidget = node.widgets?.find(w => w.name === "正向提示词");
    const negWidget = node.widgets?.find(w => w.name === "负向提示词");
    if (posWidget) {
        posWidget.value = toStringSafe(positive);
        try { posWidget.callback?.(posWidget.value); } catch (e) {}
    }
    if (negWidget) {
        negWidget.value = toStringSafe(negative);
        try { negWidget.callback?.(negWidget.value); } catch (e) {}
    }
    try { node.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.change?.(); } catch (e) {}
}

async function requestReverse(imageDataUrl, extraInstruction = "") {
    const model = toStringSafe(arkState.model) || "deepseek-v4-1-flash-economy-261017";
    const resp = await apiFetch("/reverse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            image_data_url: toStringSafe(imageDataUrl),
            api_key: toStringSafe(arkState.apiKey),
            model,
            extra_instruction: toStringSafe(extraInstruction),
        }),
    });
    const rawText = await resp.text();
    let data = null;
    try {
        data = JSON.parse(rawText);
    } catch (e) {
        throw new Error(`后端返回非 JSON (HTTP ${resp.status})：${rawText.slice(0, 200)}`);
    }
    if (!data.ok) throw new Error(toStringSafe(data.error) || "未知错误");
    return data;
}

async function doReversePrompt(node) {
    if (!arkState.apiKey) {
        await syncArkConfigToBackend(true);
        if (!arkState.apiKey) {
            const dlg = ensureArkKeyDialog();
            dlg.querySelector("#nk-ark-key-input").value = "";
            dlg.querySelector("#nk-ark-model-select").value = arkState.model;
            dlg.classList.add("open");
            toast("请先填写火山方舟 API Key", "info");
            return;
        }
    }
    toast("⏳ 正在读取图像...", "info");
    const dataUrl = await tensorWidgetToDataUrl(node);
    if (!dataUrl) {
        toast("⚠️ 请先把图像接入节点的「图像」端口", "error");
        return;
    }
    const extraWidget = node.widgets?.find(w => w.name === "反推附加要求");
    const extra = toStringSafe(extraWidget?.value).trim();
    toast(`⏳ 正在调用方舟（${arkState.model}）反推中文提示词...`, "info");
    try {
        const data = await requestReverse(dataUrl, extra);
        const positive = toStringSafe(data.positive);
        const negative = toStringSafe(data.negative);
        applyReversedPromptsToNode(node, positive, negative);
        toast(`✅ 反推完成\n正向 ${positive.length} 字 / 负向 ${negative.length} 字（共 ${positive.length + negative.length}/1000 字）`, "success");
    } catch (e) {
        toast("❌ 反推失败：" + (e.message || e), "error");
    }
}

async function doSaveToLibrary(node) {
    const posW = node.widgets?.find(w => w.name === "正向提示词");
    const negW = node.widgets?.find(w => w.name === "负向提示词");
    const nameW = node.widgets?.find(w => w.name === "提示词命名" || w.name === "条目名称");
    const catW = node.widgets?.find(w => w.name === "分类");
    const tagsW = node.widgets?.find(w => w.name === "标签");

    const positive = toStringSafe(posW?.value).trim();
    const negative = toStringSafe(negW?.value).trim();
    if (!positive && !negative) {
        toast("⚠️ 正向和负向提示词都为空，无法入库", "error");
        return;
    }
    const imageDataUrl = await tensorWidgetToDataUrl(node);
    try {
        const resp = await apiFetch("/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                positive,
                negative,
                name: toStringSafe(nameW?.value).trim(),
                category: toStringSafe(catW?.value).trim() || "自动",
                tags: toStringSafe(tagsW?.value).trim(),
                image_data_url: toStringSafe(imageDataUrl),
            }),
        });
        const raw = await resp.text();
        let data = {};
        try { data = JSON.parse(raw); } catch (e) {}
        if (!resp.ok || !data.ok) {
            toast("❌ 保存失败：" + (toStringSafe(data.error) || raw.slice(0, 120)), "error");
            return;
        }
        const entry = data.entry || {};
        toast(`✅ 已保存到资源库：「${toStringSafe(entry.name) || "未命名"}」`, "success");
    } catch (e) {
        toast("❌ 保存异常：" + e, "error");
    }
}

function doClearPrompts(node) {
    const posW = node.widgets?.find(w => w.name === "正向提示词");
    const negW = node.widgets?.find(w => w.name === "负向提示词");

    if (posW) {
        posW.value = "";
        try { posW.callback?.(posW.value); } catch (e) {}
    }
    if (negW) {
        negW.value = "";
        try { negW.callback?.(negW.value); } catch (e) {}
    }

    try { node.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.setDirtyCanvas?.(true, true); } catch (e) {}
    try { app.graph?.change?.(); } catch (e) {}

    toast("🧹 已一键清空正向和负向提示词，可开始新任务", "success");
}

let _autoReverseQueueRunning = false;

async function autoReverseSingleNode(node) {
    const autoWidget = node.widgets?.find(w => w.name === "自动反推");
    if (!autoWidget || !autoWidget.value) return false;
    if (node._nkAutoReversing) return false;

    const dataUrl = await tensorWidgetToDataUrl(node);
    if (!dataUrl) return false;
    if (!arkState.apiKey) {
        await syncArkConfigToBackend(true);
        if (!arkState.apiKey) {
            toast("⚠️ 开启了自动反推，但未设置 API Key", "error");
            return false;
        }
    }
    node._nkAutoReversing = true;
    try {
        toast("⏳ 自动反推中...", "info");
        const extraWidget = node.widgets?.find(w => w.name === "反推附加要求");
        const extra = toStringSafe(extraWidget?.value).trim();
        const data = await requestReverse(dataUrl, extra);
        const positive = toStringSafe(data.positive);
        const negative = toStringSafe(data.negative);
        applyReversedPromptsToNode(node, positive, negative);
        toast(`✅ 自动反推完成\n正向 ${positive.length} 字 / 负向 ${negative.length} 字`, "success");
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
        for (const node of targets) await autoReverseSingleNode(node);
    } finally {
        _autoReverseQueueRunning = false;
    }
}

// ══════════════════════════════════════════════════════════
// 清理重复按钮
// ══════════════════════════════════════════════════════════
const OWN_BUTTON_BASES = [
    "📚 打开提示词资源库",
    "📋 复制正向提示词",
    "📋 复制负向提示词",
    "🔑 设置方舟 API Key",
    "方舟模型预设",
    "🔍 图像反推提示词(中文)",
    "💾 保存提示词到库",
    "保存提示词到库",
    "一键清空提示词",
    "🗑️ 一键清空提示词",
    "南光AIGC宣传图",
];

function cleanDuplicateWidgets(node) {
    if (!Array.isArray(node.widgets)) return;
    node.widgets = node.widgets.filter(w => {
        const rawName = toStringSafe(w?.name).trim();
        const baseName = rawName.replace(/#\d+$/, "").trim();
        if (OWN_BUTTON_BASES.includes(baseName) || /^💾?\s*保存提示词到库(#\d+)?$/.test(rawName) || /^🗑️?\s*一键清空提示词(#\d+)?$/.test(rawName)) {
            try {
                if (w?.element?.parentNode) w.element.parentNode.removeChild(w.element);
            } catch (e) {}
            return false;
        }
        return true;
    });
}

function scheduleDuplicateCleanup(node) {
    setTimeout(() => {
        if (!Array.isArray(node.widgets)) return;
        let saveSeen = 0;
        let clearSeen = 0;
        node.widgets = node.widgets.filter(w => {
            const rawName = toStringSafe(w?.name).trim();
            if (/^💾?\s*保存提示词到库(#\d+)?$/.test(rawName)) {
                saveSeen++;
                if (saveSeen > 1) {
                    try { w?.element?.parentNode?.removeChild(w.element); } catch (e) {}
                    return false;
                }
            }
            if (/^🗑️?\s*一键清空提示词(#\d+)?$/.test(rawName)) {
                clearSeen++;
                if (clearSeen > 1) {
                    try { w?.element?.parentNode?.removeChild(w.element); } catch (e) {}
                    return false;
                }
            }
            return true;
        });
        try { node.setDirtyCanvas?.(true, true); } catch (e) {}
    }, 150);
}

// ══════════════════════════════════════════════════════════
// 注册扩展（V4.5）
// ══════════════════════════════════════════════════════════
app.registerExtension({
    name: "NK.AIGC.PromptLibrary.V4",

    async setup() {
        try { await syncArkConfigToBackend(true); } catch (e) {}
        if (app.queuePrompt && !app.queuePrompt._nkAutoReversePatchedV4) {
            const orig = app.queuePrompt.bind(app);
            const wrapped = async function (...args) {
                try { await autoReverseGraphNodes(); } catch (e) {}
                return orig(...args);
            };
            wrapped._nkAutoReversePatchedV4 = true;
            app.queuePrompt = wrapped;
        }
    },

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData?.name !== "NK_AIGC_PromptLibrary") return;
        if (nodeType.prototype._nkV4Patched) return;
        nodeType.prototype._nkV4Patched = true;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;

            cleanDuplicateWidgets(this);

            try {
                this.addWidget("button", "📚 打开提示词资源库", null, () => openPanel(this));

                this.addWidget("button", "📋 复制正向提示词", null, async () => {
                    const w = this.widgets?.find(w => w.name === "正向提示词");
                    const val = toStringSafe(w?.value).trim();
                    if (!val) { toast("⚠️ 正向提示词为空"); return; }
                    await copyText(val);
                    toast("✅ 已复制正向提示词", "success");
                });

                this.addWidget("button", "📋 复制负向提示词", null, async () => {
                    const w = this.widgets?.find(w => w.name === "负向提示词");
                    const val = toStringSafe(w?.value).trim();
                    if (!val) { toast("⚠️ 负向提示词为空"); return; }
                    await copyText(val);
                    toast("✅ 已复制负向提示词", "success");
                });

                this.addWidget("button", "🔑 设置方舟 API Key", null, () => {
                    const dlg = ensureArkKeyDialog();
                    dlg.querySelector("#nk-ark-key-input").value = toStringSafe(arkState.apiKey);
                    dlg.querySelector("#nk-ark-model-select").value = arkState.model;
                    dlg.classList.add("open");
                });

                this.addWidget("combo", "方舟模型预设", arkState.model, (v) => {
                    arkState.model = v;
                    try { localStorage.setItem(ARK_MODEL_STORAGE, v); } catch (e) {}
                    syncArkConfigToBackend(true);
                }, { values: arkState.models });

                this.addWidget("button", "🔍 图像反推提示词(中文)", null, () => {
                    doReversePrompt(this);
                });

                this.addWidget("button", "💾 保存提示词到库", null, () => {
                    doSaveToLibrary(this);
                });

                this.addWidget("button", "一键清空提示词", null, () => {
                    doClearPrompts(this);
                });
            } catch (e) {
                console.error("[NK-AIGC] 添加按钮失败", e);
            }

            attachPromoWidgetSafe(this);
            scheduleDuplicateCleanup(this);

            setTimeout(() => {
                try {
                    const size = this.computeSize();
                    this.setSize([Math.max(size[0], 440), size[1]]);
                } catch (e) {}
            }, 50);

            return r;
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            if (onExecuted) onExecuted.apply(this, arguments);
            const pl = message?.prompt_library;
            if (pl?.image_base64) nodeImageCache.set(this.id, toStringSafe(pl.image_base64));
            if (pl?.saved) {
                const name = toStringSafe(pl.entry?.name) || "未命名";
                const cat = toStringSafe(pl.entry?.category);
                toast(`✅ 已入库：「${name}」${cat ? ` · ${cat}` : ""}`, "success");
            } else if (pl?.error) {
                toast(`❌ 入库失败：${toStringSafe(pl.error)}`, "error");
            }
            if (pl?.auto_reverse_error) {
                toast(`❌ 自动反推失败：${toStringSafe(pl.auto_reverse_error)}`, "error");
            }
        };
    },
});