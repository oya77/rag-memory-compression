import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'RAG_API_ORIGIN')
  const target = env.RAG_API_ORIGIN || 'http://127.0.0.1:8000'
  const proxy = { '/api': { target, changeOrigin: true } }

  return {
    plugins: [vue()],
    server: { proxy },
    preview: { proxy },
  }
})
