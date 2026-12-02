<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage, ElTree } from 'element-plus';

const route = useRoute();
const router = useRouter();
import type { TreeNodeData } from 'element-plus/es/components/tree/src/tree.type';
import WorkspaceFrame from '../app/WorkspaceFrame.vue';
import { getAiScanMenu, getAiScanTree } from './api';
import {
  GRAPH_H, GRAPH_W, layoutGraph, makeNode,
  type GraphEdge, type GraphNode, type NodeType,
} from './graph';
import type {
  AiScanMenu, AiScanTreeNode, AiScanView,
} from './types';

const treeData = ref<AiScanTreeNode[]>([]);
const summary = ref<Record<string, number>>({});
const menu = ref<AiScanMenu | null>(null);
const selectedPath = ref('');
const selectedView = ref('');
const keyword = ref('');
const graphKeyword = ref('');
const showAllViews = ref(false);
const loading = ref(true);
const menuLoading = ref(false);
const treeRef = ref<InstanceType<typeof ElTree>>();
const svgRef = ref<SVGSVGElement | null>(null);
const selectedNodeId = ref('');
const scale = ref(1);
const offsetX = ref(0);
const offsetY = ref(0);

let searchTimer: ReturnType<typeof setTimeout> | null = null;
let requestedPath = '';
let pendingPath = '';
let dragStart: { x: number; y: number; ox: number; oy: number } | null = null;
let dragMoved = false;

const STATUS_TEXT: Record<string, string> = {
  covered: '已覆盖',
  missing_in_pages: '待补 PO',
  drift: '文案漂移',
  stale_in_pages: 'PO 独有',
  needs_review: '需人工确认',
  new: '未校准',
};
const STATUS_COLOR: Record<string, string> = {
  covered: '#2e7d32',
  missing_in_pages: '#ed6c02',
  drift: '#7b1fa2',
  stale_in_pages: '#9e9e9e',
  needs_review: '#d32f2f',
  new: '#0288d1',
};

const NODE_COLOR: Record<NodeType, string> = {
  menu: '#7b1fa2',
  view: '#0288d1',
  button: '#2e7d32',
  control: '#ed6c02',
  table: '#546e7a',
  action: '#9e9e9e',
};
const NODE_LABEL: Record<NodeType, string> = {
  menu: '菜单', view: '视图', button: '按钮',
  control: '输入框', table: '数据列表', action: '悬浮操作',
};

function shortLabel(text: string): string {
  return text.length > 18 ? `${text.slice(0, 18)}…` : text;
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function readRoute() {
  const raw = route.params.menuPath;
  const path = Array.isArray(raw) ? raw.join('/') : String(raw || '');
  selectedPath.value = path ? safeDecode(path) : '';
  const view = route.query.view;
  selectedView.value = typeof view === 'string' ? safeDecode(view) : '';
}

function writeRoute(path: string, view = '') {
  const query = view ? `?view=${encodeURIComponent(view)}` : '';
  void router.replace(`/ai-scan/${path}${query}`);
}

async function loadTree() {
  try {
    const res = await getAiScanTree();
    treeData.value = res.data.tree || [];
    summary.value = res.data.summary || {};
  } catch (e) {
    ElMessage.error(`加载扫描结果失败: ${(e as Error).message}`);
  } finally {
    loading.value = false;
  }
}

async function loadMenu(path: string) {
  if (pendingPath === path) return;
  if (requestedPath === path && menu.value?.path === path) return;
  pendingPath = path;
  requestedPath = path;
  menuLoading.value = true;
  try {
    const res = await getAiScanMenu(path);
    menu.value = res.data;
    if (!menu.value.views.some((v) => v.key === selectedView.value)) {
      selectedView.value = menu.value.views[0]?.key || '';
    }
  } catch (e) {
    requestedPath = '';
    ElMessage.error(`加载菜单失败: ${(e as Error).message}`);
  } finally {
    pendingPath = '';
    menuLoading.value = false;
  }
}

function selectMenu(path: string) {
  selectedPath.value = path;
  selectedView.value = '';
  requestedPath = '';
  selectedNodeId.value = '';
  writeRoute(path);
  void loadMenu(path);
}

function selectView(key: string) {
  showAllViews.value = false;
  selectedView.value = key;
  selectedNodeId.value = '';
  writeRoute(selectedPath.value, key);
}

function jumpToView(key: string | null) {
  if (!key) return;
  if (!menu.value?.views.some((v) => v.key === key)) {
    ElMessage.info('该动作未采集到新的视图');
    return;
  }
  selectView(key);
}

function onRouteChange() {
  readRoute();
  if (selectedPath.value) void loadMenu(selectedPath.value);
}

watch(() => route.fullPath, onRouteChange);
watch(showAllViews, () => { selectedNodeId.value = ''; });

function onSearchInput() {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    treeRef.value?.filter(keyword.value.trim().toLowerCase());
  }, 250);
}

function filterNode(value: string, data: TreeNodeData): boolean {
  if (!value) return true;
  const node = data as AiScanTreeNode;
  if (node.type !== 'menu') return true;
  return `${node.label} ${node.path ?? ''}`.toLowerCase().includes(value);
}

function onNodeClick(data: AiScanTreeNode) {
  if (data.type === 'menu' && data.path) selectMenu(data.path);
}

const currentView = computed<AiScanView | null>(
  () => menu.value?.views.find((v) => v.key === selectedView.value)
    || menu.value?.views[0]
    || null,
);

/** 参考 GitNexus 知识图谱：节点为实体，边为包含 / 打开 / 悬浮关系 */
const graph = computed<{ nodes: GraphNode[]; edges: GraphEdge[] }>(() => {
  const current = menu.value;
  if (!current) return { nodes: [], edges: [] };
  const nodes: GraphNode[] = [];
  const edges: GraphEdge[] = [];
  const rootId = 'menu';
  nodes.push(makeNode({
    id: rootId,
    label: current.cn_path.join(' / ') || current.path,
    type: 'menu',
    meta: current.path,
    detail: [current.path, current.page_object,
      `${current.views.length} 个视图`].filter(Boolean).join('\\n'),
  }));

  for (const view of current.views) {
    const viewId = `view:${view.key}`;
    nodes.push(makeNode({
      id: viewId, label: view.label, type: 'view', viewKey: view.key,
      current: view.key === currentView.value?.key,
      meta: `${view.buttons.length} 按钮 / ${(view.controls || []).length} 控件`
        + (view.key === currentView.value?.key ? ' · 当前展开' : ' · 点击展开'),
      detail: [view.key, `${view.buttons.length} 按钮 / ${(view.controls || []).length} 控件`]
        .join('\\n'),
    }));
    edges.push({
      id: `edge:${rootId}:${viewId}`,
      source: rootId, target: viewId, type: 'contains',
    });
  }

  const visibleViews = showAllViews.value
    ? current.views
    : current.views.filter((v) => v.key === currentView.value?.key);
  for (const view of visibleViews) {
    const viewId = `view:${view.key}`;
    view.buttons.forEach((button, index) => {
      const id = `button:${view.key}:${index}`;
      nodes.push(makeNode({
        id, label: button.text, type: 'button', status: button.status,
        risk: button.risk, meta: button.kind,
        detail: [button.locator, button.code_side, button.scope,
          STATUS_TEXT[button.status] || button.status].filter(Boolean).join('\\n'),
        opensView: button.opens_view,
      }));
      edges.push({
        id: `edge:${viewId}:${id}`, source: viewId, target: id, type: 'contains',
      });
      if (button.opens_view && current.views.some((v) => v.key === button.opens_view)) {
        const target = `view:${button.opens_view}`;
        edges.push({
          id: `edge:${id}:${target}`, source: id, target, type: 'opens',
        });
      }
    });
    (view.controls || []).forEach((control, index) => {
      const id = `control:${view.key}:${index}`;
      nodes.push(makeNode({
        id, label: control.placeholder || control.text, type: 'control',
        meta: control.kind,
        detail: [control.locator, control.scope].filter(Boolean).join('\\n'),
      }));
      edges.push({
        id: `edge:${viewId}:${id}`, source: viewId, target: id, type: 'contains',
      });
    });
    if (view.table) {
      const tableId = `table:${view.key}`;
      nodes.push(makeNode({
        id: tableId, label: '数据占位（空）', type: 'table',
        meta: view.table.note,
        detail: '列表内容为空，只记录悬浮操作名',
      }));
      edges.push({
        id: `edge:${viewId}:${tableId}`, source: viewId, target: tableId,
        type: 'contains',
      });
      (view.table.row_actions || []).forEach((action, index) => {
        const id = `action:${view.key}:${index}`;
        nodes.push(makeNode({
          id, label: action, type: 'action', meta: '悬浮操作',
        }));
        edges.push({
          id: `edge:${tableId}:${id}`, source: tableId, target: id, type: 'hover',
        });
      });
    }
  }
  layoutGraph(nodes, edges);
  return { nodes, edges };
});

const nodeById = computed(() => new Map(graph.value.nodes.map((n) => [n.id, n])));

const neighbors = computed(() => {
  const result = new Set<string>();
  const id = selectedNodeId.value;
  if (!id) return result;
  result.add(id);
  for (const edge of graph.value.edges) {
    if (edge.source === id) result.add(edge.target);
    if (edge.target === id) result.add(edge.source);
  }
  return result;
});

const matchedIds = computed<Set<string> | null>(() => {
  const text = graphKeyword.value.trim().toLowerCase();
  if (!text) return null;
  return new Set(graph.value.nodes
    .filter((n) => `${n.label} ${n.meta || ''}`.toLowerCase().includes(text))
    .map((n) => n.id));
});

const selectedNode = computed<GraphNode | null>(
  () => nodeById.value.get(selectedNodeId.value) || null,
);

function nodeFill(node: GraphNode): string {
  if (node.type === 'button') return STATUS_COLOR[node.status || 'new'] || '#0288d1';
  return NODE_COLOR[node.type];
}

function nodeRadius(node: GraphNode): number {
  if (node.type === 'menu') return 20;
  if (node.type === 'view') return 13;
  if (node.type === 'table') return 11;
  if (node.type === 'action') return 5;
  return 7;
}

function isDim(node: GraphNode): boolean {
  if (selectedNodeId.value && !neighbors.value.has(node.id)) return true;
  if (matchedIds.value && !matchedIds.value.has(node.id)) return true;
  return false;
}

function edgePath(edge: GraphEdge): string {
  const a = nodeById.value.get(edge.source);
  const b = nodeById.value.get(edge.target);
  if (!a || !b) return '';
  const midX = (a.x + b.x) / 2;
  const midY = (a.y + b.y) / 2 - Math.min(24, Math.abs(a.x - b.x) * 0.08);
  return `M ${a.x} ${a.y} Q ${midX} ${midY} ${b.x} ${b.y}`;
}

function edgeOpacity(edge: GraphEdge): number {
  if (matchedIds.value) {
    return matchedIds.value.has(edge.source) || matchedIds.value.has(edge.target)
      ? 0.8 : 0.08;
  }
  if (!selectedNodeId.value) return 0.55;
  return edge.source === selectedNodeId.value || edge.target === selectedNodeId.value
    ? 0.95 : 0.1;
}

function onGraphNodeClick(node: GraphNode) {
  if (dragMoved) {
    dragMoved = false;
    return;
  }
  selectedNodeId.value = node.id;
  if (node.type === 'view' && node.viewKey) {
    selectView(node.viewKey);
  }
}

/** 屏幕坐标 → SVG viewBox 坐标，缩放与拖拽都在这个坐标系里计算 */
function clientToSvg(clientX: number, clientY: number): { x: number; y: number } {
  const svg = svgRef.value;
  const ctm = svg?.getScreenCTM();
  if (!svg || !ctm) return { x: clientX, y: clientY };
  const point = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse());
  return { x: point.x, y: point.y };
}

function onWheel(event: WheelEvent) {
  const next = Math.max(0.45, Math.min(3,
    scale.value * (event.deltaY > 0 ? 0.9 : 1.1)));
  if (next === scale.value) return;
  const anchor = clientToSvg(event.clientX, event.clientY);
  const ratio = next / scale.value;
  offsetX.value = anchor.x - (anchor.x - offsetX.value) * ratio;
  offsetY.value = anchor.y - (anchor.y - offsetY.value) * ratio;
  scale.value = next;
}

function onPointerDown(event: PointerEvent) {
  dragMoved = false;
  dragStart = { x: event.clientX, y: event.clientY, ox: offsetX.value, oy: offsetY.value };
}

function onPointerMove(event: PointerEvent) {
  if (!dragStart) return;
  if (Math.hypot(event.clientX - dragStart.x, event.clientY - dragStart.y) > 4) {
    dragMoved = true;
  }
  const from = clientToSvg(dragStart.x, dragStart.y);
  const to = clientToSvg(event.clientX, event.clientY);
  offsetX.value = dragStart.ox + (to.x - from.x);
  offsetY.value = dragStart.oy + (to.y - from.y);
}

function onPointerUp() {
  dragStart = null;
}

function onGraphBlankClick() {
  if (dragMoved) {
    dragMoved = false;
    return;
  }
  selectedNodeId.value = '';
  showAllViews.value = true;
}

function resetGraph() {
  scale.value = 1;
  offsetX.value = 0;
  offsetY.value = 0;
  selectedNodeId.value = '';
  graphKeyword.value = '';
}

onMounted(() => {
  readRoute();
  void loadTree();
  if (selectedPath.value) void loadMenu(selectedPath.value);
});

onUnmounted(() => {
  if (searchTimer) clearTimeout(searchTimer);
});
</script>

<template>
  <WorkspaceFrame class="ai-scan-frame">
    <template #sidebar>
      <div v-loading="loading" class="sidebar-content">
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索菜单 / 路径..."
          @input="onSearchInput"
        />
        <el-tree
          ref="treeRef"
          class="preview-el-tree"
          :data="treeData"
          node-key="id"
          :default-expanded-keys="['primary', 'admin', 'sub']"
          :props="{ label: 'label', children: 'children' }"
          :filter-node-method="filterNode"
          empty-text="暂无扫描结果"
          @node-click="onNodeClick"
        >
          <template #default="{ data }">
            <span class="tree-node">
              <span>{{ data.label }}</span>
              <span v-if="data.buttonCount != null" class="count">{{ data.buttonCount }}</span>
              <i
                v-if="data.status && data.status !== 'ok'"
                class="status-dot"
                :style="{ background: STATUS_COLOR.needs_review }"
                title="扫描结果需人工复核"
              />
            </span>
          </template>
        </el-tree>
      </div>
    </template>

    <div class="ai-scan-content">
      <div class="summary-bar">
        <span>菜单 <b>{{ summary.menus ?? 0 }}</b></span>
        <span>按钮 <b>{{ summary.buttons ?? 0 }}</b></span>
        <span><i class="status-dot" :style="{ background: STATUS_COLOR.covered }" />已覆盖 <b>{{ summary.covered ?? 0 }}</b></span>
        <span><i class="status-dot" :style="{ background: STATUS_COLOR.missing_in_pages }" />待补 PO <b>{{ summary.missing_in_pages ?? 0 }}</b></span>
        <span><i class="status-dot" :style="{ background: STATUS_COLOR.drift }" />漂移 <b>{{ summary.drift ?? 0 }}</b></span>
        <span><i class="status-dot" :style="{ background: STATUS_COLOR.stale_in_pages }" />PO 独有 <b>{{ summary.stale_in_pages ?? 0 }}</b></span>
        <span class="scope-note">{{ showAllViews ? '静态图谱 · 全部视图' : '静态图谱 · 仅当前视图' }}</span>
      </div>

      <section v-loading="menuLoading" class="graph-detail">
        <template v-if="menu">
          <div class="graph-toolbar">
            <div class="graph-title">
              <h3>{{ menu.cn_path.join(' / ') || menu.path }}</h3>
              <span>节点 <b>{{ graph.nodes.length }}</b></span>
              <span>关系 <b>{{ graph.edges.length }}</b></span>
            </div>
            <el-input
              v-model="graphKeyword"
              size="small"
              clearable
              class="graph-search"
              placeholder="搜索图谱节点..."
            />
            <el-switch
              v-model="showAllViews"
              size="small"
              inactive-text="仅当前视图"
              active-text="全部视图"
            />
            <el-button size="small" @click="resetGraph">重置视图</el-button>
          </div>

          <div class="graph-legend">
            <span v-for="(label, type) in NODE_LABEL" :key="type" class="legend-item">
              <i class="legend-dot" :style="{ background: NODE_COLOR[type as NodeType] }" />{{ label }}
            </span>
            <span class="legend-edge">— 包含</span>
            <span class="legend-edge opens">-- 打开</span>
            <span class="legend-edge">滚轮缩放 / 拖拽平移 / 空白点击显示全部</span>
          </div>

          <div class="graph-layout">
            <div
              class="graph-canvas"
              @click="onGraphBlankClick"
              @wheel.prevent="onWheel"
              @pointerdown="onPointerDown"
              @pointermove="onPointerMove"
              @pointerup="onPointerUp"
              @pointerleave="onPointerUp"
            >
              <svg ref="svgRef" :viewBox="`0 0 ${GRAPH_W} ${GRAPH_H}`" preserveAspectRatio="xMidYMid meet">
                <g :transform="`translate(${offsetX} ${offsetY}) scale(${scale})`">
                  <path
                    v-for="edge in graph.edges"
                    :key="edge.id"
                    :d="edgePath(edge)"
                    class="graph-edge"
                    :class="['edge-' + edge.type]"
                    :opacity="edgeOpacity(edge)"
                  />
                  <g
                    v-for="(node, index) in graph.nodes"
                    :key="node.id"
                    class="graph-node"
                    :opacity="isDim(node) ? 0.16 : 1"
                    @click.stop="onGraphNodeClick(node)"
                  >
                    <circle
                      :cx="node.x"
                      :cy="node.y"
                      :r="nodeRadius(node)"
                      :fill="nodeFill(node)"
                      :stroke="node.id === selectedNodeId || node.current ? '#222' : 'none'"
                      stroke-width="2"
                    />
                    <text
                      :x="node.x"
                      :y="index % 2 === 0 ? node.y - nodeRadius(node) - 5 : node.y + nodeRadius(node) + 10"
                      text-anchor="middle"
                      class="graph-label"
                    >{{ shortLabel(node.label) }}</text>
                    <title>{{ NODE_LABEL[node.type] }}：{{ node.label }}</title>
                  </g>
                </g>
              </svg>
            </div>

            <aside class="graph-inspector">
              <h4>节点上下文</h4>
              <template v-if="selectedNode">
                <div class="inspector-head">
                  <i class="legend-dot" :style="{ background: nodeFill(selectedNode) }" />
                  <strong>{{ selectedNode.label }}</strong>
                </div>
                <div class="inspector-row"><span>类型</span>{{ NODE_LABEL[selectedNode.type] }}</div>
                <div v-if="selectedNode.meta" class="inspector-row"><span>标注</span>{{ selectedNode.meta }}</div>
                <div v-if="selectedNode.status" class="inspector-row">
                  <span>校准</span>{{ STATUS_TEXT[selectedNode.status] || selectedNode.status }}
                </div>
                <div v-if="selectedNode.risk === 'irreversible'" class="inspector-risk">危险动作</div>
                <div v-if="selectedNode.detail" class="inspector-detail">{{ selectedNode.detail }}</div>
                <el-button
                  v-if="selectedNode.viewKey"
                  size="small"
                  type="primary"
                  plain
                  @click="selectView(selectedNode.viewKey!)"
                >切换到此视图</el-button>
                <el-button
                  v-if="selectedNode.opensView"
                  size="small"
                  plain
                  @click="jumpToView(selectedNode.opensView!)"
                >查看打开的视图</el-button>
              </template>
              <p v-else class="inspector-hint">
                点击图谱中的节点，这里会显示相邻关系、定位器与校准状态。选中视图节点后可切换到该视图。
              </p>
              <div class="copilot-panel">
                <h4>Copilot 录制</h4>
                <template v-if="menu.copilot_recordings && menu.copilot_recordings.length">
                  <div
                    v-for="recording in menu.copilot_recordings"
                    :key="recording.case_id"
                    class="copilot-case"
                  >
                    <strong>{{ recording.title || recording.case_id }}</strong>
                    <div class="copilot-meta">来源 {{ recording.source }}</div>
                    <div class="copilot-meta">POM {{ recording.assertion_pom }}</div>
                    <div class="copilot-steps">
                      <span v-for="(step, index) in recording.steps" :key="index">
                        {{ step.action }}: {{ step.text || '-' }}
                        <em v-if="step.target_id">{{ step.target_id }}</em>
                      </span>
                    </div>
                  </div>
                </template>
                <p v-else class="inspector-hint">暂无 Copilot 录制投影。</p>
              </div>
            </aside>
          </div>
        </template>
        <el-empty v-else description="选择左侧菜单查看图谱" />
      </section>
    </div>
  </WorkspaceFrame>
</template>

<style scoped>
.ai-scan-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  box-sizing: border-box;
}

.sidebar-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.scope-note {
  margin-left: auto;
  font-size: var(--app-text-xs);
  color: var(--gh-text-secondary);
}

.summary-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--gh-border-muted);
  font-size: var(--app-text-sm);
  color: var(--gh-text-secondary);
}

.summary-bar b {
  color: var(--gh-text);
  font-size: var(--app-text-md);
  font-weight: 600;
}

.preview-el-tree {
  flex: 1;
  overflow-y: auto;
}

.tree-node {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.85rem;
}

.count {
  color: var(--gh-text-secondary, #888);
  font-size: 0.75rem;
}

.status-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.graph-detail {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.graph-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.graph-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-right: auto;
}

.graph-title h3 {
  margin: 0;
  font-size: 1.05rem;
}

.graph-title span {
  font-size: 0.75rem;
  color: var(--gh-text-secondary, #888);
}

.graph-search {
  width: 200px;
}

.graph-legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 0.72rem;
  color: var(--gh-text-secondary, #888);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.legend-dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}

.legend-edge.opens {
  color: #409eff;
}

.graph-layout {
  display: flex;
  flex: 1;
  min-height: 0;
  gap: 10px;
}

.graph-canvas {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--gh-border, #ddd);
  border-radius: 6px;
  overflow: hidden;
  cursor: grab;
  background-color: var(--gh-surface, #fff);
  background-image: radial-gradient(var(--gh-border, #ddd) 1px, transparent 1px);
  background-size: 22px 22px;
}

.graph-canvas:active {
  cursor: grabbing;
}

.graph-canvas svg {
  width: 100%;
  height: 100%;
  display: block;
}

.graph-edge {
  fill: none;
  stroke: #b0bec5;
  stroke-width: 1.2;
}

.graph-edge.edge-opens {
  stroke: #409eff;
  stroke-dasharray: 6 4;
}

.graph-edge.edge-hover {
  stroke: #ed6c02;
  stroke-dasharray: 2 3;
}

.graph-node {
  cursor: pointer;
}

.graph-label {
  font-size: 9px;
  fill: var(--gh-text, #333);
  pointer-events: none;
  paint-order: stroke;
  stroke: var(--gh-surface, #fff);
  stroke-width: 2px;
  stroke-linejoin: round;
}

.graph-inspector {
  width: 240px;
  flex-shrink: 0;
  overflow-y: auto;
  border-left: 1px solid var(--gh-border);
  padding: 0 0 0 12px;
  box-sizing: border-box;
  font-size: var(--app-text-sm);
}

.graph-inspector h4 {
  margin: 0 0 10px;
  font-size: 0.9rem;
}

.inspector-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  word-break: break-all;
}

.inspector-row {
  display: flex;
  gap: 8px;
  margin-bottom: 6px;
  color: var(--gh-text-secondary, #777);
}

.inspector-row span {
  min-width: 36px;
  color: var(--gh-text, #333);
}

.inspector-risk {
  color: #d32f2f;
  margin-bottom: 8px;
}

.inspector-detail {
  font-family: 'Cascadia Code', 'JetBrains Mono', Consolas, monospace;
  font-size: var(--app-text-xs);
  line-height: 1.6;
  white-space: pre-line;
  word-break: break-all;
  border-left: 2px solid var(--gh-border-muted);
  padding-left: 8px;
  margin-bottom: 10px;
}

.inspector-hint {
  color: var(--gh-text-secondary, #888);
  line-height: 1.6;
  margin: 0;
}

.graph-inspector .el-button {
  margin: 0 6px 6px 0;
}

.copilot-panel {
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px solid var(--gh-border);
}

.copilot-panel h4 {
  margin: 0 0 8px;
  font-size: 0.9rem;
}

.copilot-case {
  margin-bottom: 10px;
  padding: 8px;
  border-radius: 4px;
  background: var(--gh-bg-muted, rgba(0, 0, 0, 0.03));
}

.copilot-meta {
  margin-top: 4px;
  color: var(--gh-text-secondary);
  font-size: var(--app-text-xs);
  word-break: break-all;
}

.copilot-steps {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 6px;
  font-size: var(--app-text-xs);
}

.copilot-steps em {
  margin-left: 4px;
  color: var(--gh-text-secondary);
  font-style: normal;
}
</style>
