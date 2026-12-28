from urllib.parse import urlencode
from fastapi import APIRouter, Depends, Form, HTTPException, File, UploadFile, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import AdminAccount
from app.core.security import hash_password
from app.core.templates import templates
from app.modules.admin.models.admin import Admin
from app.platform.models.auth import AccountType, AuthAccount
from app.modules.client.models.client import Client
from app.platform.models.filing_document import FilingDocument
from app.platform.models.lookups import DocumentType
from app.modules.hr.models.hr import HR
from app.modules.hr.services import notify as hr_notify
from app.modules.staff.models.staff import Staff
from app.platform.models.tax_filing import TaxFiling
from app.platform.services import access_log, intake, payments as client_payments, tax_summary
# The client tabs in the sidebar and the case details, as staff see them (client feedback, Nov 2026)
from app.modules.staff.api.staff import _case_comments, _case_view, _latest_comments, _client_nav, _client_nav_no_case, _intake_context, efile_pins
from app.platform.services.catalog import (
    case_document_types,
    document_categories,
    case_stages,
    default_tax_year,
    open_tax_years,
    stage_codes_for_client_status,
    stage_labels,
    staff_account_roles,
    staff_roles,
    tax_types,
)
from app.modules.admin.services.billing import list_invoices
from app.platform.models.case_workflow import CaseStageHistory
from app.platform.services import assignments, email_change, team_accounts
from app.platform.services.document_review import account_names, comment_threads
from app.modules.admin.services import accounts as admin_accounts
from app.modules.admin.services.accounts import lock_state
from app.modules.admin.services.reports import dashboard_progress
from app.platform.services.storage_service import generate_uuid, save_document_file, save_profile_picture

router = APIRouter(prefix="/admin", tags=["admin"])


def _status_groups(db: Session) -> dict[str, tuple[str, list[str]]]:
    """Dashboard status cards: queue filter value -> (label, stage codes). Payment Pending has its own card."""
    in_progress = stage_codes_for_client_status(db, "In Progress")
    return {
        "group:submitted": ("Submitted", stage_codes_for_client_status(db, "Submitted")),
        "group:in_review": ("In Review", [c for c in in_progress if c != "payment_pending"]),
        "group:completed": ("Completed", stage_codes_for_client_status(db, "Completed")),
    }


@router.get("/dashboard", response_class=HTMLResponse, name="admin_dashboard")
def admin_dashboard(request: Request, account: AdminAccount, db: Session = Depends(get_db)):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    
    # Filing status counts, grouped by the client-facing status each stage maps to (case_stages)
    total_filings = db.query(TaxFiling).count()

    def _count_in(codes: list[str]) -> int:
        return db.query(TaxFiling).filter(TaxFiling.status.in_(codes)).count() if codes else 0

    groups = _status_groups(db)
    submitted_count = _count_in(groups["group:submitted"][1])
    payment_pending_count = _count_in(["payment_pending"])
    in_review_count = _count_in(groups["group:in_review"][1])
    completed_count = _count_in(groups["group:completed"][1])
    labels = stage_labels(db)

    # Calculate business overview counts
    total_clients = db.query(Client).count()
    total_staff = db.query(Staff).count()

    dashboard_stats = {
        "submitted": submitted_count,
        "in_review": in_review_count,
        "payment_pending": payment_pending_count,
        "completed": completed_count,
        "total_clients": total_clients,
        "total_filings": total_filings,
        "total_staff": total_staff,
    }

    # Fetch recent activity across filings
    recent_filings = db.query(TaxFiling).order_by(TaxFiling.updated_at.desc()).limit(5).all()
    recent_activity = []
    for f in recent_filings:
        updated_time = f.updated_at or f.created_at
        time_str = updated_time.strftime("%b %d, %H:%M") if updated_time else "Recently"
        recent_activity.append({
            "name": f"{f.first_name} {f.last_name}",
            "description": f"Filing status: {labels.get(f.status, f.status.replace('_', ' ').title())} ({f.get_case_id(db)})",
            "time": time_str,
            "tone": "teal" if f.status == "complete" else ("amber" if "pending" in f.status else "blue"),
            "case_id": f.id,
            "client_id": f.client_id,
        })

    clients_list = db.query(Client).all()
    filings_list = db.query(TaxFiling).order_by(TaxFiling.created_at.desc()).all()
    formatted_filings = [{"id": f.id, "case_id": f.get_case_id(db), "client_name": f"{f.first_name} {f.last_name}", "tax_year": f.tax_year} for f in filings_list]

    return templates.TemplateResponse(
        request, "admin/index.html",
        {
            "request": request,
            "account": account,
            "admin": admin,
            "dashboard_stats": dashboard_stats,
            "progress": dashboard_progress(db),
            # Clients' email change requests waiting for approval (client feedback, Nov 2026)
            "email_requests_waiting": len(email_change.pending(db)),
            "activity": recent_activity,
            "clients_list": clients_list,
            "filings_list": formatted_filings,
            "app_name": settings.APP_NAME,
        },
    )


@router.post("/profile/avatar")
def upload_admin_avatar(
    account: AdminAccount,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    if not admin:
        raise HTTPException(status_code=404, detail="Admin account not found")
    avatar_url = save_profile_picture(file, admin.id, "admin")
    admin.profile_picture = avatar_url
    db.commit()
    return {"message": "Admin profile picture updated successfully!", "avatar_url": avatar_url}


@router.get("/clients", response_class=HTMLResponse, name="admin_clients")
def admin_clients_directory(
    request: Request,
    account: AdminAccount,
    q: str | None = None,
    db: Session = Depends(get_db)
):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    
    query = db.query(Client)
    if q and q.strip():
        search_term = f"%{q.strip()}%"
        query = query.filter(
            (Client.client_number.ilike(search_term)) |
            (Client.first_name.ilike(search_term)) |
            (Client.last_name.ilike(search_term)) |
            ((Client.first_name + " " + Client.last_name).ilike(search_term))
        )
    
    clients = query.order_by(Client.created_at.desc()).all()
    client_ids = [c.id for c in clients]
    # One grouped query each for filing counts and emails, instead of two queries per client.
    filing_counts = dict(
        db.query(TaxFiling.client_id, func.count(TaxFiling.id))
        .filter(TaxFiling.client_id.in_(client_ids))
        .group_by(TaxFiling.client_id)
        .all()
    ) if client_ids else {}
    inactive = {a for (a,) in db.query(AuthAccount.id).filter(
        AuthAccount.id.in_([c.account_id for c in clients]), AuthAccount.is_active.is_(False))}
    emails = dict(
        db.query(AuthAccount.id, AuthAccount.email)
        .filter(AuthAccount.id.in_([c.account_id for c in clients]))
        .all()
    ) if clients else {}
    formatted_clients = []
    for c in clients:
        filing_count = filing_counts.get(c.id, 0)
        email = emails.get(c.account_id, "N/A")
        formatted_clients.append({
            "id": c.id,
            "client_number": c.client_number,
            "first_name": c.first_name,
            "last_name": c.last_name,
            "email": email,
            "phone": c.phone,
            "is_active": c.account_id not in inactive,
            "filing_count": filing_count,
        })

    return templates.TemplateResponse(
        request, "admin/clients/index.html",
        {
            "request": request,
            "account": account,
            "admin": admin,
            "clients": formatted_clients,
            "active_nav": "clients",
            "q": q or "",
            "app_name": settings.APP_NAME,
        },
    )


@router.get("/clients/{client_id}", response_class=HTMLResponse, name="admin_client_detail")
def admin_client_detail(
    request: Request,
    client_id: str,
    account: AdminAccount,
    db: Session = Depends(get_db),
    saved: str = "",
    error: str = "",
):
    return render_client_detail(request, client_id, account, db, saved=saved, error=error)


def render_client_detail(request: Request, client_id: str, account, db: Session, saved: str = "", error: str = "",
                         temp_password: str | None = None):
    """The client page. temp_password is only passed by the reset-password action, never from the URL."""
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    filings = db.query(TaxFiling).filter(TaxFiling.client_id == client.id).order_by(TaxFiling.created_at.desc()).all()
    formatted_filings = []
    for f in filings:
        formatted_filings.append({
            "id": f.id,
            "case_id": f.get_case_id(db),
            "tax_year": f.tax_year,
            "filing_type": f.filing_type,
            "status": f.status,
            "created_at": f.created_at,
        })

    return templates.TemplateResponse(
        request, "admin/clients/detail.html",
        {
            "request": request,
            "stage_labels": stage_labels(db),
            "account": account,
            "admin": admin,
            "client": client,
            "filings": formatted_filings,
            "target": client.account,
            "locked_until": lock_state(client.account) if client.account else None,
            "saved": saved,
            "error": error,
            "temp_password": temp_password,
            # The same client tabs staff see in the sidebar (client feedback, Nov 2026)
            "client_nav": _client_nav(db, filings[0], "client") if filings else _client_nav_no_case(client),
            "active_nav": "clients",
            "app_name": settings.APP_NAME,
        },
    )


@router.get("/cases", response_class=HTMLResponse, name="admin_cases_queue")
def admin_cases_queue(
    request: Request,
    account: AdminAccount,
    status: str | None = None,
    q: str | None = None,
    assigned: str = "",
    saved: str = "",
    error: str = "",
    db: Session = Depends(get_db)
):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()

    query = db.query(TaxFiling)
    status_groups = _status_groups(db)

    # status is a stage code, or one of the dashboard card groups ("group:in_review", ...)
    if status and status.strip() in status_groups:
        query = query.filter(TaxFiling.status.in_(status_groups[status.strip()][1] or [""]))
    elif status and status.strip():
        query = query.filter(TaxFiling.status == status.strip())

    if q and q.strip():
        search_term = f"%{q.strip()}%"
        query = query.filter(
            (TaxFiling.case_number.ilike(search_term)) |
            (TaxFiling.first_name.ilike(search_term)) |
            (TaxFiling.last_name.ilike(search_term)) |
            ((TaxFiling.first_name + " " + TaxFiling.last_name).ilike(search_term))
        )

    # assigned: "" = everyone's cases, "none" = nobody on the case yet, or a staff id
    if assigned == "none":
        query = query.filter(TaxFiling.id.in_(assignments.unassigned_case_ids(db) or [""]))
    elif assigned:
        query = query.filter(TaxFiling.id.in_(assignments.case_ids_for(db, assigned) or [""]))

    filings = query.order_by(TaxFiling.created_at.desc()).all()
    teams = assignments.team_names(db, [f.id for f in filings])
    # same columns as the staff Clients table (client feedback, Dec 2026)
    comments = _latest_comments(db, [f.id for f in filings])
    client_ids = list({f.client_id for f in filings if f.client_id})
    clients = {c.id: c for c in db.query(Client).filter(Client.id.in_(client_ids or [""])).all()}
    formatted_filings = []
    for i, f in enumerate(filings):
        c = clients.get(f.client_id)
        formatted_filings.append({
            "sno": i + 1,
            "customer_no": c.client_number if c else None,
            "email": f.email,
            "phone": f.phone or (c.phone if c else None),
            "comment": comments.get(f.id),
            "joined": c.created_at if c else None,  # the client's sign-up date, as in the staff Clients table
            "team": teams.get(f.id, []),
            "id": f.id,
            "case_id": f.get_case_id(db),
            "client_name": f"{f.first_name} {f.last_name}",
            "client_id": f.client_id,
            "tax_year": f.tax_year,
            "filing_type": f.filing_type,
            "status": f.status,
            "created_at": f.created_at,
        })

    return templates.TemplateResponse(
        request, "admin/cases/index.html",
        {
            "request": request,
            "stage_labels": stage_labels(db),
            "stages": case_stages(db),
            "status_groups": {k: label for k, (label, _) in status_groups.items()},
            "account": account,
            "admin": admin,
            "filings": formatted_filings,
            "active_nav": "queue",
            "selected_status": status or "",
            "assigned": assigned,
            "assignable": assignments.assignable_staff(db),
            "case_roles": staff_roles(db),
            "saved": saved,
            "error": error,
            # where the bulk-assign form returns to: this view, without old messages
            "current_url": request.url.path + ("?" + urlencode(kept) if (kept := {k: v for k, v in request.query_params.items()
                                                                                   if k not in ("saved", "error")}) else ""),
            "q": q or "",
            "app_name": settings.APP_NAME,
        },
    )


@router.get("/cases/{case_id}", response_class=HTMLResponse, name="admin_case_detail")
def admin_case_detail(
    request: Request,
    case_id: str,
    account: AdminAccount,
    db: Session = Depends(get_db),
    saved: str = "",
    error: str = "",
    area: str = "",
):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    # by id, or by the readable case number the sidebar's tax-year list uses
    filing = db.query(TaxFiling).filter((TaxFiling.id == case_id) | (TaxFiling.case_number == case_id.strip().upper())).first()
    if not filing:
        raise HTTPException(status_code=404, detail="Tax filing not found")
    access_log.record(db, request, account.id, "case_details_viewed", "tax_filing", filing.id)  # bank, FBAR and e-file details
    show_pins = bool(intake.section(db, filing, intake.EFILE))  # shown in full since Dec 2026; each view logged (E3-05)
    if show_pins:
        access_log.record(db, request, account.id, "efile_pins_viewed", "tax_filing", filing.id)

    client = db.query(Client).filter(Client.id == filing.client_id).first()
    # latest version of each document first, then older versions
    documents = (db.query(FilingDocument).filter(FilingDocument.filing_id == filing.id)
                 .order_by(FilingDocument.is_latest.desc(), FilingDocument.uploaded_at.desc()).all())
    history = (db.query(CaseStageHistory).filter(CaseStageHistory.case_id == filing.id)
               .order_by(CaseStageHistory.created_at.desc()).limit(15).all())
    movers = account_names(db, {h.changed_by_account_id for h in history})

    return templates.TemplateResponse(
        request, "admin/cases/detail.html",
        {
            "request": request,
            "stage_labels": stage_labels(db),
            "account": account,
            "admin": admin,
            "filing": filing,
            "case_number": filing.get_case_id(db),
            "client": client,
            "documents": documents,
            "category_labels": document_categories(db),  # code -> name for the Category column (FIX-07)
            "tax_summary": tax_summary.view(db, filing),  # what the preparer published for the client (WF-09)
            "invoices": list_invoices(db, case_id=filing.id),
            "team": assignments.team(db, filing.id),
            "stages": case_stages(db),
            "history": [{"at": h.created_at, "from": h.from_stage_code, "to": h.to_stage_code,
                         "by": movers.get(h.changed_by_account_id, {}).get("name") or "System"} for h in history],
            "threads": comment_threads(db, filing.id),
            "assignable": assignments.assignable_staff(db),
            "case_roles": staff_roles(db),
            "saved": saved,
            "error": error,
            "area": area or "team",
            # Personal Info, Tax Notes, Bank, FBAR, E-File and Refund, and the sidebar client tabs, as staff see them
            # (client feedback, Nov 2026)
            "case": _case_view(db, filing),
            **_intake_context(db, filing),
            "efile_pins": efile_pins(intake.section(db, filing, intake.EFILE), show_pins),
            "billing": client_payments.client_billing(db, filing.client_id, filing),
            "comments": _case_comments(db, filing),
            "client_nav": _client_nav(db, filing, "case"),
            "active_nav": "clients",
            "app_name": settings.APP_NAME,
        },
    )


@router.get("/staff", response_class=HTMLResponse, name="admin_staff")
def admin_staff_directory(
    request: Request,
    account: AdminAccount,
    q: str | None = None,
    saved: str = "",
    error: str = "",
    db: Session = Depends(get_db)
):
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    
    # Staff logins only: a staff row kept after its person moved to HR doesn't show here
    query = db.query(Staff).join(AuthAccount, AuthAccount.id == Staff.account_id).filter(AuthAccount.account_type == AccountType.STAFF)
    hr_query = db.query(HR).join(AuthAccount, AuthAccount.id == HR.account_id)
    if q and q.strip():
        search_term = f"%{q.strip()}%"
        query = query.filter(
            (Staff.staff_number.ilike(search_term)) |
            (Staff.first_name.ilike(search_term)) |
            (Staff.last_name.ilike(search_term)) |
            ((Staff.first_name + " " + Staff.last_name).ilike(search_term))
        )
        hr_query = hr_query.filter(HR.hr_number.ilike(search_term) | HR.first_name.ilike(search_term)
                                   | HR.last_name.ilike(search_term) | AuthAccount.email.ilike(search_term))

    staff_records = query.order_by(Staff.created_at.desc()).all()
    load = assignments.workload(db)
    formatted_staff = []
    for s in staff_records:
        email = s.account.email if s.account else "N/A"
        formatted_staff.append({
            "id": s.id,
            "staff_number": s.staff_number,
            "first_name": s.first_name,
            "last_name": s.last_name,
            "email": email,
            "role": s.role,
            "created_at": s.created_at,
            "active_cases": load.get(s.id, 0),
            "is_active": bool(s.account and s.account.is_active),
        })

    return templates.TemplateResponse(
        request, "admin/staff/index.html",
        {
            "request": request,
            "account": account,
            "admin": admin,
            "staff_list": formatted_staff,
            "hr_list": hr_query.order_by(HR.created_at.desc()).all(),
            "case_roles": staff_account_roles(db),
            "saved": saved,
            "error": error,
            "current_url": "/admin/staff" + (f"?{urlencode({'q': q})}" if q else ""),
            "active_nav": "staff",
            "q": q or "",
            "app_name": settings.APP_NAME,
        },
    )


@router.get("/staff/{staff_id}", response_class=HTMLResponse, name="admin_staff_detail")
def admin_staff_detail(
    request: Request,
    staff_id: str,
    account: AdminAccount,
    db: Session = Depends(get_db),
    saved: str = "",
    error: str = "",
):
    return render_staff_detail(request, staff_id, account, db, saved=saved, error=error)


def render_staff_detail(request: Request, staff_id: str, account, db: Session, saved: str = "", error: str = "",
                        temp_password: str | None = None):
    """The staff page. temp_password is only passed by the reset-password action, never from the URL."""
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    staff_member = db.query(Staff).filter(Staff.id == staff_id).first()
    if not staff_member:
        raise HTTPException(status_code=404, detail="Staff member not found")

    # The cases this staff member is assigned to, with their role on each
    roles_by_case: dict[str, list[str]] = {}
    for a in assignments.team_for_staff(db, staff_member.id):
        roles_by_case.setdefault(a["case_id"], []).append(a["role"])
    own_filings = (db.query(TaxFiling).filter(TaxFiling.id.in_(list(roles_by_case) or [""]))
                   .order_by(TaxFiling.created_at.desc()).all())
    formatted_filings = []
    for f in own_filings:
        formatted_filings.append({
            "roles": roles_by_case.get(f.id, []),
            "id": f.id,
            "case_id": f.get_case_id(db),
            "client_name": f"{f.first_name} {f.last_name}",
            "client_id": f.client_id,
            "tax_year": f.tax_year,
            "filing_type": f.filing_type,
            "status": f.status,
            "created_at": f.created_at,
        })

    return templates.TemplateResponse(
        request, "admin/staff/detail.html",
        {
            "request": request,
            "stage_labels": stage_labels(db),
            "account": account,
            "admin": admin,
            "staff_member": staff_member,
            "filings": formatted_filings,
            "target": staff_member.account,
            "locked_until": lock_state(staff_member.account) if staff_member.account else None,
            "case_roles": staff_account_roles(db),
            "saved": saved,
            "error": error,
            "temp_password": temp_password,
            "active_nav": "staff",
            "app_name": settings.APP_NAME,
        },
    )


# --------------------------------------------------------------------------
# Quick Actions APIs
# --------------------------------------------------------------------------

@router.get("/api/clients", response_class=JSONResponse)
def get_clients_api(account: AdminAccount, db: Session = Depends(get_db)):
    clients = db.query(Client).all()
    return [{"id": c.id, "client_number": c.client_number, "name": f"{c.first_name} {c.last_name}"} for c in clients]


@router.get("/api/form-options", response_class=JSONResponse)
def get_form_options_api(account: AdminAccount, db: Session = Depends(get_db)):
    """Dropdown options for the quick-action forms, from the lookup tables."""
    return {
        "tax_years": open_tax_years(db),
        "default_tax_year": default_tax_year(db),
        "tax_types": [{"code": t.code, "name": t.name} for t in tax_types(db)],
        "document_types": [{"code": d.code, "name": d.name} for d in case_document_types(db)],
        "staff_roles": [{"code": r.code, "name": r.name} for r in staff_account_roles(db)],  # incl. HR
    }


@router.get("/api/filings", response_class=JSONResponse)
def get_filings_api(account: AdminAccount, db: Session = Depends(get_db)):
    filings = db.query(TaxFiling).order_by(TaxFiling.created_at.desc()).all()
    return [{"id": f.id, "case_id": f.get_case_id(db), "client_name": f"{f.first_name} {f.last_name}", "tax_year": f.tax_year} for f in filings]


@router.post("/quick-action/client", response_class=JSONResponse)
def quick_create_client(
    account: AdminAccount,
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    db: Session = Depends(get_db)
):
    # Same rules as sign-up (Nov 2026)
    from app.platform.schemas.auth import clean_name
    from app.platform.services import email_check
    try:
        first_name = clean_name(first_name, "First name", required=True)
        last_name = clean_name(last_name, "Last name", required=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if len(first_name) > 50 or len(last_name) > 50:
        raise HTTPException(status_code=400, detail="Names can be at most 50 characters.")
    email, email_err = email_check.clean(email)
    if email_err:
        raise HTTPException(status_code=400, detail=email_err)
    # Company addresses are for staff, HR and admins (sign-up turns them into internal accounts) (FIX-04)
    from app.platform.services.auth_service import is_internal_email
    if is_internal_email(email):
        raise HTTPException(status_code=400, detail="Company addresses (@covrenttax.com) are for staff, HR and admins. Use the client's own email.")
    from app.platform.schemas.auth import clean_phone
    try:
        phone = clean_phone(phone, required=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    existing_auth = db.query(AuthAccount).filter(AuthAccount.email == email).first()
    if existing_auth:
        raise HTTPException(status_code=400, detail="An account with this email already exists.")

    temp_password = admin_accounts.temp_password()  # meets the strength rules; changed at first sign-in
    hashed_pwd = hash_password(temp_password)

    auth_acc = AuthAccount(
        email=email.strip().lower(),
        password_hash=hashed_pwd,
        account_type=AccountType.CLIENT,
        is_active=True,
        is_verified=True,
        must_change_password=True,
    )
    db.add(auth_acc)
    db.flush()

    new_client = Client(
        account_id=auth_acc.id,
        first_name=first_name.strip(),
        last_name=last_name.strip(),
        phone=phone.strip(),
    )
    db.add(new_client)
    db.commit()

    return {
        "success": True,
        "message": "Client created successfully!",
        "client_number": new_client.client_number,
        "email": email.strip().lower(),
        "temp_password": temp_password,
    }


@router.post("/quick-action/staff", response_class=JSONResponse)
def quick_create_staff(
    request: Request,
    account: AdminAccount,
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(...),
    phone: str | None = Form(None),
    role: str = Form("INITIATOR"),
    db: Session = Depends(get_db)
):
    """+ New Staff: a case role makes a staff account; HR makes an HR account (its own portal, no cases)."""
    try:
        acc, person, temp_password = team_accounts.create(db, account.id, first_name, last_name, email, phone, role)
    except team_accounts.AccountError as e:
        raise HTTPException(status_code=400, detail=str(e))
    admin = db.query(Admin).filter(Admin.account_id == account.id).first()
    hr_notify.account_created(db, hr_notify.base_url(request), person.first_name, acc.email, team_accounts.number_of(person),
                              f"{admin.first_name} {admin.last_name or ''}".strip() if admin else "your administrator")
    return {
        "success": True,
        "message": "HR account created successfully!" if acc.account_type == AccountType.HR else "Staff created successfully!",
        "staff_number": team_accounts.number_of(person),
        "email": acc.email,
        "temp_password": temp_password,
    }


def _refuse_duplicate_filing(db: Session, client: Client, tax_year: int) -> None:
    """One filing per client per tax year, as in the client portal (intake.filing_for) (FIX-06)."""
    existing = db.query(TaxFiling).filter(TaxFiling.client_id == client.id, TaxFiling.tax_year == tax_year).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"{client.first_name} already has a {tax_year} filing ({existing.case_number}). "
                                                    "Open that case instead of starting a new one.")


@router.post("/quick-action/filing", response_class=JSONResponse)
def quick_create_filing(
    account: AdminAccount,
    client_id: str = Form(...),
    tax_year: int = Form(...),
    filing_type: str = Form("individual"),
    db: Session = Depends(get_db)
):
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    _refuse_duplicate_filing(db, client, tax_year)

    email = client.account.email if client.account else f"{client.first_name.lower()}@example.com"

    new_filing = TaxFiling(
        client_id=client.id,
        tax_year=tax_year,
        filing_type=filing_type,
        first_name=client.first_name,
        last_name=client.last_name or "",
        email=email,
        phone=client.phone,
        status="pending_review",
    )
    db.add(new_filing)
    db.commit()

    return {
        "success": True,
        "message": "New filing created successfully!",
        "filing_id": new_filing.id,
        "case_number": new_filing.case_number,
        "redirect_url": f"/admin/cases/{new_filing.id}"
    }


@router.post("/quick-action/upload-document", response_class=JSONResponse)
async def quick_upload_document(
    account: AdminAccount,
    filing_id: str = Form(...),
    doc_type: str = Form("OTHER"),  # document_types.code
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    filing = db.query(TaxFiling).filter(TaxFiling.id == filing_id).first()
    if not filing:
        raise HTTPException(status_code=404, detail="Filing not found.")

    doc_type_row = db.query(DocumentType).filter(DocumentType.code == doc_type).first()
    category = doc_type_row.category if doc_type_row else "Other"

    group_id = generate_uuid()
    stored_name, relative_path, mime_type, file_size = save_document_file(
        file=file,
        client_id=filing.client_id,
        tax_year=filing.tax_year,
        filing_id=filing.id,
        category=category,
        version=1,
        document_name=file.filename,
    )

    doc_record = FilingDocument(
        filing_id=filing.id,
        document_group_id=group_id,
        category=category,
        document_name=file.filename or "uploaded_document",
        original_filename=file.filename or "uploaded_document",
        stored_filename=stored_name,
        file_path=relative_path,
        file_size=file_size,
        mime_type=mime_type,
        version=1,
        is_latest=True,
        status="pending_review",
        uploaded_by_type="ADMIN",
        uploaded_by_id=account.id,
    )
    db.add(doc_record)
    db.commit()

    return {
        "success": True,
        "message": f"Document '{file.filename}' uploaded successfully!",
        "document_id": doc_record.id,
        "case_number": filing.get_case_id(db)
    }


@router.post("/quick-action/new-filing-with-doc", response_class=JSONResponse)
async def quick_create_filing_with_doc(
    account: AdminAccount,
    client_id: str = Form(...),
    tax_year: int = Form(...),
    filing_type: str = Form("individual"),
    doc_type: str = Form("OTHER"),  # document_types.code
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    _refuse_duplicate_filing(db, client, tax_year)

    email = client.account.email if client.account else f"{client.first_name.lower()}@example.com"

    new_filing = TaxFiling(
        client_id=client.id,
        tax_year=tax_year,
        filing_type=filing_type,
        first_name=client.first_name,
        last_name=client.last_name or "",
        email=email,
        phone=client.phone,
        status="pending_review",
    )
    db.add(new_filing)
    db.flush()

    doc_type_row = db.query(DocumentType).filter(DocumentType.code == doc_type).first()
    category = doc_type_row.category if doc_type_row else "Other"

    group_id = generate_uuid()
    stored_name, relative_path, mime_type, file_size = save_document_file(
        file=file,
        client_id=client.id,
        tax_year=tax_year,
        filing_id=new_filing.id,
        category=category,
        version=1,
        document_name=file.filename,
    )

    doc_record = FilingDocument(
        filing_id=new_filing.id,
        document_group_id=group_id,
        category=category,
        document_name=file.filename or "uploaded_document",
        original_filename=file.filename or "uploaded_document",
        stored_filename=stored_name,
        file_path=relative_path,
        file_size=file_size,
        mime_type=mime_type,
        version=1,
        is_latest=True,
        status="pending_review",
        uploaded_by_type="ADMIN",
        uploaded_by_id=account.id,
    )
    db.add(doc_record)
    db.commit()

    return {
        "success": True,
        "message": f"Filing '{new_filing.case_number}' created and initial document uploaded!",
        "filing_id": new_filing.id,
        "redirect_url": f"/admin/cases/{new_filing.id}"
    }
