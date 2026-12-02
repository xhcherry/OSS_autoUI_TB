<script setup lang="ts">
import { useAppStore } from '../stores/app';
import { useTaskStore } from '../stores/task';
import type { TaskRecord } from '../types';

const appStore = useAppStore();
const taskStore = useTaskStore();

function statusType(status: string): 'success' | 'danger' | 'info' {
  if (status === 'FINISHED') return 'success';
  if (status === 'RUNNING') return 'info';
  return 'danger';
}

function viewReport() {
  appStore.activeTab = 'report';
}
</script>

<template>
  <div class="history-tab">
    <el-table :data="taskStore.history" height="100%" style="width: 100%">
      <el-table-column prop="task_id" label="任务 ID" width="200">
        <template #default="{ row }">
          <code>{{ row.task_id }}</code>
        </template>
      </el-table-column>
      <el-table-column prop="exec_type" label="模式" width="100">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ row.exec_type }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="env" label="环境" width="90">
        <template #default="{ row }">
          <el-tag size="small" type="warning" effect="plain">{{ row.env || 'default' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="110">
        <template #default="{ row }: { row: TaskRecord }">
          <el-tag size="small" :type="statusType(row.status)">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="成功/总数" width="100">
        <template #default="{ row }">{{ row.passed_count }} / {{ row.total_count }}</template>
      </el-table-column>
      <el-table-column label="耗时 (s)" width="90">
        <template #default="{ row }">{{ row.duration }}</template>
      </el-table-column>
      <el-table-column prop="created_at" label="创建时间" min-width="160" />
      <el-table-column label="操作" width="100" fixed="right">
        <template #default>
          <el-button size="small" @click="viewReport">查看报告</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped>
.history-tab {
  flex: 1;
  padding: 16px 20px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
</style>
