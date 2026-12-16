"""Search engines: the site's address, the pages to list, robots.txt, sitemap.xml and the structured data
(JSON-LD) that tells Google the site's name and logo (Dec 2026: Google showed "covrenttax.com" and a globe icon
instead of "Covrent Tax" and the logo).

The address comes from PUBLIC_BASE_URL (production: https://covrenttax.com), so canonical links and the sitemap
always name one host, even when a page is opened on www.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from markupsafe import Markup

from app.core.config import settings

SITE_NAME = "Covrent Tax"
LEGAL_NAME = "Covrent Tax Solutions Private Limited"  # as on the letterhead (HR Settings, registered company name)
CONTACT_EMAIL = "info@covrenttax.com"

# Pages for search engines: (path, template file whose change date is the page's lastmod, priority)
PUBLIC_PAGES = [
    ("/", "app/public/templates/index.html", "1.0"),
    ("/services", "app/public/templates/services.html", "0.9"),
    ("/about-us", "app/public/templates/about.html", "0.8"),
    ("/contact-us", "app/public/templates/contact.html", "0.8"),
    ("/refer-and-earn", "app/public/templates/refer.html", "0.6"),
    ("/auth/login", "app/platform/templates/auth/login.html", "0.6"),
    ("/auth/register", "app/platform/templates/auth/register.html", "0.5"),
    ("/terms-and-conditions", "app/public/templates/terms.html", "0.3"),
    ("/disclaimer", "app/public/templates/disclaimer.html", "0.3"),
]

# Signed-in areas and plumbing: nothing there for a search engine (they need a sign-in anyway)
_BLOCKED = ["/admin", "/staff", "/client", "/hr", "/chat", "/api", "/storage", "/webhooks", "/auth/"]
_ALLOWED_AUTH = ["/auth/login", "/auth/register"]


def site_url(request: Request | None = None) -> str:
    """The site's own address without a trailing slash: https://covrenttax.com."""
    base = settings.PUBLIC_BASE_URL.strip().rstrip("/")
    if base:
        return base
    return str(request.base_url).rstrip("/") if request is not None else ""


def canonical(request: Request) -> str:
    """This page's one address for search engines: no query string, the site's own host."""
    path = request.url.path
    return site_url(request) + (path if path != "/" else "/")


def robots_txt(request: Request) -> str:
    lines = ["User-agent: *"]
    lines += [f"Allow: {path}" for path in _ALLOWED_AUTH]
    lines += [f"Disallow: {path}" for path in _BLOCKED]
    lines += ["", f"Sitemap: {site_url(request)}/sitemap.xml", ""]
    return "\n".join(lines)


def _lastmod(template: str) -> str:
    try:
        return datetime.fromtimestamp(Path(template).stat().st_mtime, tz=timezone.utc).date().isoformat()
    except OSError:
        return ""


def sitemap_xml(request: Request) -> str:
    base = site_url(request)
    rows = []
    for path, template, priority in PUBLIC_PAGES:
        lastmod = _lastmod(template)
        rows.append(f"  <url><loc>{base}{path}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "")
                    + f"<priority>{priority}</priority></url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(rows) + "\n</urlset>\n")


def structured_data(request: Request) -> Markup:
    """JSON-LD for the home page: the site's name (shown above the result instead of the domain) and the
    company with its logo and registered office."""
    base = site_url(request)
    data = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebSite", "@id": f"{base}/#website", "url": f"{base}/", "name": SITE_NAME,
             "alternateName": ["CovrentTax", LEGAL_NAME], "publisher": {"@id": f"{base}/#organization"}},
            {"@type": "Organization", "@id": f"{base}/#organization", "url": f"{base}/", "name": SITE_NAME,
             "legalName": LEGAL_NAME, "alternateName": "CovrentTax",
             "logo": {"@type": "ImageObject", "url": f"{base}/static/public/img/favicon/icon-512.png",
                      "width": 512, "height": 512},
             "email": CONTACT_EMAIL,
             "address": {"@type": "PostalAddress", "streetAddress": "3rd Floor, N.V. Plaza, Dwarakapuri Colony, Punjagutta",
                         "addressLocality": "Hyderabad", "addressRegion": "Telangana", "postalCode": "500082",
                         "addressCountry": "IN"}},
        ],
    }
    # "</" can't end the <script> early: json.dumps leaves "/" alone, so escape "<" instead
    return Markup('<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
                  + "</script>")
