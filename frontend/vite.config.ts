import { fileURLToPath } from 'node:url';
import { defineConfig, searchForWorkspaceRoot } from 'vite';
import react from '@vitejs/plugin-react';
import { renderInitialTheme } from './theme-template.mjs';

export default defineConfig({
  base: './',
  plugins: [
    react(),
    { name: 'abcd-initial-theme', transformIndexHtml: { order: 'pre', handler: renderInitialTheme } },
  ],
  build: {
    cssMinify: 'lightningcss',
    chunkSizeWarningLimit: 600,
    rolldownOptions: {
      output: {
        manualChunks(id) {
          if (/[\\/]src[\\/](apiClient|dashboardFilterPresentation|dashboardMetricValue|dashboardWidgetModel|dashboardWidgetPresentation|fieldSemantics|fileDownload|metadataImpact|relationshipModel|relationshipValidation|useTableQueryResult)\.(ts|tsx)$/.test(id)) return 'app-shared';
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('react-grid-layout') || id.includes('react-resizable')) return 'vendor-grid';
          if (id.includes('zrender')) return 'vendor-zrender';
          if (/[\\/]echarts[\\/]lib[\\/](chart[\\/](heatmap|scatter|treemap)|component[\\/]visualMap)[\\/]/.test(id)) return 'vendor-echarts-advanced';
          if (id.includes('echarts')) return 'vendor-echarts';
          if (id.includes('@douyinfe')) return 'vendor-semi';
          if (id.includes('react') || id.includes('react-dom') || id.includes('scheduler')) return 'vendor-react';
          return 'vendor';
        },
      },
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    fs: {
      allow: [
        searchForWorkspaceRoot(fileURLToPath(new URL('.', import.meta.url))),
        fileURLToPath(new URL('../config/user_preferences_defaults.json', import.meta.url)),
      ],
    },
    proxy: {
      '/api': 'http://127.0.0.1:8765',
    },
  },
});
