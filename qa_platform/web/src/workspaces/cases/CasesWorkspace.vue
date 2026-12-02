<script setup lang="ts">
import { ref, watch } from 'vue';
import { ElMessage } from 'element-plus';
import { useAppStore, MAX_RUN_WORKERS, MAX_RUN_RERUNS } from '../../stores/app';
import { useTaskStore } from '../../stores/task';
import WorkspaceFrame from '../../app/WorkspaceFrame.vue';
import CaseTree from '../../components/CaseTree.vue';
import ConsoleTab from '../../components/ConsoleTab.vue';
import ReportTab from '../../components/ReportTab.vue';
import HistoryTab from '../../components/HistoryTab.vue';
import CaseDetailTab from '../../components/CaseDetailTab.vue';
import type { TreeNode } from '../../types';

const appStore = useAppStore();
const taskStore = useTaskStore();

const caseTreeRef = ref<InstanceType<typeof CaseTree>>();

// 直调调试运行开关透传后端（字符串布尔，executor 据此拼 addopts 与注入子进程环境变量）
function directExtraParams(): Record<string, string> {
  const o = appStore.runOptions;
  return {
    headless: String(o.headless),
    wecom_notify: String(o.wecomNotify),
    workers: String(o.workers),
    reruns: String(o.reruns),
  };
}

// 清空输入框时 el-input-number 给出 undefined/null，回落到 1（不并发）
function onWorkersChange(value: number | undefined | null) {
  if (!value) appStore.runOptions.workers = 1;
  appStore.saveRunOptions();
}

// 清空输入框时回落到 0（不重跑）
function onRerunsChange(value: number | undefined | null) {
  if (!value) appStore.runOptions.reruns = 0;
  appStore.saveRunOptions();
}

function runSelected() {
  const ids = caseTreeRef.value?.getSelectedNodeIds() ?? [];
  if (ids.length === 0) {
    ElMessage.error('请先在左侧用例树勾选需要运行的用例！');
    return;
  }
  appStore.activeTab = 'console';
  taskStore.startTask('DIRECT', ids, directExtraParams(), appStore.currentEnv);
}

// 按优先级一键执行：跑该优先级全部用例，不受勾选影响，运行开关同样生效
function runByPriority(command: string | number | object) {
  const priority = String(command);
  const ids = caseTreeRef.value?.getPriorityNodeIds([priority]) ?? [];
  if (ids.length === 0) {
    ElMessage.error(`当前用例树中没有 ${priority.toUpperCase()} 优先级的用例！`);
    return;
  }
  appStore.activeTab = 'console';
  taskStore.startTask('DIRECT', ids, directExtraParams(), appStore.currentEnv);
}

function runFile(file: TreeNode) {
  appStore.activeTab = 'console';
  taskStore.startTask('DIRECT', [file.id], directExtraParams(), appStore.currentEnv);
}

watch(() => appStore.activeTab, (tab) => {
  if (tab === 'history') void taskStore.loadHistory();
});

// 任务结束后刷新用例树
watch(() => taskStore.running, (running, wasRunning) => {
  if (wasRunning && !running) void caseTreeRef.value?.reload();
});
</script>

<template>
  <div class="cases-workspace">
    <WorkspaceFrame>
      <template #sidebar>
        <CaseTree ref="caseTreeRef" @run-file="runFile" />
      </template>

      <section class="content-workspace">
        <el-tabs v-model="appStore.activeTab" class="workspace-tabs">
          <el-tab-pane label="实时控制台" name="console">
            <ConsoleTab />
          </el-tab-pane>
          <el-tab-pane label="Allure 报告" name="report" lazy>
            <ReportTab v-if="appStore.activeTab === 'report'" />
          </el-tab-pane>
          <el-tab-pane label="运行历史" name="history" lazy>
            <HistoryTab />
          </el-tab-pane>
          <el-tab-pane label="用例详情" name="caseDetail" lazy>
            <CaseDetailTab />
          </el-tab-pane>
        </el-tabs>

        <div class="cases-toolbar">
          <div class="run-options">
            <el-tooltip content="无头模式：不弹浏览器窗口，服务器无人值守运行时开启（默认有头便于观察）" placement="bottom">
              <div class="run-option">
                <span>无头</span>
                <el-switch v-model="appStore.runOptions.headless" size="small" @change="appStore.saveRunOptions()" />
              </div>
            </el-tooltip>
            <el-tooltip content="运行结束推送企业微信群机器人测试摘要（默认关闭，不打扰群）" placement="bottom">
              <div class="run-option">
                <span>推送</span>
                <el-switch v-model="appStore.runOptions.wecomNotify" size="small" @change="appStore.saveRunOptions()" />
              </div>
            </el-tooltip>
            <el-tooltip content="并发进程数：1 为不并发；开并发时建议同时开启无头，并避开同一条测试数据和机构全局开关" placement="bottom">
              <div class="run-option">
                <span>并发</span>
                <el-input-number
                  v-model="appStore.runOptions.workers"
                  :min="1"
                  :max="MAX_RUN_WORKERS"
                  :step="1"
                  step-strictly
                  size="small"
                  controls-position="right"
                  class="num-input"
                  @change="onWorkersChange"
                />
              </div>
            </el-tooltip>
            <el-tooltip content="失败自动重跑次数（pytest-rerunfailures）：0 为不重跑，用于过滤偶发失败" placement="bottom">
              <div class="run-option">
                <span>重跑</span>
                <el-input-number
                  v-model="appStore.runOptions.reruns"
                  :min="0"
                  :max="MAX_RUN_RERUNS"
                  :step="1"
                  step-strictly
                  size="small"
                  controls-position="right"
                  class="num-input"
                  @change="onRerunsChange"
                />
              </div>
            </el-tooltip>
          </div>
          <el-button type="success" size="small" @click="runSelected">运行选中用例</el-button>
          <el-dropdown trigger="click" @command="runByPriority">
            <el-button
              type="primary"
              plain
              size="small"
              title="按优先级一键运行该级别全部用例（不受勾选影响），无头/并发等运行开关同样生效"
            >按优先级执行 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="p0">P0</el-dropdown-item>
                <el-dropdown-item command="p1">P1</el-dropdown-item>
                <el-dropdown-item command="p2">P2</el-dropdown-item>
                <el-dropdown-item command="p3">P3</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </section>
    </WorkspaceFrame>
  </div>
</template>

<style scoped>
.cases-workspace {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.content-workspace {
  flex: 1;
  min-height: 0;
  position: relative;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.workspace-tabs {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.workspace-tabs :deep(.el-tabs__header) {
  margin: 0;
  background: var(--gh-surface);
  padding: 0 700px 0 16px;
  border-bottom: 1px solid var(--gh-border);
}

.workspace-tabs :deep(.el-tabs__item) {
  font-size: var(--app-text-md);
  height: 46px;
  line-height: 46px;
}

.workspace-tabs :deep(.el-tabs__content),
.workspace-tabs :deep(.el-tab-pane) {
  flex: 1;
  height: 100%;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

/* 运行控件与二级导航同一行，靠 1px 竖线分区，不另起一行 */
.cases-toolbar {
  position: absolute;
  top: 0;
  right: 16px;
  z-index: 4;
  height: 46px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding-left: 12px;
  background: var(--gh-surface);
  border-left: 1px solid var(--gh-border);
}

.run-options {
  display: flex;
  align-items: center;
  gap: 10px;
}

.run-option {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: var(--app-text-xs);
  color: var(--gh-text-secondary);
  white-space: nowrap;
}

.num-input {
  width: 72px;
}
</style>
