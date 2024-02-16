#!/usr/bin/env python3
"""Fail CI when a built bundle references an external network endpoint.

The messenger must work on an air-gapped intranet: no CDN scripts, web fonts,
Gravatar avatars, or public STUN/TURN servers. This script walks the production
bundle and reports every absolute URL that is not local or a documented
non-network identifier (XML namespaces and React's error-decoder docs, which
are strings in library code and are never fetched).

Usage:
    python scripts/audit_zero_external_deps.py [DIST] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

TEXT_SUFFIXES = {".html", ".htm", ".js", ".mjs", ".css", ".webmanifest", ".json", ".svg", ".txt"}
HOST_PATTERN = (
    r"(?:[^/@\s]+@)?("
    r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"
    r"|\d{1,3}(?:\.\d{1,3}){3}"
    r"|\[[0-9A-Fa-f:]+\]"
    r"|localhost"
    r")"
)
URL_RE = re.compile(r"(?:https?:)?//" + HOST_PATTERN + r"(?::\d+)?", re.IGNORECASE)
STUN_RE = re.compile(r"""\b(?:stun|turns?):([^\s"'<>)]+)""", re.IGNORECASE)

ALLOWED_HOSTS = {
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "[::1]",
    "www.w3.org",       # XML/SVG namespaces
    "w3.org",
    "reactjs.org",      # error-decoder links embedded in react-dom
    "react.dev",
    "schema.org",       # JSON-LD vocabulary identifiers
}


@dataclass(frozen=True)
class Issue:
    path: str
    line: int
    column: int
    url: str

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path, "line": self.line, "column": self.column, "url": self.url}


def _host(url: str) -> str:
    if url.startswith("//"):
        url = "http:" + url
    authority = url.split("://", 1)[-1]
    host = authority.split("/", 1)[0]
    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.split(":", 1)[0].lower()


def scan_text(text: str, path: str) -> list[Issue]:
    issues: list[Issue] = []
    normalized = text.replace("\\/", "/")
    for lineno, line in enumerate(normalized.splitlines(), 1):
        for match in URL_RE.finditer(line):
            url = match.group(0)
            if _host(url) not in ALLOWED_HOSTS:
                issues.append(Issue(path, lineno, match.start() + 1, url))
        for match in STUN_RE.finditer(line):
            url = match.group(0)
            host = match.group(1).split("?", 1)[0]
            if _host("stun://" + host) not in ALLOWED_HOSTS:
                issues.append(Issue(path, lineno, match.start() + 1, url))
    return issues


def scan_dist(dist: Path) -> list[Issue]:
    if not dist.exists():
        raise FileNotFoundError(f"bundle directory does not exist: {dist}")
    issues: list[Issue] = []
    for path in sorted(dist.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            continue
        issues.extend(scan_text(text, str(path.relative_to(dist))))
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", nargs="?", default="web/dist", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        issues = scan_dist(args.dist)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": not issues, "issues": [issue.to_dict() for issue in issues]}, indent=2))
    elif issues:
        print(f"FAIL: {len(issues)} external endpoint(s) in {args.dist}")
        for issue in issues:
            print(f"  {issue.path}:{issue.line}:{issue.column}  {issue.url}")
    else:
        print(f"OK: no external endpoints in {args.dist}")
    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())
