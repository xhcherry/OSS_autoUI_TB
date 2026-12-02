<script setup lang="ts">
import { computed } from 'vue';
import { useAppStore } from '../stores/app';

const appStore = useAppStore();

const detail = computed(() => {
  const item = appStore.activeCase;
  if (!item) return null;

  let title = item.label || '';
  let funcName = '';
  const match = title.match(/^(.+?)\s*\((.+?)\)\s*$/);
  if (match) {
    title = match[1];
    funcName = match[2];
  }

  // markers 仅含优先级（p0/p1/p2/p3），提取为徽章展示
  const markers = item.markers || '';
  const priority = (markers.split(',').find((m) => /^p[0-3]$/i.test(m.trim())) || '-').trim().toUpperCase();

  return {
    title,
    funcName,
    priority,
    group: item.group || '-',
    online: item.online || '-',
    description: item.description || '-',
    nodeid: item.nodeid,
    dirPath: item.dirPath || '-',
    fileLabel: item.fileLabel,
  };
});

function priorityType(p: string): 'danger' | 'warning' | 'primary' | 'info' {
  if (p === 'P0') return 'danger';
  if (p === 'P1') return 'warning';
  if (p === 'P2') return 'primary';
  return 'info';
}
</script>

<template>
  <div class="case-detail-tab">
    <el-descriptions
      v-if="detail"
      title="用例详细信息"
      :column="1"
      border
      class="case-detail-card"
    >
      <el-descriptions-item label="用例标题">{{ detail.title }}</el-descriptions-item>
      <el-descriptions-item label="函数名">
        <code>{{ detail.funcName || '-' }}</code>
      </el-descriptions-item>
      <el-descriptions-item label="优先级">
        <el-tag size="small" :type="priorityType(detail.priority)">{{ detail.priority }}</el-tag>
      </el-descriptions-item>
      <el-descriptions-item label="业务组">{{ detail.group }}</el-descriptions-item>
      <el-descriptions-item label="线上执行">{{ detail.online }}</el-descriptions-item>
      <el-descriptions-item label="用例描述">
        <span class="description-text">{{ detail.description }}</span>
      </el-descriptions-item>
      <el-descriptions-item label="Node ID">
        <code>{{ detail.nodeid }}</code>
      </el-descriptions-item>
      <el-descriptions-item label="所属目录">
        <code>{{ detail.dirPath }}</code>
      </el-descriptions-item>
      <el-descriptions-item label="所属文件">
        <code>{{ detail.fileLabel }}</code>
      </el-descriptions-item>
    </el-descriptions>
    <div v-else class="empty-hint">请点击左侧用例树中的用例查看详细信息</div>
  </div>
</template>

<style scoped>
.case-detail-tab {
  flex: 1;
  padding: 20px;
  overflow-y: auto;
}

.case-detail-card code {
  color: var(--el-color-success);
  font-size: 0.82rem;
}

.description-text {
  white-space: pre-wrap;
  line-height: 1.6;
}

.empty-hint {
  color: var(--gh-text-secondary);
  text-align: center;
  padding-top: 60px;
}
</style>
