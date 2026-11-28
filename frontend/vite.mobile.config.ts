import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  root: 'mobile',
  base: './',
  publicDir: '../public',
  plugins: [react()],
  build: { outDir: '../dist-mobile', emptyOutDir: true },
  server: {
    port: 5173,
    strictPort: true,
    host: '127.0.0.1',
    proxy: { '/api/v1/sandbox': { target: 'http://127.0.0.1:8011', changeOrigin: true } },
  },
})
