"""Tests for v2.7.0 upgrades: modular exporter, sample paper API, alerts, Nginx rate limits, CSS split, CI & README."""
from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from docx import Document
from fastapi.testclient import TestClient

from paperforge import (
    alerts,
    api,
    exporter,
    exporter_docx_xml,
    exporter_markdown,
)

ROOT = Path(__file__).resolve().parents[1]


def test_exporter_modular_split_backward_compatible():
    assert exporter.build_markdown is exporter_markdown.build_markdown
    assert exporter.build_markdown_zip is exporter_markdown.build_markdown_zip
    assert exporter._three_line_table is exporter_docx_xml._three_line_table
    assert exporter._add_equation_block is exporter_docx_xml._add_equation_block
    assert exporter._parse_md_table is exporter_docx_xml._parse_md_table


def test_sample_preview_and_real_docx_download():
    with TestClient(api.app) as client:
        r_prev = client.get("/api/v1/sample/preview")
        assert r_prev.status_code == 200
        data = r_prev.json()["data"]
        assert len(data["sections"]) >= 4
        assert len(data["references"]) == 5
        assert data["docx_url"] == "/api/v1/sample/docx"
        assert "quality" in data

        r_docx = client.get("/api/v1/sample/docx")
        assert r_docx.status_code == 200
        assert "wordprocessingml" in r_docx.headers.get("content-type", "")
        raw = r_docx.content
        assert len(raw) > 5000

        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
            assert "m:oMath" in xml, "Sample docx should contain native OMML formula nodes"

        doc = Document(io.BytesIO(raw))
        full_text = "\n".join(p.text for p in doc.paragraphs)
        assert "面向多智能体协同" in full_text
        assert "参考文献" in full_text
        assert len(doc.tables) >= 1


def test_alerts_webhook_send_and_cooldown(monkeypatch):
    alerts.reset_cooldowns()
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example.com/alert")
    monkeypatch.setenv("ALERT_COOLDOWN_SECONDS", "300")
    sent: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        import json

        sent.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True})

    orig = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig(*args, **kwargs)

    with patch.object(httpx, "AsyncClient", side_effect=patched):
        ok1 = asyncio.run(alerts.notify_alert("evt_a", "测试标题", "详情内容"))
        ok2 = asyncio.run(alerts.notify_alert("evt_a", "重复告警", "冷却中应抑制"))
        ok3 = asyncio.run(alerts.notify_alert("evt_b", "其他事件", "不同 key 不受抑制"))
    assert ok1 is True
    assert ok2 is False
    assert ok3 is True
    assert len(sent) == 2


def test_nginx_rate_limits_css_split_readme_and_ci():
    nginx = (ROOT / "deploy" / "nginx.conf").read_text("utf-8")
    assert "limit_req_zone $binary_remote_addr zone=auth_login_zone:10m rate=10r/m;" in nginx
    assert "limit_req_zone $binary_remote_addr zone=auth_code_zone:10m rate=5r/m;" in nginx
    assert "limit_req_status 429;" in nginx
    assert nginx.count("limit_req_zone ") == 2  # must NOT be duplicated in commented HTTPS block
    assert "location = /api/v1/auth/send-code" in nginx
    assert r"location ~ ^/api/v1/auth/(login|register|reset-password)$" in nginx

    for css_name in ("tokens.css", "landing.css", "workspace.css"):
        assert (ROOT / "web" / "css" / css_name).exists()
    html = (ROOT / "web" / "index.html").read_text("utf-8")
    for css_name in ("tokens.css", "landing.css", "workspace.css"):
        assert f"/css/{css_name}?v=2.7.0" in html

    readme = (ROOT / "README.md").read_text("utf-8")
    assert "v2.7.0" in readme
    assert "https://paper.careerloom.app/" in readme
    assert "actions/workflows/ci.yml/badge.svg" in readme
    assert "docs/screenshots/landing-desktop.png" in readme
    assert "docs/screenshots/workspace-desktop.png" in readme

    ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    assert "Verify version synchronization" in ci_yml
    assert "redis:7-alpine" in ci_yml
    assert "frontend-smoke:" in ci_yml
    assert "playwright" in ci_yml

    for token in (
        "id=\"modalSamplePreview\"",
        "id=\"btnOpenSampleModal\"",
        "id=\"creditEstimateBox\"",
        "id=\"exportPrecheckStrip\"",
        "id=\"consoleTimer\"",
        "id=\"btnRetryCurrentSection\"",
        "id=\"btnMobileJumpAuth\"",
        "id=\"mobileWriteTip\"",
        'data-provider="zhipu"',
        'data-provider="openrouter"',
    ):
        assert token in html, f"Missing {token} in web/index.html"
