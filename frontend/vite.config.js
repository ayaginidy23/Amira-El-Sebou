// Vite settings. Every /api request goes to the FastAPI backend on port 8000,
// so the browser sees one address and no CORS setup is needed.
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': 'http://localhost:8000' },
  },
})