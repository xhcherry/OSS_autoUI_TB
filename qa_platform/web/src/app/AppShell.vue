<script setup lang="ts">
import { onMounted } from 'vue';
import AppHeader from '../components/AppHeader.vue';
import { useAppStore } from '../stores/app';

const appStore = useAppStore();

onMounted(() => {
  appStore.initTheme();
  appStore.initRunOptions();
  void appStore.initEnvs();
});
</script>

<template>
  <div class="app-container">
    <AppHeader />
    <div class="workspace-host">
      <router-view />
    </div>
  </div>
</template>

<style scoped>
.app-container {
  display: flex;
  flex-direction: column;
  height: 100vh;
}

.workspace-host {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
