import { useMemo, useState } from 'react';

import { manageableCalculatedFields } from './formulaManagementModel';
import type { CalculatedFieldConfig } from './types';

const EDITABLE_CALCULATED_PROPERTIES = ['label', 'enabled', 'agentManaged', 'format'] as const;
type EditableCalculatedProperty = typeof EDITABLE_CALCULATED_PROPERTIES[number];

function sameJson(left: unknown, right: unknown) {
  return JSON.stringify(left) === JSON.stringify(right);
}

function editablePropertyChanged(key: EditableCalculatedProperty, original: CalculatedFieldConfig, draft: CalculatedFieldConfig) {
  return key === 'format'
    ? !sameJson(original.format ?? {}, draft.format ?? {})
    : original[key] !== draft[key];
}

export function calculatedFieldChanged(original: CalculatedFieldConfig | undefined, draft: CalculatedFieldConfig) {
  return !original || EDITABLE_CALCULATED_PROPERTIES.some((key) => editablePropertyChanged(key, original, draft));
}

function savedCatalog(fields: CalculatedFieldConfig[] | undefined, owner: string) {
  const rows = manageableCalculatedFields(fields).map((field) => ({
    ...field, dependencies: { ...field.dependencies }, format: { ...field.format },
  }));
  return { owner, signature: JSON.stringify(rows), rows };
}

function retainCalculatedFieldEdits(
  saved: CalculatedFieldConfig[], current: CalculatedFieldConfig[],
  submitted: CalculatedFieldConfig[], previous: CalculatedFieldConfig[],
) {
  return saved.map((field) => {
    const matches = (item: CalculatedFieldConfig) => item.fieldKey === field.fieldKey && item.tableKey === field.tableKey;
    const after = current.find(matches);
    if (!after) return field;
    const before = submitted.find(matches);
    if (!before) return sameJson(previous.find(matches), field) ? after : field;
    let merged = field;
    for (const key of EDITABLE_CALCULATED_PROPERTIES) {
      if (editablePropertyChanged(key, before, after)) merged = { ...merged, [key]: after[key] };
    }
    return merged;
  });
}

export function useFormulaCatalogDraft(rawFields: CalculatedFieldConfig[] | undefined, owner: string, saving: boolean) {
  const saved = useMemo(() => savedCatalog(rawFields, owner), [rawFields, owner]);
  const [draft, setDraft] = useState(saved);

  // Reconnect can see a bulk save before its own receipt arrives.
  if (draft.owner !== owner || (!saving && draft.signature !== saved.signature)) setDraft(saved);

  function update(fieldKey: string, patch: Partial<CalculatedFieldConfig>) {
    setDraft((current) => ({
      ...current,
      rows: current.rows.map((field) => field.fieldKey === fieldKey ? { ...field, ...patch } : field),
    }));
  }

  function acceptReceipt(fields: CalculatedFieldConfig[] | undefined, submitted: CalculatedFieldConfig[]) {
    const next = savedCatalog(fields, owner);
    setDraft((current) => {
      if (current.owner !== owner) return current;
      if (draft.signature !== current.signature) return next;
      return { ...next, rows: retainCalculatedFieldEdits(next.rows, current.rows, submitted, saved.rows) };
    });
  }

  return { fields: draft.rows, originalFields: saved.rows, update, acceptReceipt, restore: () => setDraft(saved) };
}
