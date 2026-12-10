import userPreferenceDefaults from '../../config/user_preferences_defaults.json';
import type {
  DashboardDataPayload,
  ThemePaletteConfig,
  UserPreferencesConfig,
} from './types';
import { removeWorkspaceStorage, writeWorkspaceStorage } from './workspaceClient';
export type ThemeEditorDraft = {
  editorMode: 'create' | 'edit';
  originalKey?: string;
  themeKey: string;
  name: string;
  mode: 'light' | 'dark';
  tokens: Record<string, string>;
};
export const DEFAULT_USER_PREFERENCES: UserPreferencesConfig = userPreferenceDefaults;
export const THEME_TOKEN_LABELS: Array<{ key: string; label: string; hint: string }> = [
  { key: 'primary', label: '主按钮', hint: '保存、导入、当前操作' },
  { key: 'primaryHover', label: '主按钮悬停', hint: '按钮 hover 和深强调' },
  { key: 'selected', label: '选中底色', hint: '标签、当前项、浅强调' },
  { key: 'soft', label: '浅提示底色', hint: '提示块、弱背景' },
  { key: 'bg', label: '页面背景', hint: '画布外整体底色' },
  { key: 'surface', label: '卡片背景', hint: '主要面板和组件' },
  { key: 'panel', label: '次级面板', hint: '输入区、表头、侧栏面板' },
  { key: 'border', label: '边框', hint: '卡片和输入框分割线' },
  { key: 'text', label: '正文文字', hint: '标题和主要文字' },
  { key: 'muted', label: '辅助文字', hint: '说明、备注、弱信息' },
  { key: 'railTop', label: '左栏顶部', hint: '左侧栏渐变起点' },
  { key: 'railMid', label: '左栏中部', hint: '左侧栏默认按钮底色' },
  { key: 'railBottom', label: '左栏底部', hint: '左侧栏渐变终点' },
  { key: 'railActive', label: '左栏选中', hint: '左侧栏当前按钮' },
];
export const THEME_HEX_RE = /^#[0-9A-Fa-f]{6}$/;
export function getUserPreferences(payload?: DashboardDataPayload | null): UserPreferencesConfig {
  return {
    ...DEFAULT_USER_PREFERENCES,
    ...(payload?.config.preferences ?? {}),
  };
}
export function normalizeThemeHex(value: string): string {
  const next = value.trim();
  return THEME_HEX_RE.test(next) ? next.toUpperCase() : next;
}
export function themeIsSystem(theme: ThemePaletteConfig): boolean {
  return (theme.createdBy ?? 'system') === 'system';
}
function makeCustomThemeKey(): string {
  return `custom-${Date.now().toString(36)}`;
}
export function makeThemeDraft(base: ThemePaletteConfig | null, editorMode: ThemeEditorDraft['editorMode']): ThemeEditorDraft {
  const tokens = { ...(base?.tokens ?? {}) };
  return {
    editorMode,
    originalKey: editorMode === 'edit' ? base?.themeKey : undefined,
    themeKey: editorMode === 'edit' && base ? base.themeKey : makeCustomThemeKey(),
    name: editorMode === 'edit' && base ? base.name : `${base?.name ?? '新主题'} - 自定义`,
    mode: base?.mode === 'dark' ? 'dark' : 'light',
    tokens,
  };
}
export function validateThemeDraft(draft: ThemeEditorDraft): string | null {
  if (!/^[A-Za-z0-9_-]{2,40}$/.test(draft.themeKey.trim())) return '主题键只能包含字母、数字、下划线或短横线，长度 2-40';
  if (!draft.name.trim()) return '请输入主题名称';
  const missing = THEME_TOKEN_LABELS.filter((item) => !THEME_HEX_RE.test(String(draft.tokens[item.key] ?? '')));
  if (missing.length) return `请补齐正确色值：${missing.map((item) => item.label).join('、')}`;
  return null;
}
export function resolveThemePalette(payload: DashboardDataPayload | null, preferences: UserPreferencesConfig): ThemePaletteConfig | null {
  const palettes = payload?.config.themePalettes ?? [];
  return palettes.find((theme) => theme.themeKey === preferences.themeKey)
    ?? palettes.find((theme) => theme.themeKey === DEFAULT_USER_PREFERENCES.themeKey)
    ?? palettes[0]
    ?? null;
}
export function cacheThemeBootstrap(theme: ThemePaletteConfig | null): void {
  if (theme) writeWorkspaceStorage('biThemeBootstrap', JSON.stringify(theme));
  else removeWorkspaceStorage('biThemeBootstrap');
}

declare global {
  interface Window {
    applyAbcdThemePalette?(theme: ThemePaletteConfig | null): void;
  }
}

export function applyThemePalette(theme: ThemePaletteConfig | null): void {
  window.applyAbcdThemePalette?.(theme);
}
