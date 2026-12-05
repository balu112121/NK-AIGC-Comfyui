// NK-AIGC-Comfyui/web/js/character_studio.js
// 南光AIGC-AI角色合成台 · 面板（固定尺寸 UI · 竖版）
//
// 布局原则：节点尺寸写死，面板用 flex 填满，网格固定 3 列预览，
// 任何一块内容都不会把别人的位置挤出去（旧版用 offsetHeight 自适应 → 会溢出遮挡）。
//
// 自上而下：配方三槽（动作/服装/人像）→ 状态行 → 库页签 → 搜索条 → 3 列图墙
// 右侧留白只够原生输出端口标签透出来，不再有整条空带。
//
// 图库加载分三层（云端优先，但不会被慢站点拖死）：
//   1) 索引 / 已落盘缩略图 → 本站反代 /nk_aigc/gallery/{index,cached,img}，0ms；
//   2) 未落盘的缩略图 → 浏览器直连云端 CDN（REMOTE），并发限流 + 只加载可视区；
//   3) 云端失败 → 自动回退本站反代（由后端下载并落盘），连续失败自动熔断回本地优先。
// 外站是跨境 Cloudflare 边缘，实测单张缩略图 4~20s，所以不能让 45 张一起抢，
// 也不能让已缓存的 0ms 图片绕去云端。状态行的 ☁ / ⚡ 可手动切换来源。

import { app } from "../../scripts/app.js";

const NODE_NAME = "NK_AIGC_CharacterStudio";
const API = "/nk_aigc/gallery";
const REMOTE = "https://ai-pose-gallery.anhao.app/";

// ── 来源策略 ──────────────────────────────────────────────
const SRC_KEY = "nk_cs_img_source";     // sessionStorage：本次会话记住熔断结果
const MODE_CLOUD = "cloud";             // 云端直连优先
const MODE_LOCAL = "local";             // 本地反代优先
const MAX_INFLIGHT = 6;                 // 同时在外站排队加载的图片数（多了只会更慢）
const CLOUD_FAIL_LIMIT = 3;             // 云端连续失败到这个数就熔断

// ── 固定尺寸（唯一真相来源，改这里就整体缩放） ──────────────
const NODE_W = 420;            // 节点宽（竖版，比旧版 500 收窄）
const GUTTER = 12;             // 右侧只留一圈边距
const PANEL_W = NODE_W - 20;   // 前端把 DOM 面板宽度固定成「节点宽 - 20」
const HEAD_H = 116;            // 面板上方的原生区域：节点标题 + 5 个输出端口标签（实测 106 + 10 边距）
const PANEL_H = 890;           // 节点总高，挖空之外正好 4 行缩略图
const PAGE = 45;               // 每次追加的条数（3 的倍数，行不留半行）

const LIBS = [
  { key: "pose", label: "动作姿势", short: "姿势", icon: "🤸" },
  { key: "costume", label: "服装穿搭", short: "穿搭", icon: "👗" },
  { key: "portrait", label: "人像颜值", short: "颜值", icon: "🙂" },
];

const STATE = new WeakMap();

// ── 小工具 ────────────────────────────────────────────────
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function thumbUrl(item, kind = "thumb") {
  return `${API}/img?lib=${encodeURIComponent(item.lib)}&id=${encodeURIComponent(item.id)}&kind=${kind}`;
}

function remoteUrl(item, kind = "thumb") {
  const rel = kind === "thumb" ? item.thumb : item.full;
  if (!rel) return "";
  const s = String(rel);
  if (/^https?:\/\//i.test(s)) return s;
  return REMOTE + s.replace(/^\/+/, "");
}

// 一次问后端「哪些缩略图已经落盘」：命中的走本地 0ms，没命中的才交给云端
async function loadCached(state, lib) {
  if (state.cached[lib]) return state.cached[lib];
  const set = new Set();
  try {
    const r = await fetch(`${API}/cached?lib=${encodeURIComponent(lib)}`, { cache: "no-store" });
    if (r.ok) {
      const d = await r.json();
      (d.ids || []).forEach((x) => set.add(x));
    }
  } catch (_) { /* 老版本后端没有该接口：当全部未缓存，云端优先照常工作 */ }
  state.cached[lib] = set;
  return set;
}

// 返回按优先级排好的候选地址。云端优先只对「没落盘」的缩略图生效；
// 已缓存的图绕去跨境 CDN 纯属自找慢，必须留在本地。
function srcPlan(state, item, kind = "thumb") {
  const local = thumbUrl(item, kind);
  const remote = remoteUrl(item, kind);
  const hit = kind === "thumb" &&
    state.cached[item.lib || state.lib]?.has(item.id);
  const cloudFirst = state.srcMode === MODE_CLOUD && !!remote && !hit;
  return cloudFirst ? [remote, local] : [local, remote].filter(Boolean);
}

function noteCloud(state, ok) {
  if (ok) { state.cloudOk++; return; }
  state.cloudFail++;
  // 一张都没成功过却连续失败：说明这个网络环境直连不通，别让每张图都白等一次
  if (state.srcMode === MODE_CLOUD && state.cloudFail >= CLOUD_FAIL_LIMIT && state.cloudOk === 0) {
    state.srcMode = MODE_LOCAL;
    try { sessionStorage.setItem(SRC_KEY, MODE_LOCAL); } catch (_) {}
    console.warn("[NK-AIGC-角色合成台] 云端连续失败，已自动切回本地反代优先");
    state.onSourceChange?.();
  }
}

// ── 加载队列：可视区优先 + 限并发 ──────────────────────────
// 外站单连接只有 KB/s 级带宽，45 张一起发只会互相拖慢；
// 队列让"看得见的那十几张"先走，剩下的排队，滚动到了再进队。
const LOAD_Q = [];
let INFLIGHT = 0;

function enqueueLoad(job) {
  LOAD_Q.push(job);
  pumpLoad();
}

function pumpLoad() {
  while (INFLIGHT < MAX_INFLIGHT && LOAD_Q.length) {
    const job = LOAD_Q.shift();
    // 面板重建 / 切换库后，旧任务直接作废
    if (job.gen !== job.state.gen || !job.img.isConnected) continue;
    INFLIGHT++;
    attachImg(job);
  }
}

function attachImg(job) {
  const { img, urls, state } = job;
  const cloudAt = urls.findIndex((u) => /^https?:\/\//i.test(u));
  let i = 0;
  let noted = false;
  const markCloud = (ok) => {
    if (cloudAt < 0 || noted || i !== cloudAt) return;
    noted = true;
    noteCloud(state, ok);
  };
  const finish = () => { INFLIGHT--; pumpLoad(); };
  img.onload = () => { markCloud(true); finish(); };
  img.onerror = () => {
    markCloud(false);
    if (i + 1 < urls.length) { i++; img.src = urls[i]; return; }
    finish();
    img.parentElement?.classList.add("bad");
  };
  img.src = urls[i];
}

function widgetOf(node, name) {
  return (node.widgets || []).find((w) => w.name === name);
}

// 量一下最长的输出端口标签有多宽：头部信息卡要停在它左边，不能压住端口文字
function portLabelWidth(node) {
  try {
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = "14px Arial";                       // LiteGraph 画端口标签用的字号
    const w = Math.max(0, ...(node.outputs || []).map(
      (o) => ctx.measureText(o.label || o.name || "").width));
    return w ? Math.ceil(w) : 70;
  } catch (_) {
    return 70;
  }
}

function setWidget(node, name, value) {
  const w = widgetOf(node, name);
  if (!w) return;
  w.value = value;
  try { w.callback?.(value); } catch (_) { /* 忽略回调异常 */ }
}

function readRecipe(node) {
  const w = widgetOf(node, "配方");
  const raw = w ? String(w.value || "") : "";
  const out = { pose: "", costume: "", portrait: "" };
  if (!raw.trim()) return out;
  try {
    const d = JSON.parse(raw);
    if (d && typeof d === "object") {
      out.pose = d.pose || d["姿势"] || "";
      out.costume = d.costume || d["服装"] || "";
      out.portrait = d.portrait || d["人像"] || "";
      return out;
    }
  } catch (_) { /* 不是 JSON，按手写解析 */ }
  raw.split(/[,;\n]+/).forEach((seg) => {
    const m = seg.split(/[=:]/);
    if (m.length < 2) return;
    const k = m[0].trim();
    const v = m.slice(1).join(":").trim();
    if (/^(pose|姿势|动作姿势)$/.test(k)) out.pose = v;
    else if (/^(costume|outfit|服装|服装穿搭|穿搭)$/.test(k)) out.costume = v;
    else if (/^(portrait|face|人像|人像颜值|颜值)$/.test(k)) out.portrait = v;
  });
  return out;
}

function pushRecipe(node, state) {
  const recipe = {};
  LIBS.forEach(({ key }) => {
    const sel = state.sel[key];
    if (sel && sel.id) recipe[key] = sel.id;
  });
  setWidget(node, "配方", Object.keys(recipe).length ? JSON.stringify(recipe) : "");
  node.setDirtyCanvas?.(true, true);
}

// ── 数据 ──────────────────────────────────────────────────
async function loadIndex(state, lib, refresh = false) {
  if (!refresh && state.items[lib]) return state.items[lib];
  if (state.pending[lib]) return state.pending[lib];
  state.pending[lib] = (async () => {
    const url = `${API}/index?lib=${encodeURIComponent(lib)}${refresh ? "&refresh=1" : ""}`;
    let resp;
    try {
      resp = await fetch(url, { cache: "no-store" });
    } catch (e) {
      throw new Error(`连不上本地接口（${e.message}）。请完全重启 ComfyUI 后再试。`);
    }
    if (!resp.ok) {
      const txt = await resp.text().catch(() => "");
      if (resp.status === 404) throw new Error("图库接口未挂载：请完全重启 ComfyUI（不是刷新网页）。");
      let msg = txt;
      try { msg = JSON.parse(txt).error || txt; } catch (_) {}
      throw new Error(msg || `HTTP ${resp.status}`);
    }
    const data = await resp.json();
    const items = (data.items || []).map((it) => ({ ...it, lib: it.lib || lib }));
    state.items[lib] = items;
    state.groupName[lib] = data.groupName || "分组";
    state.count[lib] = items.length;
    // 本地接口，毫秒级。首屏渲染前必须拿到，否则已落盘的图会被误判成要走云端
    await loadCached(state, lib);
    return items;
  })();
  try {
    return await state.pending[lib];
  } finally {
    state.pending[lib] = null;
  }
}

function filtered(state, lib) {
  const items = state.items[lib] || [];
  const q = (state.q[lib] || "").trim().toLowerCase();
  const g = state.group[lib] || "";
  return items.filter((it) => {
    if (g && it.group !== g) return false;
    if (!q) return true;
    const hay = [it.title, it.group, it.sub, (it.tags || []).join(" "), it.kw, it.id]
      .join(" ").toLowerCase();
    return hay.includes(q);
  });
}

function groupsOf(state, lib) {
  const m = new Map();
  (state.items[lib] || []).forEach((it) => {
    const g = it.group || "其他";
    m.set(g, (m.get(g) || 0) + 1);
  });
  return [...m.entries()].sort((a, b) => b[1] - a[1]);
}

// ── 样式 ──────────────────────────────────────────────────
function injectStyle() {
  if (document.getElementById("nk-cs-style")) return;
  const s = document.createElement("style");
  s.id = "nk-cs-style";
  s.textContent = `
  /* 宽高由 applySize() 直接写死（前端会把它撑满并盖住端口标签）
     顶部 HEAD_H 像素留透明：canvas 画的节点标题、5 个输出端口标签从这儿透出来。
     面板本身 pointer-events:none，避免挡住拖拽节点标题；子元素各自兜回来。 */
  .nkcs{position:relative;box-sizing:border-box;
    display:flex;flex-direction:column;gap:6px;padding:${HEAD_H}px 8px 8px;overflow:hidden;
    font:12px/1.35 system-ui,"Microsoft YaHei",sans-serif;color:#e6e6ea;
    pointer-events:none;
    background:linear-gradient(180deg,rgba(23,23,27,0) 0,rgba(23,23,27,0) ${HEAD_H - 4}px,
      #17171b ${HEAD_H}px);
    border-radius:6px}
  .nkcs > *{pointer-events:auto}
  .nkcs *{box-sizing:border-box}

  /* ── 顶部卡片：三槽 + 状态行，正好落在端口标签左侧的原生空白里 ── */
  .nkcs-head{position:absolute;left:0;top:30px;height:${HEAD_H - 34}px;
    display:flex;flex-direction:column;justify-content:space-between;gap:4px;padding:7px;
    background:linear-gradient(180deg,#1e1e26 0,#18181f 100%);
    border:1px solid #2e2e38;border-radius:9px;
    box-shadow:0 2px 8px rgba(0,0,0,.26)}

  /* 三个选择槽 */
  .nkcs-slots{display:flex;gap:4px;height:44px}
  .nkcs-slot{flex:1;min-width:0;display:flex;align-items:center;gap:5px;padding:3px 4px;
    background:#15151b;border:1px solid #2b2b34;border-radius:7px;cursor:pointer;position:relative;
    overflow:hidden;transition:border-color .15s,background .15s}
  .nkcs-slot:hover{border-color:#454550;background:#1c1c24}
  .nkcs-slot.on{border-color:#3d6fbe;background:#182031}
  .nkcs-slot .img{width:26px;height:36px;flex:none;border-radius:4px;overflow:hidden;
    background:#24242c;display:flex;align-items:center;justify-content:center;
    font-size:13px;color:#55555f;line-height:1}
  .nkcs-slot .img.ph{font-size:15px;color:#4a4a56;font-weight:400}
  .nkcs-slot.on .img{background:#22242c}
  .nkcs-slot .img img{width:100%;height:100%;object-fit:cover;display:block}
  .nkcs-slot .meta{min-width:0;flex:1;display:flex;flex-direction:column;justify-content:center;gap:1px}
  .nkcs-slot .k{font-size:9px;color:#6f6f7c;letter-spacing:.1px;line-height:1.2}
  .nkcs-slot .v{font-size:10.5px;color:#dcdce4;line-height:1.3;white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis}
  .nkcs-slot .v.empty{color:#5d5d69}
  .nkcs-slot .x{position:absolute;top:0;right:0;width:12px;height:12px;line-height:10px;
    text-align:center;font-size:10px;color:#6c6c77;background:#26262e;border-radius:0 6px 0 4px}
  .nkcs-slot .x:hover{color:#fff;background:#b03636}

  /* 状态行 */
  .nkcs-foot{display:flex;align-items:center;gap:6px;flex:none;height:13px;
    color:#6e6e79;font-size:9.5px;white-space:nowrap;padding:0 1px}
  .nkcs-foot .grow{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis}
  .nkcs-foot .cur{color:#9a9aa6;overflow:hidden;text-overflow:ellipsis}
  .nkcs-advbtn{cursor:pointer;color:#7f7f8a;padding:0 2px;user-select:none;flex:none}
  .nkcs-advbtn:hover{color:#c2c2cb}

  /* ── 库页签 ── */
  .nkcs-tabs{display:flex;gap:4px;flex:none;height:27px}
  .nkcs-tab{flex:1;display:flex;align-items:center;justify-content:center;gap:4px;
    border-radius:8px;background:#17171d;border:1px solid #2b2b34;color:#b6b6c0;
    cursor:pointer;font-weight:600;font-size:11.5px;user-select:none;
    white-space:nowrap;overflow:hidden;transition:background .15s,color .15s,border-color .15s}
  .nkcs-tab:hover{background:#212129;color:#dcdce4}
  .nkcs-tab.on{background:linear-gradient(180deg,#2f86f7,#1f63d6);border-color:#4b8ef7;
    color:#fff;box-shadow:0 2px 8px rgba(31,111,235,.42)}
  .nkcs-tab .n{opacity:.75;font-weight:400;font-size:9.5px}

  /* ── 搜索条 ── */
  .nkcs-bar{display:flex;gap:4px;flex:none;height:27px}
  .nkcs-in{flex:1.25 1 0;min-width:0;height:27px;background:#121216;border:1px solid #2f2f38;
    border-radius:7px;color:#e6e6ea;padding:0 8px 0 24px;font-size:11.5px;outline:none;
    background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%236e6e79' stroke-width='2.5' stroke-linecap='round'><circle cx='10.5' cy='10.5' r='7'/><path d='M16.2 16.2 21 21'/></svg>");
    background-repeat:no-repeat;background-position:7px center}
  .nkcs-in:focus{border-color:#4b8ef7;background-color:#14141a}
  .nkcs-sel{flex:1 1 0;min-width:0;height:27px;background:#121216;border:1px solid #2f2f38;
    border-radius:7px;color:#d0d0d8;font-size:11px;padding:0 2px;outline:none}
  .nkcs-sel:focus{border-color:#4b8ef7}
  .nkcs-btn{height:27px;width:27px;padding:0;background:#17171d;border:1px solid #2b2b34;
    border-radius:7px;color:#c8c8d1;cursor:pointer;font-size:12px;white-space:nowrap;flex:none;
    display:flex;align-items:center;justify-content:center;
    transition:background .15s,border-color .15s}
  .nkcs-btn:hover{background:#2b2b34;border-color:#474751}
  .nkcs-btn:disabled{opacity:.45;cursor:default}
  .nkcs-btn.primary{background:linear-gradient(180deg,#2b7cf5,#1f63d6);border-color:#4b8ef7;color:#fff}

  /* ── 3 列图墙 ── */
  .nkcs-scroll{flex:1 1 auto;min-height:0;overflow-y:auto;overflow-x:hidden;
    background:#101014;border:1px solid #282830;border-radius:8px;padding:6px;
    scrollbar-gutter:stable}
  .nkcs-scroll::-webkit-scrollbar{width:6px}
  .nkcs-scroll::-webkit-scrollbar-track{background:transparent}
  .nkcs-scroll::-webkit-scrollbar-thumb{background:#3a3a44;border-radius:3px}
  .nkcs-scroll::-webkit-scrollbar-thumb:hover{background:#4a4a56}
  .nkcs-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}
  .nkcs-cell{position:relative;padding-top:133.33%;border-radius:6px;overflow:hidden;
    background:#232329;border:2px solid transparent;cursor:pointer;content-visibility:auto;
    transition:border-color .12s}
  .nkcs-cell:hover{border-color:#4d4d59}
  .nkcs-cell img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block;
    background:#232329;transition:transform .18s}
  .nkcs-cell:hover img{transform:scale(1.03)}
  .nkcs-cell .t{position:absolute;left:0;right:0;bottom:0;padding:8px 5px 4px;font-size:9.5px;
    line-height:1.25;color:#f5f5f7;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;
    text-shadow:0 1px 2px rgba(0,0,0,.85);
    background:linear-gradient(transparent,rgba(0,0,0,.55) 40%,rgba(0,0,0,.92))}
  .nkcs-cell.on{border-color:#4b8ef7;box-shadow:0 0 0 1px #4b8ef7 inset}
  .nkcs-cell.on:after{content:"✓";position:absolute;top:0;right:0;color:#fff;font-weight:700;
    font-size:9.5px;line-height:14px;padding:0 4px;background:#1f6feb;border-radius:0 3px 0 6px}
  .nkcs-cell.bad:after{content:"✕";background:#7a3030}
  .nkcs-cell.bad img{opacity:.15}
  .nkcs-hint{grid-column:1/-1;color:#84848f;text-align:center;padding:34px 8px;line-height:1.9;
    font-size:11.5px}

  /* ── 高级参数：浮层，从底部盖住图墙，不影响节点尺寸 ── */
  .nkcs-adv{display:none;position:absolute;left:8px;right:8px;bottom:8px;z-index:20;
    flex-direction:column;gap:6px;padding:9px 10px 10px;
    background:#202028;border:1px solid #3a3a45;
    box-shadow:0 -10px 22px rgba(0,0,0,.55);border-radius:8px}
  .nkcs-adv.open{display:flex}
  .nkcs-adv .hd{display:flex;align-items:center;justify-content:space-between;
    color:#9a9aa4;font-size:10.5px;height:14px}
  .nkcs-adv .hd .x{cursor:pointer;color:#8a8a94;padding:0 3px}
  .nkcs-adv .hd .x:hover{color:#fff}
  .nkcs-adv textarea{width:100%;height:46px;resize:none;background:#121216;color:#dcdce2;
    border:1px solid #2f2f38;border-radius:6px;font:11px/1.35 ui-monospace,Consolas,monospace;
    padding:5px 6px;outline:none}
  .nkcs-adv textarea:focus{border-color:#4b8ef7}
  .nkcs-adv .row{display:flex;gap:5px;align-items:center;height:24px}
  .nkcs-adv .row .lb{color:#8a8a94;font-size:10.5px;flex:none}
  .nkcs-adv .row input[type=text],.nkcs-adv .row input[type=number]{flex:1;min-width:0;height:24px;
    background:#121216;border:1px solid #2f2f38;border-radius:6px;color:#dcdce2;font-size:11px;
    padding:0 6px;outline:none}
  .nkcs-adv .row input:focus{border-color:#4b8ef7}
  .nkcs-adv .row select{height:24px;background:#121216;border:1px solid #2f2f38;border-radius:6px;
    color:#dcdce2;font-size:11px;outline:none}
  `;
  document.head.appendChild(s);
}

// ── 面板 ──────────────────────────────────────────────────
function buildPanel(node) {
  injectStyle();

  let savedMode = MODE_CLOUD;
  try { if (sessionStorage.getItem(SRC_KEY) === MODE_LOCAL) savedMode = MODE_LOCAL; } catch (_) {}

  const state = {
    lib: "pose",
    q: { pose: "", costume: "", portrait: "" },
    group: { pose: "", costume: "", portrait: "" },
    items: {},
    count: {},
    groupName: {},
    pending: {},
    shown: { pose: PAGE, costume: PAGE, portrait: PAGE },
    error: {},
    sel: { pose: null, costume: null, portrait: null },
    adv: false,
    cached: {},                 // lib -> Set(已落盘 id)
    cells: new Map(),           // `${lib}:${id}` -> { el, img, item, loaded, gen }
    gen: 0,                     // 图墙每次重建 +1，作废旧加载任务
    srcMode: savedMode,         // 云端优先 / 本地优先
    cloudOk: 0,
    cloudFail: 0,
    onSourceChange: null,       // 熔断或手动切换后由 buildPanel 注入
  };
  STATE.set(node, state);

  const root = h("div", "nkcs");

  // ── 顶部卡片：三个选择槽 + 状态行（正好占住端口标签左侧那段原生空白） ──
  const head = h("div", "nkcs-head");
  const slots = h("div", "nkcs-slots");

  const foot = h("div", "nkcs-foot");
  const footL = h("span");                  // 已显示 x / y
  const footM = h("span", "grow cur");      // 当前 · 已选项
  const srcBtn = h("span", "nkcs-advbtn", "");   // ☁ / ⚡ 来源切换
  srcBtn.title = "缩略图来源：云端直连优先 / 本地反代优先（点击切换）";
  const advBtn = h("span", "nkcs-advbtn", "高级 ▾");
  foot.append(footL, footM, srcBtn, advBtn);
  head.append(slots, foot);

  // ── 页签 ──
  const tabs = h("div", "nkcs-tabs");
  const tabEls = {};
  LIBS.forEach(({ key, label, icon }) => {
    const t = h("div", "nkcs-tab");
    t.append(document.createTextNode(`${icon} ${label}`), h("span", "n"));
    t.onclick = () => { state.lib = key; renderAll(); };
    tabEls[key] = t;
    tabs.appendChild(t);
  });

  // ── 工具条 ──
  const bar = h("div", "nkcs-bar");
  const search = h("input", "nkcs-in");
  search.placeholder = "搜姿势 / 服装 / 发型 / 标签";
  const groupSel = h("select", "nkcs-sel");
  const dice = h("button", "nkcs-btn", "🎲");
  dice.title = "当前库里随机一张";
  const refresh = h("button", "nkcs-btn", "⟳");
  refresh.title = "从线上重新拉取当前库索引";
  bar.append(search, groupSel, dice, refresh);

  // ── 3 列图墙 ──
  const scroll = h("div", "nkcs-scroll");
  const grid = h("div", "nkcs-grid");
  scroll.appendChild(grid);

  // ── 高级抽屉 ──
  const adv = h("div", "nkcs-adv");
  const taTemplate = h("textarea");
  taTemplate.placeholder = "提示词模板，可用 {pose} {outfit} {face} {tags}";
  const row1 = h("div", "row");
  const lbLang = h("span", "lb", "语言");
  const selLang = h("select");
  ["中文", "中英混合"].forEach((v) => {
    const o = h("option", null, v); o.value = v; selLang.appendChild(o);
  });
  const lbSide = h("span", "lb", "参考长边");
  const inpSide = h("input");
  inpSide.type = "number"; inpSide.min = "0"; inpSide.step = "64";
  const lbExtra = h("span", "lb", "附加");
  row1.append(lbLang, selLang, lbSide, inpSide);
  const row2 = h("div", "row");
  const inpExtra = h("input");
  inpExtra.type = "text";
  inpExtra.placeholder = "追加到提示词末尾，例如：逆光、35mm 胶片质感";
  row2.append(lbExtra, inpExtra);
  const advHead = h("div", "hd");
  const advClose = h("span", "x", "✕ 收起");
  advClose.onclick = () => { state.adv = false; adv.classList.remove("open"); advBtn.textContent = "高级 ▾"; };
  advHead.append(h("span", null, "提示词模板 / 语言 / 参考长边 / 附加提示词"), advClose);
  adv.append(advHead, taTemplate, row1, row2);

  root.append(head, tabs, bar, scroll, adv);

  // ── 把原生参数搬进抽屉（原生控件隐藏，值仍然照常提交） ──
  const bind = (name, el, num) => {
    const w = widgetOf(node, name);
    if (!w) return;
    const read = () => (num ? Number(w.value) || 0 : String(w.value ?? ""));
    const write = (v) => setWidget(node, name, num ? Number(v) || 0 : String(v));
    if (el.tagName === "SELECT") {
      if (![...el.options].some((o) => o.value === read())) {
        const o = h("option", null, read()); o.value = read(); el.appendChild(o);
      }
      el.value = read();
    } else {
      el.value = read();
    }
    el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => write(el.value));
    w._nkSync = () => {
      if (document.activeElement === el) return;
      el.value = read();
    };
  };
  bind("提示词模板", taTemplate, false);
  bind("提示词语言", selLang, false);
  bind("参考图长边", inpSide, true);
  bind("附加提示词", inpExtra, false);

  // ── 尺寸 ──
  // 实测：前端把 DOM 面板钉在「节点顶部 + 116px」处（节点标题 30 + 5 个输出端口行）。
  // 这里把面板整体上提 116px、高度补上 116，于是面板从节点顶部铺到底：
  // 顶部 116px 背景透明（原生标题和端口标签透出来），内容仍从 116px 开始。
  const LABEL_W = portLabelWidth(node);                      // 端口标签占位（最长「角色提示词」≈70）
  const HEAD_W = Math.max(200, NODE_W - LABEL_W - 26);       // 信息卡宽度：停在标签左边（10 面板内缩 + 16 呼吸）

  function panelHeight() {
    return PANEL_H;
  }

  function nodeHeight() {
    return HEAD_H + panelHeight();
  }

  function applySize() {
    // 前端给 DOM 面板加了 w-full/h-full，这里按像素锁死宽高
    const w = PANEL_W - GUTTER;
    root.style.setProperty("width", w + "px", "important");
    root.style.setProperty("height", nodeHeight() + "px", "important");
    root.style.setProperty("top", -HEAD_H + "px", "important");
    head.style.setProperty("width", HEAD_W + "px", "important");
    if (!node.size) return;
    node.size[0] = NODE_W;
    node.size[1] = nodeHeight();
    node.setDirtyCanvas?.(true, true);
    app.canvas?.setDirty?.(true, true);
  }

  // 顶部状态行：右边显示当前库已选中的那一条
  function renderHead() {
    const sel = state.sel[state.lib];
    footM.textContent = sel ? `当前 · ${sel.title || sel.id}` : "";
    footM.title = footM.textContent;
  }

  // ── 渲染 ──
  function renderTabs() {
    LIBS.forEach(({ key }) => {
      const t = tabEls[key];
      const on = state.lib === key;
      t.classList.toggle("on", on);
      // 条数只挂在当前页签上，和设计稿一致，其余留白更干净
      t.querySelector(".n").textContent = on && state.count[key] ? `${state.count[key]}` : "";
    });
  }

  function renderBar() {
    search.value = state.q[state.lib] || "";
    const cur = state.group[state.lib] || "";
    groupSel.innerHTML = "";
    const all = h("option", null, `全部 · ${(state.items[state.lib] || []).length}`);
    all.value = "";
    groupSel.appendChild(all);
    groupsOf(state, state.lib).forEach(([g, n]) => {
      const o = h("option", null, `${g} · ${n}`);
      o.value = g;
      groupSel.appendChild(o);
    });
    groupSel.value = cur;
  }

  function renderSlots() {
    slots.innerHTML = "";
    LIBS.forEach(({ key, label }) => {
      const sel = state.sel[key];
      const box = h("div", "nkcs-slot" + (sel ? " on" : ""));
      box.title = `${label}：${sel ? (sel.title || sel.id) : "未选择"}（点击切到该库）`;

      const imgBox = h("div", "img");
      if (sel) {
        const img = document.createElement("img");
        img.decoding = "async";
        img.src = thumbUrl({ ...sel, lib: key });
        img.onerror = () => {
          const r = remoteUrl({ ...sel, lib: key });
          if (r && img.src !== r) img.src = r;
        };
        imgBox.appendChild(img);
      } else {
        // 空槽用「+」占位：emoji 在不同系统上渲染不一致，加号更干净也点了就明白
        imgBox.textContent = "+";
        imgBox.classList.add("ph");
      }

      const meta = h("div", "meta");
      const k = h("div", "k", label);
      const v = h("div", "v" + (sel ? "" : " empty"), sel ? (sel.title || sel.id) : "未选择");
      v.title = sel ? (sel.title || sel.id) : label;
      meta.append(k, v);
      box.append(imgBox, meta);

      if (sel) {
        const x = h("div", "x", "×");
        x.title = "清空这一项";
        x.onclick = (e) => {
          e.stopPropagation();
          state.sel[key] = null;
          pushRecipe(node, state);
          renderSlots();
          renderGrid();
        };
        box.appendChild(x);
      }
      box.onclick = () => { state.lib = key; renderAll(); };
      slots.appendChild(box);
    });
    renderHead();
  }

  function cell(item) {
    const c = h("div", "nkcs-cell" + (state.sel[state.lib]?.id === item.id ? " on" : ""));
    const img = document.createElement("img");
    img.decoding = "async";
    img.alt = item.title || item.id;
    img.src = thumbUrl(item);
    img.onerror = () => {
      if (!img.dataset.retried) {
        img.dataset.retried = "1";
        const r = remoteUrl(item);
        if (r) { img.src = r; return; }
      }
      c.classList.add("bad");
    };
    const t = h("div", "t", item.title || item.id);
    c.append(img, t);
    c.title = [item.title, item.sub, item.group].filter(Boolean).join(" ｜ ");
    c.onclick = () => {
      state.sel[state.lib] = item;
      pushRecipe(node, state);
      renderSlots();
      renderGrid();
    };
    return c;
  }

  function renderGrid() {
    const lib = state.lib;
    grid.innerHTML = "";
    const err = state.error[lib];
    if (err) {
      const box = h("div", "nkcs-hint");
      box.innerHTML = `⚠️ ${esc(err)}<br><br>`;
      const b = h("button", "nkcs-btn primary", "重试");
      b.onclick = () => { delete state.error[lib]; state.items[lib] = null; renderAll(true); };
      box.appendChild(b);
      grid.appendChild(box);
      return;
    }
    if (!state.items[lib]) {
      grid.appendChild(h("div", "nkcs-hint", "加载图库索引…（已在本地缓存时是秒开）"));
      loadIndex(state, lib)
        .then(() => renderAll())
        .catch((e) => { state.error[lib] = e.message || String(e); renderAll(); });
      return;
    }
    const list = filtered(state, lib);
    if (!list.length) {
      grid.appendChild(h("div", "nkcs-hint", "没有匹配的条目，换个关键词或分组试试"));
      return;
    }
    const n = Math.min(state.shown[lib] || PAGE, list.length);
    const frag = document.createDocumentFragment();
    for (let i = 0; i < n; i++) frag.appendChild(cell(list[i]));
    grid.appendChild(frag);
    updateFoot(list.length);
  }

  function updateFoot(total) {
    const lib = state.lib;
    const n = Math.min(state.shown[lib] || PAGE, total);
    footL.textContent = `已显示 ${n} / ${total}`;
    renderHead();
  }

  function renderAll(resetPage) {
    if (resetPage) state.shown[state.lib] = PAGE;
    renderTabs();
    renderBar();
    renderSlots();
    renderHead();
    renderGrid();
  }

  // ── 交互 ──
  search.oninput = () => {
    state.q[state.lib] = search.value;
    state.shown[state.lib] = PAGE;
    renderGrid();
  };

  groupSel.onchange = () => {
    state.group[state.lib] = groupSel.value;
    state.shown[state.lib] = PAGE;
    renderGrid();
  };

  scroll.onscroll = () => {
    const lib = state.lib;
    if (!state.items[lib]) return;
    if (scroll.scrollTop + scroll.clientHeight < scroll.scrollHeight - 80) return;
    const list = filtered(state, lib);
    const cur = state.shown[lib] || PAGE;
    if (cur >= list.length) return;
    const next = Math.min(cur + PAGE, list.length);
    const frag = document.createDocumentFragment();
    for (let i = cur; i < next; i++) frag.appendChild(cell(list[i]));
    grid.appendChild(frag);
    state.shown[lib] = next;
    updateFoot(list.length);
  };

  dice.onclick = () => {
    const list = filtered(state, state.lib);
    if (!list.length) return;
    state.sel[state.lib] = list[Math.floor(Math.random() * list.length)];
    pushRecipe(node, state);
    renderSlots();
    renderGrid();
  };

  refresh.onclick = async () => {
    const lib = state.lib;
    refresh.disabled = true;
    refresh.textContent = "…";
    try {
      state.items[lib] = null;
      await loadIndex(state, lib, true);
      delete state.error[lib];
    } catch (e) {
      state.error[lib] = e.message || String(e);
    } finally {
      refresh.disabled = false;
      refresh.textContent = "⟳";
      renderAll(true);
    }
  };

  advBtn.onclick = () => {
    state.adv = !state.adv;
    adv.classList.toggle("open", state.adv);
    advBtn.textContent = state.adv ? "高级 ▴" : "高级 ▾";
  };

  // ── 挂到节点 ──
  const domWidget = node.addDOMWidget("nk_cs_panel", "NKCharacterStudioPanel", root, {
    serialize: false,
    hideOnZoom: false,
  });
  domWidget.computeSize = () => [PANEL_W, panelHeight()];
  try {
    const i = node.widgets.indexOf(domWidget);
    if (i > 0) { node.widgets.splice(i, 1); node.widgets.unshift(domWidget); }
  } catch (_) { /* 位置不重要 */ }

  // 原生控件全部收进抽屉：画布上不占行、不绘制，但值照常序列化提交
  // 前端 1.59 的可见性判定走 widget.visibility.surfaces.canvas，用 hidden 只挡绘制不挡排版，
  // 而且 isNeverShown 为真时可能连序列化一起跳过 —— 所以这里只把「画布/节点」两路关掉。
  ["配方", "提示词模板", "提示词语言", "参考图长边", "附加提示词"].forEach((name) => {
    const w = widgetOf(node, name);
    if (!w) return;
    try {
      w.computeSize = () => [0, -4];
      w.options = w.options || {};
      w.hidden = true;              // 前端按这个推导 visibility.suppression
      w.options.hidden = true;
      w.draw = () => {};
      w.mouse = () => false;
    } catch (e) {
      console.warn("[NK-AIGC-角色合成台] 收起原生控件失败（不影响使用）", name, e);
    }
  });

  try {
    // 节点总高 = 标题 + 端口行 + 面板，节点框与面板刚好闭合
    node.computeSize = () => [NODE_W, nodeHeight()];
    node.resizable = false;
    const onResize = node.onResize;
    node.onResize = function () {
      onResize?.apply(this, arguments);
      if (this.size[0] !== NODE_W || Math.abs(this.size[1] - nodeHeight()) > 1) applySize();
    };
  } catch (e) {
    console.warn("[NK-AIGC-角色合成台] 固定尺寸设置失败", e);
  }

  renderAll();
  applySize();
  node._nkApplySize = applySize;   // 载入工作流后由 onConfigure 重新压一次尺寸

  // 还原上次选择
  const saved = readRecipe(node);
  LIBS.forEach(({ key }) => {
    if (saved[key]) state.sel[key] = { id: saved[key], lib: key, title: saved[key] };
  });
  renderSlots();
  renderGrid();

  LIBS.forEach(({ key }) => {
    if (!state.sel[key]) return;
    loadIndex(state, key)
      .then((items) => {
        const hit = items.find((x) => x.id === state.sel[key]?.id);
        if (hit) {
          state.sel[key] = hit;
          renderSlots();
          if (state.lib === key) renderGrid();
        }
      })
      .catch(() => {});
  });

  // 后台预取另外两个库：信息卡的条数、页签角标才不会一直挂着「·」
  LIBS.forEach(({ key }, i) => {
    if (state.items[key]) return;
    setTimeout(() => {
      loadIndex(state, key)
        .then(() => { renderTabs(); renderHead(); })
        .catch(() => { /* 备用库拉不到就保持占位，不打扰用户 */ });
    }, 1200 + i * 900);
  });
}

app.registerExtension({
  name: "NK.AIGC.CharacterStudio",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      onNodeCreated?.apply(this, arguments);
      try {
        buildPanel(this);
      } catch (e) {
        console.error("[NK-AIGC-角色合成台] 面板初始化失败", e);
      }
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      onConfigure?.apply(this, arguments);
      const state = STATE.get(this);
      if (!state) return;
      // 载入工作流后同步选择
      const saved = readRecipe(this);
      LIBS.forEach(({ key }) => {
        const id = saved[key];
        if (id && state.sel[key]?.id !== id) {
          state.sel[key] = { id, lib: key, title: id };
        } else if (!id && state.sel[key]) {
          state.sel[key] = null;
        }
      });
      // 尺寸可能被工作流里的旧值覆盖，重新压回固定尺寸
      this.size[0] = NODE_W;
      this.size[1] = PANEL_H + HEAD_H;
      this._nkApplySize?.();
      (this.widgets || []).forEach((w) => { if (w._nkSync) setTimeout(w._nkSync, 0); });
    };
  },
});
