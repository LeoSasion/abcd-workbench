import { useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconPlus } from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import {
  deleteThemePalette as deleteThemePaletteConfig,
  saveThemePalette,
} from './systemApi';
import {
  makeThemeDraft,
  normalizeThemeHex,
  THEME_HEX_RE,
  THEME_TOKEN_LABELS,
  themeIsSystem,
  validateThemeDraft,
} from './theme';
import type { ThemeEditorDraft } from './theme';
import type { DashboardDataPayload, ThemePaletteConfig } from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import type { WorkspaceRequestScope } from './workspaceClient';

type ThemeManagerProps = {
  requestScope: WorkspaceRequestScope | undefined;
  themePalettes: ThemePaletteConfig[];
  selectedThemeKey: string;
  savedThemeKey: string;
  inheritedThemeKey: string;
  inheritLabel: string;
  allowInherit?: boolean;
  manageThemeLibrary?: boolean;
  onSelectTheme: (themeKey: string) => void;
  onPayloadSaved: (data: DashboardDataPayload) => void;
};

export function ThemeManager({
  requestScope,
  themePalettes,
  selectedThemeKey,
  savedThemeKey,
  inheritedThemeKey,
  inheritLabel,
  allowInherit = true,
  manageThemeLibrary = true,
  onSelectTheme,
  onPayloadSaved,
}: ThemeManagerProps) {
  const [themeEditor, setThemeEditor] = useState<ThemeEditorDraft | null>(null);
  const [themeDeleteDialog, setThemeDeleteDialog] = useState<ThemePaletteConfig | null>(null);
  const [themeSaving, setThemeSaving] = useState(false);
  const { run } = useMetadataActionChannel(setThemeSaving);
  const effectiveThemeKey = selectedThemeKey || inheritedThemeKey;
  const selectedTheme = themePalettes.find((theme) => theme.themeKey === effectiveThemeKey)
    ?? themePalettes[0]
    ?? null;
  const inheritedTheme = themePalettes.find((theme) => theme.themeKey === inheritedThemeKey) ?? null;
  const themeDraftChanged = selectedThemeKey !== savedThemeKey;
  const themeOptions = [
    ...(allowInherit ? [{ label: `未选择（${inheritLabel}）`, value: '' }] : []),
    ...themePalettes.map((theme) => ({
    label: `${theme.name}${theme.mode === 'dark' ? ' · 深色' : ' · 亮色'}`,
    value: theme.themeKey,
    })),
  ];

  function submitThemePalette() {
    if (!themeEditor) return;
    const validationError = validateThemeDraft(themeEditor);
    if (validationError) {
      Toast.warning(validationError);
      return;
    }
    void run(
      requestScope,
      (options) => saveThemePalette({
        themeKey: themeEditor.themeKey.trim(),
        name: themeEditor.name.trim(),
        mode: themeEditor.mode,
        tokens: Object.fromEntries(
          THEME_TOKEN_LABELS.map((item) => [item.key, normalizeThemeHex(themeEditor.tokens[item.key] ?? '')]),
        ),
      }, options),
      (nextPayload) => {
        onPayloadSaved(nextPayload);
        setThemeEditor((current) => current === themeEditor ? null : current);
        Toast.success('主题配色已保存');
      },
      '保存主题失败',
      setThemeSaving,
    );
  }

  function deleteThemePalette(theme: ThemePaletteConfig) {
    if (themeIsSystem(theme)) {
      Toast.warning('系统内置主题不能删除，可以复制后再修改');
      return;
    }
    void run(
      requestScope,
      (options) => deleteThemePaletteConfig(theme.themeKey, options),
      (nextPayload) => {
        onPayloadSaved(nextPayload);
        if (themeEditor?.themeKey === theme.themeKey) setThemeEditor((current) => current === themeEditor ? null : current);
        setThemeDeleteDialog(null);
        Toast.success('主题配色已删除');
      },
      '删除主题失败',
      setThemeSaving,
    );
  }

  function requestDeleteThemePalette(theme: ThemePaletteConfig) {
    if (themeIsSystem(theme)) {
      Toast.warning('系统内置主题不能删除，可以复制后再修改');
      return;
    }
    setThemeDeleteDialog(theme);
  }

  return (
    <>
      <div className="settings-theme-row">
        <span>
          <strong>配色风格</strong>
          <em>
            {selectedThemeKey
              ? themeDraftChanged
                ? `正在预览：${selectedTheme?.name ?? selectedThemeKey}；保存本层设置后生效`
                : `本层已选择：${selectedTheme?.name ?? selectedThemeKey}`
              : allowInherit
                ? `${inheritLabel}：${inheritedTheme?.name ?? inheritedThemeKey}`
                : `系统默认：${inheritedTheme?.name ?? inheritedThemeKey}`}
          </em>
        </span>
        <Select
          className="theme-selector-control"
          value={allowInherit ? selectedThemeKey : effectiveThemeKey}
          optionList={themeOptions}
          onChange={(value) => onSelectTheme(String(value || ''))}
        />
      </div>
      <div className="theme-manager">
        <div className="theme-manager-head">
          <span>
            <strong>主题库</strong>
            <em>
              {manageThemeLibrary
                ? '内置主题可复制，自定义主题可编辑和删除。新增主题会保存到当前沙盒。'
                : '当前层级使用内置主题；自定义主题请在沙盒设置中维护。'}
            </em>
          </span>
          {manageThemeLibrary && (
            <Button
              className="theme-create-button"
              size="small"
              icon={<IconPlus />}
              onClick={() => setThemeEditor(makeThemeDraft(selectedTheme, 'create'))}
            >
              新建自定义主题
            </Button>
          )}
        </div>
        <div className="theme-card-grid">
          {themePalettes.map((theme) => (
            <article className={`theme-card ${theme.themeKey === effectiveThemeKey ? 'active' : ''}`} key={theme.themeKey}>
              <button
                className="theme-card-preview"
                type="button"
                onClick={() => onSelectTheme(theme.themeKey)}
                aria-label={`选择主题 ${theme.name}`}
              >
                <span className="theme-preview-rail" style={{ background: `linear-gradient(180deg, ${theme.tokens.railTop}, ${theme.tokens.railBottom})` }}>
                  <i style={{ background: theme.tokens.railActive }} />
                </span>
                <span className="theme-preview-body" style={{ background: theme.tokens.bg }}>
                  <i style={{ background: theme.tokens.surface, borderColor: theme.tokens.border }} />
                  <i style={{ background: theme.tokens.selected, borderColor: theme.tokens.primary }} />
                  <i style={{ background: theme.tokens.primary }} />
                </span>
              </button>
              <div className="theme-card-meta">
                <span>
                  <strong>{theme.name}</strong>
                  <em>{theme.mode === 'dark' ? '深色' : '亮色'} · {themeIsSystem(theme) ? '内置' : '自定义'}</em>
                </span>
                {theme.themeKey === effectiveThemeKey && (
                  <Tag className="bi-info-tag" size="small">
                    {selectedThemeKey ? '本层' : allowInherit ? '继承' : '默认'}
                  </Tag>
                )}
              </div>
              {manageThemeLibrary && (
                <div className="theme-card-actions">
                  <Button size="small" onClick={() => setThemeEditor(makeThemeDraft(theme, 'create'))}>复制</Button>
                  {!themeIsSystem(theme) && (
                    <>
                      <Button size="small" onClick={() => setThemeEditor(makeThemeDraft(theme, 'edit'))}>编辑</Button>
                      <Button size="small" type="danger" loading={themeSaving && themeDeleteDialog?.themeKey === theme.themeKey} onClick={() => requestDeleteThemePalette(theme)}>删除</Button>
                    </>
                  )}
                </div>
              )}
            </article>
          ))}
        </div>
        {manageThemeLibrary && themeEditor && (
          <div className="theme-editor-panel">
            <div className="theme-editor-head">
              <span>
                <strong>{themeEditor.editorMode === 'edit' ? '编辑自定义主题' : '新建自定义主题'}</strong>
                <em>色值使用 #RRGGBB。建议先复制一套接近的主题，再微调少量颜色。</em>
              </span>
              <Button size="small" onClick={() => setThemeEditor(null)}>取消</Button>
            </div>
            <div className="theme-editor-basic">
              <label>
                <span>主题键</span>
                <Input
                  value={themeEditor.themeKey}
                  disabled={themeEditor.editorMode === 'edit'}
                  onChange={(value) => setThemeEditor((current) => current ? { ...current, themeKey: value } : current)}
                />
              </label>
              <label>
                <span>主题名称</span>
                <Input
                  value={themeEditor.name}
                  onChange={(value) => setThemeEditor((current) => current ? { ...current, name: value } : current)}
                />
              </label>
              <label>
                <span>模式</span>
                <Select
                  value={themeEditor.mode}
                  optionList={[
                    { label: '亮色', value: 'light' },
                    { label: '深色', value: 'dark' },
                  ]}
                  onChange={(value) => setThemeEditor((current) => current ? { ...current, mode: value === 'dark' ? 'dark' : 'light' } : current)}
                />
              </label>
            </div>
            <div className="theme-token-grid">
              {THEME_TOKEN_LABELS.map((item) => {
                const value = themeEditor.tokens[item.key] ?? '#000000';
                return (
                  <label className="theme-token-field" key={item.key}>
                    <span>
                      <strong>{item.label}</strong>
                      <em>{item.hint}</em>
                    </span>
                    <div className="theme-token-inputs">
                      <input
                        type="color"
                        value={THEME_HEX_RE.test(value) ? value : '#000000'}
                        onChange={(event) => setThemeEditor((current) => current ? {
                          ...current,
                          tokens: { ...current.tokens, [item.key]: event.target.value.toUpperCase() },
                        } : current)}
                      />
                      <Input
                        value={value}
                        onChange={(next) => setThemeEditor((current) => current ? {
                          ...current,
                          tokens: { ...current.tokens, [item.key]: normalizeThemeHex(next) },
                        } : current)}
                      />
                    </div>
                  </label>
                );
              })}
            </div>
            <div className="theme-editor-actions">
              <Button onClick={() => setThemeEditor(null)}>取消</Button>
              <Button theme="solid" loading={themeSaving} onClick={() => void submitThemePalette()}>保存主题</Button>
            </div>
          </div>
        )}
      </div>
      {themeDeleteDialog && (
        <AppDialogFrame
          ariaLabel="删除自定义主题"
          eyebrow="主题库"
          title="删除自定义主题"
          compact
          busy={themeSaving}
          onClose={() => setThemeDeleteDialog(null)}
          actions={(
            <>
              <Button disabled={themeSaving} onClick={() => setThemeDeleteDialog(null)}>取消</Button>
              <Button type="danger" theme="solid" loading={themeSaving} onClick={() => void deleteThemePalette(themeDeleteDialog)}>删除主题</Button>
            </>
          )}
        >
          <div className="app-modal-warning">
            确认删除自定义主题“{themeDeleteDialog.name}”？
          </div>
          <div className="app-modal-meta danger">
            <span>主题键</span>
            <strong>{themeDeleteDialog.themeKey}</strong>
            <em>{themeDeleteDialog.mode === 'dark' ? '深色' : '亮色'} · 自定义主题</em>
          </div>
          <div className="app-modal-note">这会从主题列表移除该配色，不会删除业务数据。</div>
        </AppDialogFrame>
      )}
    </>
  );
}
