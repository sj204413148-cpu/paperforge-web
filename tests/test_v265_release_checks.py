"""Release consistency & UI/gateway regression checks for v2.6.5."""
from __future__ import annotations

import re
from pathlib import Path

from paperforge import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_versions_and_static_cache_busters_unified():
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    assert m and m.group(1) == __version__

    index_html = (ROOT / "web" / "index.html").read_text("utf-8")
    assert f"v{__version__}" in index_html
    assert "v2.6.3" not in index_html
    assert "v2.6.4" not in index_html
    html_vs = set(re.findall(r"\?v=([0-9]+\.[0-9]+\.[0-9]+)", index_html))
    assert html_vs == {__version__}

    app_js = (ROOT / "web" / "js" / "app.js").read_text("utf-8")
    js_vs = set(re.findall(r"\?v=([0-9]+\.[0-9]+\.[0-9]+)", app_js))
    assert js_vs == {__version__}

    readme = (ROOT / "README.md").read_text("utf-8")
    assert f"v{__version__}" in readme
    deploy_md = (ROOT / "deploy" / "DEPLOY.md").read_text("utf-8")
    assert f"v{__version__}" in deploy_md

    # Initial landing load should not flash empty workspace shell or "检测配置中…" badge
    assert 'id="appLayout" class="layout hidden"' in index_html
    assert 'id="llmBadge" class="badge warn topbar-badge hidden"' in index_html


def test_scanner_opaque_mutex_clip_and_theme_switching_css():
    css = "\n".join(p.read_text("utf-8") for p in sorted((ROOT / "web" / "css").glob("*.css")))
    assert "html.theme-switching" in css
    assert ':root[data-theme="light"]' in css
    assert "clip-path: inset(0 0 0 var(--scan-pos, 50%));" in css
    assert "background: #1c1418;" in css
    assert ":root[data-theme=\"light\"] .scanner-raw" in css


def test_nginx_blocks_openapi_docs_and_dedupes_security_headers():
    nginx_conf = (ROOT / "deploy" / "nginx.conf").read_text("utf-8")
    assert r"location ~ ^/(docs|redoc|openapi\.json)(/.*)?$" in nginx_conf
    assert "return 404;" in nginx_conf
    assert "proxy_hide_header X-Content-Type-Options;" in nginx_conf
    assert "proxy_hide_header X-Frame-Options;" in nginx_conf
    assert "proxy_hide_header Referrer-Policy;" in nginx_conf
