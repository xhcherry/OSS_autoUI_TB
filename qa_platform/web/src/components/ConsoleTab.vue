<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { ElMessageBox } from 'element-plus';
import { useTaskStore } from '../stores/task';

const taskStore = useTaskStore();
const terminalRef = ref<HTMLElement>();

// 日志追加后自动滚动到底部
watch(
  () => taskStore.logs,
  async () => {
    await nextTick();
    if (terminalRef.value) terminalRef.value.scrollTop = terminalRef.value.scrollHeight;
  },
);

async function cancelTask() {
  try {
    await ElMessageBox.confirm(`确定要强制取消任务 [${taskStore.currentTaskId}] 吗？`, '取消任务', {
      type: 'warning',
    });
    await taskStore.cancelCurrentTask();
  } catch {
    // 用户取消确认框
  }
}
</script>

<template>
  <div class="console-tab">
    <div class="terminal-toolbar">
      <div>
        <span>当前任务 ID: <strong class="task-id">{{ taskStore.currentTaskId || '无' }}</strong></span>
        <el-tag size="small" :type="taskStore.running ? 'primary' : 'info'" style="margin-left: 12px">
          {{ taskStore.status }}
        </el-tag>
      </div>
      <el-button v-if="taskStore.running" type="danger" size="small" @click="cancelTask">⏹ 中止任务</el-button>
    </div>
    <pre ref="terminalRef" class="terminal-window">{{ taskStore.logs }}</pre>
  </div>
</template>

<style scoped>
.console-tab {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.terminal-toolbar {
  height: 44px;
  background: var(--gh-surface);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 20px;
  border-bottom: 1px solid var(--gh-border);
  font-size: 0.93rem;
  flex-shrink: 0;
}

.task-id {
  color: var(--el-color-primary);
}
</style>
