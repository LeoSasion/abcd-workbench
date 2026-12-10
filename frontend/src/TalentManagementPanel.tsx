import { useEffect, useMemo, useState } from 'react'
import Button from './Button'
import Input from '@douyinfe/semi-ui/lib/es/input'
import Toast from '@douyinfe/semi-ui/lib/es/toast'
import {
clearDouyinAuth,
fetchDouyinAuth,
fetchDouyinQrStatus,
finalizeDouyinAuth,
fetchTalentMap,
resendDouyinRiskSmsAuth,
resolveTalentSyncConflicts,
saveTalentMap,
startDouyinQrAuth,
startDouyinRiskSmsAuth,
stopDouyinQrAuth,
submitDouyinPhoneAuth,
submitDouyinSmsAuth,
syncDouyinTalentMap,
syncTableTalentMap,
toggleDouyinBrowserAuth,
} from './api';
import { DouyinAuthDialog } from './DouyinAuthDialog';
import { formatCompactNumber } from './dashboardModel';
import { TalentImportDialog } from './TalentImportDialog';
import type { TalentSourceCleanupCandidate, TalentSyncConflict } from './talentApiTypes';
import type { DashboardDataPayload, DouyinAuthStatus, DouyinBridgeStatus, WorkspaceMemberRole as Role } from './types';
import { useLatestRequest } from './useLatestRequest';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { TalentMapTable, type TalentEditableField } from './TalentMapTable';
import { TalentSourceCleanupDialog } from './TalentSourceCleanupDialog';
import { TalentSyncConflictDialog } from './TalentSyncConflictDialog';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import './talent-management.css';
type TalentManagementPanelProps = { payload: DashboardDataPayload; memberRole: Role; onRefreshDashboardData: () => Promise<void> };
type TalentRow = Record<string, unknown>;
type TalentAction = 'save' | 'douyin' | 'table' | 'resolve';
type TalentWriteOptions = { signal: AbortSignal; requestScope: WorkspaceRequestScope };
const talentMapWriteRows = (rows: TalentRow[]) => rows.map((row) => ({
  '达人ID': row['达人ID'],
  '达人昵称': row['达人昵称'],
  '视频账号': row['视频账号'],
}));
export default function TalentManagementPanel({ payload, memberRole, onRefreshDashboardData }: TalentManagementPanelProps) {
  const requestScope = getPayloadRequestScope(payload);
  const { userWorkspaceKey, workspaceKey } = requestScope ?? {};
  const canAuth = memberRole === 'owner';
  const [talentDraft, setTalentDraft] = useState<TalentRow[]>([]);
  const [talentOriginal, setTalentOriginal] = useState<TalentRow[]>([]);
  const [talentLoading, setTalentLoading] = useState(false);
  const [talentSearch, setTalentSearch] = useState('');
  const [activeTalentAction, setActiveTalentAction] = useState<TalentAction | null>(null);
  const [talentImportOpen, setTalentImportOpen] = useState(false);
  const [cleanupCandidates, setCleanupCandidates] = useState<TalentSourceCleanupCandidate[]>([]);
  const [pendingTalentConflicts, setPendingTalentConflicts] = useState<{
    token: string;
    sourceLabel: string;
    conflicts: TalentSyncConflict[];
  } | null>(null);
  const [douyinAuth, setDouyinAuth] = useState<DouyinAuthStatus | null>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [douyinAuthBusy, setDouyinAuthBusy] = useState(false);
  const [douyinBridge, setDouyinBridge] = useState<DouyinBridgeStatus | null>(null);
  const [douyinPhone, setDouyinPhone] = useState('');
  const [douyinSmsCode, setDouyinSmsCode] = useState('');
  const { run: loadTalentMap, cancel: cancelTalentMap } = useMetadataActionChannel(setTalentLoading);
  const talentActionRequest = useLatestRequest();
  const douyinStatusRequest = useLatestRequest();
  useEffect(() => {
    if (!requestScope) return;
    void loadTalentMap(requestScope, fetchTalentMap,
      (response) => replaceTalentRows(response.talentMap ?? []), '读取达人插件数据失败', setTalentLoading);
    return cancelTalentMap;
  }, [cancelTalentMap, loadTalentMap, userWorkspaceKey, workspaceKey]);
  useEffect(() => {
    if (!authOpen || !canAuth) return;
    const refresh = () => {
      const lease = douyinStatusRequest.begin();
      fetchDouyinQrStatus({ signal: lease.controller.signal })
        .then(async (response) => {
          if (!douyinStatusRequest.isCurrent(lease)) return;
          const finalized = response.bridge.authenticated && !response.bridge.douyinAuth?.enabled
            ? await finalizeDouyinAuth({ signal: lease.controller.signal })
            : response;
          if (!douyinStatusRequest.isCurrent(lease)) return;
          setDouyinBridge(finalized.bridge);
          if (finalized.bridge.douyinAuth) setDouyinAuth(finalized.bridge.douyinAuth);
        })
        .catch(() => {
          if (douyinStatusRequest.isCurrent(lease)) setDouyinBridge((current) => current ?? { running: false, authenticated: false, url: '', message: '桥接服务未启动', updatedAt: '', cookieLength: 0 });
        })
        .finally(() => douyinStatusRequest.finish(lease));
    };
    refresh();
    const timer = window.setInterval(refresh, 2000);
    return () => {
      window.clearInterval(timer);
      douyinStatusRequest.cancel();
    };
  }, [authOpen, canAuth, douyinStatusRequest.begin, douyinStatusRequest.cancel, douyinStatusRequest.finish, douyinStatusRequest.isCurrent]);
  function beginTalentActionRequest(action: TalentAction | null = null) {
    setActiveTalentAction(action);
    setDouyinAuthBusy(false);
    return talentActionRequest.begin();
  }
  async function runTalentWrite<T>(
    action: TalentAction,
    send: (options: TalentWriteOptions) => Promise<T>,
    apply: (response: T) => void,
    onError: (error: unknown) => void,
  ) {
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = beginTalentActionRequest(action);
    const canPublish = () => talentActionRequest.isCurrent(lease) && isCurrentWorkspaceRequestScope(requestScope);
    try {
      const response = await send({ signal: lease.controller.signal, requestScope });
      if (canPublish()) apply(response);
    } catch (error) {
      if (canPublish()) onError(error);
    } finally {
      if (talentActionRequest.isCurrent(lease)) setActiveTalentAction(null);
      talentActionRequest.finish(lease);
    }
  }
  function replaceTalentRows(serverRows: TalentRow[]) {
    setTalentDraft(serverRows);
    setTalentOriginal(serverRows);
  }
  function publishTalentRows(rows: TalentRow[]) {
    replaceTalentRows(rows);
    cancelTalentMap();
    void onRefreshDashboardData().catch((error) => {
      Toast.warning(error instanceof Error ? `已保存，但刷新看板失败：${error.message}` : '已保存，但刷新看板失败');
    });
  }
  function finishTalentSync(response: { talentMap: TalentRow[]; conflicts?: TalentSyncConflict[]; conflictToken?: string; sourceCleanupCandidates?: TalentSourceCleanupCandidate[] }, sourceLabel: string, successMessage: string) {
    publishTalentRows(response.talentMap ?? []);
    const conflicts = response.conflicts ?? [];
    if (conflicts.length && response.conflictToken) {
      setCleanupCandidates([]);
      setPendingTalentConflicts({ token: response.conflictToken, sourceLabel, conflicts });
      Toast.warning(`${sourceLabel}发现 ${conflicts.length} 项差异，请选择保留或覆盖`);
    } else {
      setCleanupCandidates(response.sourceCleanupCandidates ?? []);
      Toast.success(successMessage);
    }
  }
  function resolveTalentConflicts(decision: 'keep' | 'overwrite') {
    if (!pendingTalentConflicts) return;
    return runTalentWrite('resolve',
      (options) => resolveTalentSyncConflicts(pendingTalentConflicts.token, decision, options),
      (response) => {
        setPendingTalentConflicts(null);
        acceptTalentMapReceipt(response);
        Toast.success(decision === 'overwrite' ? `已覆盖 ${response.resolution.overwrittenCount} 项已有值` : '已保留全部已有值');
      }, (error) => {
        setPendingTalentConflicts(null);
        setCleanupCandidates([]);
        Toast.error(error instanceof Error ? `${error.message}，请重新同步` : '处理同步差异失败，请重新同步');
      });
  }
  async function runDouyinBridgeAction(
    request: (signal: AbortSignal) => Promise<{ bridge: DouyinBridgeStatus }>,
    successMessage: string | ((bridge: DouyinBridgeStatus) => string),
    failureMessage: string,
    onSuccess?: (bridge: DouyinBridgeStatus) => void,
  ) {
    const lease = beginTalentActionRequest();
    setDouyinAuthBusy(true);
    try {
      const { bridge } = await request(lease.controller.signal);
      if (!talentActionRequest.isCurrent(lease)) return;
      setDouyinBridge(bridge);
      if (bridge.douyinAuth) setDouyinAuth(bridge.douyinAuth);
      onSuccess?.(bridge);
      Toast.success(typeof successMessage === 'function' ? successMessage(bridge) : successMessage);
    } catch (error) {
      if (talentActionRequest.isCurrent(lease)) Toast.error(error instanceof Error ? error.message : failureMessage);
    } finally {
      if (talentActionRequest.isCurrent(lease)) setDouyinAuthBusy(false);
      talentActionRequest.finish(lease);
    }
  }
  async function syncDouyinNicknames(talentIds: string[]) {
    if (!talentIds.length) {
      Toast.warning('暂无可同步的达人ID');
      return;
    }
    const lease = beginTalentActionRequest();
    try {
      if (canAuth) {
        const authResponse = await fetchDouyinAuth({ signal: lease.controller.signal });
        if (!talentActionRequest.isCurrent(lease)) return;
        setDouyinAuth(authResponse.douyinAuth);
        if (!authResponse.douyinAuth.enabled) {
          setAuthOpen(true);
          Toast.warning('请扫描二维码登录抖音');
          void beginDouyinQrAuth();
          return;
        }
      }
      setActiveTalentAction('douyin');
      const response = await syncDouyinTalentMap(talentIds, { signal: lease.controller.signal, operationKey: lease.operationKey });
      if (!talentActionRequest.isCurrent(lease)) return;
      const summary = response.syncSummary;
      finishTalentSync(response, '抖音同步', `抖音同步：成功 ${summary.success}，补齐昵称 ${summary.filledBlankNicknames}，失败 ${summary.failed}`);
      const needsLogin = response.results.some((row) => /登录|桥接|网页登录态|cookie/i.test(String(row.message ?? '')));
      if (needsLogin && summary.success === 0) {
        if (!canAuth) { Toast.warning('请联系所有者登录抖音'); return; }
        setAuthOpen(true);
        Toast.warning('抖音登录失效，请重新扫码');
        void beginDouyinQrAuth();
      }
    } catch (error) {
      if (talentActionRequest.isCurrent(lease)) Toast.error(error instanceof Error ? error.message : '抖音同步失败');
    } finally {
      if (talentActionRequest.isCurrent(lease)) setActiveTalentAction(null);
      talentActionRequest.finish(lease);
    }
  }
  function syncTableNicknames() {
    if (!talentDraft.length) {
      Toast.warning('暂无可同步的达人ID');
      return;
    }
    return runTalentWrite('table',
      (options) => {
        setCleanupCandidates([]);
        return syncTableTalentMap(talentMapWriteRows(talentDraft), options);
      }, (response) => {
        const summary = response.syncSummary;
        const changedCount = (summary.insertedTalentIds ?? 0) + (summary.filledBlankNicknames ?? 0) + (summary.filledBlankVideoAccounts ?? 0);
        finishTalentSync(
          response,
          '关联表同步',
          changedCount > 0
            ? `关联同步：新增 ${summary.insertedTalentIds ?? 0} 个ID，补齐昵称 ${summary.filledBlankNicknames ?? 0}、视频账号 ${summary.filledBlankVideoAccounts ?? 0}`
            : '关联表同步完成：无新增或可补齐数据',
        );
      }, (error) => Toast.error(error instanceof Error ? error.message : '从表格同步失败'));
  }
  function beginDouyinQrAuth() {
    const sampleId = String(talentDraft.find((row) => String(row['达人ID'] ?? '').trim())?.['达人ID'] ?? '');
    return runDouyinBridgeAction(
      (signal) => startDouyinQrAuth(sampleId, { signal }),
      (bridge) => bridge.authenticated ? '抖音已桥接' : '二维码已生成，请扫码登录',
      '启动抖音二维码失败',
    );
  }
  function submitDouyinPhone() {
    const phone = douyinPhone.trim();
    if (!phone) {
      Toast.warning('请输入手机号');
      return Promise.resolve();
    }
    return runDouyinBridgeAction(
      (signal) => submitDouyinPhoneAuth(phone, { signal }),
      (bridge) => bridge.authenticated ? '抖音已桥接' : '已转发手机号到官方抖音页面',
      '提交手机号失败',
    );
  }
  function submitDouyinSms() {
    const code = douyinSmsCode.trim();
    if (!code) {
      Toast.warning('请输入验证码');
      return Promise.resolve();
    }
    return runDouyinBridgeAction(
      (signal) => submitDouyinSmsAuth(code, { signal }),
      (bridge) => bridge.authenticated ? '抖音已桥接' : '已转发验证码到官方抖音页面',
      '提交验证码失败',
      (bridge) => { if (bridge.authenticated) setDouyinSmsCode(''); },
    );
  }
  async function removeDouyinAuth() {
    const lease = beginTalentActionRequest();
    setDouyinAuthBusy(true);
    try {
      const response = await clearDouyinAuth({ signal: lease.controller.signal });
      if (!talentActionRequest.isCurrent(lease)) return;
      setDouyinAuth(response.douyinAuth);
      Toast.success('已清除抖音登录桥接');
    } catch (error) {
      if (talentActionRequest.isCurrent(lease)) Toast.error(error instanceof Error ? error.message : '清除抖音桥接失败');
    } finally {
      if (talentActionRequest.isCurrent(lease)) setDouyinAuthBusy(false);
      talentActionRequest.finish(lease);
    }
  }
  function submitTalentMap() {
    return runTalentWrite('save',
      (options) => saveTalentMap(talentMapWriteRows(talentDraft), options),
      (response) => {
        const savedRows = response.talentMap ?? talentDraft;
        publishTalentRows(savedRows);
        Toast.success(`已保存 ${savedRows.length} 条达人映射`);
      }, (error) => Toast.error(error instanceof Error ? error.message : '保存达人映射失败'));
  }
  function acceptTalentMapReceipt(response: { talentMap: TalentRow[]; sourceCleanupCandidates?: TalentSourceCleanupCandidate[] }) {
    setCleanupCandidates(response.sourceCleanupCandidates ?? []);
    publishTalentRows(response.talentMap ?? []);
  }
  const talentRelationships = (payload.config.relationships ?? []).filter((relationship) => relationship.leftTableKey === '达人映射' || relationship.rightTableKey === '达人映射');
  const keyword = talentSearch.trim().toLowerCase();
  const rows = useMemo(() => keyword ? talentDraft.filter((row) => `${row['达人ID'] ?? ''} ${row['达人昵称'] ?? ''} ${row['视频账号'] ?? ''} ${row['抖音昵称'] ?? ''}`.toLowerCase().includes(keyword)) : talentDraft, [keyword, talentDraft]);
  const talentOriginalById = useMemo(() => new Map(talentOriginal.map((item) => [String(item['达人ID'] ?? ''), item])), [talentOriginal]);
  const changedCount = useMemo(() => talentDraft.filter((row) => {
    const original = talentOriginalById.get(String(row['达人ID'] ?? ''));
    return String(row['达人昵称'] ?? '') !== String(original?.['达人昵称'] ?? '') || String(row['视频账号'] ?? '') !== String(original?.['视频账号'] ?? '');
  }).length, [talentDraft, talentOriginalById]);
  const talentActionBusy = activeTalentAction !== null;
  const talentMutationBlocked = talentActionBusy || changedCount > 0 || Boolean(pendingTalentConflicts);
  const editTalentField = (talentId: string, field: TalentEditableField, value: string) => setTalentDraft((current) => current.map((item) => String(item['达人ID'] ?? '') === talentId ? { ...item, [field]: value } : item));
  return (
    <div className="sheet-stack talent-panel">
      <div className="sheet-banner">达人ID是唯一关联键；跨表补齐先配置关联建模。视频账号仅保存在本系统，不回写抖音；差异可保留或覆盖。</div>
      <div className="talent-toolbar">
        <Input value={talentSearch} onChange={setTalentSearch} showClear prefix="搜索" placeholder="搜索达人ID、视频账号或昵称" />
        <Button title={changedCount ? '请先保存编辑' : undefined} disabled={talentMutationBlocked} onClick={() => setTalentImportOpen(true)}>Excel/CSV 导入</Button>
        <Button title={changedCount ? '请先保存编辑' : '仅同步抖音昵称'} loading={activeTalentAction === 'douyin'} disabled={!rows.length || talentMutationBlocked} onClick={() => void syncDouyinNicknames(rows.map((row) => String(row['达人ID'] ?? '')).filter(Boolean))}>从抖音同步</Button>
        <Button title={changedCount ? '请先保存编辑' : '从关联数据源同步'} loading={activeTalentAction === 'table'} disabled={!talentRelationships.length || talentMutationBlocked} onClick={() => void syncTableNicknames()}>从关联表同步</Button>
      </div>
      <TalentMapTable rows={rows} loading={talentLoading} onChange={editTalentField} />
      <div className="talent-savebar">
        <span>{formatCompactNumber(rows.length)} / {formatCompactNumber(talentDraft.length)} 条 · {formatCompactNumber(changedCount)} 条待保存</span>
        <Button theme="solid" loading={activeTalentAction === 'save'} disabled={!changedCount || talentActionBusy || Boolean(pendingTalentConflicts)} onClick={submitTalentMap}>保存达人映射</Button>
      </div>
      <TalentSyncConflictDialog conflicts={pendingTalentConflicts?.conflicts ?? []} sourceLabel={pendingTalentConflicts?.sourceLabel ?? ''} busy={activeTalentAction === 'resolve'} onKeep={() => void resolveTalentConflicts('keep')} onOverwrite={() => void resolveTalentConflicts('overwrite')} />
      <TalentImportDialog open={talentImportOpen} payload={payload} onClose={() => setTalentImportOpen(false)} onImported={acceptTalentMapReceipt} />
      <TalentSourceCleanupDialog candidates={talentImportOpen || pendingTalentConflicts ? [] : cleanupCandidates} requestScope={requestScope} onClose={() => setCleanupCandidates([])} onCleaned={acceptTalentMapReceipt} />
      <DouyinAuthDialog
        open={canAuth && authOpen} auth={douyinAuth} bridge={douyinBridge}
        busy={douyinAuthBusy} phone={douyinPhone} smsCode={douyinSmsCode}
        onClose={() => { if (!douyinAuthBusy) { setAuthOpen(false); setDouyinPhone(''); setDouyinSmsCode(''); if (douyinBridge?.running) void runDouyinBridgeAction((signal) => stopDouyinQrAuth({ signal }), '已停止二维码桥接', '停止抖音桥接失败'); } }}
        onStart={beginDouyinQrAuth}
        onToggleBrowser={() => runDouyinBridgeAction((signal) => toggleDouyinBrowserAuth({ signal }), (bridge) => bridge.browserVisible ? '已显示抖音浏览器' : '已隐藏抖音浏览器', '切换抖音浏览器失败')}
        onPhoneChange={setDouyinPhone}
        onSmsCodeChange={setDouyinSmsCode}
        onSubmitPhone={submitDouyinPhone}
        onSubmitSms={submitDouyinSms}
        onStartRiskSms={() => runDouyinBridgeAction((signal) => startDouyinRiskSmsAuth({ signal }), '已点击接收手机验证码', '接收手机验证码失败')}
        onResendRiskSms={() => runDouyinBridgeAction((signal) => resendDouyinRiskSmsAuth({ signal }), '已请求重新发送验证码', '重新发送验证码失败')}
        onClear={removeDouyinAuth}
      />
    </div>
  );
}
