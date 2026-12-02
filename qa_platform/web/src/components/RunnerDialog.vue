<script setup lang="ts">
import { ref } from 'vue';

const visible = defineModel<boolean>({ required: true });
const emit = defineEmits<{
  submit: [params: { targets: string; workers: string; reruns: string; notify: boolean }];
}>();

const targets = ref('tests/');
const workers = ref(2);
const reruns = ref(1);
const notify = ref(true);

function submit() {
  visible.value = false;
  emit('submit', {
    targets: targets.value.trim() || 'tests/',
    workers: String(workers.value),
    reruns: String(reruns.value),
    notify: notify.value,
  });
}
</script>

<template>
  <el-dialog v-model="visible" title="🚀 发起 Runner CI 全量回归测试" width="560px">
    <el-form label-position="top">
      <el-form-item label="回归目标目录">
        <el-input v-model="targets" placeholder="tests/" />
      </el-form-item>
      <el-form-item label="并发进程数 (Workers)">
        <el-input-number v-model="workers" :min="1" :max="8" />
      </el-form-item>
      <el-form-item label="失败重试次数 (Reruns)">
        <el-input-number v-model="reruns" :min="0" :max="3" />
      </el-form-item>
      <el-form-item>
        <el-checkbox v-model="notify">开启企微群机器人通知</el-checkbox>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" @click="submit">确认发起全量回归</el-button>
    </template>
  </el-dialog>
</template>
