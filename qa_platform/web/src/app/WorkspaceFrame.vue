<script setup lang="ts">
import { ref } from 'vue';

/** 两个一级 Workspace 共用的骨架：可拖拽侧栏 + 分隔条 + 内容区 */
const STORAGE_KEY = 'workspaceSidebarWidth';
const sidebarWidth = ref(
  parseInt(localStorage.getItem(STORAGE_KEY) || '0', 10) || 280,
);

function startResize(e: MouseEvent) {
  const startX = e.clientX;
  const startWidth = sidebarWidth.value;
  const onMove = (ev: MouseEvent) => {
    sidebarWidth.value = Math.min(560, Math.max(220, startWidth + ev.clientX - startX));
  };
  const onUp = () => {
    localStorage.setItem(STORAGE_KEY, String(sidebarWidth.value));
    document.removeEventListener('mousemove', onMove);
    document.removeEventListener('mouseup', onUp);
  };
  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp);
  e.preventDefault();
}
</script>

<template>
  <div class="workspace-frame">
    <aside class="frame-sidebar" :style="{ width: sidebarWidth + 'px' }">
      <div class="frame-sidebar-inner">
        <slot name="sidebar" />
      </div>
    </aside>
    <div
      class="frame-resizer"
      title="拖拽调整侧栏宽度"
      @mousedown="startResize"
    />
    <section class="frame-content">
      <slot />
    </section>
  </div>
</template>

<style scoped>
.workspace-frame {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
  background: var(--gh-bg);
}

.frame-sidebar {
  flex-shrink: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--gh-surface);
  border-right: 1px solid var(--gh-border);
}

.frame-sidebar-inner {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  overflow: hidden;
}

.frame-resizer {
  width: 5px;
  flex-shrink: 0;
  cursor: col-resize;
  background: var(--gh-surface);
  border-right: 1px solid var(--gh-border);
  transition: background-color 0.2s ease;
}

.frame-resizer:hover {
  background: var(--gh-accent);
}

.frame-content {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
