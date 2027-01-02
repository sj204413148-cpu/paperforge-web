"""Regression tests for v2.6.2 reliability, OMML macros, UX guards, and CI alignment."""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from lxml import etree

from paperforge import omml, worker
from paperforge.routes import pipeline_export


def test_omml_high_frequency_academic_macros():
    """Guard v2.6.2: \\mathbb, \\mathcal, \\mid, \\langle/\\rangle, \\lfloor/\\rfloor, \\|, \\arg\\max."""
    cases = [
        (r"x \in \mathbb{R}^d", "ℝ"),
        (r"\mathbb{1}[y = \hat{y}]", "𝟙"),
        (r"\mathcal{D} = \{(x_i, y_i)\}", "𝒟"),
        (r"P(y \mid x; \theta)", "∣"),
        (r"\left\langle u, v \right\rangle", "⟨"),
        (r"\left\langle u, v \right\rangle", "⟩"),
        (r"\left\lfloor x \right\rfloor", "⌊"),
        (r"\left\lfloor x \right\rfloor", "⌋"),
        (r"\left\| x \right\|_2", "‖"),
        (r"\operatorname{softmax}(z)", "softmax"),
        (r"\arg\max_{\theta} \mathcal{L}(\theta)", "ℒ"),
    ]
    for expr, expected_char in cases:
        el = omml.latex_to_omml(expr)
        xml = etree.tostring(el, encoding="unicode")
        assert expected_char in xml, f"{expr} missing {expected_char!r} in {xml}"
        assert "\\" not in "".join(el.itertext()), f"Raw backslash leaked in {expr}: {''.join(el.itertext())}"


def test_export_distributed_lock_and_atomic_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Redis distributed export lock acquire/release and atomic file replacement."""
    src = tmp_path / "src.docx"
    dst = tmp_path / "latest.docx"
    src.write_bytes(b"new-content-v2")
    dst.write_bytes(b"old-content-v1")
    pipeline_export._atomic_copy(src, dst, "abcd1234")
    assert dst.read_bytes() == b"new-content-v2"
    assert not list(tmp_path.glob("*.tmp"))

    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    monkeypatch.setattr(pipeline_export, "is_web_mode", lambda: True)
    monkeypatch.setattr(pipeline_export, "get_redis_url", lambda: "redis://127.0.0.1:6379/0")
    with patch.object(pipeline_export.redis, "from_url", return_value=fake_redis):
        with pipeline_export._project_export_lock("proj-lock-1"):
            pass
    fake_redis.set.assert_called_once()
    fake_redis.eval.assert_called_once()
    fake_redis.close.assert_called_once()


def test_worker_healthcheck_validates_heartbeat_and_db(monkeypatch: pytest.MonkeyPatch):
    """Worker health check must fail when heartbeat is missing/stale and pass when fresh."""
    monkeypatch.setattr(worker, "get_redis_url", lambda: "redis://127.0.0.1:6379/0")

    fake_redis = MagicMock()
    fake_redis.ping.return_value = True

    # Missing heartbeat -> fails
    fake_redis.get.return_value = None
    with patch.object(worker.redis, "from_url", return_value=fake_redis):
        with pytest.raises(RuntimeError, match="missing"):
            worker.check_worker_health()

    # Stale heartbeat -> fails
    fake_redis.get.return_value = str(time.time() - 300).encode("utf-8")
    with patch.object(worker.redis, "from_url", return_value=fake_redis):
        with pytest.raises(RuntimeError, match="stale"):
            worker.check_worker_health()

    # Fresh heartbeat + working DB -> passes
    fake_redis.get.return_value = str(time.time()).encode("utf-8")
    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.execute.return_value.scalar_one.return_value = 1
    fake_engine = MagicMock()
    fake_engine.connect.return_value = fake_conn
    with patch.object(worker.redis, "from_url", return_value=fake_redis), \
         patch.object(worker.storage, "get_engine", return_value=fake_engine):
        res = worker.check_worker_health()
    assert res["ok"] is True and res["db"] is True and res["redis"] is True


def test_frontend_ux_guards_esm_syntax_and_deploy_consistency():
    """Ensure zero native confirm/prompt/alert, beforeunload exists, ESM parses, and deploy files align."""
    repo = Path(__file__).resolve().parents[1]

    # 1. Zero native confirm/prompt/alert calls in app.js & modules/*.js
    js_files = [repo / "web" / "js" / "app.js"] + sorted((repo / "web" / "js" / "modules").glob("*.js"))
    native_re = re.compile(r"(?<![A-Za-z0-9_])(?:confirm|prompt|alert)\s*\(")
    for path in js_files:
        text = path.read_text(encoding="utf-8")
        # Strip line/block comments before scanning
        cleaned = re.sub(r"/\*[\s\S]*?\*/|//.*$", "", text, flags=re.M)
        assert not native_re.search(cleaned), f"Native dialog found in {path}"
        # Explicit ESM syntax check (compatible with Node 18/20/22 without package.json)
        proc = subprocess.run(
            ["node", "--input-type=module", "--check"],
            input=text,
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        assert proc.returncode == 0, f"ESM check failed for {path}:\n{proc.stderr}"

    # 2. beforeunload listener & unified dialog module exist
    dialog_js = (repo / "web" / "js" / "modules" / "dialog.js").read_text(encoding="utf-8")
    assert "beforeunload" in dialog_js
    assert "function uiConfirm(" in dialog_js and "function uiPrompt(" in dialog_js
    index_html = (repo / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="modalDialog"' in index_html
    assert 'role="dialog"' in index_html and 'aria-modal="true"' in index_html

    # 3. Mobile <640px CSS rules exist (modular CSS files)
    app_css = "\n".join(p.read_text(encoding="utf-8") for p in sorted((repo / "web" / "css").glob("*.css")))
    assert "@media (max-width: 640px)" in app_css

    # 4. Dockerfile, nginx.conf, docker-compose.yml & CI workflow alignment
    dockerfile = (repo / "Dockerfile").read_text(encoding="utf-8")
    assert "/app/data/figures" in dockerfile
    nginx_conf = (repo / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    assert nginx_conf.count(r"location ~* \.(css|js)$") >= 2
    compose = (repo / "docker-compose.yml").read_text(encoding="utf-8")
    assert "check_worker_health" in compose
    ci_yml = (repo / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "node --input-type=module --check" in ci_yml
    assert "ruff check src tests" in ci_yml
    assert "postgres-verify" in ci_yml
