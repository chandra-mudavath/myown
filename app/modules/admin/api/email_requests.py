"""Admin: approve or reject clients' requests to change their sign-in email (client feedback, Nov 2026)."""
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import AdminAccount
from app.core.templates import templates
from app.modules.admin.services.profile_service import current_admin
from app.platform.models.auth import EmailChangeRequest
from app.platform.services import email_change
from app.platform.tasks import email_tasks

router = APIRouter(prefix="/admin", tags=["admin"])


def _back(err: str | None, saved: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/email-requests?{urlencode({'error': err} if err else {'saved': saved})}", status_code=303)


def _tell_client(background_tasks: BackgroundTasks, req: EmailChangeRequest) -> None:
    """Email the client the decision (A5-04: a rejection was only visible on the Email & Mobile page).
    Sent to the old address: it is the one the client reads, and on approval it confirms the change was theirs."""
    url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/client/update-contact" if settings.PUBLIC_BASE_URL else None
    if req.status == "approved":
        subject = f"Your {settings.APP_NAME} sign-in email was changed"
        lines = [f"Your request was approved. From now on, sign in with {req.new_email}. Your password is unchanged.",
                 "If you didn't ask for this change, contact us right away."]
    else:
        subject = f"Your {settings.APP_NAME} email change request was not approved"
        lines = [f"Your request to change your sign-in email to {req.new_email} was not approved.",
                 f"Reason: {req.reason}", f"Keep signing in with {req.old_email}."]
    background_tasks.add_task(email_tasks.enqueue, email_tasks.send_notice, req.old_email, subject, lines,
                              ["Open Email & Mobile", url] if url else None)


def _request_or_404(db: Session, request_id: str) -> EmailChangeRequest:
    req = db.get(EmailChangeRequest, request_id)
    if not req:
        raise HTTPException(status_code=404, detail="Request not found.")
    return req


@router.get("/email-requests", response_class=HTMLResponse, name="admin_email_requests")
def email_requests(request: Request, account: AdminAccount, db: Session = Depends(get_db), saved: str = "", error: str = ""):
    return templates.TemplateResponse(request, "admin/email_requests.html", {
        "request": request, "account": account, "admin": current_admin(db, account), "app_name": settings.APP_NAME,
        "active_nav": "dashboard", "pending": email_change.pending(db), "recent": email_change.recent(db),
        "saved": saved, "error": error,
    })


@router.post("/email-requests/{request_id}/approve")
def email_request_approve(request_id: str, background_tasks: BackgroundTasks, account: AdminAccount, db: Session = Depends(get_db)):
    req = _request_or_404(db, request_id)
    err = email_change.approve(db, account.id, req)
    if not err:
        _tell_client(background_tasks, req)
    return _back(err, f"Approved. {req.new_email} is now the client's sign-in email; the password is unchanged.")


@router.post("/email-requests/{request_id}/reject")
def email_request_reject(request_id: str, background_tasks: BackgroundTasks, account: AdminAccount, db: Session = Depends(get_db),
                         reason: str = Form("")):
    req = _request_or_404(db, request_id)
    err = email_change.reject(db, account.id, req, reason)
    if not err:
        _tell_client(background_tasks, req)
    return _back(err, "Rejected. The client is emailed the reason and can see it on Email & Mobile.")
