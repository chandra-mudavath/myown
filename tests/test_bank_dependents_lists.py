"""Client feedback (Dec 2026): up to 3 refund bank accounts and any number of dependents (up to 15), each with
Edit / Delete; their numbers show in full to the client, staff and admin."""
from __future__ import annotations

from app.platform.models.tax_filing import TaxFiling
from app.platform.services import intake

from tests.test_client_forms import _section, as_, env  # noqa: F401

ACCOUNT = {"bank_name": "Chase", "account_type": "checking", "routing_number": "021000021",
           "account_number": "123456789012", "confirm_account_number": "123456789012", "holder_name": "Mike T",
           "declare": "on"}


def _accounts(env):
    return _section(env, intake.BANK)[0].data["accounts"]


def test_add_edit_delete_up_to_three_bank_accounts(env):
    client = as_(env, "client")
    for i, number in enumerate(("111122223333", "444455556666", "777788889999")):
        r = client.post("/client/bank-details", data={**ACCOUNT, "account_number": number, "confirm_account_number": number},
                        follow_redirects=False)
        assert "Bank+account+added" in r.headers["location"], i
    r = client.post("/client/bank-details", data=ACCOUNT, follow_redirects=False)
    assert "up+to+3" in r.headers["location"]
    page = client.get("/client/bank-details").text
    assert all(n in page for n in ("111122223333", "444455556666", "777788889999"))
    assert "Add a bank account" not in page and "Delete one to add another" in page
    # edit the second one: the form opens filled in
    form = client.get("/client/bank-details?edit=1").text
    assert 'value="444455556666"' in form and "Edit bank account" in form and 'name="index" value="1"' in form
    r = client.post("/client/bank-details", data={**ACCOUNT, "index": "1", "bank_name": "Wells Fargo"}, follow_redirects=False)
    assert "updated" in r.headers["location"]
    assert [a["bank_name"] for a in _accounts(env)] == ["Chase", "Wells Fargo", "Chase"]
    assert _accounts(env)[1]["account_number"] == "123456789012"
    # a mistake while editing stays on the same account, as typed, with only the wrong field emptied (Dec 2026)
    r = client.post("/client/bank-details", data={**ACCOUNT, "index": "1", "routing_number": "123", "bank_name": "Citi"},
                    follow_redirects=False)
    assert r.status_code == 200 and "must be 9 digits" in r.text and 'name="index" value="1"' in r.text
    assert 'value="Citi"' in r.text and 'value="123456789012"' in r.text  # what was typed stays
    assert 'name="routing_number" aria-invalid="true"' in r.text and 'value="123"' not in r.text
    assert client.post("/client/bank-details", data={"action": "delete", "index": "0"}, follow_redirects=False).status_code == 303
    assert [a["account_number"] for a in _accounts(env)] == ["123456789012", "777788889999"]
    # staff see every account in full
    db = env["Session"]()
    case_id = db.query(TaxFiling).one().id
    db.close()
    staff = as_(env, "staff").get(f"/staff/cases/{case_id}").text
    assert "123456789012" in staff and "777788889999" in staff and "Account 2" in staff


def test_declaration_and_refund_method(env):
    client = as_(env, "client")
    r = client.post("/client/bank-details", data={k: v for k, v in ACCOUNT.items() if k != "declare"}, follow_redirects=False)
    assert r.status_code == 200 and "Tick the declaration" in r.text and 'value="021000021"' in r.text
    client.post("/client/bank-details", data={"action": "method", "refund_method": "check"})
    assert _section(env, intake.BANK)[0].data == {"refund_method": "check", "accounts": []}


def test_old_single_account_is_read_as_a_list():
    old = {"refund_method": "direct", "bank_name": "Chase", "account_type": "savings", "routing_number": "021000021",
           "account_number": "999988887777", "holder_name": "Mike"}
    assert intake.bank_accounts(old) == [{"bank_name": "Chase", "account_type": "savings", "routing_number": "021000021",
                                          "account_number": "999988887777", "holder_name": "Mike"}]
    assert intake.bank_accounts({"refund_method": "check"}) == []


DEP = {"dep_first": "Anya", "dep_last": "T", "dep_rel": "Daughter", "dep_dob": "2020-01-02", "dep_id": "ssn",
       "dep_id_number": "123-45-6789", "dep_months": "12", "dep_visa": "H4"}


def test_dependents_edit_and_delete(env):
    client = as_(env, "client")
    client.post("/client/profile/dependents", data=DEP)
    client.post("/client/profile/dependents", data={**DEP, "dep_first": "Ravi", "dep_rel": "Son", "dep_id_number": "234-56-7890"})
    page = client.get("/client/profile").text
    assert '<dd class="cx-mono">123-45-6789</dd>' in page and '<dd class="cx-mono">234-56-7890</dd>' in page  # in full (Dec 2026)
    assert "Dependent # 2" in page and "Next: Tax Notes" not in page  # a small table each; no saved note
    form = client.get("/client/profile?edit_dep=1").text
    assert 'value="Ravi"' in form and 'value="234-56-7890"' in form and "Edit dependent" in form
    r = client.post("/client/profile/dependents", data={**DEP, "index": "1", "dep_first": "Ravi", "dep_months": "6"},
                    follow_redirects=False)
    assert "updated" in r.headers["location"]
    items = _section(env, intake.DEPENDENTS)[0].data["items"]
    assert [(d["first_name"], d["months"]) for d in items] == [("Anya", "12"), ("Ravi", "6")]
    r = client.post("/client/profile/dependents", data={**DEP, "index": "1", "dep_months": "13"}, follow_redirects=False)
    assert "edit_dep=1" in r.headers["location"]
    client.post("/client/profile/dependents", data={"action": "remove", "index": "0"})
    assert [d["first_name"] for d in _section(env, intake.DEPENDENTS)[0].data["items"]] == ["Ravi"]


def test_dependent_visa_and_applying_itin_like_the_spouse(env):
    client = as_(env, "client")
    r = client.post("/client/profile/dependents", data={**DEP, "dep_visa": ""}, follow_redirects=False)
    assert "visa+type" in r.headers["location"]
    r = client.post("/client/profile/dependents", data={**DEP, "dep_visa": "Other"}, follow_redirects=False)
    assert "Enter+the+dependent" in r.headers["location"]
    applying = {**DEP, "dep_id": "applying", "dep_id_number": "", "dep_visa": "Other", "dep_visa_other": "H4 EAD"}
    r = client.post("/client/profile/dependents", data=applying, follow_redirects=False)
    assert "apply+for+the+ITIN" in r.headers["location"]
    r = client.post("/client/profile/dependents", data={**applying, "dep_itin_via": "covrenttax"}, follow_redirects=False)
    assert "name+as+in+passport" in r.headers["location"]
    itin = {"dep_itin_passport_name": "Anya T", "dep_itin_passport_number": "P7654321", "dep_itin_first_entry": "2021-03-03",
            "dep_itin_passport_expiry": "2031-01-01", "dep_itin_visa_expiry": "2027-01-01", "dep_itin_visa_number": "V112233"}
    client.post("/client/profile/dependents", data={**applying, "dep_itin_via": "covrenttax", **itin})
    d = _section(env, intake.DEPENDENTS)[0].data["items"][0]
    assert d["visa_other"] == "H4 EAD" and d["itin"]["passport_number"] == "P7654321"
    # editable after saving: the form opens with everything filled in, and a change saves
    form = client.get("/client/profile?edit_dep=0").text
    assert 'value="P7654321"' in form and 'value="H4 EAD"' in form and '<option value="covrenttax" selected>' in form
    client.post("/client/profile/dependents", data={**DEP, "index": "0", "dep_visa": "L2"})
    d = _section(env, intake.DEPENDENTS)[0].data["items"][0]
    assert d["id_type"] == "ssn" and d["visa"] == "L2" and d["itin"] == {}
    db = env["Session"]()
    case_id = db.query(TaxFiling).one().id
    db.close()
    assert "Visa L2" in as_(env, "staff").get(f"/staff/cases/{case_id}").text


def test_a_wrong_routing_number_empties_only_that_field(env):
    """Client feedback, Dec 2026: a wrong field is emptied and marked; the others keep what was typed, and the
    "Saved for tax year … on …" note is gone."""
    client = as_(env, "client")
    r = client.post("/client/bank-details", data={**ACCOUNT, "routing_number": "123456789"}, follow_redirects=False)
    assert r.status_code == 200 and "That routing number isn't valid" in r.text
    assert 'name="routing_number" aria-invalid="true"' in r.text and 'value="123456789"' not in r.text
    for kept in ('value="Chase"', 'value="checking" selected', 'value="123456789012"', 'value="Mike T"'):
        assert kept in r.text, kept
    assert 'name="declare" required checked' in r.text  # the tick stays too
    # a mismatch empties only the confirm box
    r = client.post("/client/bank-details", data={**ACCOUNT, "confirm_account_number": "1"}, follow_redirects=False)
    assert 'name="confirm_account_number" aria-invalid="true"' in r.text and 'value="021000021"' in r.text
    client.post("/client/bank-details", data=ACCOUNT)
    assert "Saved for tax year" not in client.get("/client/bank-details").text
