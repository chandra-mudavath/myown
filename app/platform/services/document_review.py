"""Shared helpers for document uploads, uploader names and staff ↔ client comment threads."""
from __future__ import annotations

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.admin.models.admin import Admin
from app.modules.client.models.client import Client
from app.modules.hr.models.hr import HR
from app.platform.models.filing_document import DocumentComment, FilingDocument
from app.modules.staff.models.staff import Staff
from app.platform.models.tax_filing import TaxFiling
from app.platform.services.storage_service import document_types_error, generate_uuid, save_document_file


# Documents the tax team prepares (draft return, filled forms) and sends to the client to approve or
# reject on Review Documents. Stored as filing_documents in this category; re-uploads are new versions.
REVIEW_CATEGORY = "Client_Review"
REVIEW_STATUS = {
    "client_review_pending": ("Awaiting client review", "amber"),
    "client_approved": ("Approved by client", "green"),
    "client_rejected": ("Rejected by client", "coral"),
}


# Final tax documents the team uploads once the return is filed (client decision, Nov 2026: WF-11). The client
# downloads them on Final Documents. Each kind is one document group, so a corrected upload is its next version.
FINAL_CATEGORY = "Final_Documents"
FINAL_KINDS = [
    ("Federal return (Form 1040)", "Complete filed copy with all schedules"),
    ("State return", "Filed copy for each state you filed in"),
    ("IRS e-file acceptance", "Confirmation that the IRS accepted your return"),
    ("Signed Form 8879", "Your e-file signature authorization"),
    ("FBAR confirmation", "FinCEN BSA e-filing receipt, if applicable"),
]


# E-File Authorization documents (client feedback, Dec 2026): the tax team uploads Form 8879 and the like with a
# comment; the client downloads it and uploads the signed copy with a comment, then signs and authorizes.
EFILE_CATEGORY = "EFile_Documents"


def document_rows(db: Session, filing_id: str | None, category: str) -> list[dict]:
    """The current documents of one category (E-File, Download Tax Docs) as table rows, oldest first: the document,
    who uploaded it (shown to staff only), the comment sent with it, and its type (Download Tax Docs)."""
    if not filing_id:
        return []
    docs = (db.query(FilingDocument)
            .filter(FilingDocument.filing_id == filing_id, FilingDocument.category == category, FilingDocument.is_latest.is_(True))
            .order_by(FilingDocument.uploaded_at).all())
    names = account_names(db, {d.uploaded_by_id for d in docs})
    notes: dict[str, str] = {}
    if docs:
        for c in (db.query(DocumentComment).filter(DocumentComment.document_id.in_([d.id for d in docs]))
                  .order_by(DocumentComment.created_at)):
            notes.setdefault(c.document_id, c.body)  # the comment sent with the upload
    kinds = {t for t, _ in FINAL_KINDS}
    return [{"doc": d, "uploaded_by": (names.get(d.uploaded_by_id) or {}).get("name", ""),
             "uploader_type": d.uploaded_by_type, "comment": notes.get(d.id, ""),
             # final documents uploaded before Dec 2026 have their type as their name
             "type": d.document_type or (d.document_name if d.document_name in kinds else "")}
            for d in docs]


def final_documents(db: Session, filing_id: str) -> list[FilingDocument]:
    """Current version of each final document for a filing, oldest first."""
    return (db.query(FilingDocument)
            .filter(FilingDocument.filing_id == filing_id, FilingDocument.category == FINAL_CATEGORY, FilingDocument.is_latest.is_(True))
            .order_by(FilingDocument.uploaded_at).all())


def _full_name(person) -> str:
    return " ".join(p for p in (person.first_name, person.last_name) if p) or "Unknown"


def account_names(db: Session, account_ids: set[str]) -> dict[str, dict]:
    """Map login account ids to {"name", "role"} across clients, staff, admins and HR."""
    ids = {a for a in account_ids if a}
    if not ids:
        return {}
    names: dict[str, dict] = {}
    for model, role in ((Client, "client"), (Staff, "staff"), (Admin, "admin"), (HR, "hr")):
        for person in db.query(model).filter(model.account_id.in_(ids)).all():
            # picture: the profile photo, shown in Messages too (S7-04)
            names[person.account_id] = {"name": _full_name(person), "role": role,
                                        "picture": getattr(person, "profile_picture", None) or None}
    return names


def author_for(db: Session, account_id: str, role: str) -> str:
    """Display name to snapshot on a comment written by this account."""
    return account_names(db, {account_id}).get(account_id, {}).get("name") or role.capitalize()


def comment_threads(db: Session, filing_id: str) -> dict[str, list[DocumentComment]]:
    """All comments on a filing's documents, grouped by document group, oldest first."""
    threads: dict[str, list[DocumentComment]] = {}
    rows = (
        db.query(DocumentComment)
        .filter(DocumentComment.filing_id == filing_id)
        .order_by(DocumentComment.created_at)
        .all()
    )
    for c in rows:
        threads.setdefault(c.document_group_id, []).append(c)
    return threads


def review_documents(db: Session, filing_id: str) -> list[dict]:
    """Current version of each document sent for client review, newest first, with its comment thread."""
    docs = (
        db.query(FilingDocument)
        .filter(FilingDocument.filing_id == filing_id, FilingDocument.category == REVIEW_CATEGORY,
                FilingDocument.is_latest.is_(True))
        .order_by(FilingDocument.uploaded_at.desc())
        .all()
    )
    threads = comment_threads(db, filing_id)
    names = account_names(db, {d.uploaded_by_id for d in docs})  # "Uploaded by", shown to staff only (Dec 2026)
    return [
        {"doc": d, "status": REVIEW_STATUS.get(d.status, (d.status.replace("_", " ").capitalize(), "blue")),
         "comments": threads.get(d.document_group_id, []),
         "uploaded_by": (names.get(d.uploaded_by_id) or {}).get("name", "")}
        for d in docs
    ]


def add_comment(
    db: Session,
    *,
    document: FilingDocument,
    kind: str,
    body: str,
    author_type: str,
    author_account_id: str,
) -> DocumentComment:
    comment = DocumentComment(
        filing_id=document.filing_id,
        document_group_id=document.document_group_id,
        document_id=document.id,
        kind=kind,
        body=body.strip()[:2000],
        author_type=author_type,
        author_account_id=author_account_id,
        author_name=author_for(db, author_account_id, author_type)[:80],
    )
    db.add(comment)
    return comment


def store_upload(
    db: Session,
    *,
    client: Client,
    filing: TaxFiling,
    file: UploadFile,
    category: str,
    document_name: str | None,
    document_group_id: str | None,
    uploaded_by_type: str,
    uploaded_by_id: str,
    document_type: str | None = None,
) -> FilingDocument:
    """Save one uploaded file as a new document, or as the next version of an existing group."""
    ext = f".{file.filename.split('.')[-1].lower()}" if "." in (file.filename or "") else ""
    if ext not in settings.DOCUMENT_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=document_types_error(ext))

    group_id = document_group_id or generate_uuid()
    version = 1
    if document_group_id:
        existing = db.query(FilingDocument).filter(
            FilingDocument.filing_id == filing.id,
            FilingDocument.document_group_id == document_group_id,
        ).all()
        if existing:
            version = max(d.version for d in existing) + 1
            for d in existing:
                d.is_latest = False
                d.status = "superseded"

    stored_name, relative_path, mime_type, file_size = save_document_file(
        file=file,
        client_id=client.id,
        tax_year=filing.tax_year,
        filing_id=filing.id,
        category=category,
        version=version,
        document_name=document_name or file.filename,
    )
    doc = FilingDocument(
        filing_id=filing.id,
        document_group_id=group_id,
        category=category,
        document_type=document_type,
        document_name=document_name or file.filename,
        original_filename=file.filename,
        stored_filename=stored_name,
        file_path=relative_path,
        file_size=file_size,
        mime_type=mime_type,
        version=version,
        is_latest=True,
        status="pending_review",
        uploaded_by_type=uploaded_by_type,
        uploaded_by_id=uploaded_by_id,
    )
    db.add(doc)
    return doc
