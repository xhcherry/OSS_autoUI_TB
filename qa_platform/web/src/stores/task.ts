import { defineStore } from 'pinia';
import { ElMessage } from 'element-plus';
import { apiRequest } from '../api/client';
import type { ExecType, TaskLogChunk, TaskRecord } from '../types';

const POLL_INTERVAL = 800;

/** 任务执行状态：提交、日志轮询、取消、历史记录 */
export const useTaskStore = defineStore('task', {
  state: () => ({
    currentTaskId: '',
    status: '空闲',
    logs: '等待触发测试任务...',
    running: false,
    history: [] as TaskRecord[],
    _logOffset: 0,
    _pollTimer: 0 as unknown as ReturnType<typeof setInterval> | null,
  }),
  actions: {
    async startTask(execType: ExecType, targets: string[], extraParams: Record<string, string> = {}, env = '') {
      if (targets.length === 0) {
        ElMessage.error('请先勾选需要运行的测试用例！');
        return;
      }
      try {
        const res = await apiRequest<{ task_id: string }>('/api/tasks/run', {
          method: 'POST',
          body: { exec_type: execType, targets, extra_params: extraParams, env },
        });
        this.currentTaskId = res.data.task_id;
        this.status = '运行中';
        this.running = true;
        this._logOffset = 0;
        // 把运行目标固化进控制台开头：任务结束后仍可回看本次跑了哪些用例
        const targetList = targets.length <= 30
          ? targets.map((t) => `  - ${t}`).join('\n')
          : `  (共 ${targets.length} 项，数量较多不逐条列出)`;
        this.logs = (
          `=== 提交任务成功 [${this.currentTaskId}] (${execType} 模式, 环境: ${env || 'vs2'}) ===\n`
          + `运行目标 (${targets.length} 项):\n${targetList}\n\n`
        );
        this._startPolling();
      } catch (e) {
        ElMessage.error(`提交任务失败: ${(e as Error).message}`);
      }
    },

    _startPolling() {
      this._stopPolling();
      this._pollTimer = setInterval(() => void this._pollLog(), POLL_INTERVAL);
    },

    _stopPolling() {
      if (this._pollTimer) {
        clearInterval(this._pollTimer);
        this._pollTimer = null;
      }
    },

    async _pollLog() {
      if (!this.currentTaskId) return;
      try {
        const res = await apiRequest<TaskLogChunk>(
          `/api/tasks/${this.currentTaskId}/log?offset=${this._logOffset}`,
        );
        const { content, next_offset, finished, status } = res.data;
        if (content) {
          this.logs += content;
          this._logOffset = next_offset;
        }
        if (status) this.status = status;
        if (finished) {
          this._stopPolling();
          this.running = false;
          this.logs += `\n\n=== 任务终结 [状态: ${status}] ===\n`;
          void this.loadHistory();
        }
      } catch (e) {
        console.error('轮询日志异常:', e);
      }
    },

    async cancelCurrentTask() {
      if (!this.currentTaskId) return;
      try {
        await apiRequest(`/api/tasks/${this.currentTaskId}/cancel`, { method: 'POST' });
        ElMessage.info('已发送取消信号');
      } catch (e) {
        ElMessage.error(`取消失败: ${(e as Error).message}`);
      }
    },

    async loadHistory() {
      try {
        const res = await apiRequest<TaskRecord[]>('/api/tasks?limit=20');
        this.history = res.data || [];
      } catch (e) {
        console.error('加载历史记录失败:', e);
      }
    },
  },
});
