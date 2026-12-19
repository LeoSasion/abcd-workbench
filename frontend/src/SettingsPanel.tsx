import { InterfaceSwitch } from './InterfaceMode';
import { useEffect, useLayoutEffect, useMemo, useState, type Dispatch, type SetStateAction } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDeleteStroked } from '@douyinfe/semi-icons';
import { fetchDomainEnhancementImpact, saveGlobalLlmConfig, saveUserPreferences } from './systemApi';
import { ThemeManager } from './ThemeManager';
import {
  DEFAULT_USER_PREFERENCES,
  getUserPreferences,
  themeIsSystem,
} from './theme';
import { renderTabList } from './renderTabList';
import type {
  DashboardDataPayload,
  DomainEnhancementImpact,
  PreferenceSaveReceipt,
  PreferenceSettingsState,
  SettingsScope,
  UserPreferencesConfig,
  UserPreferencesOverride,
} from './types';
import { useLatestRequest } from './useLatestRequest';
import { getPayloadRequestScope, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

type SettingsPanelProps = {
  payload: DashboardDataPayload;
  setPayload: Dispatch<SetStateAction<DashboardDataPayload | null>>;
  onPreviewTheme: (themeKey: string) => void;
};

type BooleanPreferenceKey = Exclude<keyof UserPreferencesConfig, 'themeKey' | 'domainEnhancementPackKey'>;
type PreferenceChoice = 'inherit' | 'enabled' | 'disabled';
type LlmModelVariant = 'flash' | 'pro';

const SCOPES: Array<{ key: SettingsScope; label: string }> = [
  { key: 'global', label: '全局设置' },
  { key: 'user', label: '用户设置' },
  { key: 'workspace', label: '沙盒设置' },
];

const BOOLEAN_SETTINGS: Array<{
  key: BooleanPreferenceKey;
  title: string;
  description: string;
  globalOnly?: boolean;
}> = [
  {
    key: 'requireDeleteNameConfirmation',
    title: '删除时要求输入完整名称',
    description: '关闭后仍保留删除确认弹窗，但不再要求手动输入完整名称。',
  },
  {
    key: 'autoSaveDashboardOnSwitch',
    title: '切换时自动保存仪表盘草稿',
    description: '离开当前仪表盘前先保存草稿，再继续切换。',
  },
  {
    key: 'agentCanManageGeneratedAssets',
    title: '允许 AI 管理 AI 创建资产',
    description: 'AI 创建的仪表盘和数据源可由 AI 后续维护；写入操作仍按规则确认。',
  },
  {
    key: 'agentCanManageManualAssets',
    title: '允许 AI 管理人工创建资产',
    description: '开启后，AI 可删除人工创建的仪表盘内容，并可删除或覆盖人工导入的数据源；视图不受此设置限制。',
  },
  {
    key: 'talentPluginEnabled',
    title: '加载达人ID管理插件',
    description: '关闭后隐藏工具入口并停止加载达人映射；已保存的映射和关系不会删除。',
    globalOnly: true,
  },
];

function getPanelSettings(payload: DashboardDataPayload): PreferenceSettingsState {
  if (payload.config.preferenceSettings) return payload.config.preferenceSettings;
  const effective = getUserPreferences(payload);
  return {
    effective,
    overrides: { global: {}, user: {}, workspace: { ...effective } },
    sources: Object.fromEntries(
      Object.keys(DEFAULT_USER_PREFERENCES).map((key) => [key, 'workspace']),
    ) as PreferenceSettingsState['sources'],
    context: {
      userWorkspaceKey: payload.workspace?.userWorkspaceKey ?? 'user-main',
      userWorkspaceName: '当前用户工作区',
      workspaceKey: payload.workspace?.key ?? 'main',
      workspaceName: payload.workspace?.name ?? '当前沙盒工作区',
    },
  };
}

type SettingsDraft = { scopeKey: string; baseline: string; overrides: PreferenceSettingsState['overrides'] };

function cloneOverrides(settings: PreferenceSettingsState): SettingsDraft['overrides'] {
  return {
    global: { ...settings.overrides.global },
    user: { ...settings.overrides.user },
    workspace: { ...settings.overrides.workspace },
  };
}

function retainDraftEdits(
  savedSettings: PreferenceSettingsState,
  submitted: SettingsDraft['overrides'],
  current: SettingsDraft['overrides'],
): SettingsDraft['overrides'] {
  const next = cloneOverrides(savedSettings);
  const keys = Object.keys(DEFAULT_USER_PREFERENCES) as Array<keyof UserPreferencesConfig>;
  for (const { key: scope } of SCOPES) {
    for (const key of keys) {
      const value = current[scope][key];
      if (value === submitted[scope][key]) continue;
      if (value === undefined) delete next[scope][key];
      else Object.assign(next[scope], { [key]: value });
    }
  }
  return next;
}

function resolveThroughScope(
  settings: PreferenceSettingsState,
  scope: SettingsScope,
  override: UserPreferencesOverride,
): UserPreferencesConfig {
  const resolved = { ...DEFAULT_USER_PREFERENCES };
  for (const currentScope of ['global', 'user', 'workspace'] as SettingsScope[]) {
    Object.assign(resolved, currentScope === scope ? override : settings.overrides[currentScope]);
    if (currentScope === scope) break;
  }
  return resolved;
}

function resolveAllScopes(
  drafts: Record<SettingsScope, UserPreferencesOverride>,
): UserPreferencesConfig {
  return Object.assign(
    { ...DEFAULT_USER_PREFERENCES },
    drafts.global,
    drafts.user,
    drafts.workspace,
  );
}

function parentSourceLabel(
  settings: PreferenceSettingsState,
  scope: SettingsScope,
  key: keyof UserPreferencesConfig,
): string {
  if (scope === 'global') return '系统默认';
  if (scope === 'user') {
    return key in settings.overrides.global ? '继承全局设置' : '继承系统默认';
  }
  if (key in settings.overrides.user) return '继承用户设置';
  if (key in settings.overrides.global) return '继承全局设置';
  return '继承系统默认';
}

function overrideSignature(value: UserPreferencesOverride): string {
  return JSON.stringify(
    (Object.keys(DEFAULT_USER_PREFERENCES) as Array<keyof UserPreferencesConfig>)
      .filter((key) => key in value)
      .map((key) => [key, value[key]]),
  );
}

function settingsDraftScopeKey(settings: PreferenceSettingsState): string {
  return JSON.stringify([settings.context.userWorkspaceKey, settings.context.workspaceKey]);
}

function settingsDraftSignature(settings: PreferenceSettingsState): string {
  return JSON.stringify([settingsDraftScopeKey(settings), ...SCOPES.map(({ key }) => overrideSignature(settings.overrides[key]))]);
}

function currentLlmVariant(payload: DashboardDataPayload): LlmModelVariant {
  const status = payload.config.llmStatus;
  return status?.modelVariant === 'flash' || status?.model.endsWith('-flash') ? 'flash' : 'pro';
}

export function SettingsPanel({ payload, setPayload, onPreviewTheme }: SettingsPanelProps) {
  const settings = getPanelSettings(payload);
  const requestScope = getPayloadRequestScope(payload);
  const scopeKey = settingsDraftScopeKey(settings);
  const baseline = settingsDraftSignature(settings);
  const [scope, setScope] = useState<SettingsScope>('workspace');
  const [previewRequested, setPreviewRequested] = useState(false);
  const [draftState, setDraftState] = useState<SettingsDraft>(() => ({ scopeKey, baseline, overrides: cloneOverrides(settings) }));
  const drafts = draftState.overrides;
  const [preferencesSaving, setPreferencesSaving] = useState(false);
  const [impactSnapshot, setImpactSnapshot] = useState<{
    key: string;
    value?: DomainEnhancementImpact;
    error?: string;
  }>();
  const [llmApiKey, setLlmApiKey] = useState('');
  const [llmModelVariant, setLlmModelVariant] = useState<LlmModelVariant>(() => currentLlmVariant(payload));
  const [llmSaving, setLlmSaving] = useState(false);
  const preferenceRequest = useLatestRequest();
  const domainImpactRequest = useLatestRequest();
  const llmRequest = useLatestRequest();
  const themePalettes = payload.config.themePalettes ?? [];
  const domainEnhancementPacks = payload.config.domainEnhancementPacks ?? [];
  const currentDraft = drafts[scope];
  const savedOverride = settings.overrides[scope];
  const changed = overrideSignature(currentDraft) !== overrideSignature(savedOverride);
  const hasOverrides = Object.keys(savedOverride).length > 0;
  const scopeEffective = resolveThroughScope(settings, scope, currentDraft);
  const parentPreferences = resolveThroughScope(settings, scope, {});
  const draftThemeKey = previewRequested || currentDraft.themeKey !== savedOverride.themeKey ? scopeEffective.themeKey : '';
  useLayoutEffect(() => {
    onPreviewTheme(draftThemeKey);
    return () => onPreviewTheme('');
  }, [draftThemeKey, onPreviewTheme, scope]);
  const previewEffective = resolveAllScopes(drafts);
  const sourceDomainEnhancementKey = settings.effective.domainEnhancementPackKey || 'none';
  const targetDomainEnhancementKey = previewEffective.domainEnhancementPackKey || 'none';
  const impactKey = requestScope && JSON.stringify([scopeKey, sourceDomainEnhancementKey, targetDomainEnhancementKey]);
  const impact = impactSnapshot?.key === impactKey ? impactSnapshot : undefined;
  const domainImpact = impact?.value;
  const domainImpactError = impact?.error;
  const llmStatus = payload.config.llmStatus;
  const availableThemes = useMemo(
    () => scope === 'workspace' ? themePalettes : themePalettes.filter(themeIsSystem),
    [scope, themePalettes],
  );

  // A same-workspace refresh can observe the save before the panel receives its receipt.
  if (draftState.baseline !== baseline && (!preferencesSaving || draftState.scopeKey !== scopeKey)) {
    setDraftState({ scopeKey, baseline, overrides: cloneOverrides(settings) });
    setPreviewRequested(false);
  }

  useEffect(() => {
    setLlmApiKey('');
    setLlmModelVariant(currentLlmVariant(payload));
  }, [llmStatus?.apiKeyLength, llmStatus?.model, llmStatus?.modelVariant, llmStatus?.updatedAt]);

  useEffect(() => {
    if (!requestScope || !impactKey) return;
    const lease = domainImpactRequest.begin();
    void fetchDomainEnhancementImpact(
      sourceDomainEnhancementKey,
      targetDomainEnhancementKey,
      { signal: lease.controller.signal, requestScope },
    ).then((response) => {
      if (!domainImpactRequest.isCurrent(lease)) return;
      setImpactSnapshot({ key: impactKey, value: response.domainEnhancementImpact });
    }).catch((error) => {
      if (!domainImpactRequest.isCurrent(lease)) return;
      setImpactSnapshot({ key: impactKey, error: error instanceof Error ? error.message : '影响预览加载失败' });
    }).finally(() => domainImpactRequest.finish(lease));
    return () => lease.controller.abort();
  }, [impactKey]);

  function updateCurrentDraft(updater: (current: UserPreferencesOverride) => UserPreferencesOverride) {
    setDraftState((current) => ({
      ...current,
      overrides: { ...current.overrides, [scope]: updater(current.overrides[scope]) },
    }));
  }

  function setPreferenceChoice(key: BooleanPreferenceKey, choice: PreferenceChoice) {
    updateCurrentDraft((current) => {
      const next = { ...current };
      if (choice === 'inherit') delete next[key];
      else next[key] = choice === 'enabled';
      return next;
    });
  }

  function previewThemeKey(themeKey: string) {
    setPreviewRequested(true);
    updateCurrentDraft((current) => {
      const next = { ...current };
      if (themeKey) next.themeKey = themeKey;
      else delete next.themeKey;
      return next;
    });
  }

  function setDomainEnhancementChoice(value: string) {
    updateCurrentDraft((current) => {
      const next = { ...current };
      if (value === 'inherit') delete next.domainEnhancementPackKey;
      else next.domainEnhancementPackKey = value;
      return next;
    });
  }

  function restorePreferencesDraft() {
    updateCurrentDraft(() => ({ ...savedOverride }));
    setPreviewRequested(false);
  }

  async function submitPreferences(clear = false) {
    if (!isCurrentWorkspaceRequestScope(settings.context)) {
      Toast.error('工作区已切换，请重新打开设置');
      return;
    }
    const submitted = {
      scopeKey,
      baseline,
      overrides: { ...settings.overrides, [scope]: currentDraft },
    };
    const lease = preferenceRequest.begin();
    setPreferencesSaving(true);
    try {
      const nextPayload = await saveUserPreferences(
        clear ? {} : currentDraft,
        { signal: lease.controller.signal, scope, clear },
      );
      if (!preferenceRequest.isCurrent(lease) || !isCurrentWorkspaceRequestScope(settings.context)) return;
      acceptSettingsReceipt(nextPayload, submitted);
      if (nextPayload.warnings?.length) Toast.warning(nextPayload.warnings[0]);
      else Toast.success(
        clear
          ? scope === 'global' ? '全局设置已恢复系统默认值' : '本层设置已清空，当前使用继承值'
          : `${SCOPES.find((item) => item.key === scope)?.label}已保存`,
      );
    } catch (error) {
      if (!preferenceRequest.isCurrent(lease) || !isCurrentWorkspaceRequestScope(settings.context)) return;
      Toast.error(error instanceof Error ? error.message : '保存设置失败');
      setPreviewRequested(false);
      onPreviewTheme('');
    } finally {
      if (preferenceRequest.isCurrent(lease)) setPreferencesSaving(false);
      preferenceRequest.finish(lease);
    }
  }

  async function submitLlmConfig() {
    const lease = llmRequest.begin();
    setLlmSaving(true);
    try {
      const { config: { llmStatus }, warnings } = await saveGlobalLlmConfig(llmApiKey, llmModelVariant, {
        signal: lease.controller.signal,
      });
      if (!llmRequest.isCurrent(lease)) return;
      setLlmApiKey('');
      if (llmStatus) updatePayloadConfig({ llmStatus });
      if (warnings?.length) Toast.warning(warnings[0]);
      else Toast.success(`DeepSeek V4 ${llmModelVariant === 'flash' ? 'Flash' : 'Pro'} 已保存，连接测试通过`);
    } catch (error) {
      if (!llmRequest.isCurrent(lease)) return;
      Toast.error(error instanceof Error ? error.message : '模型配置保存失败');
    } finally {
      if (llmRequest.isCurrent(lease)) setLlmSaving(false);
      llmRequest.finish(lease);
    }
  }

  function updatePayloadConfig(config: Partial<DashboardDataPayload['config']>, scope?: WorkspaceRequestScope) {
    setPayload((current) => current && (!scope || hasSameScope(scope, getPayloadRequestScope(current)))
      ? { ...current, config: { ...current.config, ...config } }
      : current);
  }

  function acceptSettingsReceipt(nextPayload: PreferenceSaveReceipt, submitted?: SettingsDraft) {
    const fullPayload = 'tableColumns' in nextPayload;
    const savedSettings = fullPayload ? getPanelSettings(nextPayload) : nextPayload.config.preferenceSettings;
    const savedScopeKey = settingsDraftScopeKey(savedSettings);
    setPreviewRequested(false);
    setDraftState((current) => ({
      scopeKey: savedScopeKey,
      baseline: settingsDraftSignature(savedSettings),
      overrides: submitted?.scopeKey === savedScopeKey && submitted.baseline === current.baseline
        ? retainDraftEdits(savedSettings, submitted.overrides, current.overrides)
        : cloneOverrides(savedSettings),
    }));
    if (fullPayload) setPayload(nextPayload);
    else updatePayloadConfig(nextPayload.config, savedSettings.context);
  }

  const contextLabel = scope === 'global'
    ? '本机全部用户工作区'
    : scope === 'user'
      ? settings.context.userWorkspaceName
      : settings.context.workspaceName;
  const scopeDescription = scope === 'global'
    ? '作为整套 BI 的基础设置；未选择时使用系统默认值。'
    : scope === 'user'
      ? '只影响当前用户及其沙盒；未选择的项目继承全局设置。'
      : '只影响当前沙盒；未选择的项目依次继承用户设置和全局设置。';
  const inheritedThemeLabel = parentSourceLabel(settings, scope, 'themeKey');
  const hasDomainEnhancementOverride = 'domainEnhancementPackKey' in currentDraft;
  const selectedDomainEnhancementChoice = hasDomainEnhancementOverride
    ? currentDraft.domainEnhancementPackKey ?? 'none'
    : scope === 'global'
      ? scopeEffective.domainEnhancementPackKey
      : 'inherit';
  const effectiveDomainEnhancement = domainEnhancementPacks.find(
    (item) => item.packKey === scopeEffective.domainEnhancementPackKey,
  );
  const parentDomainEnhancement = domainEnhancementPacks.find(
    (item) => item.packKey === parentPreferences.domainEnhancementPackKey,
  );
  const domainEnhancementOptions = [
    ...(scope === 'global'
      ? []
      : [{
          label: `继承（${parentDomainEnhancement?.name ?? (parentPreferences.domainEnhancementPackKey === 'none' ? '无' : parentPreferences.domainEnhancementPackKey)}）`,
          value: 'inherit',
        }]),
    { label: '无', value: 'none' },
    ...domainEnhancementPacks.map((item) => ({
      label: `${item.name} · v${item.version}`,
      value: item.packKey,
    })),
  ];

  return (
    <div className="sheet-stack settings-panel">
      <InterfaceSwitch />
      {renderTabList('settings-scope', '设置层级', SCOPES.map(({ key, label }) => [key, label] as const), scope, (key) => {
        setScope(key);
        setPreviewRequested(false);
      }, 'settings-scope-tabs')}

      <div className="settings-context-bar">
        <span>
          <strong>{contextLabel}</strong>
          <em>{scopeDescription}</em>
        </span>
        <Button
          type="danger"
          theme="borderless"
          icon={<IconDeleteStroked />}
          loading={preferencesSaving}
          disabled={!hasOverrides && !changed}
          onClick={() => void submitPreferences(true)}
        >
          {scope === 'global' ? '恢复默认' : '清空设置'}
        </Button>
      </div>

      {!Object.keys(currentDraft).length && (
        <div className="settings-inheritance-banner" role="status">
          {scope === 'global'
            ? '全局设置当前使用系统默认值。'
            : '本层未选择任何设置，当前全部使用父级配置。'}
        </div>
      )}

      <section id={`settings-scope-panel-${scope}`} className="settings-section" role="tabpanel" aria-labelledby={`settings-scope-tab-${scope}`}>
        <details className="settings-theme-disclosure">
          <summary>界面主题 · {themePalettes.find((theme) => theme.themeKey === scopeEffective.themeKey)?.name ?? scopeEffective.themeKey}</summary>
        <ThemeManager key={scopeKey}
          requestScope={requestScope}
          themePalettes={availableThemes}
          selectedThemeKey={currentDraft.themeKey ?? ''}
          savedThemeKey={savedOverride.themeKey ?? ''}
          inheritedThemeKey={parentPreferences.themeKey}
          inheritLabel={inheritedThemeLabel}
          allowInherit={scope !== 'global'}
          manageThemeLibrary={scope === 'workspace'}
          onSelectTheme={previewThemeKey}
          onPayloadSaved={acceptSettingsReceipt}
        />
        </details>

        <article className="settings-theme-row settings-domain-enhancement-row">
          <span>
            <strong>领域增强包</strong>
            <em>按当前层级加载可插拔领域资料；选择“无”时仅使用模型与通用核心能力，不注入领域定向引导。</em>
            <small>
              当前生效：{scopeEffective.domainEnhancementPackKey === 'none'
                ? '无'
                : effectiveDomainEnhancement?.name ?? `不可用（${scopeEffective.domainEnhancementPackKey}）`}
              {scope === 'global' && !hasDomainEnhancementOverride
                ? ' · 系统默认'
                : selectedDomainEnhancementChoice === 'inherit'
                  ? ` · ${parentSourceLabel(settings, scope, 'domainEnhancementPackKey')}`
                  : ' · 本层已指定'}
            </small>
          </span>
          <Select
            className="domain-enhancement-selector-control"
            aria-label="领域增强包"
            value={selectedDomainEnhancementChoice}
            optionList={domainEnhancementOptions}
            onChange={(value) => setDomainEnhancementChoice(String(value || 'none'))}
          />
        </article>

        <div className="settings-domain-impact" aria-live="polite">
          <div className="settings-domain-impact-head">
            <strong>资产影响预览</strong>
            {impactKey && !impact ? <span className="loading-feedback">检查中</span> : domainImpactError ? <span className="error">加载失败</span> : (
              <span>{domainImpact?.summary.total ?? 0} 个关联资产</span>
            )}
          </div>
          {domainImpactError ? <p>{domainImpactError}</p> : domainImpact && (
            <>
              <p>
                {domainImpact.transition === 'disable'
                  ? '保存后将停用当前领域增强包；已有资产保留，不再由该包定向维护。'
                  : domainImpact.transition === 'switch'
                    ? '保存后将切换领域增强包；已有资产保留，不会自动改写。'
                    : domainImpact.transition === 'upgrade'
                      ? '检测到来源版本变化；升级前需要逐项确认。'
                      : domainImpact.transition === 'missing'
                        ? '来源包当前不可用，无法复现原配方。'
                        : '当前选择不会改变领域增强包；仍会检查来源版本和人工修改。'}
              </p>
              {domainImpact.summary.total > 0 && (
                <div className="settings-domain-impact-assets">
                  {domainImpact.assets.slice(0, 6).map((asset) => (
                    <span key={`${asset.assetType}-${asset.assetKey}`} title={asset.source.recipeKey || asset.source.resourceType || asset.source.packKey}>
                      <b>{asset.name}</b>
                      <em>{asset.modified ? '已人工修改' : asset.status === 'upgrade-available' ? '待升级确认' : asset.status === 'missing' ? '来源缺失' : '受影响'}</em>
                    </span>
                  ))}
                  {domainImpact.summary.total > 6 && <small>另有 {domainImpact.summary.total - 6} 个资产</small>}
                </div>
              )}
              {domainImpact.warnings.map((warning) => <p className="warning" key={warning}>{warning}</p>)}
            </>
          )}
        </div>

        {scope === 'global' && (
          <article className="settings-llm-config">
            <div className="settings-llm-head">
              <span>
                <strong>DeepSeek V4</strong>
                <em>全局模型</em>
              </span>
              <small className={llmStatus?.configured ? 'configured' : ''}>
                {llmStatus?.configured ? `API Key 已保存 · ${llmStatus.apiKeyLength} 位` : 'API Key 未配置'}
              </small>
            </div>
            <div className="settings-llm-controls">
              <label className="settings-llm-key-field">
                <span>API Key</span>
                <Input
                  type="password"
                  aria-label="DeepSeek API Key"
                  autoComplete="off"
                  value={llmApiKey}
                  onChange={setLlmApiKey}
                  placeholder={llmStatus?.configured ? '留空则保留当前 Key' : '输入 DeepSeek API Key'}
                />
              </label>
              <div className="settings-llm-model-field">
                <span>模型</span>
                <div className="settings-choice two-options" role="radiogroup" aria-label="DeepSeek V4 模型">
                  {(['flash', 'pro'] as LlmModelVariant[]).map((variant) => (
                    <button
                      type="button"
                      role="radio"
                      aria-checked={llmModelVariant === variant}
                      className={llmModelVariant === variant ? 'active' : ''}
                      key={variant}
                      onClick={() => setLlmModelVariant(variant)}
                    >
                      {variant === 'flash' ? 'Flash' : 'Pro'}
                    </button>
                  ))}
                </div>
              </div>
              <Button
                theme="solid"
                loading={llmSaving}
                disabled={!llmStatus?.configured && !llmApiKey.trim()}
                onClick={() => void submitLlmConfig()}
              >
                保存并测试
              </Button>
            </div>
          </article>
        )}

        {BOOLEAN_SETTINGS.filter((item) => !item.globalOnly || scope === 'global').map((item) => {
          const hasOverride = item.key in currentDraft;
          const selected: PreferenceChoice = hasOverride
            ? currentDraft[item.key] ? 'enabled' : 'disabled'
            : scope === 'global'
              ? DEFAULT_USER_PREFERENCES[item.key] ? 'enabled' : 'disabled'
              : 'inherit';
          const choices: Array<[PreferenceChoice, string]> = scope === 'global'
            ? [['enabled', '开'], ['disabled', '关']]
            : [['inherit', '继承'], ['enabled', '开'], ['disabled', '关']];
          return (
            <article className="settings-preference-row" key={item.key}>
              <span>
                <strong>{item.title}</strong>
                <em>{item.description}</em>
                <small>
                  当前生效：{scopeEffective[item.key] ? '开' : '关'}
                  {scope === 'global' && !hasOverride
                    ? ' · 系统默认'
                    : selected === 'inherit'
                      ? ` · ${parentSourceLabel(settings, scope, item.key)}`
                      : ' · 本层已指定'}
                </small>
              </span>
              <div
                className={`settings-choice${scope === 'global' ? ' two-options' : ''}`}
                role="radiogroup"
                aria-label={item.title}
              >
                {choices.map(([value, label]) => (
                  <button
                    type="button"
                    role="radio"
                    aria-checked={selected === value}
                    className={selected === value ? 'active' : ''}
                    key={value}
                    onClick={() => setPreferenceChoice(item.key, value)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </article>
          );
        })}
      </section>

      <div className="settings-actions">
        <Button onClick={restorePreferencesDraft} disabled={!changed || preferencesSaving}>还原</Button>
        <Button theme="solid" loading={preferencesSaving} disabled={!changed} onClick={() => void submitPreferences()}>保存本层设置</Button>
      </div>
    </div>
  );
}
