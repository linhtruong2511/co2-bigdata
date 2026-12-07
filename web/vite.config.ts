import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

export default defineConfig({
  base: '/',
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    port: 5173,
    host: true,
    strictPort: true,
    // Dev: gọi `python -m co2.api` (mặc định 127.0.0.1:8000) qua proxy, cùng origin nên không cần CORS.
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY_TARGET ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('maplibre-gl')) return 'vendor-maplibre';
          if (id.includes('@deck.gl') || id.includes('@vis.gl')) return 'vendor-deckgl';
          if (id.includes('echarts') || id.includes('zrender')) return 'vendor-echarts';
          if (id.includes('lucide-react') || id.includes('zustand') || id.includes('axios')) return 'vendor-ui';
        },
      },
    },
  },
});
