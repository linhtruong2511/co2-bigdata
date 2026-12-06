import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

export default defineConfig({
  base: '/co2/',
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
    hmr: {
      clientPort: 80,
      path: '/co2/',
    },
    proxy: {
      '/api/co2': {
        target: 'http://localhost',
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
