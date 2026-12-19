import type { FieldPair } from './useRelationshipWorkbenchController';
import { fieldSemanticRoleLabel } from './fieldSemantics';
import type { RelationshipGraphEdge } from './metadataImpact';
import type { DashboardDataPayload, NavigationModule, ReferenceSourceConfig } from './types';

export type RelationshipTableView = {
  tableKey: string;
  name: string;
  rowCount: number;
  fieldCount: number;
  fields: Array<{ name: string; roleLabel: string; relationshipCount: number; saved: boolean }>;
  connectableFields: string[];
  connectedFieldNames: string[];
  relationshipCount: number;
  kind: 'table' | 'system-reference';
  locked: boolean;
};

const fieldKey = (tableKey: string, field: string) => `${tableKey}::${field}`;

export function buildRelationshipTableViews(
  payload: DashboardDataPayload,
  tableModules: NavigationModule[],
  edges: RelationshipGraphEdge[],
  referenceSources: ReferenceSourceConfig[] = [],
): RelationshipTableView[] {
  const roles = new Map((payload.config.fieldSemantics ?? []).map((item) => [fieldKey(item.tableKey, item.field), item.role]));
  const edgeStateByField = new Map<string, [number, boolean]>();
  edges.forEach((edge) => {
    edge.fieldMappings.flatMap((mapping) => [
      fieldKey(edge.leftTableKey, mapping.leftField),
      fieldKey(edge.rightTableKey, mapping.rightField),
    ]).forEach((key) => {
      const [count, saved] = edgeStateByField.get(key) ?? [0, false];
      edgeStateByField.set(key, [count + 1, saved || edge.saved]);
    });
  });

  const moduleTableKeys = new Set(tableModules.map((module) => module.tableKey));
  const sources = [
    ...tableModules.map((module) => ({ tableKey: module.tableKey, name: module.name, columns: payload.tableColumns[module.tableKey] ?? [], relationshipKeyFields: payload.tableColumns[module.tableKey] ?? [], rowCount: payload.summary.tableCounts[module.tableKey] ?? 0, kind: 'table' as const, locked: false })),
    ...referenceSources.filter((source) => source.exists && !moduleTableKeys.has(source.tableKey)).map((source) => ({
      tableKey: source.tableKey,
      name: source.name,
      columns: source.columns,
      relationshipKeyFields: source.pluginEnabled ? source.relationshipKeyFields : [],
      rowCount: source.rowCount,
      kind: 'system-reference' as const,
      locked: true,
    })),
  ];
  return sources.map((source) => {
    const columns = source.columns;
    const fields = columns.map((name) => {
      const key = fieldKey(source.tableKey, name);
      const [relationshipCount, saved] = edgeStateByField.get(key) ?? [0, false];
      return { name, roleLabel: fieldSemanticRoleLabel(roles.get(key)), relationshipCount, saved };
    }).sort((left, right) => right.relationshipCount - left.relationshipCount);
    return {
      tableKey: source.tableKey,
      name: source.name,
      rowCount: source.rowCount,
      fieldCount: columns.length,
      fields,
      connectableFields: source.relationshipKeyFields.filter((field) => columns.includes(field)),
      connectedFieldNames: fields.filter((field) => field.relationshipCount).map((field) => field.name),
      relationshipCount: edges.filter((edge) => edge.leftTableKey === source.tableKey || edge.rightTableKey === source.tableKey).length,
      kind: source.kind,
      locked: source.locked,
    };
  });
}

export function resolveCanvasReference(connection: FieldPair, sources: ReferenceSourceConfig[], edges: RelationshipGraphEdge[]):
  { existing: RelationshipGraphEdge } | { error: string } | { tableKey: string; sourceField: string } | null {
  const left = sources.find((ref) => ref.tableKey === connection.leftTableKey);
  const right = sources.find((ref) => ref.tableKey === connection.rightTableKey);
  const referenceSource = left ?? right;
  if (!referenceSource) return null;
  const existing = edges.find((edge) => edge.fieldMappings.some((mapping) =>
    (edge.leftTableKey === connection.leftTableKey && edge.rightTableKey === connection.rightTableKey && mapping.leftField === connection.leftField && mapping.rightField === connection.rightField)
    || (edge.rightTableKey === connection.leftTableKey && edge.leftTableKey === connection.rightTableKey && mapping.rightField === connection.leftField && mapping.leftField === connection.rightField)));
  if (existing) return { existing };
  const referenceField = left ? connection.leftField : connection.rightField;
  if ((left && right) || referenceSource.tableKey !== '达人映射' || !referenceSource.relationshipKeyFields.includes(referenceField)) {
    return { error: '达人映射仅允许通过达人ID建立关系' };
  }
  return { tableKey: left ? connection.rightTableKey : connection.leftTableKey, sourceField: left ? connection.rightField : connection.leftField };
}
