"""Public site pages (no sign-in needed)."""
from fastapi.testclient import TestClient

from app.main import app


def test_disclaimer_page_is_linked_from_the_footer():
    """The footer's Disclaimer link went nowhere (href="#"); it opens its own page now (client feedback, Nov 2026)."""
    c = TestClient(app)
    page = c.get("/disclaimer")
    assert page.status_code == 200
    assert 'id="disclaimer"' in page.text and 'id="irs-circular-230-disclosure"' in page.text
    assert "IRS Circular 230" in page.text and "competent qualified advisors" in page.text
    home = c.get("/").text
    # Useful Links only; the bottom bar's copy was removed (Dec 2026)
    assert home.count('href="/disclaimer"') == 1 and '<a href="#">Disclaimer</a>' not in home


# ── Search engines (Dec 2026: Google showed a globe icon and "covrenttax.com" instead of the logo and "Covrent Tax") ──

def test_favicon_and_touch_icon_at_the_site_root():
    c = TestClient(app)
    ico = c.get("/favicon.ico")
    assert ico.status_code == 200 and ico.headers["content-type"] == "image/x-icon" and ico.content[:4] == b"\x00\x00\x01\x00"
    assert c.get("/apple-touch-icon.png").content[:8] == b"\x89PNG\r\n\x1a\n"
    home = c.get("/").text
    assert 'rel="icon" href="/favicon.ico"' in home and "img/favicon/icon-192.png" in home and 'rel="apple-touch-icon"' in home
    assert 'rel="icon" href="/favicon.ico"' in c.get("/auth/login").text  # every page, signed-in ones too (base.html)


def test_robots_and_sitemap():
    c = TestClient(app)
    robots = c.get("/robots.txt")
    assert robots.status_code == 200 and robots.headers["content-type"].startswith("text/plain")
    lines = robots.text.splitlines()
    assert "Allow: /auth/login" in lines and "Disallow: /admin" in lines and "Disallow: /client" in lines
    assert any(line.startswith("Sitemap: ") and line.endswith("/sitemap.xml") for line in lines)
    sitemap = c.get("/sitemap.xml")
    assert sitemap.status_code == 200 and sitemap.headers["content-type"].startswith("application/xml")
    for path in ("/</loc>", "/services</loc>", "/about-us</loc>", "/contact-us</loc>", "/auth/login</loc>"):
        assert path in sitemap.text
    assert "/admin" not in sitemap.text and "/client" not in sitemap.text


def test_home_page_tells_google_the_site_name_and_logo():
    import json, re
    c = TestClient(app)
    home = c.get("/").text
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S).group(1))
    kinds = {node["@type"]: node for node in data["@graph"]}
    assert kinds["WebSite"]["name"] == "Covrent Tax"
    assert kinds["Organization"]["legalName"] == "Covrent Tax Solutions Private Limited"
    assert kinds["Organization"]["logo"]["url"].endswith("/static/public/img/favicon/icon-512.png")
    assert '<meta property="og:site_name" content="Covrent Tax" />' in home
    assert '<meta property="og:title" content="Covrent Tax" />' in home
    assert re.search(r'<link rel="canonical" href="[^"]+/" />', home)
    services = c.get("/services?utm=x").text  # canonical: no query string
    assert re.search(r'<link rel="canonical" href="[^"?]+/services" />', services)
    assert "application/ld+json" not in services  # the JSON-LD is on the home page only
    login = c.get("/auth/login").text
    assert 'rel="canonical"' in login and "Sign in to your Covrent Tax account" in login


def test_head_requests_on_public_pages_only():
    c = TestClient(app)
    for path in ("/", "/services", "/robots.txt", "/sitemap.xml", "/favicon.ico"):
        r = c.head(path)
        assert r.status_code == 200 and r.content == b"", path
    assert c.head("/auth/logout").status_code == 405  # signed-in links that do something never run on HEAD
