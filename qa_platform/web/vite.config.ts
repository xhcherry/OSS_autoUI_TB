import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      // 开发模式将 API 与平台资源代理到 Flask
      '/api': 'http://127.0.0.1:5000',
      '/assets': 'http://127.0.0.1:5000',
    },
  },
  build: {
    outDir: 'dist',
    // 避免与 Flask 的 /assets 路由（项目头像等资源）冲突
    assetsDir: 'static',
  },
});
