"""Party details: GSTIN, PAN, state, MSME, address, payment terms and bank details (Aadish, 13 Oct 2026).

Bank details can be changed by the owner only; Accounts see them. The audit trail never holds a full account number.
"""
import io

import openpyxl
import pytest

from app.services import party_rules
from conftest import add_user, client_as

GSTIN = "27AAPFU0939F1ZV"   # a well-known sample whose last character is the right checksum
PAN = "AAPFU0939F"
BASE = {"party_code": "FML", "party_name": "Force Motors Ltd", "party_type": "Customer"}
BANK = {"bank_account_name": "Force Motors Ltd", "bank_name": "HDFC Bank", "bank_account_no": "50100123456789",
        "bank_ifsc": "HDFC0001234", "bank_branch": "Pune"}


@pytest.fixture
def people(client):
    add_user("acc", "accounts")
    add_user("flo", "floor")
    add_user("vie", "viewer")
    return {"owner": client, "accounts": client_as("acc"), "floor": client_as("flo"), "viewer": client_as("vie")}


def _post(c, **extra):
    return c.post("/api/parties", json={**BASE, **extra})


def _audit(c, action):
    return [e for e in c.get("/api/audit", params={"limit": 500}).json()["entries"] if e["action"] == action]


# ---------- the rules ----------

def test_the_checksum_accepts_a_real_gstin_and_refuses_a_typo():
    assert party_rules.gstin_check_character(GSTIN[:14]) == GSTIN[14]
    r = party_rules.clean_details({"gstin": GSTIN})
    assert r["state_code"] == "27" and r["pan"] == PAN
    typo = GSTIN[:5] + "Q" + GSTIN[6:]
    with pytest.raises(Exception, match="doesn't look right"):
        party_rules.clean_details({"gstin": typo})


@pytest.mark.parametrize("bad, message", [
    ({"gstin": "27AAPFU0939F1Z"}, "15 characters"),
    ({"gstin": "99AAPFU0939F1ZV"}, "not a GST state code"),
    ({"pan": "ABC123"}, "PAN must be"),
    ({"pincode": "12345"}, "6 digits"),
    ({"pincode": "012345"}, "6 digits"),
    ({"udyam_no": "UDYAM-1"}, "Udyam number must look like"),
    ({"msme_category": "Huge"}, "MSME category must be"),
    ({"payment_days": 366}, "0 to 365"),
    ({"payment_days": "abc"}, "whole number"),
    ({"bank_account_no": "123"}, "9 to 18 digits"),
    ({"bank_ifsc": "HDFC1001234"}, "IFSC must be"),
    ({"bank_name": "HDFC Bank"}, "at least the account number and the IFSC"),
    ({"state_code": "25"}, "isn't a GST state"),
    ({"address": "x" * 501}, "too long"),
])
def test_bad_values_are_refused_in_plain_words(bad, message):
    with pytest.raises(Exception, match=message):
        party_rules.clean_details(bad)


def test_state_pan_and_gstin_must_agree():
    with pytest.raises(Exception, match="starts with 27 \\(Maharashtra\\) but the state is 23 \\(Madhya Pradesh\\)"):
        party_rules.clean_details({"gstin": GSTIN, "state_code": "23"})
    with pytest.raises(Exception, match="PAN doesn't match"):
        party_rules.clean_details({"gstin": GSTIN, "pan": "ABCDE1234F"})
    assert party_rules.clean_details({"gstin": GSTIN, "state_code": "27", "pan": PAN})["gstin"] == GSTIN


def test_state_names_and_codes_are_understood():
    assert party_rules.state_code_from_name("Madhya Pradesh") == "23"
    assert party_rules.state_code_from_name("madhya  pradesh") == "23"
    assert party_rules.state_code_from_name("jammu & kashmir") == "01"
    assert party_rules.state_code_from_name("7") == "07"
    assert party_rules.state_code_from_name("Atlantis") == ""
    assert party_rules.STATES["26"].startswith("Dadra") and "25" not in party_rules.STATES and party_rules.STATES["38"] == "Ladakh"


def test_gstin_in_lower_case_with_spaces_is_tidied():
    assert party_rules.clean_details({"gstin": " 27aapfu0939f1zv "})["gstin"] == GSTIN
    assert party_rules.clean_details({"bank_account_no": "5010 0123-456789", "bank_ifsc": "hdfc0001234"})["bank_account_no"] == "50100123456789"


# ---------- creating and editing ----------

def test_a_party_with_all_the_details_is_saved_and_returned(people):
    o = people["owner"]
    r = _post(o, gstin=GSTIN, address="Plot 1, MIDC", city="Pune", pincode="411019", payment_days=30,
              payment_terms="30 days from invoice", msme_category="Small", udyam_no="UDYAM-MH-26-0001234", **BANK)
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["gstin"], p["state_code"], p["state"], p["pan"]) == (GSTIN, "27", "Maharashtra", PAN)  # filled from the GSTIN
    assert (p["payment_days"], p["city"], p["msme_category"], p["bank_ifsc"]) == (30, "Pune", "Small", "HDFC0001234")
    same = lambda d: {k: v for k, v in d.items() if k not in ("created_at", "updated_at")}  # SQLite writes them without a zone
    assert same(o.get(f"/api/parties/{p['id']}").json()) == same(p)
    assert same([x for x in o.get("/api/parties").json() if x["party_code"] == "FML"][0]) == same(p)


def test_a_party_without_details_still_works_and_old_clients_change_nothing(people):
    o = people["owner"]
    p = _post(o).json()
    assert (p["gstin"], p["payment_days"], p["bank_account_no"]) == ("", None, "")
    o.put(f"/api/parties/{p['id']}", json={**BASE, "gstin": GSTIN, "payment_days": 45, **BANK})
    # an older screen sends only the old fields: everything new stays
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "party_name": "Force Motors Limited"})
    assert r.status_code == 200 and r.json()["party_name"] == "Force Motors Limited"
    assert (r.json()["gstin"], r.json()["payment_days"], r.json()["bank_account_no"]) == (GSTIN, 45, "50100123456789")
    # "" and null clear
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "gstin": "", "payment_days": None})
    assert (r.json()["gstin"], r.json()["payment_days"]) == ("", None)


def test_the_same_gstin_cannot_belong_to_two_parties(people):
    o = people["owner"]
    assert _post(o, gstin=GSTIN).status_code == 201
    r = o.post("/api/parties", json={**BASE, "party_code": "OTHER", "party_name": "Other", "gstin": GSTIN})
    assert r.status_code == 409 and "already used by FML" in r.json()["detail"] and "Customer & Supplier" in r.json()["detail"]
    second = o.post("/api/parties", json={**BASE, "party_code": "OTHER", "party_name": "Other"}).json()
    r = o.put(f"/api/parties/{second['id']}", json={**BASE, "party_code": "OTHER", "party_name": "Other", "gstin": GSTIN})
    assert r.status_code == 409
    # empty GSTINs never clash, and a party may keep its own
    assert o.post("/api/parties", json={**BASE, "party_code": "THIRD", "party_name": "Third"}).status_code == 201
    first = [x for x in o.get("/api/parties").json() if x["party_code"] == "FML"][0]
    assert o.put(f"/api/parties/{first['id']}", json={**BASE, "gstin": GSTIN}).status_code == 200


def test_validation_errors_come_back_as_plain_422s_and_nothing_is_saved(people):
    o = people["owner"]
    for body, text in (({"gstin": "27AAPFU0939F1ZX"}, "doesn't look right"), ({"payment_days": 999}, "can't be more than 365"),
                       ({"bank_account_no": "1234"}, "9 to 18")):
        r = _post(o, **body)
        assert r.status_code == 422 and text in r.json()["detail"], (body, r.text)
    assert o.get("/api/parties").json() == []


def test_party_types_cover_customer_supplier_and_both(people):
    types = people["owner"].get("/api/meta").json()["party_types"]
    assert {"Customer", "Supplier", "Customer & Supplier"} <= set(types)


def test_meta_lists_the_states_and_msme_categories(people):
    meta = people["floor"].get("/api/meta").json()
    assert {"code": "23", "name": "Madhya Pradesh"} in meta["states"] and meta["msme_categories"] == ["Micro", "Small", "Medium"]
    assert len(meta["states"]) == len(party_rules.STATES)  # none of their keys is removed for Floor


# ---------- who may change bank details ----------

def test_only_the_owner_can_set_or_change_bank_details(people):
    a, o = people["accounts"], people["owner"]
    r = _post(a, **BANK)
    assert r.status_code == 403 and r.json()["detail"] == "Only the owner can change bank details."
    assert o.get("/api/parties").json() == []  # nothing saved
    p = _post(a, gstin=GSTIN, payment_days=30)  # Accounts may add a party without bank details
    assert p.status_code == 201
    pid = p.json()["id"]
    assert o.put(f"/api/parties/{pid}", json={**BASE, **BANK}).status_code == 200
    # Accounts see them, may send them back unchanged, and may change everything else
    seen = a.get(f"/api/parties/{pid}").json()
    assert seen["bank_account_no"] == "50100123456789"
    r = a.put(f"/api/parties/{pid}", json={**BASE, "payment_days": 60, **BANK})
    assert r.status_code == 200 and r.json()["payment_days"] == 60 and r.json()["bank_ifsc"] == "HDFC0001234"
    r = a.put(f"/api/parties/{pid}", json={**BASE, "payment_days": 60})  # or leave them out
    assert r.status_code == 200 and r.json()["bank_account_no"] == "50100123456789"
    # ... but not change or clear them
    for change in ({"bank_account_no": "99999999999"}, {"bank_ifsc": "SBIN0001234"}, {"bank_name": "Other Bank"},
                   {"bank_account_no": ""}, {"bank_account_name": "Someone Else"}):
        r = a.put(f"/api/parties/{pid}", json={**BASE, **BANK, **change})
        assert r.status_code == 403 and r.json()["detail"] == "Only the owner can change bank details.", change
    assert o.get(f"/api/parties/{pid}").json()["bank_account_no"] == "50100123456789"
    # the same value in another spelling is not a change
    assert a.put(f"/api/parties/{pid}", json={**BASE, "bank_account_no": "5010 0123 456789", "bank_ifsc": "hdfc0001234"}).status_code == 200


def test_floor_and_viewer_never_reach_parties_or_their_bank_details(people):
    pid = _post(people["owner"], gstin=GSTIN, **BANK).json()["id"]
    for role in ("floor", "viewer"):
        c = people[role]
        for method, url in (("GET", "/api/parties"), ("GET", f"/api/parties/{pid}"), ("GET", "/api/parties/export"),
                            ("POST", "/api/parties"), ("PUT", f"/api/parties/{pid}")):
            assert c.request(method, url, json=BASE if method in ("POST", "PUT") else None).status_code == 403, (role, url)


# ---------- the audit trail ----------

def test_the_audit_trail_keeps_only_the_last_four_digits_of_an_account_number(people):
    o = people["owner"]
    p = _post(o, gstin=GSTIN, **BANK).json()
    o.put(f"/api/parties/{p['id']}", json={**BASE, "bank_account_no": "50100999999999", "payment_days": 30})
    o.delete(f"/api/parties/{p['id']}")
    trail = o.get("/api/audit", params={"limit": 500}).text
    assert "50100123456789" not in trail and "50100999999999" not in trail
    assert "••••6789" in trail and "••••9999" in trail
    update = _audit(o, "party.update")[0]
    assert update["details"]["changed"]["bank_account_no"] == ["••••6789", "••••9999"]
    assert "Bank account number" in update["summary"]
    assert _audit(o, "party.create")[0]["details"]["bank_account_no"] == "••••6789"


# ---------- Excel ----------

def _xlsx(header, *rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("parties.xlsx", buf.getvalue())}


def test_export_has_the_new_columns_and_bank_columns_only_for_the_owner(people):
    _post(people["owner"], gstin=GSTIN, city="Pune", payment_days=30, **BANK)
    for role, bank in (("owner", True), ("accounts", False)):
        ws = openpyxl.load_workbook(io.BytesIO(people[role].get("/api/parties/export").content)).active
        header = [c.value for c in ws[1]]
        assert header[:7] == ["Party Code", "Party Name", "Party Type", "Contact Person", "Phone Number", "Email", "Status"]
        assert len(header) == len(set(header)) and {"GSTIN", "State", "Payment Days", "MSME Category"} <= set(header)
        assert ("Account Number" in header) is bank and ("IFSC" in header) is bank
        row = dict(zip(header, [c.value for c in ws[2]]))
        assert row["GSTIN"] == GSTIN and row["State"] == "Maharashtra" and row["Payment Days"] == 30
        assert ("50100123456789" in [str(v) for v in row.values()]) is bank


def test_import_reads_the_new_columns_and_state_names(people):
    o = people["owner"]
    header = ["Party Code", "Party Name", "Party Type", "GSTIN", "State", "Payment Days", "City", "Pincode"]
    files = _xlsx(header, ["FML", "Force Motors", "Customer", GSTIN.lower(), "Maharashtra", 30, "Pune", 411019],
                  ["ACE", "Ace Plastics", "Supplier", None, "Madhya Pradesh", None, "Indore", None])
    r = o.post("/api/parties/import", files=files, params={"dry_run": False}).json()
    assert r["error_count"] == 0 and r["created"] == 2, r
    by = {p["party_code"]: p for p in o.get("/api/parties").json()}
    assert (by["FML"]["gstin"], by["FML"]["state_code"], by["FML"]["payment_days"], by["FML"]["pincode"]) == (GSTIN, "27", 30, "411019")
    assert (by["ACE"]["state_code"], by["ACE"]["city"]) == ("23", "Indore")
    again = o.post("/api/parties/import", files=files, params={"dry_run": False}).json()
    assert (again["created"], again["updated"], again["unchanged"]) == (0, 0, 2), again


def test_import_refuses_bad_rows_and_saves_nothing(people):
    o = people["owner"]
    files = _xlsx(["Party Code", "Party Name", "Party Type", "GSTIN", "State"],
                  ["A1", "Good", "Customer", GSTIN, None], ["A2", "Bad", "Customer", "27AAPFU0939F1ZX", None],
                  ["A3", "Worse", "Customer", None, "Atlantis"])
    r = o.post("/api/parties/import", files=files, params={"dry_run": False}).json()
    assert r["error_count"] == 2 and {e["row"] for e in r["errors"]} == {3, 4}
    assert o.get("/api/parties").json() == []


def test_accounts_cannot_set_bank_details_through_an_import(people):
    a, o = people["accounts"], people["owner"]
    header = ["Party Code", "Party Name", "Party Type", "Account Number", "IFSC"]
    r = a.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", "50100123456789", "HDFC0001234"]),
               params={"dry_run": False}).json()
    assert r["error_count"] == 1 and "Only the owner can change bank details" in r["errors"][0]["message"]
    assert o.get("/api/parties").json() == []
    r = o.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", "50100123456789", "HDFC0001234"]),
               params={"dry_run": False}).json()
    assert r["error_count"] == 0 and o.get("/api/parties").json()[0]["bank_ifsc"] == "HDFC0001234"
    # Accounts importing the same file again (bank unchanged) is fine; a different number is not
    same = a.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", "50100123456789", "HDFC0001234"]),
                  params={"dry_run": False}).json()
    assert same["error_count"] == 0
    other = a.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", "99999999999", "HDFC0001234"]),
                   params={"dry_run": False}).json()
    assert other["error_count"] == 1


# ---------- custom columns can't take the new names ----------

def test_every_party_import_header_is_a_standard_column_name():
    from app.routers.parties import IMPORT_COLUMNS
    from app.services.fields import is_standard

    missing = [a for aliases in IMPORT_COLUMNS.values() for a in aliases if not is_standard("party", a)]
    assert missing == []


def test_a_custom_party_column_cant_be_called_gstin_or_bank(people):
    o = people["owner"]
    for label in ("GSTIN", "gst no.", "Bank", "IFSC", "Payment Days", "State", "Pin-code"):
        r = o.post("/api/fields", json={"entity": "party", "label": label, "type": "text"})
        assert r.status_code == 409 and "already a standard column" in r.json()["detail"], label
    assert o.post("/api/fields", json={"entity": "party", "label": "Preferred Transporter", "type": "text"}).status_code == 201
