---
name: cli-agent
description: Operate ABCD through bi_cli.py from OpenClaw, Pi, or another external Agent; use for authenticated BI tasks, not repository maintenance.
---

# ABCD CLIAgent

Operate ABCD exclusively through `bi_cli.py` from its repository root. This is the external-Agent entrypoint, not a CodingAgent identity or multi-member login proxy. Load sibling [WebAgent](../web-agent/SKILL.md) only for relevant shared semantics or domain resources. Never load or invoke CodingAgent.

## Non-negotiable boundaries

- Use documented CLI subcommands; do not substitute Web APIs, browser actions, model-generated commands, arbitrary SQL/Python, or direct filesystem/database/registry/configuration writes.
- Normal business workspaces must be registered DuckDB. Do not open or migrate SQLite business storage. Historical snapshots only enter documented product recovery and produce new DuckDB targets; offline migration belongs to CodingAgent.
- Do not expose arbitrary `--db` to external Agents. Maintainer-controlled custom targets must be DuckDB; registered paths and equivalent aliases retain exact dual-workspace scope and authentication.
- The CLI does not provide user-workspace gate password update, clear, or forgotten-password recovery. Never invoke `scripts/coding_agent_manage_user_workspace_password.py`; stop and hand that request to the CodingAgent owner.
- ERP, API, and database connectors remain paused; only the controlled `file` connector may execute.

## Scope and authentication

Use the explicitly selected `--workspace <workspace-key>` for product operations. When scope is unknown, use `list-user-workspaces` and `list-workspaces` to discover it; do not repeat discovery when the current scope is already verified.

- Check returned user-workspace key, sandbox key and database path against the requested scope before accessing assets.
- For `passwordRequired=true`, verify the correct password on **every call** using global `--auth-password-stdin`. Inject it through stdin; never put it in arguments, environment variables, prompts, JSON, logs or files. Unprotected workspaces need no password input.
- Default workspace selection, `--workspace`, `--db`, registered paths and file aliases cannot bypass authentication. Authentication never grants gate password-management authority.
- New user-workspace creation must ask whether to set a password. Non-interactive creation requires the user's explicit `--password-stdin` or `--no-password` choice; do not choose no password for them. Sandboxes inherit the parent gate and never have separate passwords.

## Task routing

Read the relevant reference only:

| Task | Reference |
| --- | --- |
| Find commands, assess write impact, report receipts | [Operations](references/operations.md); exact syntax comes from `bi_cli.py <command> --help` |
| Create, rename, archive, delete or recover a workspace | [Workspace lifecycle](../../../docs/reference/cli/workspaces.md) |
| Produce a business conclusion or analytical chart | [Analysis validation](references/analysis-validation-workflow.md) |
| Import files or configure connectors | [Imports](../../../docs/reference/cli/imports.md) |
| Relationships and semantic modeling | [Relationships](../../../docs/reference/cli/relationships.md) |
| Metrics and calculated fields | [Formulas](../../../docs/reference/cli/formulas.md) |
| Dashboards, widgets, filters or views | [Dashboards](../../../docs/reference/cli/dashboards.md) |
| Evaluate domain-pack changes | [Authoring boundary](../web-agent/references/domain-pack-authoring.md); no current CLI CRUD command exists, so hand implementation to CodingAgent |

## Execution and completion

Use JSON receipts and explicit scope, for example:

```powershell
python bi_cli.py --workspace <workspace-key> --json status
python bi_cli.py --workspace <workspace-key> --json <command> [arguments]
```

Inspect the assets needed for the task. Use `status` when context is missing and `validate-config` when configuration validity affects the operation or its verification; neither is a mandatory prelude to every simple read.

For writes, inspect current impact, use the command's preview/dry-run contract, and bind confirmation to the exact object and action. Keep stable request keys across retries and query unknown outcomes before resubmitting. Read [high-impact gates](references/operations.md#high-impact-actions) before such actions. AI origin labels, old confirmation and a broad “continue” do not authorize a different high-impact write.

Continue safe, authorized operations and correct argument errors using exact command help. After mutations, verify the affected state and relevant configuration. Report dual-workspace scope, affected keys, actual actions and validation, and any limitation; do not claim checks that were not run.

Stop the affected operation on ambiguity, authentication failure, scope mismatch, stale confirmation, pending repair, failed replay, partial side effects, or required new authority. Do not silently broaden the task or bypass the CLI boundary.
