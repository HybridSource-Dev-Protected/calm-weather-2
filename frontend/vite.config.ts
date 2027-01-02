import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'react-vendor': ['react', 'react-dom'],
          'map-vendor': ['leaflet', 'react-leaflet'],
          'chart-vendor': ['recharts'],
          'query-vendor': ['@tanstack/react-query'],
          'ui-vendor': ['zustand', 'clsx', 'lucide-react'],
        },
      },
    },
    chunkSizeWarningLimit: 600,
  },
  server: {
    proxy: {
      '/api/': {
        target: 'http://localhost',
        changeOrigin: true,
      },
      '/static/': {
        target: 'http://localhost',
        changeOrigin: true,
      },
    },
  },
});
