import re
import time
from collections import defaultdict, deque

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.templates import templates
from app.platform.schemas.auth import clean_name
from app.platform.services import email_check, referrals
from app.platform.tasks import email_tasks
from app.public import seo

router = APIRouter(include_in_schema=False)


# ── Search engines and browsers: robots.txt, sitemap.xml and the icons they ask for at the site's root ──
_ICONS = "app/public/static/img/favicon/"
_ICON_CACHE = {"Cache-Control": "public, max-age=604800"}  # a week


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt(request: Request):
    return PlainTextResponse(seo.robots_txt(request))


@router.get("/sitemap.xml")
def sitemap_xml(request: Request):
    return Response(seo.sitemap_xml(request), media_type="application/xml")


@router.get("/favicon.ico")
def favicon():
    return FileResponse(_ICONS + "favicon.ico", media_type="image/x-icon", headers=_ICON_CACHE)


@router.get("/apple-touch-icon.png")
@router.get("/apple-touch-icon-precomposed.png")
def apple_touch_icon():
    return FileResponse(_ICONS + "apple-touch-icon.png", media_type="image/png", headers=_ICON_CACHE)


@router.get("/", response_class=HTMLResponse)
def root(request: Request):
    return templates.TemplateResponse(request, "index.html", {"request": request, "app_name": settings.APP_NAME})


@router.get("/about-us", response_class=HTMLResponse)
def about_us(request: Request):
    return templates.TemplateResponse(request, "about.html", {"request": request, "app_name": settings.APP_NAME})


@router.get("/services", response_class=HTMLResponse)
def services(request: Request):
    return templates.TemplateResponse(request, "services.html", {"request": request, "app_name": settings.APP_NAME})


@router.get("/refer-and-earn", response_class=HTMLResponse)
def refer_and_earn(request: Request):
    return templates.TemplateResponse(request, "refer.html", {"request": request, "app_name": settings.APP_NAME})


@router.get("/terms-and-conditions", response_class=HTMLResponse)
def terms_and_conditions(request: Request):
    return templates.TemplateResponse(request, "terms.html", {"request": request, "app_name": settings.APP_NAME})


@router.get("/disclaimer", response_class=HTMLResponse)
def disclaimer(request: Request):
    return templates.TemplateResponse(request, "disclaimer.html", {"request": request, "app_name": settings.APP_NAME})


# Branches on Contact Us. A blank field isn't shown; a branch with no address shows "address coming soon" and no map.
# US details are the ones in the footer (partials/landing_footer.html); keep the two in step.
BRANCHES = [
    {"key": "us", "flag": "us", "name": "United States", "tag": "Corporate Office", "currency": "USD",
     # Street line "324 Aspen Way" hidden for now (user, Dec 2026); add it back as the first item to show it again.
     "address": ["Lavon, Texas 75166", "USA"],
     "phone": "+1 (945) 378-5068", "email": "info@covrenttax.com", "hours": "Mon–Fri, 9 AM – 6 PM EST",
     "map_query": "324 Aspen Way, Lavon, TX 75166"},
    # India office address (client, Nov 2026). Phone: blank (not shown) until the India line is set up — the US
    # number is not shown here any more (user, Dec 2026; replaces FIX-13). TODO: India phone and hours.
    {"key": "in", "flag": "in", "name": "India", "tag": "Indian Office", "currency": "INR",
     "address": ["3rd Floor, 6-3-347/N/1, N.V Plaza", "Dwarakapuri Colony, Panjagutta", "Hyderabad, Telangana 500082", "India"],
     "phone": "", "email": "info@covrenttax.com", "hours": "",
     "map_query": "N.V Plaza, 6-3-347/N/1, Dwarakapuri Colony, Panjagutta, Hyderabad, Telangana 500082"},
]


@router.get("/contact-us", response_class=HTMLResponse)
def contact_us(request: Request):
    return templates.TemplateResponse(request, "contact.html", {"request": request, "app_name": settings.APP_NAME,
                                                                "branches": BRANCHES})


# ── Website contact form (Home → Contact) ────────────────────────────────────
# The inquiry is saved as a referral lead (source "website") so the team follows it up on admin Referrals,
# and info@ gets an email. A few tries per visitor per hour; the form is public.
CONTACT_INBOX = "info@covrenttax.com"
_CONTACT_PHONE = re.compile(r"^\+\d{1,3}\d{7,15}$")
_CONTACT_LIMIT, _CONTACT_WINDOW = 5, 3600
_contact_hits: dict[str, deque] = defaultdict(deque)


def _contact_allowed(ip: str) -> bool:
    now, hits = time.monotonic(), _contact_hits[ip]
    while hits and now - hits[0] > _CONTACT_WINDOW:
        hits.popleft()
    if len(hits) >= _CONTACT_LIMIT:
        return False
    hits.append(now)
    return True


def _bad(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg}, status_code=code)


@router.post("/contact")
async def contact_inquiry(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    try:
        data = await request.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}

    def get(key):
        return str(data.get(key) or "").strip()

    try:
        name = clean_name(get("name"), "Full name", required=True)
    except ValueError as e:
        return _bad("Please enter your name." if not get("name") else str(e))
    if len(name) > 80:
        return _bad("Please enter a shorter name (80 characters at most).")
    if len(name) < 2:  # same rule as the referral list it's saved to; that rule's message speaks of a colleague
        return _bad("Please enter your full name.")
    email, err = email_check.clean(get("email"))
    if err:
        return _bad(err)
    phone = re.sub(r"[\s()\-]", "", get("phone"))
    if not _CONTACT_PHONE.fullmatch(phone):
        return _bad("Please enter a valid phone number.")
    message = " ".join(get("message").split())[:2000]
    if not _contact_allowed(request.client.host if request.client else "?"):
        return _bad("You've sent a few inquiries already. Please try again in an hour, or email info@covrenttax.com.", 429)
    err = referrals.add_lead(db, referrer=None, name=name, phone=phone, email=email, relationship="Website inquiry",
                             note=message, source="website", actor_account_id=None)
    repeat = bool(err and "already on the referral list" in err)
    if err and not repeat:
        return _bad(err)
    lines = [f"Name: {name}", f"Email: {email}", f"Phone: {phone}", f"Message: {message or '(none)'}",
             "This person had sent an inquiry before; it is on admin Referrals." if repeat
             else "It is on admin Referrals as a Website inquiry."]
    background.add_task(email_tasks.enqueue, email_tasks.send_notice, CONTACT_INBOX, f"Website inquiry from {name}",
                        lines, None, None, "CovrentTax website")
    return {"ok": True}
