import { useEffect, useRef, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconPlus, IconServerStroked } from '@douyinfe/semi-icons';
import { fetchUserWorkspaceMembers, saveUserWorkspaceMember } from './workspaceApi';
import type { UserWorkspaceInfo, WorkspaceMemberInfo, WorkspaceMemberRole } from './types';

const ROLE_LABEL: Record<WorkspaceMemberRole, string> = { owner: '所有者', editor: '编辑者', viewer: '查看者' };
const EMPTY_MEMBER_FORM = { memberKey: '', displayName: '', role: 'viewer' as WorkspaceMemberRole, password: '' };

export function WorkspaceMemberManager({ workspace, open, onOpenChange }: { workspace: UserWorkspaceInfo; open: boolean; onOpenChange: (open: boolean) => void }) {
  const [busy, setBusy] = useState(false);
  const [members, setMembers] = useState<WorkspaceMemberInfo[]>([]);
  const [form, setForm] = useState(EMPTY_MEMBER_FORM);
  const { memberKey, displayName, role, password } = form;
  const panel = useRef<HTMLDivElement>(null);
  const load = async () => {
    setBusy(true);
    try {
      const result = await fetchUserWorkspaceMembers(workspace.key);
      if (panel.current) setMembers(result.members);
    } catch (error) {
      if (panel.current) Toast.error(error instanceof Error ? error.message : '读取成员失败');
    }
    finally { setBusy(false); }
  };
  useEffect(() => { if (open) void load(); }, [open, workspace.key]);
  const edit = ({ memberKey, displayName, role }: WorkspaceMemberInfo) => setForm({ memberKey, displayName, role, password: '' });
  const updateMember = async (member: Parameters<typeof saveUserWorkspaceMember>[1], submitted = false) => {
    if (submitted) setBusy(true);
    try {
      await saveUserWorkspaceMember(workspace.key, member);
      if (!panel.current) return;
      if (submitted) {
        Toast.success('成员权限已保存');
        setForm(EMPTY_MEMBER_FORM);
      }
      await load();
    } catch (error) {
      if (panel.current) Toast.error(error instanceof Error ? error.message : submitted ? '保存成员失败' : '停用成员失败');
    } finally {
      if (submitted) setBusy(false);
    }
  };
  const save = () => {
    const key = memberKey.trim();
    const name = displayName.trim();
    if (!key || !name) return;
    const existingMember = members.some((member) => member.memberKey === key);
    if (key !== 'local-owner' && !existingMember && password.length < 6) {
      Toast.warning('新增成员必须设置至少 6 位的独立密码');
      return;
    }
    void updateMember({ memberKey: key, displayName: name, role, enabled: true, ...(password ? { password } : {}) }, true);
  };
  return <>
    <button type="button" className="workspace-inline-action workspace-member-entry" onClick={() => onOpenChange(true)}><IconServerStroked /> 成员与权限{workspace.memberCount ? ` ${workspace.memberCount}` : ''}</button>
    <SideSheet data-workspace-members title={`${workspace.name} · 成员与权限`} visible={open} footer={null} width="min(620px, calc(var(--bi-viewport-width) - 16px))" onCancel={() => onOpenChange(false)}>
      <div ref={panel} className="workspace-member-panel">
        <div className="workspace-form-note">所有者可管理成员和恢复版本；编辑者可维护分析资产；查看者只能查询和预览。</div>
        <div className="workspace-member-form">
          <Input value={memberKey} disabled={memberKey === 'local-owner'} onChange={(memberKey) => setForm({ ...form, memberKey })} placeholder="成员键，例如 finance-viewer" aria-label="成员键" />
          <Input value={displayName} onChange={(displayName) => setForm({ ...form, displayName })} placeholder="显示名称" aria-label="成员显示名称" />
          <Select value={role} onChange={(role) => setForm({ ...form, role: role as WorkspaceMemberRole })} aria-label="成员角色"><Select.Option value="owner">所有者</Select.Option><Select.Option value="editor">编辑者</Select.Option><Select.Option value="viewer">查看者</Select.Option></Select>
          {memberKey !== 'local-owner' && <Input type="password" value={password} onChange={(password) => setForm({ ...form, password })} placeholder={members.some((member) => member.memberKey === memberKey) ? '新密码（留空则不修改）' : '独立密码（至少 6 位）'} aria-label="成员独立密码" />}
          <Button theme="solid" icon={<IconPlus />} loading={busy} disabled={!memberKey.trim() || !displayName.trim()} onClick={save}>保存成员</Button>
        </div>
        <div className="workspace-member-list">
          {members.map((member) => <article key={member.memberKey} className={!member.enabled ? 'disabled' : ''}>
            <div><strong>{member.displayName}</strong><Tag color={member.role === 'owner' ? 'green' : member.role === 'editor' ? 'blue' : 'grey'}>{ROLE_LABEL[member.role]}</Tag>{!member.enabled && <Tag color="red">已停用</Tag>}</div>
            <span>{member.memberKey} · {member.passwordConfigured ? '已设密码' : '未设密码'} · 更新于 {member.updatedAt}</span>
            <div><Button size="small" theme="borderless" onClick={() => edit(member)}>编辑</Button>{member.memberKey !== 'local-owner' && member.enabled && <Button size="small" theme="borderless" type="danger" onClick={() => void updateMember({ memberKey: member.memberKey, displayName: member.displayName, role: member.role, enabled: false })}>停用</Button>}</div>
          </article>)}
          {!members.length && !busy && <Empty title="暂无成员" description="添加成员后可分配查看、编辑或所有者权限。" />}
        </div>
      </div>
    </SideSheet>
  </>;
}
