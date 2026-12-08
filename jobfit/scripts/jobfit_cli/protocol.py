"""Strict wire validation and versioned deterministic JSON encoding."""
import hashlib
import json
import math
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


def contracts():
    bundled = Path(__file__).parent / "contracts/v1"
    return bundled if bundled.exists() else Path(__file__).resolve().parents[3] / "schemas/v1"


SCHEMA = json.loads((contracts() / "contract.schema.json").read_text(encoding="utf-8"))
COMMANDS = {v["command"]: v for v in json.loads((contracts() / "commands.json").read_text(encoding="utf-8"))["commands"]}
ERRORS = {v["code"]: v for v in json.loads((contracts() / "errors.json").read_text(encoding="utf-8"))["errors"]}


class Fault(Exception):
    def __init__(self, code, message, operation_id=None):
        super().__init__(message)
        self.code, self.operation_id = code, operation_id


def strict_load(raw):
    if len(raw) > 8 * 1024 * 1024:
        raise Fault("INVALID_INPUT", "JSON exceeds 8 MiB")

    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError("duplicate key")
            result[k] = v
        return result

    def check(v, depth=0):
        if depth > 32:
            raise ValueError("JSON exceeds 32 levels")
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("nonfinite number")
        if isinstance(v, (list, dict)):
            for child in (v.values() if isinstance(v, dict) else v):
                check(child, depth + 1)

    try:
        result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite number")))
        check(result)
        return result
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Fault("INVALID_INPUT", "Invalid UTF-8 JSON, duplicate key or resource limit") from exc


def canonical(value):
    """jf-json-1: sorted Unicode keys, UTF-8, no whitespace; finite numbers.

    Integral floats encode as integers; other floats use Python shortest round-trip
    representation (lowercase e). This version is Python-specific, not RFC 8785.
    """
    def normalize(v):
        if isinstance(v, float):
            if not math.isfinite(v):
                raise ValueError("nonfinite")
            return int(v) if v.is_integer() else v
        if isinstance(v, dict):
            return {k: normalize(x) for k, x in v.items()}
        if isinstance(v, list):
            return [normalize(x) for x in v]
        return v
    return json.dumps(normalize(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def fingerprint(value):
    return digest(canonical(value))


def payload_hash(req):
    return fingerprint({"hash_version": "jf-json-1", **{k: req.get(k) for k in
                       ("api_version", "command", "workspace_id", "data")}})


def validate(value, name):
    validator = Draft202012Validator({**SCHEMA, "$ref": "#/$defs/" + name}, format_checker=FormatChecker())
    if not validator.is_valid(value):
        # Never put private payload values into diagnostics.
        raise Fault("INVALID_INPUT", "Does not satisfy " + name)


def success(req, data):
    return dict(api_version="1", command=req["command"], ok=True,
                request_id=req.get("request_id"), replayed=False, data=data, warnings=[])


def failure(req, exc):
    code = exc.code
    return dict(api_version="1", command=req.get("command") if req.get("command") in COMMANDS else None,
                ok=False, request_id=req.get("request_id"), warnings=[],
                error=dict(code=code, message=str(exc), retryable=ERRORS[code]["retryable"],
                           details=[], operation_id=exc.operation_id))
