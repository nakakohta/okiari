<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'

const saveFailure = ref(false)
function showSaveFailure() { saveFailure.value = true }
onMounted(() => window.addEventListener('okiari-save-failed', showSaveFailure))
onUnmounted(() => window.removeEventListener('okiari-save-failed', showSaveFailure))
</script>

<template>
  <RouterView />
  <aside v-if="saveFailure" class="save-notice" role="alert">
    入力を保存できませんでした。最新の内容を確認し、必要に応じて入力し直してください。
    <button type="button" @click="saveFailure = false">閉じる</button>
  </aside>
</template>
<style>
.save-notice {
  position: fixed;
  z-index: 150;
  bottom: 1rem;
  inset-inline: 1rem;
  margin-inline: auto;
  max-width: 38rem;
  padding: .8rem 1rem;
  background: #fee2e2;
  color: #7f1d1d;
  border: 1px solid #fca5a5;
  border-radius: .5rem;
}
/* 画面全体の一番シンプルな共通スタイル */
html, body {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
  font-family: sans-serif;
  background-color: #f3f4f6;
  color: #333;
}

*, *:before, *:after {
  box-sizing: inherit; /* 要素の幅や高さの計算を狂わせない設定 */
}

/* アシスト設定 */
.layout {
  display: flex;
  min-height: 100vh;
  width: 100%;
}
</style>
