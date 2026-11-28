import { createApp } from 'vue'
import './style.css'

const path = window.location.pathname.match(/^\/knowledge-bases(?:\/([^/]+))?\/?$/)
const page = path ? import('./knowledge-page.vue') : import('./app.vue')

page.then(({ default: app }) => {
  createApp(app, path ? { libraryId: path[1] ?? null } : null).mount('#app')
})
