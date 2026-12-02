<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiRequest } from '../api/client';
import type { ReportItem } from '../types';

const reports = ref<ReportItem[]>([]);
const activeDirName = ref('');
const iframeSrc = ref('');
const error = ref('');

/** 无报告时的占位页：用 srcdoc 渲染（继承页面 UTF-8，避免 data: URL 缺 charset 导致中文乱码） */
const EMPTY_HTML =
  '<div style="padding:40px;text-align:center;color:#666;font-family:sans-serif;">' +
  '<h3>暂无报告</h3><p>请先运行测试任务，报告将在任务完成后自动生成。</p></div>';
const showEmpty = ref(false);

async function loadReports() {
  try {
    const res = await apiRequest<ReportItem[]>('/api/reports/list');
    reports.value = res.data || [];
    // 默认加载最新报告
    if (reports.value.length > 0) {
      selectReport(reports.value[0].dir_name);
    } else {
      showEmpty.value = true;
    }
  } catch (e) {
    error.value = `加载失败: ${(e as Error).message}`;
  }
}

function selectReport(dirName: string) {
  activeDirName.value = dirName;
  showEmpty.value = false;
  iframeSrc.value = `/api/reports/${dirName}/index.html`;
}

onMounted(loadReports);
</script>

<template>
  <div class="report-layout">
    <div class="report-sidebar">
      <div class="report-sidebar-header">📂 历史报告列表</div>
      <div class="report-list">
        <div v-if="error" class="report-error">{{ error }}</div>
        <div v-else-if="reports.length === 0" class="report-empty">暂无历史报告</div>
        <div
          v-for="r in reports"
          v-else
          :key="r.dir_name"
          class="report-list-item"
          :class="{ active: activeDirName === r.dir_name }"
          @click="selectReport(r.dir_name)"
        >
          {{ r.label }}
        </div>
      </div>
    </div>
    <div class="report-preview">
      <iframe v-if="showEmpty" class="report-iframe" :srcdoc="EMPTY_HTML"></iframe>
      <iframe v-else class="report-iframe" :src="iframeSrc || 'about:blank'"></iframe>
    </div>
  </div>
</template>

<style scoped>
.report-layout {
  display: flex;
  height: 100%;
  overflow: hidden;
}

.report-sidebar {
  width: 240px;
  min-width: 200px;
  background: var(--gh-surface);
  border-right: 1px solid var(--gh-border);
  display: flex;
  flex-direction: column;
}

.report-sidebar-header {
  padding: 12px 14px;
  font-weight: 600;
  font-size: 0.93rem;
  border-bottom: 1px solid var(--gh-border);
}

.report-list {
  flex: 1;
  overflow-y: auto;
  padding: 6px;
}

.report-list-item {
  padding: 9px 12px;
  font-size: 0.88rem;
  cursor: pointer;
  border-radius: 6px;
  color: var(--gh-text-secondary);
  font-family: 'Cascadia Code', Consolas, monospace;
  word-break: break-all;
  margin-bottom: 2px;
  transition: all 0.2s ease;
}

.report-list-item:hover {
  background: var(--gh-hover);
  color: var(--gh-text);
}

.report-list-item.active {
  background: var(--gh-active);
  color: var(--gh-accent);
  font-weight: 600;
}

.report-empty,
.report-error {
  padding: 12px;
  text-align: center;
  color: var(--gh-text-secondary);
}

.report-error {
  color: var(--el-color-danger);
}

.report-preview {
  flex: 1;
  overflow: hidden;
}
</style>
