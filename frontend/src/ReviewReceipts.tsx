import { useEffect, useRef, useState } from 'react';
import Button from './Button';
import { actions, pendingRequests, rememberRequest, type Pending } from './reviewRecovery';
import { lookupReceipt } from './reviewRecoveryApi';
import type { OperationScope } from './operationApi';

function Receipt({ item, member, scope }: { item: Pending; member: string; scope: OperationScope }) {
  const active = useRef<AbortController>();
  const [status, setStatus] = useState('');
  const [event, setEvent] = useState('');
  useEffect(() => () => active.current?.abort(), []);
  async function check() {
    if (active.current || event) return;
    const controller = new AbortController();
    active.current = controller;
    setStatus('正在核对…');
    try {
      const key = await lookupReceipt(item, { requestScope: scope, signal: controller.signal });
      if (controller.signal.aborted) return;
      if (key) {
        rememberRequest(member, item.requestKey, 'committed', item.action);
        setEvent(key);
        setStatus('已提交，重新计算后可查看最新状态。');
      } else setStatus('结果仍未知。未查到回执不能证明未提交，请稍后按原号核对，勿重复登记。');
    } catch {
      if (!controller.signal.aborted) setStatus('暂时无法核对，原请求号已保留。请检查当前成员和工作区后重试。');
    } finally { active.current = undefined; }
  }
  return <div className="apparel-heading">
    <div><b>{actions[item.action]}</b> · 原请求号 {item.requestKey}
      <p role="status">{status}{event && ' 审计号 ' + event}</p></div>
    {!event && <Button size="small" disabled={!!active.current} onClick={() => void check()}>核对原请求</Button>}
  </div>;
}

export default function ReviewReceipts({ member, scope }: { member: string; scope: OperationScope }) {
  const [items] = useState(() => pendingRequests(member));
  if (!items.length) return null;
  return <section className="apparel-alert" aria-label="跟进请求核对">
    <strong>跟进请求核对</strong> · 只读查询，不会再次提交。
    {items.map(item => <Receipt key={item.requestKey} member={member} scope={scope} item={item} />)}
  </section>;
}
