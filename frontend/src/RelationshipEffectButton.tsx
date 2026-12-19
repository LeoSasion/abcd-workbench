import { lazy, Suspense, useState } from 'react';
import Button from './Button';
import type { DataRelationshipConfig, DataRelationshipPreview } from './types';

const EffectDialog = lazy(() => import('./RelationshipEffectDialog'));

export function RelationshipEffectButton({ relation, target, source }: {
  relation: DataRelationshipConfig | DataRelationshipPreview; target: string; source: string;
}) {
  const [open, setOpen] = useState(false);
  return <>
    <Button onClick={() => setOpen(true)}>补字段效果预览</Button>
    {open && <Suspense fallback={<span role="status">正在打开预览…</span>}>
      <EffectDialog relation={relation} target={target} source={source} onClose={() => setOpen(false)} />
    </Suspense>}
  </>;
}
