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
  // Grid layout imports ESM and its resize handles use require. Share DraggableCore.
  resolve: {
    alias: [{ find: /^react-draggable$/, replacement: fileURLToPath(import.meta.resolve('react-draggable')) }],
  },
  build: {
    cssMinify: 'lightningcss',
    chunkSizeWarningLimit: 600,
    rolldownOptions: {
      output: {
        manualChunks(id) {
          if (/[\\/]src[\\/](apiClient|dashboardFilterPresentation|dashboardMetricValue|dashboardWidgetModel|dashboardWidgetPresentation|fieldSemantics|fileDownload|metadataImpact|relationshipModel|relationshipValidation|useTableQueryResult)\.(ts|tsx)$/.test(id)) return 'app-shared';
          if (/[/\\]src[/\\](AssetOriginBadge|connectorModel|DependentViews|detailCsvExport|relationshipEvidenceApi|WorkspaceContextStrip)\.tsx?$/.test(id)) return 'workspace-shared';
          if (/[/\\]src[/\\](AiAssistantContextEvidence|AnalysisDefinitionPanel)\.tsx$/.test(id)) return 'web-agent-analysis';
          if (!id.includes('node_modules')) return undefined;
          // The shell needs the grid stylesheet and React DOM, not the grid or graph engines.
          if (id.endsWith('/react-grid-layout/css/styles.css')) return undefined;
          if (id.includes('/react-dom/') || id.includes('/scheduler/')) return 'vendor-dom';
          if (id.includes('/@xyflow/') || id.includes('/d3-') || id.includes('/zustand/')) return 'vendor-xyflow';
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
