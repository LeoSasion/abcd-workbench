import { useMemo, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import { IconRefresh, IconServerStroked } from '@douyinfe/semi-icons';

import type { UserWorkspaceInfo } from './types';
import { handleRadioGroupKeyDown } from './tabKeyboardNavigation';
import { verifyUserWorkspace } from './workspaceApi';
import {
  setActiveUserWorkspaceKey,
  setActiveWorkspaceKey,
  setUserWorkspaceToken,
} from './workspaceClient';

export function WorkspaceAccessRecovery({
  userWorkspaces,
  activeUserWorkspaceKey,
  message,
  onRetry,
}: {
  userWorkspaces: UserWorkspaceInfo[];
  activeUserWorkspaceKey: string;
  message: string;
  onRetry: () => Promise<void>;
}) {
  const activeItems = useMemo(
    () => userWorkspaces.filter((workspace) => workspace.status !== 'archived'),
    [userWorkspaces],
  );
  const initialTarget = activeItems.find((workspace) => workspace.key === activeUserWorkspaceKey) ?? activeItems[0] ?? null;
  const [targetKey, setTargetKey] = useState(initialTarget?.key ?? '');
  const [memberKey, setMemberKey] = useState('local-owner');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const passwordRef = useRef<HTMLInputElement | null>(null);
  const target = activeItems.find((workspace) => workspace.key === targetKey) ?? initialTarget;

  async function enterWorkspace() {
    if (!target || busy) return;
    setBusy(true);
    setError('');
    try {
      if (target.passwordRequired) {
        const verification = await verifyUserWorkspace(target.key, password, memberKey.trim());
        setUserWorkspaceToken(target.key, verification.token);
      } else {
        setUserWorkspaceToken(target.key, '');
      }
      setActiveUserWorkspaceKey(target.key);
      setActiveWorkspaceKey(target.defaultWorkspaceKey);
      window.location.reload();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '验证用户工作区失败');
      window.requestAnimationFrame(() => passwordRef.current?.focus({ preventScroll: true }));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="loading-screen loading-error-screen workspace-access-recovery">
      <section className="workspace-access-card" aria-labelledby="workspace-access-title">
        <IconServerStroked aria-hidden="true" />
        <div>
          <span>用户工作区访问验证</span>
          <h1 id="workspace-access-title">重新解锁或切换工作区</h1>
          <p>{message || '当前会话已失效，请重新验证后继续。'}</p>
        </div>
        {activeItems.length > 0 ? (
          <>
            <div className="workspace-access-list" role="radiogroup" aria-label="选择用户工作区" onKeyDown={handleRadioGroupKeyDown}>
              {activeItems.map((workspace) => (
                <button
                  key={workspace.key}
                  type="button"
                  role="radio"
                  aria-checked={workspace.key === target?.key}
                  tabIndex={workspace.key === target?.key ? 0 : -1}
                  className={workspace.key === target?.key ? 'active' : ''}
                  onClick={() => {
                    setTargetKey(workspace.key);
                    setPassword('');
                    setError('');
                  }}
                >
                  <strong>{workspace.name}</strong>
                  <span>{workspace.workspaceCount ?? 0} 个沙盒{workspace.passwordRequired ? ' · 需要密码' : ' · 无密码'}</span>
                </button>
              ))}
            </div>
            {target?.passwordRequired && (
              <form onSubmit={(event) => { event.preventDefault(); void enterWorkspace(); }}>
                <Input value={memberKey} onChange={setMemberKey} aria-label="成员键" placeholder="成员键" autoFocus />
                <Input
                  ref={passwordRef}
                  type="password"
                  value={password}
                  onChange={setPassword}
                  aria-label="成员密码"
                  placeholder="成员密码"
                />
                {error && <div className="workspace-form-error" role="alert">{error}</div>}
                <Button htmlType="submit" theme="solid" block loading={busy} disabled={!memberKey.trim() || !password}>验证并进入</Button>
              </form>
            )}
            {target && !target.passwordRequired && (
              <Button theme="solid" block loading={busy} onClick={() => void enterWorkspace()}>切换并进入</Button>
            )}
          </>
        ) : (
          <div className="workspace-form-error" role="alert">没有可进入的用户工作区，请检查本地注册表。</div>
        )}
        <Button icon={<IconRefresh />} onClick={() => void onRetry()}>重新加载工作区列表</Button>
      </section>
    </main>
  );
}
