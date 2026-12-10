import { useEffect, useMemo, useRef, useState } from 'react';
import { IconGridView, IconLockStroked } from '@douyinfe/semi-icons';
import type { RelationshipGraphEdge } from './metadataImpact';
import { relationshipQualityClass } from './relationshipModel';
import type { RelationshipTableView } from './relationshipCanvasModel';

type Point = { x: number; y: number };

function tablePositions(tables: RelationshipTableView[], columns: number) {
  const rows = Math.max(1, Math.ceil(tables.length / columns));
  return new Map(tables.map((table, index) => {
    const point = { x: ((index % columns) + .5) * 100 / columns, y: (Math.floor(index / columns) + .5) * 100 / rows };
    return [table.tableKey, point] as const;
  }));
}

function edgePath(left: Point, right: Point, index: number) {
  const dx = right.x - left.x;
  const dy = right.y - left.y;
  const spread = ((index % 5) - 2) * 1.4;
  const horizontal = Math.abs(dx) >= Math.abs(dy);
  return `M ${left.x} ${left.y} Q ${(left.x + right.x) / 2 + (horizontal ? 0 : spread)} ${(left.y + right.y) / 2 + (horizontal ? spread : 0)} ${right.x} ${right.y}`;
}

export function RelationshipOverviewCanvas({ tableViews, edges, selectedEdgeKey, onSelectEdge }: {
  tableViews: RelationshipTableView[];
  edges: RelationshipGraphEdge[];
  selectedEdgeKey: string;
  onSelectEdge: (edgeKey: string) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [capacity, setCapacity] = useState(3);
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setCapacity(Math.max(1, Math.floor(element.clientWidth / 250))));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const columns = Math.max(1, Math.min(capacity, Math.ceil(Math.sqrt(tableViews.length))));
  const positions = useMemo(() => tablePositions(tableViews, columns), [tableViews, columns]);
  const referenceTables = new Set(tableViews.filter((table) => table.locked).map((table) => table.tableKey));
  const isReference = (edge: RelationshipGraphEdge) => referenceTables.has(edge.leftTableKey) || referenceTables.has(edge.rightTableKey);
  return (
    <div ref={scrollRef} className="relationship-overview-scroll" tabIndex={0} role="region" aria-label="关系概览，可滚动查看全部表">
    <div className="relationship-graph relationship-overview-canvas" data-testid="relationship-overview-canvas" style={{ minHeight: Math.max(1, Math.ceil(tableViews.length / columns)) * 180 }}>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        {edges.map((edge, index) => {
          const left = positions.get(edge.leftTableKey);
          const right = positions.get(edge.rightTableKey);
          if (!left || !right) return null;
          const path = edgePath(left, right, index);
          const selected = selectedEdgeKey === edge.key ? ' selected' : '';
          const reference = isReference(edge);
          return (
            <g key={edge.key} className={`relationship-graph-edge ${relationshipQualityClass(edge)}${edge.saved ? '' : ' candidate'}${reference ? ' system-reference' : ''}${selected}`}>
              <path className="edge-line" d={path} vectorEffect="non-scaling-stroke" />
              <path className="hit-area" d={path} vectorEffect="non-scaling-stroke" onClick={() => { if (!reference) onSelectEdge(edge.key); }} />
              <circle className="edge-port" cx={left.x} cy={left.y} r={0.72} vectorEffect="non-scaling-stroke" />
              <circle className="edge-port" cx={right.x} cy={right.y} r={0.72} vectorEffect="non-scaling-stroke" />
            </g>
          );
        })}
      </svg>
      {edges.filter((edge) => edge.fieldMappings.length > 1 && !isReference(edge)).map((edge) => {
        const left = positions.get(edge.leftTableKey);
        const right = positions.get(edge.rightTableKey);
        if (!left || !right) return null;
        return (
          <button
            key={`${edge.key}-composite-label`}
            type="button"
            className={`relationship-overview-edge-label${selectedEdgeKey === edge.key ? ' active' : ''}`}
            style={{ left: `${(left.x + right.x) / 2}%`, top: `${(left.y + right.y) / 2}%` }}
            onClick={() => onSelectEdge(edge.key)}
          >
            <strong>同时满足</strong><span>{edge.fieldMappings.length} 字段</span>
          </button>
        );
      })}
      {tableViews.map((table) => {
        const position = positions.get(table.tableKey) ?? { x: 50, y: 50 };
        const connected = edges.filter((edge) => edge.leftTableKey === table.tableKey || edge.rightTableKey === table.tableKey);
        return (
          <button
            key={table.tableKey}
            type="button"
            className={`relationship-graph-node${table.locked ? ' system-reference' : ''}${connected.some((edge) => edge.key === selectedEdgeKey) ? ' active' : ''}`}
            style={{ left: `${position.x}%`, top: `${position.y}%` }}
            aria-disabled={table.locked || !connected.length}
            onClick={() => { if (!table.locked && connected[0]) onSelectEdge(connected[0].key); }}
          >
            <span className="relationship-graph-node-head">{table.locked ? <IconLockStroked /> : <IconGridView />}<b>{table.locked ? '系统引用' : `${table.relationshipCount} 条关联`}</b></span>
            <strong>{table.name}</strong><em>{table.rowCount} 行 · {table.fieldCount} 字段</em>
            <small>{table.connectedFieldNames.slice(0, 3).join('、') || '暂无匹配字段'}</small>
          </button>
        );
      })}
      {!edges.length && <div className="relationship-graph-empty"><strong>没有匹配的关系</strong><span>调整搜索词或切换筛选条件。</span></div>}
    </div>
    </div>
  );
}
