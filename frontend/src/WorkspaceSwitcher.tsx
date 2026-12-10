import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { DIALOG_FOCUSABLE, getViewportOverlayRoot, trapDialogTab } from './viewportFloor';
import { IconArchive, IconArrowLeft, IconChevronDown, IconClose, IconDeleteStroked, IconPlus, IconServerStroked, IconTick } from '@douyinfe/semi-icons';
import type { AppBootstrapResponse, UserWorkspaceInfo, WorkspaceInfo } from './types';
import { handleRadioGroupKeyDown } from './tabKeyboardNavigation';
import { useWorkspaceActions } from './useWorkspaceActions';
import type { WorkspaceScopeGuard, WorkspaceNavigationRegistry } from './workspaceNavigationTypes';
import { createOperationKey } from './operationApi';
import { getUserWorkspaceToken, hasSameScope, type WorkspaceRequestScope } from './workspaceClient';
import { WorkspaceMemberManager } from './WorkspaceMemberManager';
type WorkspaceSwitcherProps = WorkspaceNavigationRegistry & {
  activeUserWorkspaceKey: string;
  sandboxContext: WorkspaceScopeGuard & { activeKey: string };
  currentMember: AppBootstrapResponse['session'];
  onRecover: () => void;
  disabled?: boolean;
};

type SwitcherView = 'list' | 'verify' | 'create-user' | 'password' | 'members' | 'create-sandbox' | 'archive-confirm' | 'recycle-bin' | 'delete-confirm';
type WorkspaceTarget = { kind: 'sandbox'; workspace: WorkspaceInfo } | { kind: 'user'; workspace: UserWorkspaceInfo };

export default function WorkspaceSwitcher({
  userWorkspaces,
  activeUserWorkspaceKey,
  workspaces,
  sandboxContext: { activeKey: activeWorkspaceKey, requestScope, scopeIsCurrent },
  currentMember: { role },
  setUserWorkspaces,
  setWorkspaces,
  requestDiscardDashboardChanges,
  onRecover,
  disabled = false,
}: WorkspaceSwitcherProps) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<SwitcherView>('list');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [memberKey, setMemberKey] = useState('local-owner');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [passwordMode, setPasswordMode] = useState<'set' | 'none' | ''>('');
  const [mode, setMode] = useState<'blank' | 'clone'>('clone');
  const [formScope, setFormScope] = useState<WorkspaceRequestScope>();
  const [verifyTarget, setVerifyTarget] = useState<UserWorkspaceInfo | null>(null);
  const [archiveTarget, setArchiveTarget] = useState<(WorkspaceTarget & { operationKey: string }) | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<WorkspaceTarget | null>(null);
  const [confirmation, setConfirmation] = useState('');
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const activeUserWorkspace = userWorkspaces.find((workspace) => workspace.key === activeUserWorkspaceKey) ?? userWorkspaces[0];
  const activeWorkspace = workspaces.find((workspace) => workspace.key === activeWorkspaceKey) ?? workspaces[0];
  const activeUserName = activeUserWorkspace?.name ?? '本地用户工作区';
  const activeWorkspaceName = activeWorkspace?.name ?? '工作区 1';
  const {
    task,
    switchUserWorkspace: onSelectUser,
    createUserWorkspace: onCreateUser,
    updateWorkspaceLifecycle,
    changeUserWorkspacePassword: onUpdateUserPassword,
    switchWorkspace: onSelect,
    createWorkspace: onCreate,
    deleteNow,
  } = useWorkspaceActions({
    requestScope,
    scopeIsCurrent,
    activeUserWorkspace,
    activeWorkspace,
    setUserWorkspaces,
    setWorkspaces,
    requestDiscardDashboardChanges,
  });
  const activeUserWorkspaces = userWorkspaces.filter((workspace) => workspace.status !== 'archived');
  const archivedUserWorkspaces = userWorkspaces.filter((workspace) => workspace.status === 'archived');
  const activeWorkspaces = workspaces.filter((workspace) => workspace.status !== 'archived');
  const archivedWorkspaces = workspaces.filter((workspace) => workspace.status === 'archived');
  const isOwner = role === 'owner';
  const busy = task !== null;
  const restoring = task?.action === 'restore';
  const confirmArchive = (target: WorkspaceTarget) => {
    setArchiveTarget({ ...target, operationKey: createOperationKey('workspace-archive') });
    setView('archive-confirm');
  };
  const sandboxForm = view === 'create-sandbox' || (view === 'archive-confirm' && archiveTarget?.kind === 'sandbox') || (view === 'delete-confirm' && deleteTarget?.kind === 'sandbox');
  const editingUserPassword = view === 'password';
  const membersOpen = view === 'members';
  const canManageMembers = isOwner && activeUserWorkspace?.passwordRequired;
  if (membersOpen && !canManageMembers) setView('list');
  else if (editingUserPassword || membersOpen ? formScope?.userWorkspaceKey !== activeUserWorkspace?.key
    : sandboxForm && (!formScope || !hasSameScope(formScope, requestScope))) setView('list');

  const closeSwitcher = () => {
    setOpen(false);
    requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
  };

  const resetForm = (nextView: SwitcherView = 'list', scope?: WorkspaceRequestScope) => {
    setFormScope(scope);
    setView(nextView);
    setName(''); setPassword(''); setConfirmPassword('');
    setMemberKey('local-owner');
    setPasswordMode('');
    setVerifyTarget(null); setArchiveTarget(null);
    setDeleteTarget(null); setConfirmation('');
  };

  const focusRoot = () => membersOpen
    ? document.querySelector<HTMLElement>('[data-workspace-members] [role=dialog]') : popoverRef.current;
  const closeMemberManager = () => {
    setView('list');
    popoverRef.current?.querySelector<HTMLElement>('.workspace-member-entry')?.focus({ preventScroll: true });
  };
  const handleKeyboard = (event: KeyboardEvent) => {
    const root = focusRoot();
    if (event.key === 'Escape') {
      // Select owns Escape while its dropdown is open, including its portal.
      if (membersOpen && root?.querySelector('[role=combobox][aria-expanded=true]')) return;
      event.preventDefault(); event.stopPropagation();
      if (membersOpen) closeMemberManager();
      else if (view === 'list') closeSwitcher(); else resetForm();
    } else if (root) trapDialogTab(event.nativeEvent, root, membersOpen);
  };

  useEffect(() => {
    if (!open) return undefined;
    const focusFrame = requestAnimationFrame(() => {
      const root = focusRoot();
      if (root?.contains(document.activeElement)) return;
      root?.querySelector<HTMLElement>(`[autofocus],${DIALOG_FOCUSABLE}`)?.focus({ preventScroll: true });
    });
    const closeOnPointer = ({ target }: PointerEvent) => {
      if (!(target instanceof Node) || (!triggerRef.current?.contains(target) && !popoverRef.current?.contains(target))) closeSwitcher();
    };
    if (!membersOpen) document.addEventListener('pointerdown', closeOnPointer);
    return () => {
      cancelAnimationFrame(focusFrame);
      document.removeEventListener('pointerdown', closeOnPointer);
    };
  }, [open, view, membersOpen]);

  const renderFormHeader = (title: string, backTo?: SwitcherView) => (
    <div className={`workspace-create-title${backTo ? ' workspace-back-title' : ''}`}>
      {backTo && <Button size="small" theme="borderless" icon={<IconArrowLeft />} aria-label={`返回${backTo === 'list' ? '工作区列表' : '回收站'}`} title="返回" onClick={() => resetForm(backTo)} />}
      <strong>{title}</strong>
      <Button size="small" theme="borderless" icon={<IconClose />} aria-label={backTo ? '关闭工作区菜单' : `取消${title}`} title={backTo ? '关闭' : '取消'} onClick={backTo ? closeSwitcher : () => resetForm()} />
    </div>
  );

  const passwordMatches = password === confirmPassword;
  const needsTargetVerification = Boolean(
    deleteTarget?.kind === 'user'
    && deleteTarget.workspace.passwordRequired
    && !getUserWorkspaceToken(deleteTarget.workspace.key),
  );
  const validCreatePassword = passwordMode === 'none'
    || (passwordMode === 'set' && password.length >= 6 && passwordMatches);
  const recycleCount = archivedWorkspaces.length + archivedUserWorkspaces.length;
  const popover = open ? createPortal(
    <div ref={popoverRef} onKeyDown={handleKeyboard} className="workspace-switcher-popover" role="dialog" aria-modal="true" aria-label="工作区切换与管理">
      <div className="workspace-switcher-head">
        <div>
          <span>用户工作区</span>
          <strong>{activeUserName}</strong>
          <small>{activeWorkspaceName}</small>
        </div>
        <Tag color={role === 'owner' ? 'green' : role === 'editor' ? 'blue' : 'grey'}>{role === 'owner' ? '所有者' : role === 'editor' ? '编辑者' : '查看者'}</Tag>
        <Button theme="borderless" icon={<IconClose />} aria-label="关闭工作区菜单" title="关闭" onClick={closeSwitcher} />
      </div>
      {task?.label && (
        <div className="workspace-busy-status" role="status" aria-live="polite">{task.label}</div>
      )}

      {(view === 'list' || membersOpen) && (
        <>
          <section className="workspace-switcher-section user-workspace-section">
            <div className="workspace-section-heading">
              <strong>用户工作区</strong>
              {isOwner && <button type="button" className="workspace-inline-action" onClick={() => resetForm('create-user')}>新建</button>}
            </div>
            {activeUserWorkspaces.map((workspace) => (
              <div key={workspace.key} className={`workspace-switcher-row${workspace.key === activeUserWorkspaceKey ? ' active' : ''}`}>
                <button type="button" className="workspace-switcher-row-main" disabled={busy || workspace.key === activeUserWorkspaceKey} onClick={() => {
                  if (!workspace.passwordRequired) onSelectUser(workspace);
                  else { setVerifyTarget(workspace); setPassword(''); setView('verify'); }
                }}>
                  <span className="workspace-health-dot ready" aria-hidden="true" />
                  <span className="workspace-switcher-row-copy"><strong>{workspace.name}</strong><span>{workspace.workspaceCount ?? 0} 个沙盒工作区{workspace.passwordRequired ? ' · 已设密码' : ''}</span></span>
                  {workspace.key === activeUserWorkspaceKey && <IconTick aria-label="当前用户工作区" />}
                </button>
                {isOwner && workspace.key === activeUserWorkspaceKey && <Button size="small" theme="borderless" icon={<IconArchive />} aria-label={`归档用户工作区 ${workspace.name}`} title={activeUserWorkspaces.length <= 1 ? '至少保留一个可用用户工作区' : '移入回收站'} disabled={busy || activeUserWorkspaces.length <= 1} onClick={() => confirmArchive({ kind: 'user', workspace })} />}
              </div>
            ))}
            {isOwner && <button type="button" className="workspace-inline-action workspace-password-entry" onClick={() => resetForm('password', requestScope)}>
              {activeUserWorkspace?.passwordRequired ? '修改当前工作区密码' : '为当前工作区设置密码'}
            </button>}
            {canManageMembers && <WorkspaceMemberManager key={activeUserWorkspace.key} workspace={activeUserWorkspace} open={membersOpen} onOpenChange={(next) => next ? resetForm('members', requestScope) : closeMemberManager()} />}
          </section>

          <div className="workspace-data-heading">
            <div><strong>沙盒工作区</strong><span>当前用户工作区下的全部工作区</span></div>
            <div className="workspace-heading-actions">
              <button type="button" className="workspace-inline-action" onClick={() => { closeSwitcher(); requestAnimationFrame(onRecover); }}>恢复点</button>
              <button type="button" className="workspace-inline-action" onClick={() => resetForm('recycle-bin')}><IconArchive aria-hidden="true" /> 回收站{recycleCount ? ` ${recycleCount}` : ''}</button>
              {role !== 'viewer' && <button type="button" className="workspace-inline-action" onClick={() => { if (requestScope) resetForm('create-sandbox', requestScope); }}><IconPlus aria-hidden="true" /> 新建</button>}
            </div>
          </div>
          <div className="workspace-switcher-list">
            {activeWorkspaces.length > 0 && (
              <section className="workspace-switcher-section">
                {activeWorkspaces.map((workspace) => {
                  const active = workspace.key === activeWorkspaceKey;
                  return (
                    <div key={workspace.key} className={`workspace-switcher-row${active ? ' active' : ''}`}>
                      <button type="button" className="workspace-switcher-row-main" disabled={busy} onClick={() => { setOpen(false); onSelect(workspace); }}>
                        <span className={`workspace-health-dot ${workspace.summary?.health === 'ready' ? 'ready' : 'warning'}`} aria-hidden="true" />
                        <span className="workspace-switcher-row-copy"><strong>{workspace.name}</strong><span>{workspace.summary?.tables ?? 0} 数据源 · {workspace.summary?.dashboards ?? 0} 看板</span></span>
                        {active && <IconTick aria-label="当前数据环境" />}
                      </button>
                      {isOwner && <Button size="small" theme="borderless" icon={<IconArchive />} aria-label={`归档工作区 ${workspace.name}`} title={active ? '当前工作区不能直接归档，请先切换' : activeWorkspaces.length <= 1 ? '至少保留一个可用工作区' : '移入回收站'} disabled={busy || active || activeWorkspaces.length <= 1} onClick={() => { setFormScope(requestScope); confirmArchive({ kind: 'sandbox', workspace }); }} />}
                    </div>
                  );
                })}
              </section>
            )}
            {!workspaces.length && <div className="workspace-switcher-empty">当前用户工作区没有沙盒工作区</div>}
          </div>
        </>
      )}

      {view === 'verify' && verifyTarget && (
        <div className="workspace-create-form">
          {renderFormHeader('验证用户工作区')}
          <div className="workspace-form-note">使用你的成员键和独立密码进入“{verifyTarget.name}”。本机所有者成员键为 local-owner。</div>
          <Input value={memberKey} onChange={setMemberKey} placeholder="成员键" aria-label="成员键" autoFocus />
          <Input type="password" value={password} onChange={setPassword} placeholder="成员密码" aria-label="成员密码" />
          <Button theme="solid" block loading={busy} disabled={!memberKey.trim() || !password} onClick={() => onSelectUser(verifyTarget, password, memberKey.trim())}>验证并切换</Button>
        </div>
      )}

      {(view === 'create-user' || editingUserPassword) && activeUserWorkspace && (
        <div className="workspace-create-form">
          {renderFormHeader(editingUserPassword ? (activeUserWorkspace.passwordRequired ? '修改工作区密码' : '设置工作区密码') : '新建用户工作区')}
          {!editingUserPassword && <Input value={name} onChange={setName} maxLength={80} placeholder="负责人、部门或公司名称" aria-label="用户工作区名称" autoFocus />}
          {editingUserPassword && <div className="workspace-form-note">密码只保护“{activeUserWorkspace.name}”及其下属数据环境。</div>}
          {!editingUserPassword && (
            <div className="workspace-create-modes" role="radiogroup" aria-label="用户工作区密码保护方式" onKeyDown={handleRadioGroupKeyDown}>
              <button type="button" role="radio" aria-checked={passwordMode === 'set'} tabIndex={passwordMode === 'set' || !passwordMode ? 0 : -1} className={passwordMode === 'set' ? 'active' : ''} onClick={() => setPasswordMode('set')}>
                <strong>设置密码</strong><span>进入此用户工作区时先验证身份</span>
              </button>
              <button type="button" role="radio" aria-checked={passwordMode === 'none'} tabIndex={passwordMode === 'none' ? 0 : -1} className={passwordMode === 'none' ? 'active' : ''} onClick={() => { setPasswordMode('none'); setPassword(''); setConfirmPassword(''); }}>
                <strong>确认无密码</strong><span>任何本机使用者都可进入</span>
              </button>
            </div>
          )}
          {(editingUserPassword || passwordMode === 'set') && (
            <>
              <Input type="password" value={password} onChange={setPassword} placeholder="新密码（至少 6 位）" aria-label="用户工作区密码" />
              <Input type="password" value={confirmPassword} onChange={setConfirmPassword} placeholder="再次输入密码" aria-label="确认用户工作区密码" />
              {!passwordMatches && <div className="workspace-form-error">两次输入的密码不一致</div>}
            </>
          )}
          {!editingUserPassword && !passwordMode && <div className="workspace-form-note">请选择是否设置密码后再创建。</div>}
          <Button theme="solid" block loading={busy}
            disabled={editingUserPassword ? password.length < 6 || !passwordMatches : !name.trim() || !validCreatePassword}
            onClick={() => editingUserPassword
              ? onUpdateUserPassword(activeUserWorkspace, password, confirmPassword)
              : onCreateUser(name.trim(), passwordMode as 'set' | 'none', password, confirmPassword)}>
            {editingUserPassword ? '保存密码' : '创建并进入工作区'}</Button>
        </div>
      )}

      {view === 'create-sandbox' && (
        <div className="workspace-create-form">
          {renderFormHeader('新建沙盒工作区')}
          <Input value={name} onChange={setName} maxLength={80} placeholder="按业务场景命名" aria-label="沙盒工作区名称" autoFocus />
          <div className="workspace-create-modes" role="group" aria-label="沙盒创建方式">
            <button type="button" className={mode === 'clone' ? 'active' : ''} onClick={() => setMode('clone')}>
              <strong>复制当前环境</strong><span>带数据、口径和看板，并复制当前领域增强设置</span>
            </button>
            <button type="button" className={mode === 'blank' ? 'active' : ''} onClick={() => setMode('blank')}>
              <strong>空白创建</strong><span>只保留数据库结构，领域增强包默认为无</span>
            </button>
          </div>
          <Button theme="solid" block loading={busy} disabled={!name.trim()} onClick={() => onCreate(name.trim(), mode)}>创建并切换</Button>
        </div>
      )}

      {view === 'archive-confirm' && archiveTarget && isOwner && (
        <div className="workspace-create-form">
          {renderFormHeader(archiveTarget.kind === 'user' ? '归档用户工作区' : '归档沙盒工作区')}
          <div className="workspace-form-note">“{archiveTarget.workspace.name}”{archiveTarget.kind === 'user' ? '及其沙盒将暂时不可进入' : '将不再参与工作区切换'}，但不会删除数据；可在回收站恢复。</div>
          <Button theme="solid" block disabled={busy} onClick={() =>
            updateWorkspaceLifecycle(archiveTarget.workspace, 'archive', archiveTarget.operationKey, () => {
              setView((current) => current === 'archive-confirm' ? 'list' : current);
            })
          }>确认移入回收站</Button>
        </div>
      )}

      {view === 'recycle-bin' && (
        <div className="workspace-recycle-bin">
          {renderFormHeader('回收站', 'list')}
          <div className="workspace-form-note">归档工作区不会继续参与切换。恢复后可重新使用，彻底删除会移除数据库和全部配置。</div>
          <div className="workspace-switcher-list">
            {archivedUserWorkspaces.length > 0 && <strong className="workspace-recycle-section-title">用户工作区</strong>}
            {archivedUserWorkspaces.map((workspace) => (
              <div key={workspace.key} className="workspace-switcher-row archived">
                <div className="workspace-switcher-row-main workspace-recycle-copy"><span className="workspace-health-dot warning" aria-hidden="true" /><span className="workspace-switcher-row-copy"><strong>{workspace.name}</strong><span>{workspace.workspaceCount ?? 0} 个沙盒{workspace.purgeAfter ? ` · 保留至 ${workspace.purgeAfter.slice(0, 10)}` : ''}</span></span><span /></div>
                <div className="workspace-recycle-actions">
                  {isOwner && <Button size="small" theme="borderless" icon={<IconTick />} aria-label={`恢复用户工作区 ${workspace.name}`} title="恢复" disabled={busy} loading={restoring && task.targetKey === workspace.key} onClick={() => updateWorkspaceLifecycle(workspace, 'restore')} />}
                  {isOwner && <Button size="small" theme="borderless" type="danger" icon={<IconDeleteStroked />} aria-label={`彻底删除用户工作区 ${workspace.name}`} title={workspace.key === 'user-main' ? '默认用户工作区不能彻底删除' : '彻底删除'} disabled={busy || workspace.key === 'user-main'} onClick={() => { setDeleteTarget({ kind: 'user', workspace }); setConfirmation(''); setMemberKey('local-owner'); setPassword(''); setView('delete-confirm'); }} />}
                </div>
              </div>
            ))}
            {archivedWorkspaces.length > 0 && <strong className="workspace-recycle-section-title">沙盒工作区</strong>}
            {archivedWorkspaces.map((workspace) => (
              <div key={workspace.key} className="workspace-switcher-row archived">
                <div className="workspace-switcher-row-main workspace-recycle-copy">
                  <span className="workspace-health-dot warning" aria-hidden="true" />
                  <span className="workspace-switcher-row-copy"><strong>{workspace.name}</strong><span>{workspace.summary?.tables ?? 0} 数据源 · {workspace.summary?.dashboards ?? 0} 看板{workspace.purgeAfter ? ` · 保留至 ${workspace.purgeAfter.slice(0, 10)}` : ''}</span></span>
                  <span />
                </div>
                <div className="workspace-recycle-actions">
                  {isOwner && <Button size="small" theme="borderless" icon={<IconTick />} aria-label={`恢复工作区 ${workspace.name}`} title="恢复" disabled={busy} loading={restoring && task.targetKey === workspace.key} onClick={() => updateWorkspaceLifecycle(workspace, 'restore')} />}
                  {isOwner && <Button size="small" theme="borderless" type="danger" icon={<IconDeleteStroked />} aria-label={`彻底删除工作区 ${workspace.name}`} title="彻底删除" disabled={busy} onClick={() => { setFormScope(requestScope); setDeleteTarget({ kind: 'sandbox', workspace }); setConfirmation(''); setView('delete-confirm'); }} />}
                </div>
              </div>
            ))}
            {!archivedWorkspaces.length && !archivedUserWorkspaces.length && <div className="workspace-switcher-empty">回收站为空</div>}
          </div>
        </div>
      )}

      {view === 'delete-confirm' && deleteTarget && (
        <div className="workspace-create-form">
          {renderFormHeader(deleteTarget.kind === 'user' ? '彻底删除用户工作区' : '彻底删除工作区', 'recycle-bin')}
          <div className="workspace-delete-warning">{deleteTarget.kind === 'user'
            ? `这会永久删除“${deleteTarget.workspace.name}”及其全部沙盒数据库、看板、关系和口径，无法恢复。`
            : `这会永久删除“${deleteTarget.workspace.name}”的数据库、看板、关系、口径和全部配置。删除前系统会创建恢复点，可恢复为新的同级沙盒。`}</div>
          <Input value={confirmation} onChange={setConfirmation} placeholder={deleteTarget.workspace.name} aria-label={`输入 ${deleteTarget.workspace.name} 确认彻底删除`} autoFocus />
          {needsTargetVerification && (
            <>
              <div className="workspace-form-note">该归档用户工作区受密码保护，请先验证目标工作区所有者身份。</div>
              <Input value={memberKey} onChange={setMemberKey} placeholder="成员键" aria-label="目标用户工作区成员键" />
              <Input type="password" value={password} onChange={setPassword} placeholder="成员密码" aria-label="目标用户工作区成员密码" />
            </>
          )}
          <Button type="danger" theme="solid" block loading={busy} disabled={
            confirmation !== deleteTarget.workspace.name
            || (needsTargetVerification && (!memberKey.trim() || !password))
          } onClick={async () => {
            const deleted = await deleteNow(deleteTarget.workspace, confirmation,
              needsTargetVerification ? { memberKey: memberKey.trim(), password } : undefined);
            if (deleted) resetForm('recycle-bin');
          }}>彻底删除</Button>
        </div>
      )}
    </div>,
    getViewportOverlayRoot(),
  ) : null;

  return (
    <div className="workspace-switcher-shell">
      <button
        ref={triggerRef}
        onKeyDown={open ? handleKeyboard : undefined}
        type="button"
        className={open ? 'workspace-switcher-trigger active' : 'workspace-switcher-trigger'}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`用户工作区：${activeUserName}；沙盒工作区：${activeWorkspaceName}`}
        title={disabled ? '导入处理中，暂不能切换工作区' : `${activeUserName} / ${activeWorkspaceName}`}
        disabled={disabled}
        onClick={() => { setOpen((value) => !value); resetForm(); }}
      >
        <IconServerStroked />
        <span className={`workspace-trigger-dot ${activeWorkspace?.summary?.health === 'ready' ? 'ready' : 'warning'}`} aria-hidden="true" />
        <IconChevronDown className="workspace-trigger-chevron" />
      </button>
      {popover}
    </div>
  );
}
