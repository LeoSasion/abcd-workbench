"""Scoped, expiring review of historical evidence or a single creator name decision."""
import time

from field_equivalence_actions import signed_review
from field_equivalence_store import digest
from grouped_import import validate_token
from review_evidence import source_version
import trade_aliases
import trade_evidence
import trade_history
import trade_history_store as store
import trade_reconciliation as trade

FIELDS = {"supplement": {"uploadToken"}, "retire": {"batch"}, "alias": {"shop", "hid", "name"}}


def check_scope(db, scope):
    if scope != store.scope(db):
        raise ValueError("工作区已变更，请重新选择")


class ReviewChanged(ValueError):
    code = "TRADE_REVIEW_CHANGED"

    def __init__(self, reason="原表、历史依据或核对版本已变化"):
        super().__init__(reason + "，请重新核对后再继续")


def report_version(db, selection, actor, op):
    return digest(["trade-report-v1", store.scope(db), actor, selection,
                   source_version(db, selection, op.check_canceled, full_trade=True)])


def _reviewed_tables(db, body, actor, op, section):
    selection = body["selection"]
    try:
        tables = trade._tables(db, selection)
    except ValueError as exc:
        raise ReviewChanged(str(exc)) from exc
    if reason := trade.paused_sections(db, selection).get(section):
        raise ReviewChanged(reason)
    expected = body.get("reportVersion")
    if not isinstance(expected, str) or len(expected) != 64 or expected != report_version(db, selection, actor, op):
        raise ReviewChanged()
    return tables


def list_evidence(db, scope, body, op, *, actor, export=False):
    check_scope(db, scope)
    if not isinstance(body, dict) or set(body) - {"reportVersion"} != {"selection", "kind", "filters"}:
        raise ValueError("请指定要查看的清单与三张原表")
    selection, kind, options = body["selection"], body["kind"], body["filters"]
    tables = _reviewed_tables(db, body, actor, op, "hosts" if kind == "aliases" else "history")
    op.check_canceled()
    op.progress("querying", 15, "正在按店铺核对原始记录")
    if kind == "gaps":
        return trade_evidence.gap_report(db, selection, tables, options, op, export=export)
    if not export and kind == "records":
        return trade_history.records(db, selection, tables, options)
    if not export and kind == "batches":
        return trade_history.batches(db, selection, tables, options)
    if not export and kind == "aliases":
        return trade_aliases.candidates(db, selection, tables, options)
    raise ValueError("该清单或导出类型不受支持")


def validate(body, *, apply):
    keys = {"selection", "intent"}
    if apply:
        keys.update({"confirm", "requestKey", "token"})
    if not isinstance(body, dict) or set(body) - {"reportVersion"} != keys:
        raise ValueError("需要明确的原表与核对操作")
    intent = body["intent"]
    action = intent.get("action") if isinstance(intent, dict) else None
    if (not isinstance(action, str) or action not in FIELDS or set(intent) != FIELDS[action] | {"action"}
            or not all(isinstance(v, str) and len(v) <= 512 and (v.strip() or k == "name")
                       for k, v in intent.items())):
        raise ValueError("请选择单一补录文件、历史批次或同店主播")
    if apply and (body["confirm"] is not True or not all(isinstance(body[k], str) and
            0 < len(body[k].strip()) <= 180 for k in ("requestKey", "token"))):
        raise ValueError("请先预演，并确认本次操作")
    return action


def decide(db, root, scope, actor, body, op, *, apply=False):
    check_scope(db, scope)
    action = validate(body, apply=apply)
    if not actor[0] or actor[1] not in ("editor", "owner"):
        raise ValueError("当前角色不能维护经营核对")
    selection, intent = body["selection"], body["intent"]
    tables = _reviewed_tables(db, body, actor, op, "hosts" if action == "alias" else "history")
    op.check_canceled()
    if action == "alias":
        op.progress("querying", 30, "核实同店主播原名和已有映射")
        impact, evidence, execute = trade_aliases.plan(db, selection, tables, intent)
    else:
        impact, evidence, execute = trade_history.plan(db, root, selection, tables, intent, op)
    op.check_canceled()
    stamp = digest(["trade-v2", scope, selection, intent, body["reportVersion"], evidence, impact])
    if not apply:
        expiry = int(time.time()) + 900
        token = f"{expiry}.{signed_review(stamp, actor, expiry)}" if impact["canApply"] else ""
        return dict(impact=impact, token=token)
    validate_token(body["token"], lambda expiry: signed_review(stamp, actor, expiry))
    if not impact["canApply"]:
        raise ValueError("没有可以应用的变更")
    op.set_cancelable(False, stage="committing", message="保存核对依据与审计回执")
    store.advance(db, selection["orders"])
    execute()
    return impact
