# CLI command and mutation reference

Read for command discovery, high-impact writes, or detailed receipts. Run only the commands relevant to the request; this catalog does not authorize their execution. Workspace lifecycle examples and authentication rules are maintained in [workspaces](../../../../docs/reference/cli/workspaces.md).

## Capability index

Use `<command> --help` for final syntax.

- System and audit: `ask`, `status`, `validate-config`, `refresh-data`, `system-events`, `audit-events`, `export-config`, `apply-config`, `preferences`, `llm-config`.
- User workspaces: `list-user-workspaces`, `create-user-workspace`, `rename-user-workspace`, `archive-user-workspace`, `restore-user-workspace`, `list-workspace-members`, `set-workspace-member`.
- Sandboxes and recovery points: `list-workspaces`, `create-workspace`, `rename-workspace`, `archive-workspace`, `restore-workspace`, `delete-workspace`, `list-workspace-snapshots`, `verify-workspace-snapshot`, `create-workspace-snapshot`.
- Data sources and fields: `list-tables`, `inspect-table`, `rename-source`, `delete-source`, `set-field-config`, `prune-ai-metadata`.
- Semantics and metrics: `infer-semantics`, `list-semantics`, `set-semantic`, `infer-metrics`, `list-metrics`, `add-metric`, `query-metric`, `list-calculated-fields`, `add-calculated-field`.
- Queries and indexes: `query`, `query-table`, `recommend-indexes`, `create-index`.
- Views: `list-views`, `copy-view`.
- Dashboards: `list-dashboards`, `add-dashboard`, `copy-dashboard`, `rename-dashboard`, `retarget-dashboard-widgets`, `remove-dashboard`, `dashboard-versions`, `restore-dashboard-version`.
- Widgets: `recommend-widgets`, `add-recommended-widgets`, `add-widget`, `set-widget`, `copy-widget`, `remove-widget`, `add-relationship-widget`.
- Filters: `list-filters`, `add-filter`, `set-filter`, `remove-filter`, `remove-stale-filters`, `clear-filters`.
- Relationships: `recommend-relationships`, `list-relationships`, `add-relationship`, `remove-relationship`, `preview-relationship`, `query-relationship`, `link-relationship-widgets`, `relationship-validation-history`.
- Imports: `preview-import`, `import-file`, `set-import-policy`, `list-import-jobs`, `remove-import-job`.
- Connectors: `list-connectors`, `save-connector`, `sync-connector`, `remove-connector`, `douyin-auth`.

## High-impact actions

Apply these gates:

- `apply-config --yes`: preview and confirm the exact configuration target.
- `import-file --mode replace|merge`: preview the file, destination, key strategy, and affected rows.
- `sync-connector ... --yes`: allow only the executable `file` connector and confirm the target.
- `delete-source ... --yes`: confirm the exact object and recovery boundary. `delete-workspace ... --yes --confirm-name "<current-full-name>"` additionally requires the current complete sandbox name to match exactly.
- `restore-dashboard-version ... --yes`: confirm dashboard and version.
- `create-index ... --yes`: review the recommendation and target table.
- `set-import-policy`: review overwrite and merge behavior.
- Asset removal commands: confirm each dashboard, widget, filter, relationship, or import job.

Stop on ambiguity, authentication failure, scope mismatch, stale confirmation, pending repair, failed replay, or partial side effects. Do not silently broaden the operation.

## Final receipt

Report:

- user-workspace key and sandbox key;
- commands actually executed, without secrets;
- affected object keys and row counts where available;
- preview and confirmation status for high-impact actions;
- task-specific readback and any `validate-config` result actually obtained;
- whether the task completed, made no change, or was blocked;
- exact retryable limitation without bypassing the CLI boundary.
