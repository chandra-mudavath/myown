"""Client feedback (Dec 30 2026): forms open only on click (Add dependent, Add bank account from the 2nd one, Refer),
fields grey until Edit (FBAR, Email & Mobile), Contact information off Personal Info, a simpler Dashboard and
E-File page, and year cards only for years the client opened."""
from __future__ import annotations

import re

from tests.test_bank_dependents_lists import ACCOUNT
from tests.test_client_forms import as_, env  # noqa: F401


def _tag(page: str, needle: str) -> str:
    """The opening tag that contains needle."""
    i = page.index(needle)
    return page[page.rindex("<", 0, i):page.index(">", i) + 1]


def test_personal_info_has_no_contact_part_and_dependent_form_opens_on_click(env):
    client = as_(env, "client")
    page = client.get("/client/profile").text
    assert 'data-form="contact"' not in page and 'id="email-form"' not in page and "Request an email change" not in page
    assert "Address &amp; contact" not in page
    assert " hidden" in _tag(page, 'id="dep-add-form"') and 'data-cx-open="dep-add-form"' in page
    # editing a dependent or a mistake opens the form straight away
    r = client.post("/client/profile/dependents", data={"dep_first": "A"}, follow_redirects=True)
    assert " hidden" not in _tag(r.text, 'id="dep-add-form"')


def test_bank_form_shows_for_the_first_account_then_on_click(env):
    client = as_(env, "client")
    page = client.get("/client/bank-details").text
    assert " hidden" not in _tag(page, 'id="bank-form"') and 'data-cx-open="bank-form"' not in page
    client.post("/client/bank-details", data=ACCOUNT)
    page = client.get("/client/bank-details").text
    assert " hidden" in _tag(page, 'id="bank-form"') and 'data-cx-open="bank-form"' in page
    assert " hidden" not in _tag(client.get("/client/bank-details?edit=0").text, 'id="bank-form"')


def test_fbar_and_email_mobile_are_view_first(env):
    client = as_(env, "client")
    fbar = client.get("/client/fbar").text
    assert fbar.count("data-cx-lock>") == 3 and fbar.count("data-cx-lock-edit") == 3
    contact = client.get("/client/update-contact").text
    assert contact.count("data-cx-lock>") == 2 and contact.count("data-cx-lock-edit") == 2


def test_dashboard_is_simpler(env):
    page = as_(env, "client").get("/client/dashboard").text
    assert "You haven't started a return" not in page and "Return <span" not in page and "filing stages are complete" not in page
    assert "data-cx-greeting" in page  # greeting stays; only the status line was removed
    assert re.search(r'Tax-year <span class="cx-accent">\d{4}</span></h2>', page) and "filing stages</span>" not in page


def test_efile_signs_without_pins(env):
    client = as_(env, "client")
    page = client.get("/client/efile-authorization").text
    assert 'name="taxpayer_pin"' not in page and "Choose any 5 digits" not in page
    r = client.post("/client/efile-authorization", files={"efile_file": ("8879.pdf", b"%PDF-1.4 signed", "application/pdf")}, data={"consent_efile": "on"}, follow_redirects=False)
    assert "saved=" in r.headers["location"]


def test_year_cards_only_for_years_opened(env):
    client = as_(env, "client")
    client.post("/client/efile-authorization", files={"efile_file": ("8879.pdf", b"%PDF-1.4 signed", "application/pdf")}, data={"consent_efile": "on"})  # starts a 2025 filing: still no card
    page = client.get("/client/years").text
    assert "No tax years yet" in page and 'class="year-tile ' not in page
    year = re.search(r'<option value="(\d{4})" selected', page).group(1)
    client.post("/client/years", data={"tax_year": year}, follow_redirects=False)
    page = client.get("/client/years").text
    assert f'data-year="{year}"' in page and "No tax years yet" not in page


def test_refer_form_opens_on_click_and_referrals_are_a_table(env):
    client = as_(env, "client")
    page = client.get("/client/referrals").text
    assert " hidden" in _tag(page, 'id="refer-box"') and 'data-cx-open="refer-box"' in page
    client.post("/client/referrals", data={"name": "Rohan Mehta", "phone": "+14155550142", "relationship": "Colleague",
                                              "note": "Best to call after 6 pm"})
    page = client.get("/client/referrals").text
    assert "<th>S.No</th><th>Name</th><th>Relationship</th><th>Phone</th>" in page and "Rohan Mehta" in page
    assert "<th>Comment</th>" in page and "Best to call after 6 pm" in page


def test_saved_dependent_shows_its_itin_application_details(env):
    """Client feedback (Dec 31 2026): a saved "Applying ITIN" dependent listed only "Applying ITIN"."""
    client = as_(env, "client")
    client.post("/client/profile/dependents", data={
        "dep_first": "Ava", "dep_last": "K", "dep_rel": "Son", "dep_dob": "2016-01-02", "dep_months": "12", "dep_visa": "H4",
        "dep_id": "applying", "dep_itin_via": "covrenttax", "dep_itin_passport_name": "AVA K",
        "dep_itin_passport_number": "P1234567", "dep_itin_first_entry": "2020-01-01", "dep_itin_passport_expiry": "2030-01-01",
        "dep_itin_visa_expiry": "2028-01-01", "dep_itin_visa_number": "V998877"})
    page = client.get("/client/profile").text
    table = page[page.index('class="cx-deplist"'):page.index('id="dep-add-form"')]
    for text in ("Apply ITIN through", "AVA K", "P1234567", "01/01/2030", "V998877"):
        assert text in table, text
    edit = client.get("/client/profile?edit_dep=0").text
    assert 'value="applying" checked' in edit and '<option value="covrenttax" selected>' in edit and 'value="P1234567"' in edit


def test_only_real_calendar_dates_are_taken():
    """Client feedback (Dec 31 2026): a 6-digit year (275760) or a day the month doesn't have is not a date."""
    from app.platform.services import intake
    for bad in ("275760-01-01", "2025-02-30", "2023-02-29", "2020-04-31", "2020-13-01", "1899-12-31", "12/23/1997"):
        assert intake._date({"d": bad}, "d") == "", bad
    for good in ("1997-12-23", "2024-02-29", "2020-04-30"):
        assert intake._date({"d": good}, "d") == good, good
