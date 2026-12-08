import { app } from "../../scripts/app.js";

/**
 * NK-AIGC-Comfyui | 南光AIGC-MM_H3图像分块高清修复放大
 *
 * 前端扩展：
 *   1. 按「LoRA数量」折叠 / 展开 LoRA 槽位（隐藏的槽位数值仍完整序列化）
 *   2. seed 键名保持英文以保留「生成后控制」按钮，界面显示为「随机种子」
 */

const NODE_CLASS = "NanguangAIGCMMH3TileFixUpscale";
const MAX_LORAS = 6;
const COUNT_WIDGET = "LoRA数量";

/** 旧版节点曾有这三个连线输入，加载旧工作流时清掉残留槽位 */
const STALE_INPUTS = ["模型输入", "CLIP输入", "VAE输入"];

function findWidget(node, name) {
	return node.widgets ? node.widgets.find((w) => w.name === name) : undefined;
}

function collapse(widget) {
	if (!widget || widget.__nkCollapsed) return;
	widget.__nkCollapsed = true;
	if (!widget.__nkComputeSize) widget.__nkComputeSize = widget.computeSize;
	widget.computeSize = () => [0, -4];
	if (widget.inputEl) widget.inputEl.style.display = "none";
	if (widget.element) widget.element.style.display = "none";
}

function expand(widget) {
	if (!widget || !widget.__nkCollapsed) return;
	widget.__nkCollapsed = false;
	if (widget.__nkComputeSize) widget.computeSize = widget.__nkComputeSize;
	else delete widget.computeSize;
	if (widget.inputEl) widget.inputEl.style.display = "";
	if (widget.element) widget.element.style.display = "";
}

function applyVisibility(node) {
	if (!node || !node.widgets) return;

	const countWidget = findWidget(node, COUNT_WIDGET);
	let count = Number(countWidget ? countWidget.value : 1);
	if (!Number.isFinite(count)) count = 1;
	count = Math.max(1, Math.min(MAX_LORAS, Math.round(count)));

	for (let i = 1; i <= MAX_LORAS; i++) {
		const show = i <= count;
		for (const name of [`LoRA_${i}`, `LoRA强度_${i}`]) {
			const w = findWidget(node, name);
			if (!w) continue;
			if (show) expand(w);
			else collapse(w);
		}
	}

	try {
		node.setSize([node.size[0], node.computeSize()[1]]);
		app.graph.setDirtyCanvas(true, true);
	} catch (e) {
		/* 布局刷新失败不影响功能 */
	}
}

function localizeWidgets(node) {
	const seedWidget = findWidget(node, "seed");
	if (seedWidget) seedWidget.label = "随机种子";
}

/** 删掉旧工作流里残留在画布上的 模型/CLIP/VAE 输入槽 */
function dropStaleInputs(node) {
	if (!node || !Array.isArray(node.inputs)) return;
	let changed = false;
	for (let i = node.inputs.length - 1; i >= 0; i--) {
		const inp = node.inputs[i];
		if (!inp) continue;
		const name = inp.name || inp.label;
		if (STALE_INPUTS.indexOf(name) === -1) continue;
		if (inp.link !== null && inp.link !== undefined) {
			try {
				node.disconnectInput(i);
			} catch (e) {
				/* 无连线，忽略 */
			}
		}
		node.removeInput(i);
		changed = true;
	}
	if (changed) {
		try {
			node.setSize([node.size[0], node.computeSize()[1]]);
			app.graph.setDirtyCanvas(true, true);
		} catch (e) {
			/* 布局刷新失败不影响功能 */
		}
	}
}

app.registerExtension({
	name: "NK-AIGC.MM_H3.UI",

	async beforeRegisterNodeDef(nodeType, nodeData) {
		if (nodeData.name !== NODE_CLASS) return;

		const onNodeCreated = nodeType.prototype.onNodeCreated;
		nodeType.prototype.onNodeCreated = function () {
			const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;
			const node = this;

			localizeWidgets(node);
			dropStaleInputs(node);

			const countWidget = findWidget(node, COUNT_WIDGET);
			if (countWidget) {
				const cb = countWidget.callback;
				countWidget.callback = function () {
					const out = cb ? cb.apply(this, arguments) : undefined;
					applyVisibility(node);
					return out;
				};
			}

			if (node.size && node.size[0] < 340) node.setSize([340, node.size[1]]);
			setTimeout(() => applyVisibility(node), 0);
			return r;
		};

		const onConfigure = nodeType.prototype.onConfigure;
		nodeType.prototype.onConfigure = function () {
			const r = onConfigure ? onConfigure.apply(this, arguments) : undefined;
			const node = this;
			localizeWidgets(node);
			dropStaleInputs(node);
			setTimeout(() => applyVisibility(node), 0);
			return r;
		};
	},
});
