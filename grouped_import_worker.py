"""Isolate the native DuckDB writer. Only the authenticated HTTP parent owns the review key."""
import multiprocessing
from pathlib import Path

from grouped_import import BatchImportEngine, apply, receipts, signed_review
from import_dashboard_data import ImportValidationError
from product_hardening import run_audited_mutation
from web_agent.application_service import authorize_web_agent_execution_grant
from workspace_database import workspace_database


class _Control:
    def __init__(self, pipe):
        self.pipe = pipe

    def request(self, action, *args):
        self.pipe.send((action, args))
        return self.pipe.recv()

    def progress(self, *args):
        self.request("progress", *args)

    def check_canceled(self):
        self.request("check")

    def sign(self, stamp, actor, expiry):
        return self.request("sign", stamp, expiry)


def replay_only_request(body):
    confirm = body.get("confirm")
    replay_only = body.get("replayOnly", False)
    if confirm is True and replay_only is False:
        return False
    if confirm is False and replay_only is True:
        return True
    raise ValueError("请明确选择确认导入或仅核对原批次")


def _write(pipe, descriptor, root, spec, body):
    with pipe:
        try:
            scope = (spec.user_workspace_key, spec.workspace_key)
            if (descriptor.user_workspace_key, descriptor.workspace_key) != scope:
                raise ValueError("导入目标不匹配")
            replay_only = replay_only_request(body)
            op = _Control(pipe)
            with workspace_database(descriptor, project_root=Path(__file__).resolve().parent,
                                    purpose="grouped-import") as db:
                authorize_web_agent_execution_grant(db, spec, body)
                # This isolated writer holds all files until one commit. The
                # normal 1 GB interactive limit caused native failures on spill.
                db.execute("SET memory_limit = '3GB'")

                def write_group(target):
                    # The audit layer only invokes this callback on a replay miss.
                    if replay_only:
                        raise ValueError("未查到原批次的提交回执，本次核对没有写入。请重新确认后再导入。")
                    rows = apply(target, root, scope, body["intent"], (spec.actor, spec.role),
                                 op, BatchImportEngine(), body.get("plan"), body["token"], signer=op.sign)
                    op.request("committing")
                    return rows

                outcome = run_audited_mutation(db, spec, write_group)
                db.commit()
                rows = receipts(db, scope, spec.object_key) if outcome.replayed else outcome.value
            pipe.send(("done", (outcome, rows)))
        except (EOFError, BrokenPipeError):
            # Parent unavailable. No further commit handshake can succeed.
            return
        except (ValueError, ImportValidationError) as exc:
            pipe.send(("invalid", str(exc)))
        except Exception as exc:
            pipe.send(("failed", type(exc).__name__))


def execute(descriptor, root, spec, body, op):
    context = multiprocessing.get_context("spawn")
    channel, child = context.Pipe()
    worker = context.Process(target=_write, args=(child, descriptor, root, spec, body))
    worker.start()
    child.close()
    try:
        with channel:
            while True:
                try:
                    action, args = channel.recv()
                except (EOFError, OSError) as exc:
                    raise RuntimeError("批量写入进程异常结束，请核对原批次回执") from exc
                if action == "done":
                    return args
                if action == "invalid":
                    raise ValueError(args)
                if action == "failed":
                    raise RuntimeError(f"批量写入未返回成功回执（{args}），请核对原批次")
                op.check_canceled()
                response = None
                if action == "sign":
                    response = signed_review(args[0], (spec.actor, spec.role), args[1])
                elif action == "progress":
                    op.progress(*args)
                elif action == "committing":
                    op.set_cancelable(False, stage="committing", message="正在提交全部文件")
                    op.check_canceled()
                elif action != "check":
                    raise RuntimeError("未知的批量写入阶段")
                channel.send(response)
    finally:
        # Closing the pipe cancels a waiting worker before commit. Keep the
        # workspace lock until its transaction and all native handles are gone.
        worker.join()
        worker.close()
