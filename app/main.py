import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core import error_handlers
from app.core.assets import STATIC_MOUNTS, mount_name
from app.core.config import settings
from app.core.database import Base, engine
from app.core.session import renew_session
import app.db_models  # noqa: F401 — registers all models with Base.metadata
from app.modules.admin.api import hr_accounts as admin_hr_accounts
from app.modules.hr.api import documents as hr_documents, hr as hr_portal, time_off as hr_time_off
from app.modules.admin.api import hr_records as admin_hr_records
from app.modules.staff.api import my_hr as staff_my_hr
from app.modules.admin.api import email_requests as admin_email_requests
from app.modules.admin.api import referrals as admin_referrals, accounts as admin_accounts, admin, assignments as admin_assignments, case_actions as admin_case_actions, notifications as admin_notifications, profile as admin_profile, payments as admin_payments, reports as admin_reports, system_settings as admin_settings
from app.modules.client.api import client as client_routes, dashboard, profile
from app.modules.staff.api import staff
from app.platform.api import auth, chat, webhooks
from app.public.api import pages

@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    lifespan=lifespan,
    title=settings.APP_NAME,
    debug=settings.DEBUG,
    docs_url="/api/docs" if settings.DEBUG else None,
    redoc_url=None,
)


# Error screens for pages, JSON with a code for fetch() calls, maintenance mode (see app/core/error_handlers.py)
error_handlers.register(app)


# Security headers on every response (added after the error middleware, so error screens get them too)
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",            # browsers never guess a file's type
    "X-Frame-Options": "SAMEORIGIN",                # no framing by other sites (document previews are same-site)
    # Only our own site plus the few outside hosts the pages use (fonts, flag images, the footer map,
    # and Razorpay's Checkout window for Pay in INR: its script, its frames and the calls it makes).
    # 'unsafe-inline' stays until the inline <script> blocks and onclick= handlers move into .js files.
    "Content-Security-Policy": "; ".join([
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' https://checkout.razorpay.com",  # Tailwind is a local file now (FIX-29)
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob: https://flagcdn.com https://cdn.razorpay.com",
        "frame-src 'self' https://www.google.com https://maps.google.com https://api.razorpay.com https://checkout.razorpay.com",
        "connect-src 'self' https://api.razorpay.com https://lumberjack.razorpay.com",  # fetch() can't send data elsewhere
        "frame-ancestors 'self'", "base-uri 'self'", "object-src 'none'",
    ]),
    "Referrer-Policy": "strict-origin-when-cross-origin",  # reset-password tokens in a URL never leave the site
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
if settings.is_production:
    _SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    # Signed-in pages are never kept by the browser, so Back after signing out can't show them again (C11-01, E3-01)
    if (request.url.path.startswith(_PRIVATE_PREFIXES)
            and response.headers.get("content-type", "").startswith("text/html")):
        response.headers["Cache-Control"] = "no-store"
    return response


_PRIVATE_PREFIXES = ("/client", "/staff", "/admin", "/hr", "/chat", "/auth/change-password")


# HEAD (search engines and link checkers ask it before GET) gets the GET answer without the body, instead of 405.
# Only on the public website pages and robots/sitemap/icons: some signed-in GET links do things (sign out, verify),
# and a HEAD must never trigger those. The app sees a GET on a copy of the request; the server sends no body.
class HeadAsGet:
    def __init__(self, app):
        from app.public.seo import PUBLIC_PAGES
        self.app = app
        self.paths = {path for path, _, _ in PUBLIC_PAGES} | {
            "/robots.txt", "/sitemap.xml", "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "HEAD" or scope["path"] not in self.paths:
            return await self.app(scope, receive, send)

        async def send_headers_only(message):
            if message["type"] == "http.response.body":
                message = {"type": "http.response.body", "body": b"", "more_body": message.get("more_body", False)}
            await send(message)

        await self.app(dict(scope, method="GET"), receive, send_headers_only)


# Idle timeout: each request renews the sign-in cookie, so only doing nothing for SESSION_IDLE_MINUTES signs out
app.middleware("http")(renew_session)


# Production: answer only for our own host names, so a forged Host header can't end up in emailed links
if settings.is_production:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(HeadAsGet)  # outermost: every route answers HEAD like GET


# Static files: each module serves its own static/ folder (see app/core/assets.py).
for module, prefix, directory in STATIC_MOUNTS:
    app.mount(prefix, StaticFiles(directory=directory), name=mount_name(module))
# Profile pictures are the only public files under storage/. Client documents also live there
# (storage/client_documents) and are served only by the signed-in download routes, so storage/
# is never mounted as a whole.
_SAFE_PART = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,199}$")


@app.get("/storage/{owner_id}/avatar/{filename}", include_in_schema=False)
def avatar_file(owner_id: str, filename: str):
    path = Path("storage") / owner_id / "avatar" / filename
    if not (_SAFE_PART.match(owner_id) and _SAFE_PART.match(filename)) or ".." in filename             or owner_id == "client_documents" or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)


# Routers
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(profile.router)
app.include_router(client_routes.router)
app.include_router(staff_my_hr.router)  # before staff.router: /staff/hr/... pages
app.include_router(staff.router)
app.include_router(admin.router)
app.include_router(admin_profile.router)
app.include_router(admin_notifications.router)
app.include_router(admin_settings.router)
app.include_router(admin_reports.router)
app.include_router(admin_payments.router)
app.include_router(admin_assignments.router)
app.include_router(admin_accounts.router)
app.include_router(admin_hr_accounts.router)
app.include_router(admin_hr_records.router)
app.include_router(hr_portal.router)
app.include_router(hr_time_off.router)
app.include_router(hr_documents.router)
app.include_router(admin_case_actions.router)
app.include_router(admin_referrals.router)
app.include_router(admin_email_requests.router)
app.include_router(chat.router)
app.include_router(webhooks.router)  # Stripe calls these (signed); no sign-in
app.include_router(pages.router)
