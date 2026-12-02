<script setup lang="ts">
import { computed } from 'vue';
import { ElMessage } from 'element-plus';
import { useRoute, useRouter } from 'vue-router';
import { useAppStore } from '../stores/app';
import { WORKSPACES, workspaceOf } from '../app/workspaces';

const appStore = useAppStore();
const route = useRoute();
const router = useRouter();

// Flask 托管的平台资源（非 Vite 构建产物），保持运行时绝对路径
const avatarUrl = '/assets/灵骐.png';

const activeWorkspace = computed(() => workspaceOf(route.path).route);

function onWorkspaceSelect(target: string) {
  if (target !== activeWorkspace.value) void router.push(target);
}

function onEnvChange(env: string) {
  appStore.setEnv(env);
  const label = appStore.envs.find((e) => e.key === env)?.label || env;
  ElMessage.info(`已切换测试环境: ${label}`);
}
</script>

<template>
  <header class="header-navbar">
    <div class="logo-area">
      <img class="logo-avatar" :src="avatarUrl" alt="avatar" @error="($event.target as HTMLImageElement).style.display = 'none'">
      <span class="logo-title">研三灵骐测试平台</span>
      <el-tag size="small" effect="plain" class="logo-tag">AI-Native TEST</el-tag>
    </div>

    <div class="workspace-switch" role="tablist" aria-label="一级工作区">
      <button
        v-for="item in WORKSPACES"
        :key="item.key"
        type="button"
        role="tab"
        class="workspace-pill"
        :class="{ active: item.route === activeWorkspace }"
        :aria-selected="item.route === activeWorkspace"
        :title="item.label"
        @click="onWorkspaceSelect(item.route)"
      >
        <svg v-if="item.icon === 'graph'" class="pill-icon" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M4 8 L11 4 M4 8 L11 12 M11 4 L11 12" stroke="currentColor" stroke-width="1.3" fill="none" />
          <circle cx="3.5" cy="8" r="2" fill="currentColor" />
          <circle cx="12" cy="4" r="1.8" fill="currentColor" />
          <circle cx="12" cy="12" r="1.8" fill="currentColor" />
        </svg>
        <svg v-else class="pill-icon" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M2 4h9M2 8h9M2 12h9" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" />
          <circle cx="13.5" cy="4" r="1" fill="currentColor" />
          <circle cx="13.5" cy="8" r="1" fill="currentColor" />
          <circle cx="13.5" cy="12" r="1" fill="currentColor" />
        </svg>
        <span>{{ item.label }}</span>
      </button>
    </div>

    <div class="nav-actions">
      <el-select
        :model-value="appStore.currentEnv"
        size="small"
        style="width: 160px"
        title="切换测试环境"
        @change="onEnvChange"
      >
        <el-option v-for="e in appStore.envs" :key="e.key" :value="e.key" :label="e.label" />
      </el-select>
      <el-tooltip :content="appStore.theme === 'dark' ? '切换到亮色主题' : '切换到暗色主题'" placement="bottom">
        <el-switch
          :model-value="appStore.theme === 'dark'"
          inline-prompt
          active-text="暗"
          inactive-text="亮"
          @change="appStore.toggleTheme()"
        />
      </el-tooltip>
    </div>
  </header>
</template>

<style scoped>
.header-navbar {
  height: 60px;
  background: var(--gh-surface);
  border-bottom: 1px solid var(--gh-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 0 24px;
  flex-shrink: 0;
}

.logo-area {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.logo-avatar {
  width: 38px;
  height: 38px;
  border-radius: 50%;
  object-fit: cover;
  border: 2px solid var(--gh-accent);
}

.logo-title {
  display: inline-flex;
  align-items: center;
  line-height: 1;
  font-size: 1.15rem;
  font-weight: 700;
  letter-spacing: 0.5px;
  white-space: nowrap;
}

.workspace-switch {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 999px;
  background: var(--el-fill-color-light);
  flex-shrink: 0;
}

.workspace-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 16px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--el-text-color-regular);
  font-size: 14px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.2s ease, color 0.2s ease, box-shadow 0.2s ease;
}

.workspace-pill:hover {
  color: var(--el-color-primary);
}

.workspace-pill:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}

.workspace-pill.active {
  background: var(--el-color-primary);
  color: #fff;
  font-weight: 600;
  box-shadow: 0 2px 8px rgba(64, 158, 255, 0.28);
}

.workspace-pill.active:hover {
  color: #fff;
}

.pill-icon {
  width: 14px;
  height: 14px;
  flex-shrink: 0;
}

.nav-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  flex-shrink: 0;
}

@media (max-width: 1180px) {
  .logo-tag,
  .logo-title {
    display: none;
  }

  .header-navbar {
    gap: 12px;
  }
}
</style>
