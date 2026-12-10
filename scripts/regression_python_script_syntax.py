from __future__ import annotations

import json
import sys
from pathlib import Path


def project_sources(root: Path) -> list[Path]:
    sources = [
        *root.glob("*.py"),
        *(root / "scripts").rglob("*.py"),
        *(root / "web_agent").rglob("*.py"),
    ]
    return [source.relative_to(root) for source in sources if source.is_file()]


def main(arguments: list[str]) -> int:
    root = Path.cwd().resolve() if arguments else Path(__file__).resolve().parents[1]
    sources = [Path(argument) for argument in arguments] if arguments else project_sources(root)
    findings = []
    for source in sorted(sources):
        filename = source.as_posix()
        try:
            path = (root / source).resolve()
            if not path.is_relative_to(root):
                raise ValueError("Python source resolves outside the selected checkout")
            compile(path.read_bytes(), filename, "exec", dont_inherit=True)
        except (OSError, SyntaxError, ValueError) as error:
            findings.append({
                "file": filename,
                "rule": "python-script-syntax",
                "detail": getattr(error, "msg", str(error)),
                "line": getattr(error, "lineno", None),
                "column": getattr(error, "offset", None),
            })
    print(json.dumps({"ok": not findings, "checkedCount": len(sources), "findings": findings}, indent=2))
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
