"""Stage-1 dispatch. Future contracts remain explicitly unavailable."""
import sqlite3
from contextlib import closing

from .operations import Operations
from .protocol import COMMANDS, ERRORS, Fault, failure, strict_load, success, validate
from .store import receipt, replay, transaction
from .workspace import Workspace, translate_sql
from . import ingestion
from .upgrade import upgrade
from .sources import Sources
from . import generation
from .templates import Templates
from . import resumes, deliveries
from .builds import Builds
from . import ingestion_review

SUPPORTED = {"workspace init", "workspace status", "request read", "operation inspect",
             "operation recover", "workspace upgrade", "backup create", "backup inspect"} | ingestion.SUPPORTED | generation.SUPPORTED | resumes.SUPPORTED | deliveries.SUPPORTED | ingestion_review.SUPPORTED

PUBLIC_SUPPORTED = SUPPORTED - ingestion_review.INTERNAL_COMMANDS


def dispatch(root, relative, req, hook=None):
    ws = Workspace(root, relative, hook)
    command = req["command"]
    validate(req, command.replace(" ", "_") + "_request")
    if command not in SUPPORTED:
        raise Fault("RUNTIME_UNAVAILABLE", "Command belongs to a later implementation stage")
    if command == "workspace init":
        return ws.init(req)
    if command == "workspace status":
        return success(req, ws.status(req.get("workspace_id")))
    if command == 'workspace upgrade':
        return upgrade(ws, req)
    meta = ws.identity(req["workspace_id"])
    if command in ingestion_review.SUPPORTED:
        return ingestion_review.dispatch(ws, req)
    if command in deliveries.SUPPORTED:
        return deliveries.dispatch(ws, req)
    if command in resumes.SUPPORTED:
        return resumes.dispatch(ws, req)
    if command in generation.SUPPORTED:
        return generation.dispatch(ws, req)
    if command in ingestion.SUPPORTED:
        return ingestion.dispatch(ws, req)
    ops = Operations(ws)
    if command == "request read":
        rid = req["data"]["lookup_request_id"]
        with closing(ws.db(readonly=True)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
            operations = db.execute("SELECT * FROM file_operations WHERE request_id=? ORDER BY operation_id", (rid,)).fetchall()
            data = dict(lookup_request_id=rid, state=row["state"] if row else ("in_progress" if operations else "not_found"),
                        command=row["command"] if row else (strict_load(operations[0]['manifest_json'].encode())['request']['command'] if operations else None),
                        payload_hash=row["payload_hash"] if row else (operations[0]["payload_hash"] if operations else None),
                        operation_ids=[r["operation_id"] for r in operations],
                        response=strict_load(row["response_json"].encode()) if row else None)
        return success(req, data)
    if command == "operation inspect":
        with closing(ws.db(readonly=True)) as db:
            row = db.execute('SELECT kind FROM file_operations WHERE operation_id=?', (req['data']['operation_id'],)).fetchone()
        if row and row[0]=="delivery":
            return success(req, deliveries.Deliveries(ws).inspect(req["data"]["operation_id"]))
        if row and row[0] in ("resume_source", "resume_build"):
            handler = resumes.Projects(ws) if row[0] == "resume_source" else Builds(ws)
            return success(req, handler.inspect(req["data"]["operation_id"]))
        if row and row[0].startswith('source_'):
            return success(req, Sources(ws).inspect(req['data']['operation_id']))
        if row and row[0] == 'template':
            return success(req, Templates(ws).inspect(req['data']['operation_id']))
        return success(req, ops.inspect(req["data"]["operation_id"]))
    if command == "operation recover":
        with closing(ws.db(readonly=True)) as db:
            row = db.execute('SELECT kind FROM file_operations WHERE operation_id=?', (req['data']['operation_id'],)).fetchone()
        if row and row[0]=="delivery":
            return deliveries.Deliveries(ws).recover(req)
        if row and row[0] in ("resume_source", "resume_build"):
            handler = resumes.Projects(ws) if row[0] == "resume_source" else Builds(ws)
            return handler.recover(req)
        if row and row[0].startswith('source_'):
            return Sources(ws).recover(req)
        if row and row[0] == 'template':
            return Templates(ws).recover(req)
        return ops.recover(req)
    if command == "backup create":
        return ops.create(req)
    if command == "backup inspect":
        return success(req, ops.backup_inspect(req["data"]["backup_id"]))


def execute(root, relative, req, hook=None):
    safe = {}
    try:
        if not isinstance(req, dict) or req.get("command") not in COMMANDS:
            raise Fault("INVALID_INPUT", "Unknown command or request envelope")
        safe = {"command": req["command"]}
        if isinstance(req.get("request_id"), str):
            try:
                validate(req["request_id"], "Id")
                safe["request_id"] = req["request_id"]
            except Fault:
                pass
        response = dispatch(root, relative, req, hook)
        validate(response, req["command"].replace(" ", "_") + "_response")
        return response, 0 if response['ok'] else ERRORS[response['error']['code']]['exit_code']
    except Fault as exc:
        return failure(safe, exc), ERRORS[exc.code]["exit_code"]
    except sqlite3.Error as exc:
        fault = translate_sql(exc)
        return failure(safe, fault), ERRORS[fault.code]["exit_code"]
    except OSError:
        return failure(safe, Fault("IO_ERROR", "File operation failed; inspect receipt and recovery state")), 5
    except (KeyError, TypeError, ValueError):
        return failure(safe, Fault("FILE_CORRUPT", "Stored metadata is malformed; no automatic repair")), 4
