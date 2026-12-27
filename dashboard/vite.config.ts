import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

const port = Number(process.env.AGENTTRUST_API_PORT ?? 8000)
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid AGENTTRUST_API_PORT')
const proxy = { '/api': { target: `http://127.0.0.1:${port}`, rewrite: (path: string) => path.replace(/^\/api/, '') } }
export default defineConfig({
  plugins: [react(), tailwind()],
  server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, proxy },
})
