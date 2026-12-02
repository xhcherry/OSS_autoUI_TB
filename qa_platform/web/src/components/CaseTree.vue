<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref } from 'vue';
import { ElMessage, ElTree } from 'element-plus';
import type { TreeNodeData } from 'element-plus/es/components/tree/src/tree.type';
import { apiRequest } from '../api/client';
import { useAppStore } from '../stores/app';
import type { CaseItem, TreeNode } from '../types';

const emit = defineEmits<{ runFile: [file: TreeNode] }>();

const appStore = useAppStore();

const treeRef = ref<InstanceType<typeof ElTree>>();
const treeData = ref<TreeNode[]>([]);
const totalCases = ref(0);
const keyword = ref('');
const loading = ref(true);
const syncing = ref(false);

let flatCases: CaseItem[] = [];
let searchTimer: ReturnType<typeof setTimeout> | null = null;
/** 需要恢复的节点 id（每次加载默认展开一级目录；搜索触发的展开不记录） */
const expandedKeys = new Set<string>();

/** 递归扁平化所有用例节点，补充目录/文件信息 */
function buildFlatCases(nodes: TreeNode[]) {
  flatCases = [];
  const walk = (list: TreeNode[], dirParts: string[], fileLabel: string, fileId: string) => {
    for (const node of list) {
      if (node.type === 'dir') {
        walk(node.children || [], [...dirParts, node.label], fileLabel, fileId);
      } else if (node.type === 'file') {
        walk(node.children || [], dirParts, node.fileName || node.label, node.id);
      } else if (node.type === 'case' && node.nodeid) {
        flatCases.push({ ...node, nodeid: node.nodeid, dirPath: dirParts.join('/'), fileLabel, fileId });
      }
    }
  };
  walk(nodes, [], '', '');
}

/** 数据替换后恢复手动展开的节点（BFS 保证父节点先于子节点展开） */
async function restoreExpanded() {
  await nextTick();
  const store = treeRef.value?.store as { getNode?: (key: string) => { expanded: boolean } | null } | undefined;
  if (!store?.getNode || expandedKeys.size === 0) return;
  const queue = [...treeData.value];
  while (queue.length > 0) {
    const item = queue.shift() as TreeNode;
    if (expandedKeys.has(item.id)) {
      const node = store.getNode(item.id);
      if (node) node.expanded = true;
    }
    queue.push(...(item.children || []));
  }
}

function onNodeExpand(data: TreeNode) {
  // 搜索时的自动展开不记录，避免清空搜索后整棵树保持展开
  if (!keyword.value.trim()) expandedKeys.add(data.id);
}

function onNodeCollapse(data: TreeNode) {
  expandedKeys.delete(data.id);
}

/**
 * 替换树数据并保留勾选 / 展开状态。
 *
 * el-tree 在 data 被整体替换后会重建内部节点，勾选状态随之丢失，
 * 因此必须在替换前取出已勾选的 key，替换后再写回。
 */
async function applyTreeData(tree: TreeNode[], total: number) {
  const checkedBefore = (treeRef.value?.getCheckedKeys(true) as string[]) ?? [];
  for (const node of tree) expandedKeys.add(node.id);
  treeData.value = tree;
  totalCases.value = total;
  buildFlatCases(treeData.value);
  await restoreExpanded();
  // 只恢复仍存在的用例：文件被删除或用例改名时自动剔除
  const validIds = new Set(flatCases.map((c) => c.nodeid));
  const kept = checkedBefore.filter((id) => validIds.has(id));
  if (kept.length) treeRef.value?.setCheckedKeys(kept);
}

async function loadTree() {
  try {
    const res = await apiRequest<{ tree: TreeNode[]; total: number }>('/api/cases/tree');
    await applyTreeData(res.data.tree || [], res.data.total || 0);
  } catch (e) {
    ElMessage.error(`加载用例树失败: ${(e as Error).message}`);
  } finally {
    loading.value = false;
  }
}

async function syncCases() {
  syncing.value = true;
  try {
    const res = await apiRequest<{ tree: TreeNode[]; total: number }>('/api/cases/sync', { method: 'POST' });
    await applyTreeData(res.data.tree || [], res.data.total || 0);
    ElMessage.success(res.msg);
  } catch (e) {
    ElMessage.error(`同步失败: ${(e as Error).message}`);
    void loadTree();
  } finally {
    syncing.value = false;
  }
}

/** 搜索过滤（250ms 防抖）：目录与文件按自身名称匹配，用例补充直属文件/模块匹配 */
function onSearchInput() {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    treeRef.value?.filter(keyword.value.trim().toLowerCase());
  }, 250);
}

function filterNode(value: string, data: TreeNodeData): boolean {
  if (!value) return true;
  const node = data as TreeNode;
  if (node.type !== 'case') {
    return `${node.label} ${node.fileName ?? ''}`.toLowerCase().includes(value);
  }
  const item = flatCases.find((c) => c.nodeid === node.nodeid);
  const moduleName = item?.dirPath.split('/').pop() ?? '';
  const text = `${node.label} ${item?.fileLabel ?? ''} ${moduleName}`.toLowerCase();
  return text.includes(value);
}

function onNodeClick(data: TreeNode) {
  if (data.type !== 'case' || !data.nodeid) return;
  const full = flatCases.find((c) => c.nodeid === data.nodeid);
  if (full) appStore.showCaseDetail(full);
}

/** 供父组件获取当前勾选的用例 nodeid（仅叶子节点） */
function getSelectedNodeIds(): string[] {
  return (treeRef.value?.getCheckedKeys(true) as string[]) ?? [];
}

/** 供父组件按优先级筛选用例 nodeid（markers 为逗号分隔的 p0-p3，与勾选/搜索无关） */
function getPriorityNodeIds(priorities: string[]): string[] {
  const wanted = new Set(priorities);
  return flatCases
    .filter((c) => (c.markers || '').split(',').some((m) => wanted.has(m.trim())))
    .map((c) => c.nodeid);
}

/** 供父组件在任务结束后刷新树（更新各节点最近执行状态） */
async function reload() {
  await loadTree();
}

const STATUS_TEXT: Record<string, string> = { passed: '通过', failed: '失败', skipped: '跳过' };

defineExpose({ getSelectedNodeIds, getPriorityNodeIds, reload });

onMounted(() => {
  void loadTree();
});

onUnmounted(() => {
  if (searchTimer) clearTimeout(searchTimer);
});
</script>

<template>
  <div class="sidebar-header">
    <div class="sidebar-title-row">
      <span class="sidebar-title">用例库 ({{ totalCases }})</span>
      <el-button size="small" :loading="syncing" @click="syncCases">🔄 同步</el-button>
    </div>
    <el-input
      v-model="keyword"
      size="small"
      clearable
      placeholder="搜索用例 / 文件 / 模块..."
      @input="onSearchInput"
    />
    <div class="legend-row">
      <span class="legend-item"><span class="run-dot passed" />通过</span>
      <span class="legend-item"><span class="run-dot failed" />失败</span>
      <span class="legend-item"><span class="run-dot skipped" />跳过</span>
      <span class="legend-hint">最近一次运行</span>
    </div>
  </div>
  <div v-loading="loading" class="tree-container">
    <el-tree
      ref="treeRef"
      class="case-tree"
      :data="treeData"
      node-key="id"
      show-checkbox
      :props="{ label: 'label', children: 'children' }"
      :filter-node-method="filterNode"
      empty-text="暂无用例"
      @node-click="onNodeClick"
      @node-expand="onNodeExpand"
      @node-collapse="onNodeCollapse"
    >
      <template #default="{ data }">
        <span class="tree-node-label" :class="{ 'is-dir': data.type === 'dir' }">
          <span class="label-text">{{ data.label }}</span>
          <span v-if="data.type === 'file' && data.fileName" class="file-name">{{ data.fileName }}</span>
          <span
            v-if="data.type !== 'case' && data.caseCount != null"
            class="case-count"
            :title="`该模块共 ${data.caseCount} 条用例`"
          >{{ data.caseCount }}条</span>
          <span
            v-if="data.lastStatus"
            class="run-dot"
            :class="data.lastStatus"
            :title="`最近一次运行（${data.lastRunAt ?? ''}）：${STATUS_TEXT[data.lastStatus] ?? ''}`"
          />
          <el-button
            v-if="data.type === 'file'"
            size="small"
            link
            type="primary"
            @click.stop="emit('runFile', data)"
          >运行</el-button>
        </span>
      </template>
    </el-tree>
  </div>
</template>

<style scoped>
.sidebar-header {
  padding: 14px 16px;
  border-bottom: 1px solid var(--gh-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sidebar-title-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.sidebar-title {
  font-weight: 600;
  font-size: 0.97rem;
}

.tree-container {
  flex: 1;
  overflow: auto;
  padding: 8px;
}

/* 文件节点的原始文件名：灰色小字副标题，保留技术可追溯性 */
.file-name {
  margin-left: 6px;
  font-size: 0.78rem;
  color: var(--el-text-color-placeholder, #a8abb2);
  white-space: nowrap;
}

/* 模块用例数徽标（目录 / 文件节点） */
.case-count {
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 9px;
  font-size: 0.72rem;
  line-height: 16px;
  color: var(--el-text-color-secondary, #909399);
  background: var(--el-fill-color, #f0f2f5);
  white-space: nowrap;
}

/* 最近一次运行状态圆点：绿=通过 红=失败 黄=跳过 */
.run-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-left: 4px;
  border-radius: 50%;
  flex-shrink: 0;
}

.run-dot.passed {
  background: var(--el-color-success, #67c23a);
}

.run-dot.failed {
  background: var(--el-color-danger, #f56c6c);
}

.run-dot.skipped {
  background: var(--el-color-warning, #e6a23c);
}

/* 侧栏头部图例：圆点颜色含义说明 */
.legend-row {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 0.72rem;
  color: var(--el-text-color-secondary, #909399);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.legend-item .run-dot {
  margin-left: 0;
}

.legend-hint {
  margin-left: auto;
}
</style>
