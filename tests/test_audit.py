"""The zero-CDN bundle audit must fail on real external endpoints."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_zero_external_deps.py"


def _run(dist: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(dist), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_bundle_passes(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        '<script src="/assets/app.js"></script><img src="data:image/png;base64,AA==">'
        '<a href="http://localhost:8000/api">api</a>'
    )
    (dist / "app.js").write_text('fetch("/api/health").then(() => location.reload());')
    result = _run(dist)
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["ok"] is True


def test_cdn_script_fails(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<script src="https://cdn.jsdelivr.net/npm/evil@1/x.js"></script>')
    result = _run(dist)
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["issues"][0]["url"].startswith("https://cdn.jsdelivr.net")
    assert payload["issues"][0]["line"] == 1


def test_protocol_relative_and_escaped_urls_fail(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<script src="//cdn.evil.example/x.js"></script>')
    (dist / "app.js").write_text('const u = "https:\\/\\/fonts.evil.example/a.woff2";')
    result = _run(dist)
    assert result.returncode == 1
    urls = [issue["url"] for issue in json.loads(result.stdout)["issues"]]
    assert any("cdn.evil.example" in url for url in urls)
    assert any("fonts.evil.example" in url for url in urls)


def test_google_fonts_and_gravatar_fail(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "styles.css").write_text(
        '@import url("https://fonts.googleapis.com/css2?family=Inter");\n'
        ".avatar{background:url(https://secure.gravatar.com/avatar/abc)}"
    )
    result = _run(dist)
    assert result.returncode == 1
    urls = [issue["url"] for issue in json.loads(result.stdout)["issues"]]
    assert any("fonts.googleapis.com" in url for url in urls)
    assert any("gravatar.com" in url for url in urls)


def test_external_stun_server_fails(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "app.js").write_text('const cfg = {iceServers:[{urls:"stun:stun.l.google.com:19302"}]};')
    result = _run(dist)
    assert result.returncode == 1
    assert "stun:stun.l.google.com" in json.loads(result.stdout)["issues"][0]["url"]


def test_ip_literals_and_userinfo_fail(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "app.js").write_text(
        'fetch("http://203.0.113.5/x.js");'
        'fetch("http://169.254.169.254/latest/meta-data");'
        'fetch("https://user:pass@cdn.evil.example/x.js");'
        'fetch("http://[2001:db8::1]/x");'
    )
    result = _run(dist)
    assert result.returncode == 1
    urls = [issue["url"] for issue in json.loads(result.stdout)["issues"]]
    assert any("203.0.113.5" in url for url in urls)
    assert any("169.254.169.254" in url for url in urls)
    assert any("user:pass@" in url for url in urls)
    assert any("[2001:db8::1]" in url for url in urls)


def test_scheme_relative_localhost_and_namespace_are_allowed(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        '<script src="//localhost:8000/x.js"></script>'
        '<img src="//127.0.0.1/api"></svg>'
    )
    (dist / "app.js").write_text('const ns = "//www.w3.org/2000/svg";')
    assert _run(dist).returncode == 0


def test_documented_namespaces_are_allowed(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "app.js").write_text(
        'const ns = "http://www.w3.org/2000/svg"; const docs = "https://reactjs.org/docs/error-decoder.html";'
    )
    assert _run(dist).returncode == 0


def test_missing_bundle_is_an_error(tmp_path: Path) -> None:
    result = _run(tmp_path / "nope")
    assert result.returncode == 2
