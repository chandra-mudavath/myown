"""Client feedback (Dec 2026): Filing status before the SSN on Personal Info → Taxpayer details, Spouse details for every
status but Single, and the Marital status tab removed."""
from __future__ import annotations

from app.platform.models.tax_filing import TaxFiling
from app.platform.services import intake

from tests.test_client_forms import _section, as_, env  # noqa: F401

TAXPAYER = {"ssn": "123-45-6789", "first_name": "Mike", "middle_name": None, "no_middle_name": "true", "last_name": "T",
            "gender": "male", "date_of_birth": "1990-01-01", "occupation": "Engineer"}
SPOUSE = {"spouse_id": "ssn", "spouse_id_number": "234-56-7890", "spouse_first": "Asha", "spouse_middle": None,
          "spouse_last": "T", "spouse_occupation": "Doctor", "spouse_dob": "1991-02-02",
          "spouse_event_date": "2018-05-05", "spouse_visa": "H4"}


def _put(client, **extra):
    return client.put("/client/api/personal", json={**TAXPAYER, **extra})


def test_page_has_filing_status_first_and_no_marital_tab(env):
    page = as_(env, "client").get("/client/personal-info").text
    assert 'aria-controls="marital"' not in page and 'id="marital"' not in page
    taxpayer = page.split('id="taxpayer"', 1)[1].split("</section>", 1)[0]
    assert taxpayer.index('name="filing_status"') < taxpayer.index('name="ssn"')
    assert taxpayer.index('name="occupation"') < taxpayer.index("data-spouse-block")  # spouse under Login email
    for label in ("Single", "Married", "Married Filing Separately", "Married Filing Jointly", "Head of Household",
                  "Divorced", "Widowed"):
        assert f">{label}</option>" in taxpayer
    for visa in ("L1", "L2", "H4", "H1B", "F1 OPT", "F1 CPT", "Green card", "US citizen", "Other"):
        assert f">{visa}</option>" in taxpayer


def test_filing_status_is_required(env):
    r = _put(as_(env, "client"))
    assert r.status_code == 422 and "filing status" in r.json()["detail"]


def test_single_saves_without_spouse(env):
    client = as_(env, "client")
    assert _put(client, filing_status="single", spouse_first="ignored").status_code == 200
    row, _ = _section(env, intake.SPOUSE)
    assert row.data == {"filing_status": "single", "married": "no"}
    db = env["Session"]()
    assert db.query(TaxFiling).one().filing_status == "single"
    db.close()


def test_every_other_status_needs_spouse_details(env):
    client = as_(env, "client")
    for status in ("married", "mfs", "mfj", "hoh", "divorced", "widowed"):
        assert _put(client, filing_status=status).status_code == 422, status
    r = _put(client, filing_status="divorced", **{**SPOUSE, "spouse_event_date": None})
    assert r.status_code == 422 and "date of divorce" in r.json()["detail"]
    r = _put(client, filing_status="mfj", **{**SPOUSE, "spouse_visa": "Other"})
    assert r.status_code == 422 and "visa type" in r.json()["detail"]
    r = _put(client, filing_status="mfj", **{**SPOUSE, "spouse_visa": "Other", "spouse_visa_other": "E2"})
    assert r.status_code == 200 and r.json()["spouse_id_masked"].endswith("7890") and "234567890" not in r.text
    row, _ = _section(env, intake.SPOUSE)
    assert row.data["filing_status"] == "mfj" and row.data["married"] == "yes" and row.data["filing"] == "jointly"
    assert row.data["spouse"]["visa_other"] == "E2" and row.data["spouse"]["occupation"] == "Doctor"
    # a blank SSN keeps the saved one; Applying ITIN needs none
    assert _put(client, filing_status="widowed", **{**SPOUSE, "spouse_id_number": None}).status_code == 200
    row, _ = _section(env, intake.SPOUSE)
    assert row.data["spouse"]["id_number"] == "234567890" and row.data["married"] == "no"
    assert _put(client, filing_status="hoh", **{**SPOUSE, "spouse_id": "applying", "spouse_id_number": None},
                spouse_itin_via="self").status_code == 200
    db = env["Session"]()
    f = db.query(TaxFiling).one()
    assert f.filing_status == "head_of_household" and f.spouse_first_name == "Asha"
    db.close()


def test_page_and_staff_show_the_saved_answers(env):
    client = as_(env, "client")
    assert _put(client, filing_status="divorced", **SPOUSE).status_code == 200
    page = client.get("/client/personal-info").text
    assert '<option value="divorced" selected>' in page and "Date of divorce" in page
    # the client sees the last 4 digits only; staff / admin see the numbers in full (Dec 2026)
    assert "7890" in page and "6789" in page
    for full in ("234-56-7890", "234567890", "123456789", 'value="123-45-6789"'):  # 123-45-6789 is also the example text
        assert full not in page
    db = env["Session"]()
    case_id = db.query(TaxFiling).one().id
    db.close()
    staff = as_(env, "staff").get(f"/staff/cases/{case_id}").text
    assert "Divorced" in staff and "Date of divorce" in staff and "Asha" in staff
    assert "SSN 234-56-7890" in staff and "123-45-6789" in staff  # spouse and taxpayer SSN in full for the tax team


def test_applying_itin_through_us_needs_passport_and_visa(env):
    client = as_(env, "client")
    applying = {**SPOUSE, "spouse_id": "applying", "spouse_id_number": None}
    r = _put(client, filing_status="mfj", **applying)
    assert r.status_code == 422 and "apply for the ITIN" in r.json()["detail"]
    assert _put(client, filing_status="mfj", **applying, spouse_itin_via="self").status_code == 200
    r = _put(client, filing_status="mfj", **applying, spouse_itin_via="covrenttax")
    assert r.status_code == 422 and "name as in passport" in r.json()["detail"]
    itin = {"itin_passport_name": "Asha T", "itin_passport_number": "Z1234567", "itin_first_entry": "2020-01-01",
            "itin_passport_expiry": "2030-01-01", "itin_visa_expiry": "2028-01-01", "itin_visa_number": "V998877"}
    assert _put(client, filing_status="mfj", **applying, spouse_itin_via="covrenttax", **itin).status_code == 200
    row, _ = _section(env, intake.SPOUSE)
    assert row.data["spouse"]["itin"]["passport_number"] == "Z1234567"
    page = client.get("/client/personal-info").text
    assert "Z1234567" not in page and "Saved •••• 4567" in page and "V998877" not in page and "Apply ITIN through" in page
    # blank passport / visa numbers keep the saved ones
    assert _put(client, filing_status="mfj", **applying, spouse_itin_via="covrenttax",
                **{**itin, "itin_passport_number": None, "itin_visa_number": None}).status_code == 200
    assert _section(env, intake.SPOUSE)[0].data["spouse"]["itin"]["visa_number"] == "V998877"
    db = env["Session"]()
    case_id = db.query(TaxFiling).one().id
    db.close()
    staff = as_(env, "staff").get(f"/staff/cases/{case_id}").text
    assert "Z1234567" in staff and "V998877" in staff and "Jan 01, 2030" in staff


def test_old_marital_answers_show_in_the_new_dropdown():
    assert intake.filing_status_of({"married": "no"}) == "single"
    assert intake.filing_status_of({"married": "yes", "filing": "separately"}) == "mfs"
    assert intake.filing_status_of({"married": "yes"}) == "mfj"
    assert intake.filing_status_of(None) == ""


def test_edit_gets_the_clients_own_numbers_in_full(env):
    # Pages show the last 4 digits; Edit asks for the full numbers (client feedback, Dec 2026)
    client = as_(env, "client")
    applying = {**SPOUSE, "spouse_id": "applying", "spouse_id_number": None, "spouse_itin_via": "covrenttax",
                "itin_passport_name": "Asha T", "itin_passport_number": "Z1234567", "itin_first_entry": "2020-01-01",
                "itin_passport_expiry": "2030-01-01", "itin_visa_expiry": "2028-01-01", "itin_visa_number": "V998877"}
    assert _put(client, filing_status="mfj", **applying).status_code == 200
    client.post("/client/bank-details", data={"refund_method": "direct", "bank_name": "Chase", "account_type": "checking",
                                              "routing_number": "021000021", "account_number": "123456789012",
                                              "confirm_account_number": "123456789012", "holder_name": "Mike T", "declare": "on"})
    assert "123456789012" in client.get("/client/bank-details").text  # bank numbers in full for the client (Dec 2026)
    r = client.get("/client/api/secure-numbers")
    assert r.headers["cache-control"] == "no-store"
    assert r.json() == {"ssn": "123-45-6789", "spouse_id_number": "", "itin_passport_number": "Z1234567",
                        "itin_visa_number": "V998877", "tin": ""}
    assert as_(env, "staff").get("/client/api/secure-numbers").status_code in (401, 403, 303, 307)  # clients only
