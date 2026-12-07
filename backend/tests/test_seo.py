"""Tests for SEO metadata, robots.txt, sitemap.xml, OG image, and *.onrender.com noindex headers."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_robots_txt_served_as_plain_text():
    with TestClient(app) as client:
        resp = client.get("/robots.txt", headers={"Host": "claimaudit-builder.me"})
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/plain")
        assert "User-agent: *" in resp.text
        assert "Disallow: /api/" in resp.text
        assert "Sitemap: https://claimaudit-builder.me/sitemap.xml" in resp.text
        assert "x-robots-tag" not in resp.headers


def test_sitemap_xml_is_valid_and_lists_canonical_urls():
    with TestClient(app) as client:
        resp = client.get("/sitemap.xml", headers={"Host": "claimaudit-builder.me"})
        assert resp.status_code == 200
        assert "xml" in resp.headers["content-type"]
        root = ET.fromstring(resp.text)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [el.text for el in root.findall("sm:url/sm:loc", ns)]
        assert "https://claimaudit-builder.me/" in locs
        assert "https://claimaudit-builder.me/privacy" in locs
        assert all(loc and loc.startswith("https://claimaudit-builder.me") for loc in locs)


def test_onrender_mirror_gets_noindex_and_canonical_link_header():
    with TestClient(app) as client:
        r_priv = client.get("/privacy", headers={"Host": "claimaudit-builder.onrender.com"})
        assert r_priv.status_code == 200
        assert r_priv.headers.get("x-robots-tag") == "noindex, nofollow"
        assert r_priv.headers.get("link") == '<https://claimaudit-builder.me/privacy>; rel="canonical"'

        r_xfh = client.get(
            "/api/health",
            headers={
                "Host": "internal-service:8000",
                "X-Forwarded-Host": "claimaudit-builder.onrender.com:443, proxy.local",
            },
        )
        assert r_xfh.status_code == 200
        assert r_xfh.headers.get("x-robots-tag") == "noindex, nofollow"
        assert "link" not in r_xfh.headers

        # Primary custom domain must remain indexable
        r_primary = client.get("/privacy", headers={"Host": "claimaudit-builder.me"})
        assert r_primary.status_code == 200
        assert "x-robots-tag" not in r_primary.headers
        assert '<link rel="canonical" href="https://claimaudit-builder.me/privacy" />' in r_primary.text


def test_index_html_contains_canonical_og_twitter_and_valid_jsonld():
    html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://claimaudit-builder.me/" />' in html
    assert 'property="og:image" content="https://claimaudit-builder.me/og-cover.png"' in html
    assert 'property="og:url" content="https://claimaudit-builder.me/"' in html
    assert 'name="twitter:card" content="summary_large_image"' in html
    assert 'name="twitter:image" content="https://claimaudit-builder.me/og-cover.png"' in html
    assert "<noscript>" in html

    match = re.search(
        r'<script type="application/ld\+json">\s*(\{.*?\})\s*</script>',
        html,
        flags=re.DOTALL,
    )
    assert match is not None, "Missing JSON-LD script block in frontend/index.html"
    ld = json.loads(match.group(1))
    assert ld["@type"] == "SoftwareApplication"
    assert ld["name"] == "ClaimAudit"
    assert ld["url"] == "https://claimaudit-builder.me/"
    assert ld["image"] == "https://claimaudit-builder.me/og-cover.png"


def test_og_cover_png_exists_with_standard_dimensions():
    og_path = REPO_ROOT / "frontend" / "public" / "og-cover.png"
    assert og_path.is_file()
    with Image.open(og_path) as im:
        assert im.format == "PNG"
        assert im.size == (1200, 630)
    # Keep comfortably under social preview size limits (typically 1-5 MB)
    assert og_path.stat().st_size < 1_000_000
