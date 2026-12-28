import { display } from './apparelResults';
import type { Execution, FollowupRow } from './reviewFollowupApi';

export default function ReviewExecution({ row, event, confirming }: {
  row: FollowupRow; event: Execution; confirming?: boolean;
}) {
  return <>
    <small>原待办 · {row.recorded} 登记 · {row.pendingTask ?? row.task}</small>
    <small>执行日 {event.recorded} · {event.task}{event.objectName && ' · ' + event.objectName}</small>
    <small>执行基准 {event.start} 至 {event.end} · {display(Number(event.base))} {event.unit}</small>
    {confirming && <p>按执行基准复查，最早 {event.due}，计划 {event.reviewDate ?? event.due}。
      请确认今天已对上述对象执行所选行动。这里只记录已完成的操作，不自动修改商品或排期。</p>}
  </>;
}
