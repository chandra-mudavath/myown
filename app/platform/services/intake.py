"""Client intake without the New filing form (client feedback, Oct 2026).

The client fills Personal Info, Tax Notes, Upload Documents and Bank Details for a tax year. The year's case
(TaxFiling) is created behind the scenes the first time they save Tax Notes, upload a document or save Bank
Details, from their profile, so staff see it in Registered as before. Tax Notes Yes/No answers drive the
"Documents we need from you" checklist.
"""
import re as _re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core.config import settings
from app.modules.client.models.client import Client
from app.platform.models.auth import AuthAccount
from app.platform.models.filing_document import FilingDocument
from app.platform.models.filing_intake import FilingIntake
from app.platform.models.tax_filing import TaxFiling
from app.platform.schemas.auth import clean_name
from app.platform.services import email_check

TAX_NOTES = "tax_notes"
BANK = "bank"
RESIDENCY = "residency"      # Personal Info → Visa & residency
DEPENDENTS = "dependents"    # Personal Info → Dependents: {"items": [...]}
FBAR = "fbar"                # FBAR: {"filer": {...}, "accounts": [...], "no_separate", "no_joint"}
EFILE = "efile_auth"         # E-File Authorization (Form 8879); submitted_at = when they signed
SPOUSE = "spouse"            # Personal Info → Marital status: {"married", "filing", "spouse": {...}} (Nov 2026)

# Checklist: (question field, answer that asks for documents, what to upload, document type codes that satisfy it).
# A document uploaded under any of the codes ticks the item off.
CHECKLIST = [
    ("inc_rental", "yes", "Rental income & expenses statement", ["RENTAL_STATEMENT"]),
    ("inc_rental", "yes", "Property tax receipts for the rental", ["PROPERTY_TAX"]),
    ("inc_india_salary", "yes", "Monthly salary payslips or Form-16", ["INDIA_FORM_16"]),
    ("inc_interest", "yes", "Form 1099-INT (or Form-16 for Indian interest)", ["FORM_1099_INT", "INDIA_FORM_16"]),
    ("inc_dividend", "yes", "Form 1099-DIV", ["FORM_1099_DIV"]),
    ("inc_distributions", "yes", "Form 1099-SA or Form 1099-R", ["FORM_1099_SA", "FORM_1099_R"]),
    ("inc_prev_return", "no", "Copy of last year's tax return", ["PRIOR_RETURN"]),
    ("exp_student_visa", "yes", "Visa / I-94 / I-20", ["VISA_I94"]),
    ("exp_tuition", "yes", "Form 1098-T", ["FORM_1098_T"]),
    ("exp_edu_loan", "yes", "Form 1098-E", ["FORM_1098_E"]),
    ("exp_mortgage", "yes", "Form 1098 (mortgage interest)", ["FORM_1098"]),
    ("exp_hsa_ira", "yes", "Form 5498-SA or 5498 IRA statement", ["FORM_5498_SA"]),
    ("exp_stock_sales", "yes", "Broker statement / Form 1099-B", ["FORM_1099_B"]),
    ("exp_foreign_mf", "yes", "Foreign mutual funds summary (the Excel sheet)", ["MF_SUMMARY"]),
    ("exp_medical", "yes", "Medical bills", ["MEDICAL_RECEIPTS"]),
    ("exp_charity", "yes", "Donation receipts", ["CHARITY_RECEIPTS"]),
    ("exp_health_ins", "yes", "Form 1099-HC (only if you lived in Massachusetts)", ["STATE_HEALTH_1099_HC"]),
    ("exp_marketplace", "yes", "Form 1095-A", ["FORM_1095_A"]),
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def filing_for(db: Session, client: Client, year: int) -> TaxFiling | None:
    return (db.query(TaxFiling).filter(TaxFiling.client_id == client.id, TaxFiling.tax_year == year)
            .order_by(TaxFiling.created_at.desc()).first())


def ensure_filing(db: Session, client: Client, account: AuthAccount, year: int) -> TaxFiling:
    """The client's case for the year, created from their profile if it doesn't exist yet."""
    filing = filing_for(db, client, year)
    if filing:
        return filing
    filing = TaxFiling(
        client_id=client.id, tax_year=year, filing_type="individual", status="pending_review",
        first_name=client.first_name, last_name=client.last_name or "", email=account.email, phone=client.phone,
        date_of_birth=client.date_of_birth, address_line_1=client.address_line_1, address_line_2=client.address_line_2,
        city=client.city, state_province=client.state_province, postal_code=client.postal_code, country=client.country,
    )  # case_number is filled in on insert
    db.add(filing)
    db.flush()
    return filing


def section(db: Session, filing: TaxFiling | None, name: str) -> FilingIntake | None:
    if not filing:
        return None
    return db.query(FilingIntake).filter(FilingIntake.filing_id == filing.id, FilingIntake.section == name).first()


def form_to_dict(form: FormData, skip: set[str] = frozenset()) -> dict:
    """Form fields as a dict: names ending in [] become lists (repeatable rows), everything else a string."""
    data: dict = {}
    for key in form.keys():
        if key in skip:
            continue
        if key.endswith("[]"):
            data[key[:-2]] = [str(v).strip()[:500] for v in form.getlist(key)]
        else:
            value = form.get(key)
            data[key] = str(value).strip()[:4000] if value is not None else ""
    return data


# Tax Notes questions whose Yes answer opens detail fields (the others ask for an upload instead), and the
# checks on those fields (C5-02, C5-04). Field names are <question>_<field> (rows: lists; grid: _taxpayer/_spouse).
TAX_NOTES_DETAILS = {"inc_stayed_usa": "the states you lived in", "inc_rental": "the rental property",
                     "exp_student_visa": "your first entry date and visa type"}
_TN_MONEY = {"rent", "price", "mortgage_interest", "property_tax", "mortgage_insurance", "repairs", "advertising",
             "legal_fees", "commission", "utilities", "misc"}
_TN_PLACE = _re.compile(r"^[A-Za-z][A-Za-z .,&'()-]{0,99}$")
_TN_VISA = _re.compile(r"^[A-Za-z][A-Za-z0-9 -]{0,19}$")


def tax_notes_problem(data: dict, tax_year: int) -> str | None:
    """Why a Tax Notes sheet can't be saved, or None."""
    for q, what in TAX_NOTES_DETAILS.items():
        if data.get(q) != "yes":
            continue
        # the Year box comes pre-filled, so it doesn't count as a detail
        values = [v for k, v in data.items() if k.startswith(q + "_") and not k.endswith(("_note", "_year"))]
        flat = [x for v in values for x in (v if isinstance(v, list) else [v])]
        if not any(str(x).strip() for x in flat):
            return f"You answered Yes: please give the details of {what}, or answer No."
    for key, value in data.items():
        items = value if isinstance(value, list) else [value]
        field = key
        for q in TAX_NOTES_DETAILS:
            if key.startswith(q + "_"):
                field = key[len(q) + 1:].removesuffix("_taxpayer").removesuffix("_spouse")
        for raw in items:
            v = str(raw).strip()
            if not v:
                continue
            if field in _TN_MONEY:
                try:
                    amount = Decimal(v.replace(",", ""))
                except InvalidOperation:
                    return "Amounts must be numbers, e.g. 1250.00."
                if not amount.is_finite() or amount < 0 or amount > Decimal("99999999.99") or amount.as_tuple().exponent < -2:
                    return "Amounts must be 0 or more, at most 99,999,999.99, with up to 2 decimals."
            elif field == "year" and key.startswith("inc_stayed_usa"):
                if not (v.isdigit() and 1990 <= int(v) <= tax_year):
                    return f"The tax year must be a 4-digit year up to {tax_year}."
            elif field == "states" and not _TN_PLACE.match(v):
                return "States resided: use letters only, e.g. New Jersey, Texas."
            elif key == "exp_student_visa_visa" and not _TN_VISA.match(v):
                return "Visa type: letters and numbers only, e.g. F-1 or J-1."
    froms, tos = data.get("inc_stayed_usa_from") or [], data.get("inc_stayed_usa_to") or []
    for start, end in zip(froms if isinstance(froms, list) else [froms], tos if isinstance(tos, list) else [tos]):
        if start and end and end < start:
            return "In the states you lived in, an end date is before its start date."
    return None


def save_section(db: Session, filing: TaxFiling, name: str, data: dict, account_id: str, *, merge: bool = False,
                 submitted: bool = False) -> FilingIntake:
    row = section(db, filing, name)
    if not row:
        row = FilingIntake(filing_id=filing.id, section=name, data={})
        db.add(row)
    row.data = {**(row.data or {}), **data} if merge else data
    row.updated_by_account_id = account_id
    if submitted:
        row.submitted_at = _now()
    filing.updated_at = _now()
    db.commit()
    return row


def checklist(db: Session, filing: TaxFiling | None) -> list[dict] | None:
    """Documents the Tax Notes answers ask for, each ticked off when a matching document is uploaded.
    None when the client hasn't saved Tax Notes yet."""
    notes = section(db, filing, TAX_NOTES)
    if not notes:
        return None
    answers = notes.data or {}
    uploaded: dict[str, list[FilingDocument]] = {}
    for d in (db.query(FilingDocument).filter(FilingDocument.filing_id == filing.id, FilingDocument.is_latest.is_(True),
                                              FilingDocument.document_type.isnot(None))):
        uploaded.setdefault(d.document_type, []).append(d)
    items = []
    for field, when, label, codes in CHECKLIST:
        if answers.get(field) != when:
            continue
        docs = [d for c in codes for d in uploaded.get(c, []) if d.status != "rejected_reupload_requested"]
        items.append({"label": label, "codes": codes, "done": bool(docs), "files": docs})
    return items


# ── For staff: the saved answers in readable form ────────────────────────────

QUESTIONS = [
    ("married", "Married (as of Dec 31)"),
    ("inc_stayed_usa", "Stayed in the USA during the year"),
    ("inc_rental", "Owns rental property"),
    ("inc_india_salary", "Salary income from India"),
    ("inc_interest", "Interest income"),
    ("inc_dividend", "Dividend income"),
    ("inc_distributions", "HSA / IRA / 401(k) distributions"),
    ("inc_prev_return", "Filed last year's return with us"),
    ("exp_student_visa", "Student on F, M, J or Q visa"),
    ("exp_tuition", "Paid tuition / higher-education expenses"),
    ("exp_edu_loan", "Paid education loan interest"),
    ("exp_mortgage", "Paid US mortgage interest"),
    ("exp_hsa_ira", "Contributed to HSA or IRA"),
    ("exp_stock_sales", "Stock sales or carry-forward losses"),
    ("exp_foreign_mf", "Owns mutual funds outside the US"),
    ("exp_medical", "Out-of-pocket medical expenses"),
    ("exp_charity", "Charitable contributions"),
    ("exp_health_ins", "Covered by health insurance"),
    ("exp_marketplace", "Marketplace insurance (Form 1095-A)"),
]


def notes_summary(data: dict) -> dict:
    """{"answers": [{"key", "label", "answer", "details": ["field: value", …]}], "income_notes", "expenses_notes"}."""
    rows = []
    for key, label in QUESTIONS:
        answer = data.get(key)
        if answer not in ("yes", "no"):
            continue
        details = []
        for field, value in data.items():
            if not field.startswith(key + "_") or field == key:
                continue
            values = [v for v in (value if isinstance(value, list) else [value]) if v]
            if values:
                details.append(f"{field[len(key) + 1:].replace('_', ' ').capitalize()}: {', '.join(values)}")
        rows.append({"key": key, "label": label, "answer": answer, "details": details})  # key: the sheet (inc_ / exp_)
    return {"answers": rows, "income_notes": data.get("income_notes", ""), "expenses_notes": data.get("expenses_notes", "")}


def masked(number: str | None) -> str:
    return f"•••• {number[-4:]}" if number and len(number) >= 4 else (number or "")


def tax_id_text(number: str | None) -> str:
    """An SSN / ITIN in full, as 123-45-6789: for staff and admin only, who need it to prepare the return. Clients see
    every secure number masked to the last 4 digits (client feedback, Dec 2026)."""
    digits = _re.sub(r"\D", "", number or "")
    return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}" if len(digits) == 9 else (number or "")


# ── Personal Info, FBAR and e-file forms (were UI only until Oct 2026) ───────


MAX_DEPENDENTS = 15
MAX_FBAR_ACCOUNTS = 50
NATIONALITIES = ("Indian", "US citizen", "Other")
VISAS = ("H1B", "H4", "L1", "L2", "F1", "F1 – OPT", "J1", "Green card", "Other")
RELATIONSHIPS = ("Son", "Daughter", "Parent", "Other")
DEP_ID_TYPES = ("ssn", "itin", "applying")
FILER_TYPES = ("Individual", "Partnership", "Corporation", "Fiduciary")
ACCOUNT_TYPES = ("Bank", "Securities", "Other")
_PIN = _re.compile(r"^(?!00000)\d{5}$")
_DATE = _re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean(form, name: str, limit: int = 120) -> str:
    return " ".join(str(form.get(name) or "").split())[:limit]


def _pick(form, name: str, allowed: tuple[str, ...]) -> str:
    value = _clean(form, name)
    return value if value in allowed else ""


def _date(form, name: str) -> str:
    """A real calendar date (yyyy-mm-dd, 4-digit year from 1900); anything else counts as not given (Dec 31 2026)."""
    value = _clean(form, name, 10)
    if not _DATE.match(value):
        return ""
    try:
        return value if date.fromisoformat(value).year >= 1900 else ""
    except ValueError:  # e.g. 2025-02-30
        return ""


def _birth_date_problem(value: str) -> str | None:
    """A date of birth can't be in the future or more than 120 years ago (FIX-19)."""
    if not value:
        return None
    try:
        born = date.fromisoformat(value)
    except ValueError:
        return "Enter the date of birth as a date."
    today = date.today()
    if born > today:
        return "Enter the date of birth (it can't be in the future)."
    if (today.year - born.year) > 120:
        return "Check the date of birth: it is more than 120 years ago."
    return None


def _yes_no(form, name: str) -> str:
    return _pick(form, name, ("yes", "no"))


def residency_from_form(form) -> tuple[dict, str | None]:
    """Nationality / current visa, each with its own name when "Other", plus one row per earlier visa when more
    than one visa was held in the year (client feedback, Nov 2026)."""
    visa_count = _clean(form, "visa_count", 1)
    if visa_count not in ("1", "2", "3"):
        return {}, "Choose how many visas you held during the year."
    nationality, visa_type = _pick(form, "nationality", NATIONALITIES), _pick(form, "visa_type", VISAS)
    nationality_other = _clean(form, "nationality_other", 60) if nationality == "Other" else ""
    if nationality == "Other" and not nationality_other:
        return {}, "Enter your nationality."
    visa_type_other = _clean(form, "visa_type_other", 60) if visa_type == "Other" else ""
    if visa_type == "Other" and not visa_type_other:
        return {}, "Enter the name of your current visa."
    # One visa in the year: its From date is needed, the To date is optional (client feedback, Dec 2026)
    visa_from = visa_to = ""
    if visa_count == "1":
        visa_from, visa_to = _date(form, "visa_from"), _date(form, "visa_to")
        if not visa_from:
            return {}, "Enter the From date of your current visa."
        if visa_to and visa_to < visa_from:
            return {}, "Current visa: the end date is before the start date."
    earlier = []
    for i in range(1, int(visa_count)):
        kind = _pick(form, f"prev{i}_type", VISAS)
        other = _clean(form, f"prev{i}_other", 60) if kind == "Other" else ""
        if not kind or (kind == "Other" and not other):
            return {}, f"Enter the type of earlier visa {i}."
        start, end = _date(form, f"prev{i}_from"), _date(form, f"prev{i}_to")
        if start and end and end < start:
            return {}, f"Earlier visa {i}: the end date is before the start date."
        earlier.append({"type": kind, "other": other, "from": start, "to": end})
    # Residential status is required: Save & continue moved on with it unanswered (client feedback, Nov 2026)
    if not _yes_no(form, "days_183"):
        return {}, "Please answer: did you stay in the US for at least 183 days this year?"
    return {"nationality": nationality, "nationality_other": nationality_other, "visa_count": visa_count,
            "visa_type": visa_type, "visa_type_other": visa_type_other, "visa_from": visa_from, "visa_to": visa_to,
            "earlier_visas": earlier,
            "first_entry": _date(form, "first_entry"), "days_183": _yes_no(form, "days_183")}, None


def _tax_id(form, kind_field: str, number_field: str, saved: dict | None, who: str) -> tuple[str, str, str | None]:
    """(id type, 9-digit number, error). SSN and ITIN need the number; "applying" has none. A blank number keeps
    the one saved before, so the full number never has to be shown again."""
    kind = _pick(form, kind_field, DEP_ID_TYPES) or "ssn"
    if kind == "applying":
        return kind, "", None
    number = _re.sub(r"\D", "", str(form.get(number_field) or ""))
    if not number and saved and saved.get("id_type") == kind:
        number = saved.get("id_number", "")
    if len(number) != 9:
        return kind, "", f"Enter {who} 9-digit {'SSN' if kind == 'ssn' else 'ITIN'}."
    return kind, number, None


MARITAL_FILING = ("jointly", "separately")


def _names(form, first_field: str, last_field: str, max_length: int, who: str) -> tuple[str, str, str | None]:
    """(first, last, error): both required; letters, numbers and spaces, like sign-up (Nov 2026)."""
    first, last = _clean(form, first_field, max_length), _clean(form, last_field, max_length)
    if not first or not last:
        return first, last, f"Enter {who} first and last name."
    # Too long is refused, not silently cut short (FIX-17)
    if any(len(_clean(form, f, 10_000)) > max_length for f in (first_field, last_field)):
        return first, last, f"Names can be at most {max_length} characters."
    try:
        return (clean_name(first, f"{who.capitalize()} first name", required=True),
                clean_name(last, f"{who.capitalize()} last name", required=True), None)
    except ValueError as e:
        return first, last, str(e)


def spouse_from_form(form, saved: dict | None) -> tuple[dict, str | None]:
    """Personal Info → Marital status (moved here from Tax Notes; client feedback, Nov 2026)."""
    married = _yes_no(form, "married")
    if not married:
        return {}, "Tell us whether you are married."
    if married == "no":
        return {"married": "no"}, None
    first, last, err = _names(form, "spouse_first", "spouse_last", 50, "your spouse's")
    if err:
        return {}, err
    spouse_email = _clean(form, "spouse_email", 120)
    if spouse_email:  # optional; same email rules as sign-up (Nov 2026)
        spouse_email, err = email_check.clean(spouse_email)
        if err:
            return {}, f"Spouse email: {err}"
    kind, number, err = _tax_id(form, "spouse_id", "spouse_id_number", (saved or {}).get("spouse"), "your spouse's")
    if err:
        return {}, err
    err = _birth_date_problem(_date(form, "spouse_dob"))  # FIX-19
    if err:
        return {}, f"Spouse: {err[0].lower()}{err[1:]}"
    return {"married": "yes", "filing": _pick(form, "filing", MARITAL_FILING) or "jointly",
            "spouse": {"first_name": first, "last_name": last, "date_of_birth": _date(form, "spouse_dob"),
                       "id_type": kind, "id_number": number, "email": spouse_email,
                       "phone": _clean(form, "spouse_phone", 25)}}, None


# ── Filing status + spouse, on Personal Info → Taxpayer details (client feedback, Dec 2026) ──
# Replaces the Marital status tab. Saved in the year's SPOUSE section with "married" / "filing" kept as before,
# so older readers (staff case view) still work.
FILING_STATUSES = (
    ("single", "Single"), ("married", "Married"), ("mfs", "Married Filing Separately"),
    ("mfj", "Married Filing Jointly"), ("hoh", "Head of Household"), ("divorced", "Divorced"), ("widowed", "Widowed"),
)
FILING_STATUS_LABELS = dict(FILING_STATUSES)
# what the case (TaxFiling.filing_status) records for each
CASE_FILING_STATUS = {"single": "single", "married": "married", "mfs": "married_separately", "mfj": "married_jointly",
                      "hoh": "head_of_household", "divorced": "divorced", "widowed": "widowed"}
SPOUSE_VISAS = ("L1", "L2", "H4", "H1B", "F1 OPT", "F1 CPT", "Green card", "US citizen", "Other")
SPOUSE_ID_TYPES = (("ssn", "SSN"), ("itin", "ITIN"), ("applying", "Applying ITIN"))
# Applying ITIN: through us (we need the passport / visa details below) or by themselves (client's screens, Dec 2026)
APP_NAME = settings.APP_NAME
ITIN_VIA = (("covrenttax", APP_NAME), ("self", "Self"))
ITIN_FIELDS = (("passport_name", "Name as in passport"), ("passport_number", "Passport number"),
               ("first_entry", "First date of entry (US)"), ("passport_expiry", "Passport expiry date"),
               ("visa_expiry", "Visa expiry date"), ("visa_number", "Visa number"))
_ITIN_DATES = ("first_entry", "passport_expiry", "visa_expiry")
ITIN_SECRET = ("passport_number", "visa_number")  # masked to the client like SSNs


def _itin_from_form(form, kind: str, via_field: str, prefix: str, saved_itin: dict | None, who: str) -> tuple[dict, str | None]:
    """Applying ITIN: through us (Name as in passport … Visa number, all needed for Form W-7) or Self. Spouse and
    dependents (client feedback, Dec 2026). A blank passport / visa number keeps the saved one."""
    if kind != "applying":
        return {}, None
    via = _pick(form, via_field, tuple(dict(ITIN_VIA)))
    if not via:
        return {}, f"Choose how {who} will apply for the ITIN."
    itin = {"via": via}
    if via == "covrenttax":
        for key, label in ITIN_FIELDS:
            value = _date(form, prefix + key) if key in _ITIN_DATES else _clean(form, prefix + key, 60)
            if not value and key in ITIN_SECRET:
                value = (saved_itin or {}).get(key, "")
            if not value:
                return {}, f"Apply ITIN through {APP_NAME}: enter the {label[0].lower()}{label[1:]}."
            itin[key] = value
    return itin, None


def _visa_from_form(form, field: str, who: str) -> tuple[str, str, str | None]:
    """(visa, the name typed for Other, error): L1 … US citizen, or Other with its name (spouse and dependents)."""
    visa = _pick(form, field, SPOUSE_VISAS)
    if not visa:
        return "", "", f"Choose {who} visa type."
    other = _clean(form, field + "_other", 60) if visa == "Other" else ""
    if visa == "Other" and not other:
        return "", "", f"Enter {who} visa type."
    return visa, other, None


def spouse_date_label(filing_status: str) -> str:
    """Date of marriage, or of the divorce / the spouse's death (the client's screens, Dec 2026)."""
    return {"divorced": "Date of divorce", "widowed": "Date widowed"}.get(filing_status, "Date of marriage")


def filing_status_of(data: dict | None) -> str:
    """The saved filing status; answers saved on the old Marital status tab are read as Single / MFS / MFJ."""
    data = data or {}
    if data.get("filing_status") in FILING_STATUS_LABELS:
        return data["filing_status"]
    if data.get("married") == "no":
        return "single"
    if data.get("married") == "yes":
        return "mfs" if data.get("filing") == "separately" else "mfj"
    return ""


def filing_status_from_form(form, saved: dict | None) -> tuple[dict, str | None]:
    """Filing status, and the spouse's details for every status but Single. A blank SSN / ITIN keeps the saved one."""
    status = _pick(form, "filing_status", tuple(FILING_STATUS_LABELS))
    if not status:
        return {}, "Choose your filing status."
    married = "yes" if status in ("married", "mfs", "mfj") else "no"
    filing = "separately" if status == "mfs" else "jointly"
    if status == "single":
        return {"filing_status": status, "married": married}, None
    first, last, err = _names(form, "spouse_first", "spouse_last", 50, "your spouse's")
    if err:
        return {}, err
    middle = _clean(form, "spouse_middle", 50)
    if middle:
        try:
            middle = clean_name(middle, "Spouse middle name", required=False) or ""
        except ValueError as e:
            return {}, str(e)
    kind, number, err = _tax_id(form, "spouse_id", "spouse_id_number", (saved or {}).get("spouse"), "your spouse's")
    if err:
        return {}, err
    itin, err = _itin_from_form(form, kind, "spouse_itin_via", "itin_", ((saved or {}).get("spouse") or {}).get("itin"),
                                "your spouse")
    if err:
        return {}, err
    dob = _date(form, "spouse_dob")
    if not dob:
        return {}, "Enter your spouse's date of birth."
    err = _birth_date_problem(dob)
    if err:
        return {}, f"Spouse: {err[0].lower()}{err[1:]}"
    label = spouse_date_label(status)
    event = _date(form, "spouse_event_date")
    if not event:
        return {}, f"Enter the {label[0].lower()}{label[1:]}."
    if event > date.today().isoformat():
        return {}, f"The {label[0].lower()}{label[1:]} can't be in the future."
    visa, visa_other, err = _visa_from_form(form, "spouse_visa", "your spouse's")
    if err:
        return {}, err
    return {"filing_status": status, "married": married, "filing": filing,
            "spouse": {"first_name": first, "middle_name": middle, "last_name": last,
                       "occupation": _clean(form, "spouse_occupation", 80), "date_of_birth": dob,
                       "event_date": event, "visa": visa, "visa_other": visa_other,
                       "id_type": kind, "id_number": number, "itin": itin}}, None


# ── Bank Details: up to 3 refund accounts, each with Edit / Delete (client feedback, Dec 2026) ──
# The tax team decides which one the refund goes to. Saved as {"refund_method", "accounts": [...]}; answers saved
# before Dec 2026 had one account's fields at the top level and are read as a one-item list.
MAX_BANK_ACCOUNTS = 3
BANK_FIELDS = ("bank_name", "account_type", "routing_number", "account_number", "holder_name")


def bank_accounts(data: dict | None) -> list[dict]:
    data = data or {}
    if isinstance(data.get("accounts"), list):
        return list(data["accounts"])
    if data.get("account_number"):
        return [{key: data.get(key, "") for key in BANK_FIELDS}]
    return []


def bank_account_from_form(form) -> tuple[dict, str | None, str | None]:
    """One refund account: bank, checking / savings, a valid 9-digit routing number (ABA check digit, FIX-21),
    a 4 to 17 digit account number typed twice, and the holder's name (sign-up name rule, FIX-17).
    Returns (account, error, field): `field` is the form field that's wrong, so only that one is cleared and the
    rest stay filled in (client feedback, Dec 2026)."""
    bank_name, account_type, holder = _clean(form, "bank_name"), _clean(form, "account_type", 10), _clean(form, "holder_name", 200)
    routing = _re.sub(r"\D", "", str(form.get("routing_number") or ""))
    number = _re.sub(r"\D", "", str(form.get("account_number") or ""))
    confirm = _re.sub(r"\D", "", str(form.get("confirm_account_number") or ""))
    if not bank_name or account_type not in ("checking", "savings") or not holder:
        missing = "bank_name" if not bank_name else "account_type" if account_type not in ("checking", "savings") else "holder_name"
        return {}, "Fill in the bank name, account type and account holder name.", missing
    if len(routing) != 9:
        return {}, "The routing number (electronic) must be 9 digits.", "routing_number"
    # ABA calculation remainder is 0
    if (3 * sum(int(routing[i]) for i in (0, 3, 6)) + 7 * sum(int(routing[i]) for i in (1, 4, 7))
            + sum(int(routing[i]) for i in (2, 5, 8))) % 10:
        return {}, "That routing number isn't valid. Check it on a cheque or your bank's website.", "routing_number"
    if not 4 <= len(number) <= 17:
        return {}, "The account number must be 4 to 17 digits.", "account_number"
    if confirm != number:
        return {}, "The account numbers don't match. Type the same account number in both boxes.", "confirm_account_number"
    if len(holder) > 100:
        return {}, "The account holder name can be at most 100 characters.", "holder_name"
    try:
        clean_name(holder, "Account holder name", required=True)
    except ValueError as e:
        return {}, str(e), "holder_name"
    return {"bank_name": bank_name[:120], "account_type": account_type, "routing_number": routing,
            "account_number": number, "holder_name": holder[:120]}, None, None


def dependent_from_form(form, saved: dict | None = None) -> tuple[dict, str | None]:
    """One dependent. ID type SSN / ITIN / Applying ITIN (through us or Self) and the visa type, as for the spouse
    (client feedback, Dec 2026). `saved`: the dependent being edited."""
    first, last, err = _names(form, "dep_first", "dep_last", 40, "the dependent's")
    if err:
        return {}, err
    # every field is required (bug #3: a dependent could be saved with only a name)
    if not _pick(form, "dep_rel", RELATIONSHIPS):
        return {}, "Choose the dependent's relationship to you."
    if not _date(form, "dep_dob"):
        return {}, "Enter the dependent's date of birth."
    months = _clean(form, "dep_months", 2)
    if not months:
        return {}, "Enter how many months the dependent lived with you (0 to 12)."
    if not (months.isdigit() and 0 <= int(months) <= 12):
        return {}, "Months lived with you must be between 0 and 12."
    err = _birth_date_problem(_date(form, "dep_dob"))  # FIX-19
    if err:
        return {}, err
    # SSN / ITIN number required for those ID types (client feedback, Nov 2026)
    kind, number, err = _tax_id(form, "dep_id", "dep_id_number", None, "the dependent's")
    if err:
        return {}, err
    itin, err = _itin_from_form(form, kind, "dep_itin_via", "dep_itin_", (saved or {}).get("itin"), "the dependent")
    if err:
        return {}, err
    visa, visa_other, err = _visa_from_form(form, "dep_visa", "the dependent's")
    if err:
        return {}, err
    return {"first_name": first, "last_name": last, "relationship": _pick(form, "dep_rel", RELATIONSHIPS) or "Other",
            "date_of_birth": _date(form, "dep_dob"), "id_type": kind, "id_number": number, "itin": itin,
            "visa": visa, "visa_other": visa_other, "months": months}, None


def fbar_filer_from_form(form, saved: dict) -> tuple[dict, str | None]:
    filer_type = _pick(form, "filer_type", FILER_TYPES)
    first, last = _clean(form, "first_name", 40), _clean(form, "last_name", 40)
    if not filer_type or not first or not last:
        return {}, "Choose the type of filer and enter your first and last name."
    has_tin = _yes_no(form, "has_tin") or "yes"
    tin = _re.sub(r"\D", "", str(form.get("tin") or ""))
    if has_tin == "yes":
        tin = tin or saved.get("tin", "")  # blank keeps the number saved earlier
        if len(tin) != 9:
            return {}, "Enter your 9-digit US taxpayer ID (SSN or ITIN)."
    else:
        tin = ""
    return {"filer_type": filer_type, "has_tin": has_tin, "tin": tin,
            "fid_type": _pick(form, "fid_type", ("passport", "other")) or "passport", "fid_number": _clean(form, "fid_number", 40),
            "fid_country": _clean(form, "fid_country", 60), "dob": _date(form, "dob"),
            "first_name": first, "middle_name": _clean(form, "middle_name", 40), "last_name": last,
            "address": _clean(form, "address", 200), "city": _clean(form, "city", 80), "state": _clean(form, "state", 80),
            "zip": _clean(form, "zip", 20), "country": _clean(form, "country", 60),
            "many_accounts": _yes_no(form, "many_accounts") or "no"}, None


def fbar_account_from_form(form, kind: str) -> tuple[dict, str | None]:
    """One foreign account from Part II (kind "sep") or Part III (kind "joint")."""
    p = kind
    acct = {"kind": kind, "type": _pick(form, f"{p}_type", ACCOUNT_TYPES), "institution": _clean(form, f"{p}_institution"),
            "number": _clean(form, f"{p}_number", 40), "address": _clean(form, f"{p}_address", 300)}
    raw_max = str(form.get(f"{p}_max") or "").replace(",", "").strip()
    try:
        max_value = Decimal(raw_max)
    except InvalidOperation:
        max_value = None
    if not (acct["type"] and acct["institution"] and acct["number"] and acct["address"]) or not raw_max:
        return {}, "Fill in every field for the account, including its maximum value."
    # a clear message for each wrong amount (C6-04)
    if max_value is None or not max_value.is_finite():
        return {}, "The maximum value must be a number, e.g. 12500.00."
    if max_value < 0:
        return {}, "The maximum value can't be negative. Enter 0 if the account was empty all year."
    if max_value > Decimal("999999999999.99") or max_value.as_tuple().exponent < -2:
        return {}, "Enter the maximum value in US dollars with at most 2 decimals (up to 999,999,999,999.99)."
    acct["max_value"] = str(max_value.quantize(Decimal("0.01")))
    if kind == "sep":
        acct["owner"] = _pick(form, "sep_owner", ("Taxpayer", "Spouse"))
        if not acct["owner"]:
            return {}, "Choose whether the account is the taxpayer's or the spouse's."
    else:
        count = _clean(form, "joint_count", 3)
        acct.update(joint_count=count, joint_last=_clean(form, "joint_last", 40),
                    joint_tin=_re.sub(r"\D", "", str(form.get("joint_tin") or ""))[:9], joint_fid=_clean(form, "joint_fid", 40))
        if not (count.isdigit() and int(count) >= 1) or not acct["joint_last"] or not acct["joint_tin"]:
            return {}, "Enter the number of joint owners, the principal owner's last name and US TIN."
    return acct, None


_IP_PIN = _re.compile(r"^\d{6}$")


def efile_from_form(form) -> tuple[dict, str | None]:
    """Form 8879: the optional self-select PIN(s) (no longer asked on the page, Dec 2026), the optional IRS Identity Protection PINs (6 digits; the spouse's if filing
    jointly, client feedback Dec 2026) and the consent."""
    pin, spouse = _clean(form, "taxpayer_pin", 5), _clean(form, "spouse_pin", 5)
    ip_pin, spouse_ip = _clean(form, "taxpayer_ip_pin", 6), _clean(form, "spouse_ip_pin", 6)
    # The PIN boxes were taken off the page (client feedback, Dec 2026): a PIN is checked only if one is sent
    if (pin and not _PIN.match(pin)) or (spouse and not _PIN.match(spouse)):
        return {}, "Each PIN must be 5 digits and not all zeros."
    if (ip_pin and not _IP_PIN.match(ip_pin)) or (spouse_ip and not _IP_PIN.match(spouse_ip)):
        return {}, "An IP PIN is the 6-digit number the IRS sent you. Leave it blank if you don't have one."
    if form.get("consent_efile") is None:
        return {}, "Tick the declaration to authorize e-filing."
    return {"taxpayer_pin": pin, "spouse_pin": spouse, "taxpayer_ip_pin": ip_pin, "spouse_ip_pin": spouse_ip,
            "consent": "yes"}, None


def fbar_summary(data: dict | None, full: bool = False) -> dict | None:
    """FBAR for screens. Clients: account numbers and TINs masked to the last 4 digits. Staff / admin (full=True):
    everything in full (client feedback, Dec 2026). The keys stay *_masked / *_text for the templates."""
    if not data:
        return None
    show = (lambda n: n or "") if full else masked  # noqa: E731
    show_tin = tax_id_text if full else masked
    filer = dict(data.get("filer") or {})
    filer["tin_text"] = show_tin(filer.get("tin"))
    accounts = [{**a, "index": i, "number_masked": show(a.get("number")), "joint_tin_text": show_tin(a.get("joint_tin"))}
                for i, a in enumerate(data.get("accounts") or [])]  # index: position for the Remove button
    return {"filer": filer, "separate": [a for a in accounts if a["kind"] == "sep"],
            "joint": [a for a in accounts if a["kind"] == "joint"], "no_separate": data.get("no_separate"),
            "no_joint": data.get("no_joint")}

