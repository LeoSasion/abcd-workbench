import { useCallback, useEffect, useMemo, useState } from 'react';
import { IconChevronDown, IconChevronUp, IconGridView, IconHandle, IconLockStroked } from '@douyinfe/semi-icons';
import {
  Background,
  BackgroundVariant,
  Controls,
  ConnectionMode,
  Handle,
  MiniMap,
  NodeResizeControl,
  Position,
  ReactFlow,
  ResizeControlVariant,
  applyNodeChanges,
  useReactFlow,
  useUpdateNodeInternals,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
  type OnNodesChange,
  type XYPosition,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { inferRelationshipCardinality, relationshipFieldSemantic } from './fieldSemantics';
import type { RelationshipGraphEdge } from './metadataImpact';
import { relationshipQualityClass } from './relationshipModel';
import type { RelationshipTableView } from './relationshipCanvasModel';
import type { DashboardDataPayload } from './types';
import { readWorkspaceStorage, writeWorkspaceStorage } from './workspaceClient';

type TableNode = Node<RelationshipTableView & Record<string, unknown>, 'relationshipTable'>;
type StoredNodeLayout = XYPosition & { width: number; height: number };

const DEFAULT_NODE_WIDTH = 288;
const MAX_NODE_WIDTH = 560;
const NODE_HEADER_HEIGHT = 46;
const NODE_ROW_HEIGHT = 30;
const NODE_FOOTER_HEIGHT = 32;
const NODE_FRAME_HEIGHT = 2;
const DEFAULT_VISIBLE_FIELDS = 7;
const EXPAND_FIELD_BATCH = 8;
const MIN_VISIBLE_FIELDS = 3;
const MIN_NODE_HEIGHT = NODE_FRAME_HEIGHT + NODE_HEADER_HEIGHT + MIN_VISIBLE_FIELDS * NODE_ROW_HEIGHT + NODE_FOOTER_HEIGHT;

function nodeHeightForFields(fieldCount: number, includeFooter = fieldCount > DEFAULT_VISIBLE_FIELDS) {
  const visibleCount = Math.max(1, fieldCount);
  return NODE_FRAME_HEIGHT + NODE_HEADER_HEIGHT + visibleCount * NODE_ROW_HEIGHT + (includeFooter ? NODE_FOOTER_HEIGHT : 0);
}

function defaultNodeHeight(fieldCount: number) {
  return nodeHeightForFields(Math.min(fieldCount, DEFAULT_VISIBLE_FIELDS), fieldCount > DEFAULT_VISIBLE_FIELDS);
}

function decodeStoredLayout<T extends XYPosition>(text: string | null): Record<string, T> {
  if (!text) return {};
  try {
    const layout = JSON.parse(text);
    return layout && typeof layout === 'object' && !Array.isArray(layout) ? layout : {};
  } catch {
    return {};
  }
}

function storedLayout() {
  return decodeStoredLayout<StoredNodeLayout>(readWorkspaceStorage('biRelationshipModelLayout:v2'));
}

function storedNode<T extends XYPosition>(layout: Record<string, T>, key: string): T | undefined {
  const node = Object.prototype.hasOwnProperty.call(layout, key) ? layout[key] : undefined;
  return node && Number.isFinite(node.x) && Number.isFinite(node.y) ? node : undefined;
}

function writeStoredLayout(tableKey: string, layout: StoredNodeLayout) {
  if (typeof window === 'undefined') return;
  try {
    writeWorkspaceStorage('biRelationshipModelLayout:v2', JSON.stringify({ ...storedLayout(), [tableKey]: layout }));
  } catch {
  }
}

function finiteDimension(value: number | undefined, fallback: number, minimum: number, maximum: number) {
  return Number.isFinite(value) ? Math.min(maximum, Math.max(minimum, Number(value))) : fallback;
}

function createNodes(tables: RelationshipTableView[], current: TableNode[] = []) {
  const saved = storedLayout();
  const legacyPositions = decodeStoredLayout<XYPosition>(readWorkspaceStorage('biRelationshipModelLayout:v1'));
  const existing = new Map(current.map((node) => [node.id, node]));
  const columns = Math.max(2, Math.ceil(Math.sqrt(tables.length)));
  return tables.map((table, index): TableNode => {
    const currentNode = existing.get(table.tableKey);
    const savedNode = storedNode(saved, table.tableKey);
    const defaultHeight = defaultNodeHeight(table.fields.length);
    const maximumHeight = Math.max(520, nodeHeightForFields(table.fields.length));
    const width = finiteDimension(currentNode?.width ?? currentNode?.measured?.width ?? savedNode?.width, DEFAULT_NODE_WIDTH, DEFAULT_NODE_WIDTH, MAX_NODE_WIDTH);
    const height = finiteDimension(currentNode?.height ?? currentNode?.measured?.height ?? savedNode?.height, defaultHeight, Math.min(MIN_NODE_HEIGHT, defaultHeight), maximumHeight);
    return {
      id: table.tableKey,
      type: 'relationshipTable',
      data: table,
      width,
      height,
      position: currentNode?.position ?? (savedNode ? { x: savedNode.x, y: savedNode.y } : undefined) ?? storedNode(legacyPositions, table.tableKey) ?? {
        x: (index % columns) * (DEFAULT_NODE_WIDTH + 48),
        y: Math.floor(index / columns) * (nodeHeightForFields(DEFAULT_VISIBLE_FIELDS, true) + 48),
      },
    };
  });
}

const handleId = (side: 'source' | 'target', field: string) => `${side}:${encodeURIComponent(field)}`;

function fieldFromHandle(id: string | null | undefined) {
  if (!id || !/^(source|target):/.test(id)) return '';
  try {
    return decodeURIComponent(id.slice(id.indexOf(':') + 1));
  } catch {
    return '';
  }
}

function TableCard({ id, data, selected, width, height, isConnectable }: NodeProps<TableNode>) {
  const { getNode, updateNode } = useReactFlow<TableNode>();
  const updateNodeInternals = useUpdateNodeInternals();
  const actualHeight = height ?? defaultNodeHeight(data.fields.length);
  const hasExpandableFields = data.fields.length > DEFAULT_VISIBLE_FIELDS;
  const visibleFieldCount = hasExpandableFields
    ? Math.min(data.fields.length, Math.max(MIN_VISIBLE_FIELDS, Math.floor((actualHeight - NODE_FRAME_HEIGHT - NODE_HEADER_HEIGHT - NODE_FOOTER_HEIGHT) / NODE_ROW_HEIGHT)))
    : data.fields.length;
  const visibleFields = data.fields.slice(0, visibleFieldCount);
  const hiddenFieldCount = Math.max(0, data.fields.length - visibleFieldCount);
  const fieldsId = `relationship-node-fields-${encodeURIComponent(id)}`;

  const resizeToFieldCount = useCallback((nextFieldCount: number) => {
    const nextHeight = nodeHeightForFields(nextFieldCount, hasExpandableFields);
    const node = getNode(id);
    updateNode(id, { height: nextHeight });
    writeStoredLayout(id, {
      x: node?.position.x ?? 0,
      y: node?.position.y ?? 0,
      width: node?.width ?? node?.measured?.width ?? width ?? DEFAULT_NODE_WIDTH,
      height: nextHeight,
    });
    requestAnimationFrame(() => updateNodeInternals(id));
  }, [getNode, hasExpandableFields, id, updateNode, updateNodeInternals, width]);

  return (
    <>
      {selected && (
        <NodeResizeControl
          className="nodrag relationship-node-resize-control"
          position="bottom-right"
          variant={ResizeControlVariant.Handle}
          minWidth={DEFAULT_NODE_WIDTH}
          minHeight={Math.min(MIN_NODE_HEIGHT, defaultNodeHeight(data.fields.length))}
          maxWidth={MAX_NODE_WIDTH}
          maxHeight={Math.max(520, nodeHeightForFields(data.fields.length))}
          onResizeEnd={(_, params) => {
            writeStoredLayout(id, { x: params.x, y: params.y, width: params.width, height: params.height });
            requestAnimationFrame(() => updateNodeInternals(id));
          }}
        >
          <span role="img" aria-label="拖动调整节点大小" title="拖动调整节点大小"><IconHandle aria-hidden="true" /></span>
        </NodeResizeControl>
      )}
      <article className={`relationship-table-node${data.locked ? ' system-reference' : ''}${selected ? ' selected' : ''}`}>
        <header className="relationship-table-node-drag-handle">
          {data.locked ? <IconLockStroked /> : <IconGridView />}
          <div><strong title={data.name}>{data.name}</strong><small>{data.rowCount} 行 · {data.fieldCount} 字段</small></div>
          <b>{data.locked ? '系统引用' : data.relationshipCount}</b>
        </header>
        <div className="relationship-table-fields nodrag nowheel" id={fieldsId}>
          {visibleFields.map((field) => {
            const fieldConnectable = isConnectable && data.connectableFields.includes(field.name);
            return (
              <div key={field.name} className={`relationship-table-field${field.relationshipCount ? ' connected' : ''}${field.saved ? ' saved' : ''}${fieldConnectable ? ' connectable' : ''}`}>
                <Handle type="target" position={Position.Left} id={handleId('target', field.name)} className="relationship-field-handle" isConnectable={fieldConnectable} isConnectableStart={fieldConnectable} isConnectableEnd={fieldConnectable} />
                <span title={field.name}>{field.name}</span><em>{field.roleLabel}</em>
                {field.relationshipCount > 0 && <b>{field.relationshipCount}</b>}
                <Handle type="source" position={Position.Right} id={handleId('source', field.name)} className="relationship-field-handle" isConnectable={fieldConnectable} isConnectableStart={fieldConnectable} isConnectableEnd={fieldConnectable} />
              </div>
            );
          })}
        </div>
        {hasExpandableFields && (
          <footer className="relationship-table-node-footer nodrag nowheel">
            <button
              type="button"
              aria-expanded={hiddenFieldCount === 0}
              aria-controls={fieldsId}
              aria-label={hiddenFieldCount ? `展开更多字段，还有 ${hiddenFieldCount} 个` : '收起字段'}
              title={hiddenFieldCount ? `展开更多字段，还有 ${hiddenFieldCount} 个` : '收起字段'}
              onClick={() => resizeToFieldCount(hiddenFieldCount
                ? Math.min(data.fields.length, visibleFieldCount + EXPAND_FIELD_BATCH)
                : DEFAULT_VISIBLE_FIELDS)}
            >
              {hiddenFieldCount ? <IconChevronDown aria-hidden="true" /> : <IconChevronUp aria-hidden="true" />}
              <span>{hiddenFieldCount ? `展开 ${Math.min(EXPAND_FIELD_BATCH, hiddenFieldCount)} 个` : '收起'}</span>
            </button>
          </footer>
        )}
      </article>
    </>
  );
}

const nodeTypes = { relationshipTable: TableCard };

export function RelationshipModelCanvas({ payload, tableViews, edges, selectedEdgeKey, onSelectEdge, onConnectFields, readOnly = false }: {
  payload: DashboardDataPayload;
  tableViews: RelationshipTableView[];
  edges: RelationshipGraphEdge[];
  selectedEdgeKey: string;
  onSelectEdge: (edgeKey: string) => void;
  onConnectFields: (connection: { leftTableKey: string; leftField: string; rightTableKey: string; rightField: string }) => void;
  readOnly?: boolean;
}) {
  const [nodes, setNodes] = useState(() => createNodes(tableViews));
  const onNodesChange = useCallback<OnNodesChange<TableNode>>((changes) => {
    setNodes((current) => applyNodeChanges(changes, current));
  }, []);
  const referenceTableKeys = useMemo(() => new Set(tableViews.filter((table) => table.locked).map((table) => table.tableKey)), [tableViews]);
  const connectableFieldsByTable = useMemo(() => new Map(tableViews.map((table) => [table.tableKey, new Set(table.connectableFields)])), [tableViews]);

  useEffect(() => setNodes((current) => createNodes(tableViews, current)), [setNodes, tableViews]);

  const flowEdges = useMemo<Edge[]>(() => edges.flatMap((edge) => edge.fieldMappings.map((mapping, index) => ({
    id: `${edge.key}::mapping-${index}`,
    source: edge.leftTableKey,
    sourceHandle: handleId('source', mapping.leftField),
    target: edge.rightTableKey,
    targetHandle: handleId('target', mapping.rightField),
    type: 'smoothstep',
    className: `relationship-model-edge ${relationshipQualityClass(edge)}${edge.saved ? '' : ' candidate'}${edge.fieldMappings.length > 1 ? ' composite' : ''}${referenceTableKeys.has(edge.leftTableKey) || referenceTableKeys.has(edge.rightTableKey) ? ' system-reference' : ''}`,
    label: index === 0
      ? edge.fieldMappings.length > 1
        ? `同时满足 · ${edge.fieldMappings.length} 字段`
        : inferRelationshipCardinality(
          relationshipFieldSemantic(payload, edge.leftTableKey, mapping.leftField),
          relationshipFieldSemantic(payload, edge.rightTableKey, mapping.rightField),
        ).shortLabel
      : '',
    labelStyle: { fill: 'var(--bi-muted-strong)', fontSize: 11 },
    selected: selectedEdgeKey === edge.key,
    data: { relationshipKey: edge.key, readOnly: referenceTableKeys.has(edge.leftTableKey) || referenceTableKeys.has(edge.rightTableKey) },
  }))), [edges, payload, referenceTableKeys, selectedEdgeKey]);

  const connectFields = useCallback((connection: Connection) => {
    const leftField = fieldFromHandle(connection.sourceHandle);
    const rightField = fieldFromHandle(connection.targetHandle);
    if (
      connection.source
      && connection.target
      && connection.source !== connection.target
      && connectableFieldsByTable.get(connection.source)?.has(leftField)
      && connectableFieldsByTable.get(connection.target)?.has(rightField)
    ) {
      onConnectFields({ leftTableKey: connection.source, leftField, rightTableKey: connection.target, rightField });
    }
  }, [connectableFieldsByTable, onConnectFields]);

  const validConnection = useCallback((connection: Connection | Edge) => {
    const sourceField = fieldFromHandle(connection.sourceHandle);
    const targetField = fieldFromHandle(connection.targetHandle);
    return Boolean(
      connection.source !== connection.target
      && connectableFieldsByTable.get(connection.source)?.has(sourceField)
      && connectableFieldsByTable.get(connection.target)?.has(targetField),
    );
  }, [connectableFieldsByTable]);

  return (
    <div className="relationship-model-canvas" data-testid="relationship-model-canvas">
      <ReactFlow
        nodes={nodes}
        edges={flowEdges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeDragStop={(_, node) => writeStoredLayout(node.id, {
          x: node.position.x,
          y: node.position.y,
          width: node.width ?? node.measured?.width ?? DEFAULT_NODE_WIDTH,
          height: node.height ?? node.measured?.height ?? defaultNodeHeight(node.data.fields.length),
        })}
        onEdgeClick={(_, edge) => { if (!edge.data?.readOnly) onSelectEdge(String(edge.data?.relationshipKey ?? edge.id)); }}
        onConnect={readOnly ? undefined : connectFields}
        isValidConnection={readOnly ? () => false : validConnection}
        connectionMode={ConnectionMode.Loose}
        nodesConnectable={!readOnly}
        fitView
        fitViewOptions={{ padding: 0.16, minZoom: 0.55, maxZoom: 1 }}
        minZoom={0.35}
        maxZoom={1.6}
        panOnScroll
        panOnDrag={[1, 2]}
        deleteKeyCode={null}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="var(--bi-bg-grid)" />
        <Controls showInteractive={false} position="bottom-left" />
        <MiniMap className="relationship-model-minimap" nodeColor="var(--bi-accent-soft)" />
      </ReactFlow>
    </div>
  );
}
