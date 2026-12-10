/// <reference types="vite/client" />

declare module '*.css';

declare module 'echarts/lib/chart/*/install.js' {
  export function install(registers: unknown): void;
}

declare module 'echarts/lib/component/*/install.js' {
  export function install(registers: unknown): void;
}

declare module 'echarts/lib/renderer/installCanvasRenderer.js' {
  export function install(registers: unknown): void;
}
