import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const proxy = Object.fromEntries([
  ['knowledge', 8000],
  ['inbox', 8001],
  ['scope', 8002],
].map(([name, port]) => [
  '/api/' + name,
  {
    target: 'http://127.0.0.1:' + (port + Number(process.env.AI_TECH_PORT_OFFSET || 0)),
    changeOrigin: true,
    rewrite: (path) => path.replace('/api/' + name, ''),
  },
]))

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy },
  preview: { port: 5173, strictPort: true, proxy },
})
