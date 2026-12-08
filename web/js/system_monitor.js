import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

/**
 * 南光AIGC-Comfyui系统监测 - 前端曲线面板
 *
 * 对 CPU / 内存 / 显卡 / 显存 四项指标进行只读实时监测：
 *   - 每 2 秒刷新一次（与后端推送节拍一致）
 *   - 曲线展示最近 2 分钟的数据（约 60 个采样点）
 *   - 仅读取并绘制系统信息，不修改任何设置
 */

// 监测节点类名（与后端 NODE_CLASS_MAPPINGS 保持一致）
const NODE_CLASS = "NkAigcSystemMonitor";
// 后端推送事件名
const EVENT_NAME = "nk_aigc_system_monitor";

// 曲线配置
const WINDOW_SECONDS = 120; // 最近 2 分钟
const SAMPLE_INTERVAL_MS = 2000; // 每 2 秒刷新

// 四项指标定义：key / 标签 / 颜色
const METRICS = [
  { key: "cpu", label: "CPU", color: "#3b82f6" },
  { key: "memory", label: "内存", color: "#f59e0b" },
  { key: "gpu", label: "显卡", color: "#10b981" },
  { key: "vram", label: "显存", color: "#ef4444" },
];

// 保存每个指标的历史采样点 {ts, value}
const history = {};
METRICS.forEach((m) => (history[m.key] = []));

// 指向各曲线 canvas 与当前值文本的引用
const charts = {};

/**
 * 裁剪历史数据，仅保留最近 2 分钟内的采样点。
 */
function pruneHistory(key, now) {
  const cutoff = now - WINDOW_SECONDS * 1000;
  history[key] = history[key].filter((p) => p.ts >= cutoff);
}

/**
 * 绘制单条曲线。
 */
function drawChart(key) {
  const chart = charts[key];
  if (!chart || !chart.ctx) return;

  const { ctx, canvas, color } = chart;
  const width = canvas.width;
  const height = canvas.height;

  ctx.clearRect(0, 0, width, height);

  // 背景网格
  ctx.strokeStyle = "rgba(128,128,128,0.15)";
  ctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const y = (height / 4) * i;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }

  const points = history[key];
  if (points.length < 2) {
    // 数据不足时绘制提示
    ctx.fillStyle = "rgba(128,128,128,0.6)";
    ctx.font = "12px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("等待数据…", width / 2, height / 2);
    return;
  }

  const now = Date.now();
  const startTs = now - WINDOW_SECONDS * 1000;

  // 将 (ts, value) 映射到画布坐标
  const px = (ts) => ((ts - startTs) / (WINDOW_SECONDS * 1000)) * width;
  const py = (v) => height - (Math.max(0, Math.min(100, v)) / 100) * height;

  // 绘制折线
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  points.forEach((p, idx) => {
    const x = px(p.ts);
    const y = py(p.value);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // 渐变填充
  ctx.lineTo(px(points[points.length - 1].ts), height);
  ctx.lineTo(px(points[0].ts), height);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, 0, 0, height);
  grad.addColorStop(0, color + "33");
  grad.addColorStop(1, color + "00");
  ctx.fillStyle = grad;
  ctx.fill();
}

/**
 * 更新指标当前值文本显示。
 */
function updateValueText(key) {
  const chart = charts[key];
  if (!chart || !chart.valueEl) return;
  const points = history[key];
  if (points.length === 0) {
    chart.valueEl.textContent = "--";
    return;
  }
  const latest = points[points.length - 1].value;
  chart.valueEl.textContent = latest.toFixed(1) + "%";
}

/**
 * 接收一条新采样数据并刷新对应曲线。
 */
function onSample(data) {
  if (!data || typeof data.ts !== "number") return;

  const now = Date.now();
  METRICS.forEach((m) => {
    const v = data[m.key];
    if (v === null || v === undefined || v < 0) return; // 不可用则跳过
    history[m.key].push({ ts: now, value: v });
    pruneHistory(m.key, now);
    drawChart(m.key);
    updateValueText(m.key);
  });
}

/**
 * 为节点构建自定义前端面板（canvas 曲线），挂载到节点 DOM 中。
 * 返回容器元素。
 */
function buildPanel(node) {
  const container = document.createElement("div");
  container.style.cssText =
    "display:flex;flex-direction:column;gap:8px;padding:8px 10px;font-family:sans-serif;";

  METRICS.forEach((m) => {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;flex-direction:column;gap:3px;";

    const header = document.createElement("div");
    header.style.cssText =
      "display:flex;justify-content:space-between;align-items:center;";

    const label = document.createElement("span");
    label.textContent = m.label;
    label.style.cssText = `color:${m.color};font-size:12px;font-weight:600;`;

    const value = document.createElement("span");
    value.textContent = "--";
    value.style.cssText = `color:${m.color};font-size:12px;font-weight:600;`;

    header.appendChild(label);
    header.appendChild(value);

    const canvas = document.createElement("canvas");
    canvas.width = 280;
    canvas.height = 56;
    canvas.style.cssText =
      "width:100%;height:56px;background:rgba(0,0,0,0.06);border-radius:4px;";

    row.appendChild(header);
    row.appendChild(canvas);
    container.appendChild(row);

    charts[m.key] = {
      ctx: canvas.getContext("2d"),
      canvas,
      color: m.color,
      valueEl: value,
    };
  });

  // 底部说明
  const note = document.createElement("div");
  note.textContent = "只读监测 · 每 2 秒刷新 · 最近 2 分钟";
  note.style.cssText =
    "font-size:10px;color:rgba(128,128,128,0.8);text-align:center;margin-top:2px;";
  container.appendChild(note);

  return container;
}

// ---------------------------------------------------------------------- #
// 节点注册与扩展
// ---------------------------------------------------------------------- #
app.registerExtension({
  name: "NK-AIGC-Comfyui.systemMonitor",

  // ComfyUI 扩展系统的标准 hook：节点创建后回调
  async nodeCreated(node) {
    // 多字段健壮匹配：优先 comfyClass，回退 type / title
    const isTarget =
      node.comfyClass === NODE_CLASS ||
      node.type === NODE_CLASS ||
      (node.constructor && node.constructor.type === NODE_CLASS) ||
      (node.constructor && node.constructor.nodeData &&
        node.constructor.nodeData.name === NODE_CLASS);

    if (!isTarget) return;

    // 构建并挂载面板到节点内容区
    const container = buildPanel(node);
    if (node.content) {
      node.content.appendChild(container);
    } else {
      // 兜底：延迟到 DOM 就绪后再挂载
      const t = setInterval(() => {
        if (node.content) {
          node.content.appendChild(container);
          clearInterval(t);
        }
      }, 100);
    }

    // 启动定时刷新（兜底：即使推送中断，也按 2 秒周期重绘窗口裁剪）
    if (!node._nkMonitorTimer) {
      node._nkMonitorTimer = setInterval(() => {
        const now = Date.now();
        METRICS.forEach((m) => {
          pruneHistory(m.key, now);
          drawChart(m.key);
        });
      }, SAMPLE_INTERVAL_MS);
    }
  },
});

// ---------------------------------------------------------------------- #
// 监听后端推送事件（WebSocket，作为辅助通道）
// ---------------------------------------------------------------------- #
api.addEventListener(EVENT_NAME, (event) => {
  // event.detail 为后端推送的完整 payload { event, data }
  const payload = event.detail;
  if (payload && payload.data) {
    onSample(payload.data);
  }
});

// ---------------------------------------------------------------------- #
// HTTP 轮询：每 2 秒拉取一次实时数据（主通道，最可靠）
// ---------------------------------------------------------------------- #
let _pollingStarted = false;

function startPolling() {
  if (_pollingStarted) return;
  _pollingStarted = true;

  const poll = async () => {
    try {
      // 优先用 api.fetchApi（自动补全 base 路径）；不存在则回退原生 fetch
      const fetcher =
        typeof api.fetchApi === "function"
          ? (p) => api.fetchApi(p)
          : (p) => fetch(p);
      const res = await fetcher("/nk_aigc/system_monitor");
      if (res && res.ok) {
        const data = await res.json();
        onSample(data);
      }
    } catch (e) {
      // 拉取失败静默跳过，下个周期重试
    }
  };

  // 立即拉取一次，之后每 2 秒拉取
  poll();
  setInterval(poll, SAMPLE_INTERVAL_MS);
}

startPolling();
