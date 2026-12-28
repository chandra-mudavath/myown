"""Client feedback (Dec 2026): the Upload Documents page has no "Documents we need from you" list, no confirm
checkbox and no View (preview) buttons; it takes only JPG / JPEG / PNG / PDF / CSV / DOC / DOCX / XLS / XLSX."""
from __future__ import annotations

from tests.test_client_forms import as_, env  # noqa: F401

ACCEPT = 'accept=".jpg,.jpeg,.png,.pdf,.csv,.doc,.docx,.xls,.xlsx"'


def test_upload_page_is_trimmed_and_lists_the_file_types(env):
    client = as_(env, "client")
    r = client.post("/client/documents/upload", data={"document_type": "W2", "category": "Income"},
                    files={"files": ("w2.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert r.status_code == 201, r.text
    page = client.get("/client/documents").text
    assert "/download" in page  # the uploaded file is listed, with Download only
    assert "need from you" not in page and 'id="checklist"' not in page
    assert "I have checked the" not in page and 'type="checkbox"' not in page
    assert "View</a>" not in page and 'download" target="_blank"' not in page
    assert ACCEPT in page
    assert "JPG, JPEG, PNG, PDF, CSV, DOC, DOCX, XLS or XLSX" in page


def test_text_files_are_refused_with_the_allowed_list(env):
    client = as_(env, "client")
    r = client.post("/client/documents/upload", data={"document_type": "W2", "category": "Income"},
                    files={"files": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400
    assert "Use JPG, JPEG, PNG, PDF, CSV, DOC, DOCX, XLS, XLSX" in r.text
