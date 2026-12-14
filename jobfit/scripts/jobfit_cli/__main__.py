import argparse
import json
import sys
from pathlib import Path

from .app import execute, SUPPORTED
from .paths import Paths
from .protocol import COMMANDS, ERRORS, Fault, failure, strict_load


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Fault("INVALID_INPUT", "Invalid CLI arguments; use --help")


def project_root():
    # No .env loading, no process-global user configuration. Installed builds
    # use the same explicit project marker as source checkouts.
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (candidate / "AGENTS.md").is_file() and (candidate / "product").is_dir():
            return candidate
    raise Fault("WORKSPACE_MISMATCH", "Run inside the Job-fit project root")


def main():
    req = {}
    try:
        parser = Parser(description="Job-fit fact ingestion and workspace maintenance")
        parser.add_argument("--project-root", help="Explicit user project directory; paths remain relative to this root")
        parser.add_argument("--workspace", default=".data/workspace")
        parser.add_argument("--input", required=True)
        parser.add_argument("command", nargs="+")
        args = parser.parse_args()
        if args.project_root and not Path(args.project_root).is_absolute():
            raise Fault("INVALID_INPUT", "Explicit project root must be absolute")
        root = Paths(args.project_root).root if args.project_root else project_root()
        if not root.is_dir():
            raise Fault("RESOURCE_NOT_FOUND", "Project root must already exist")
        if args.input == '-':
            req = strict_load(sys.stdin.buffer.read(8 * 1024 * 1024 + 1))
        else:
            p = Paths(root).checked(args.input)
            with p.open("rb") as f:
                req = strict_load(f.read(8 * 1024 * 1024 + 1))
        command = " ".join(args.command)
        if command not in SUPPORTED:
            raise Fault("INVALID_INPUT", "Unknown or removed command; use ingestion review / ingestion commit for fact maintenance")
        if not isinstance(req, dict) or command not in COMMANDS or req.get("command") != command:
            req = {}
            raise Fault("INVALID_INPUT", "CLI command and request.command must match a known command")
        response, code = execute(root, args.workspace, req)
    except Fault as exc:
        response, code = failure({}, exc), ERRORS[exc.code]["exit_code"]
    except OSError:
        response, code = failure({}, Fault("IO_ERROR", "Cannot read input file")), 5
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(response, ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
