"""Party details, second pass: try to break the owner-only bank rule, the format checks, GSTIN uniqueness, import and
export, the audit mask, roles, migration 0008 and old clients (13 Oct 2026)."""
import io
import threading

import openpyxl
import pytest
from sqlalchemy import create_engine, inspect, text

from app import database, migrate
from app.services import party_rules
from conftest import TEST_DATABASE_URL, add_user, client_as

ON_POSTGRES = bool(TEST_DATABASE_URL)
GSTIN = "27AAPFU0939F1ZV"
PAN = "AAPFU0939F"
BASE = {"party_code": "FML", "party_name": "Force Motors Ltd", "party_type": "Customer"}
BANK = {"bank_account_name": "Force Motors Ltd", "bank_name": "HDFC Bank", "bank_account_no": "50100123456789",
        "bank_ifsc": "HDFC0001234", "bank_branch": "Pune"}
DENIED = "Only the owner can change bank details."


def _gstin(first14: str) -> str:
    return first14 + party_rules.gstin_check_character(first14)


@pytest.fixture
def people(client):
    add_user("acc", "accounts")
    add_user("flo", "floor")
    add_user("vie", "viewer")
    return {"owner": client, "accounts": client_as("acc"), "floor": client_as("flo"), "viewer": client_as("vie")}


def _post(c, **extra):
    return c.post("/api/parties", json={**BASE, **extra})


def _full(c, **extra):
    r = _post(c, gstin=GSTIN, **BANK, **extra)
    assert r.status_code == 201, r.text
    return r.json()


def _get(c, pid):
    return c.get(f"/api/parties/{pid}").json()


def _xlsx(header, *rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("parties.xlsx", buf.getvalue())}


def _import(c, header, *rows, dry=False):
    r = c.post("/api/parties/import", files=_xlsx(header, *rows), params={"dry_run": dry})
    assert r.status_code == 200, r.text
    return r.json()


def _all_audit_text():
    from app.models import AuditEntry
    from sqlalchemy import select

    db = database.write_session()
    try:
        return "\n".join(f"{e.summary}\n{e.details}" for e in db.execute(select(AuditEntry)).scalars())
    finally:
        db.close()


# ---------- 1. bank-rights bypasses ----------

@pytest.mark.parametrize("change", [
    {"bank_ifsc": "hdfc0009999"},                       # lower case but a different branch code
    {"bank_account_no": "5010-0123-4567-90"},           # separators around a different number
    {"bank_account_no": "0050100123456789"},            # leading zeros: a different number
    {"bank_account_no": "050100123456789"},
    {"bank_account_no": "５０１００１２３４５６７８９"},   # full-width digits
    {"bank_account_no": "٥٠١٠٠١٢٣٤٥٦٧٨٩"},              # Arabic-Indic digits
    {"bank_branch": "Mumbai"},
    {"bank_name": "hdfc bank"},                         # case differs: a change
    {"bank_account_name": "Force Motors Ltd."},
    {"bank_account_name": ""},
    {"bank_branch": None},                              # null clears? Accounts may not clear
    {"bank_name": None},
    {"bank_account_no": None},
    {"bank_ifsc": ""},
    {"bank_ifsc": "HDFCO001234"},                       # letter O for the zero
    {"bank_account_no": "5010012345678"},               # one digit short
])
def test_accounts_cannot_change_bank_details_by_put(people, change):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    before = _get(o, pid)
    r = a.put(f"/api/parties/{pid}", json={**BASE, **change})
    assert r.status_code == 403 and r.json()["detail"] == DENIED, (change, r.status_code, r.text[:200])
    assert _get(o, pid) == before
    # also alongside unchanged other bank values
    r = a.put(f"/api/parties/{pid}", json={**BASE, **BANK, **change})
    assert r.status_code == 403 and r.json()["detail"] == DENIED, (change, r.status_code, r.text[:200])
    assert _get(o, pid) == before


@pytest.mark.parametrize("change", [{"bank_account_no": "9" * 5000}, {"bank_ifsc": "H" * 5000}, {"bank_name": "N" * 5000},
                                    {"bank_account_no": "9" * 19}, {"bank_branch": "B" * 121}])
def test_accounts_very_long_bank_values_are_refused_and_change_nothing(people, change):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    before = _get(o, pid)
    r = a.put(f"/api/parties/{pid}", json={**BASE, **change})
    assert r.status_code in (403, 422), r.status_code
    assert _get(o, pid) == before
    r = a.post("/api/parties", json={**BASE, "party_code": "NEW", **change})
    assert r.status_code in (403, 422)
    assert len(o.get("/api/parties").json()) == 1


@pytest.mark.parametrize("same", [
    {"bank_ifsc": "hdfc0001234"}, {"bank_ifsc": " HDFC0001234 "}, {"bank_account_no": "5010 0123 456789"},
    {"bank_account_no": "5010-0123-456789"}, {"bank_name": "HDFC   Bank"}, {"bank_branch": " Pune "},
    {"bank_account_name": "Force  Motors Ltd"},
])
def test_accounts_may_send_the_same_bank_value_in_another_spelling(people, same):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    before = _get(o, pid)
    r = a.put(f"/api/parties/{pid}", json={**BASE, "city": "Pune", **same})
    assert r.status_code == 200, r.text
    after = _get(o, pid)
    for f in party_rules.BANK_FIELDS:
        assert after[f] == before[f]


def test_accounts_creating_a_party_with_any_bank_field_is_refused_and_nothing_is_saved(people):
    o, a = people["owner"], people["accounts"]
    for field, value in (("bank_branch", "Pune"), ("bank_name", "HDFC Bank"), ("bank_account_name", "X"),
                         ("bank_ifsc", "HDFC0001234"), ("bank_account_no", "50100123456789")):
        r = a.post("/api/parties", json={**BASE, field: value})
        assert r.status_code == 403 and r.json()["detail"] == DENIED, field
    # empty bank values are not a change
    assert a.post("/api/parties", json={**BASE, "bank_name": "", "bank_branch": None, "bank_ifsc": ""}).status_code == 201
    assert len(o.get("/api/parties").json()) == 1


def test_accounts_changing_type_or_status_with_unchanged_bank_keeps_the_bank_and_changing_bank_blocks_all(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    r = a.put(f"/api/parties/{pid}", json={**BASE, "party_type": "Supplier", "status": "Inactive", **BANK})
    assert r.status_code == 200 and r.json()["party_type"] == "Supplier" and r.json()["status"] == "Inactive"
    assert r.json()["bank_account_no"] == "50100123456789"
    before = _get(o, pid)
    r = a.put(f"/api/parties/{pid}", json={**BASE, "party_type": "Customer", "status": "Active", "party_name": "Changed",
                                           **{**BANK, "bank_ifsc": "SBIN0001234"}})
    assert r.status_code == 403
    assert _get(o, pid) == before  # not even the name or type changed


def test_status_and_delete_routes_do_not_alter_bank_details(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    r = a.post(f"/api/parties/{pid}/status", json={"status": "Inactive"})
    assert r.status_code == 200
    assert _get(o, pid)["status"] == "Inactive" and _get(o, pid)["bank_account_no"] == "50100123456789"
    # status route ignores smuggled bank fields
    a.post(f"/api/parties/{pid}/status", json={"status": "Active", "bank_account_no": "99999999999"})
    assert _get(o, pid)["bank_account_no"] == "50100123456789"
    # the status route's answer to Accounts carries bank (Accounts may view); Floor/Viewer never reach it
    for role in ("floor", "viewer"):
        assert people[role].post(f"/api/parties/{pid}/status", json={"status": "Active"}).status_code == 403
        assert people[role].delete(f"/api/parties/{pid}").status_code == 403
    assert a.delete(f"/api/parties/{pid}").status_code == 204  # deleting a whole party is not a bank change
    assert o.get("/api/parties").json() == []


def test_accounts_extra_unknown_bank_like_fields_are_ignored(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    r = a.put(f"/api/parties/{pid}", json={**BASE, "BANK_IFSC": "SBIN0001234", "bankIfsc": "SBIN0001234",
                                           "bank": {"bank_ifsc": "SBIN0001234"}, "extra": {"bank_ifsc": "SBIN0001234"}})
    assert r.status_code in (200, 422)
    assert _get(o, pid)["bank_ifsc"] == "HDFC0001234"


def test_accounts_bank_change_attempts_through_import_are_refused_and_save_nothing(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    before = _get(o, pid)
    for header, row in (
        (["Party Code", "IFSC"], ["FML", "SBIN0001234"]),
        (["Party Code", "Bank Branch"], ["FML", "Mumbai"]),
        (["Party Code", "Bank Name"], ["FML", "SBI"]),
        (["Party Code", "Account Holder"], ["FML", "Mallory"]),
        (["Party Code", "Account No"], ["FML", "99999999999"]),
        (["Party Code", "Account No"], ["FML", 50100123456780]),          # numeric cell
        (["Party Code", "Party Name", "City", "IFSC"], ["FML", "Renamed", "Delhi", "SBIN0001234"]),
    ):
        r = _import(a, header, row)
        assert r["error_count"] == 1 and "Only the owner can change bank details" in r["errors"][0]["message"], (header, r)
        assert _get(o, pid) == before, header
    # one bad row stops the whole file: a good row next to it is not saved either
    r = _import(a, ["Party Code", "Party Name", "Party Type", "IFSC", "Account No"],
                ["NEW1", "New", "Customer", None, None], ["FML", None, None, "SBIN0001234", None])
    assert r["error_count"] == 1
    assert [p["party_code"] for p in o.get("/api/parties").json()] == ["FML"]
    # dry run is refused the same way
    assert _import(a, ["Party Code", "IFSC"], ["FML", "SBIN0001234"], dry=True)["error_count"] == 1


def test_accounts_import_with_unchanged_bank_values_and_blank_cells_is_fine(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    r = _import(a, ["Party Code", "City", "IFSC Code", "Account Number", "Bank", "Branch", "Account Holder"],
                ["FML", "Pune", "hdfc0001234", "5010 0123 456789", "HDFC Bank", "Pune", "Force Motors Ltd"])
    assert r["error_count"] == 0 and r["updated"] == 1, r
    r = _import(a, ["Party Code", "City", "IFSC", "Account No"], ["FML", "Delhi", None, None])  # blank: left alone
    assert r["error_count"] == 0
    after = _get(o, pid)
    assert after["city"] == "Delhi" and after["bank_account_no"] == "50100123456789" and after["bank_ifsc"] == "HDFC0001234"


def test_the_owner_can_import_bank_columns_and_they_are_saved(people):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "Account No", "IFSC Code", "Bank Name", "Branch"],
                ["B1", "Bank Co", "Supplier", "5010 0123 4567 89", "hdfc0001234", "HDFC Bank", "Pune"])
    assert r["error_count"] == 0 and r["created"] == 1, r
    p = o.get("/api/parties").json()[0]
    assert (p["bank_account_no"], p["bank_ifsc"], p["bank_name"], p["bank_branch"]) == ("50100123456789", "HDFC0001234", "HDFC Bank", "Pune")
    assert _import(o, ["Party Code", "IFSC"], ["B1", "SBIN0001234"])["error_count"] == 0
    assert o.get("/api/parties").json()[0]["bank_ifsc"] == "SBIN0001234"


def test_bank_name_alone_without_account_and_ifsc_is_refused_for_the_owner(people):
    o = people["owner"]
    r = _post(o, bank_branch="Pune")
    assert r.status_code == 422 and "at least the account number and the IFSC" in r.json()["detail"]
    pid = _post(o).json()["id"]
    r = o.put(f"/api/parties/{pid}", json={**BASE, "bank_name": "HDFC Bank"})
    assert r.status_code == 422


def test_clearing_one_bank_field_of_two_required_ones_is_refused(people):
    o = people["owner"]
    pid = _full(o)["id"]
    r = o.put(f"/api/parties/{pid}", json={**BASE, "bank_ifsc": ""})
    assert r.status_code == 422 and _get(o, pid)["bank_ifsc"] == "HDFC0001234"
    r = o.put(f"/api/parties/{pid}", json={**BASE, "bank_account_name": "", "bank_name": "", "bank_account_no": "",
                                           "bank_ifsc": "", "bank_branch": ""})
    assert r.status_code == 200 and _get(o, pid)["bank_account_no"] == ""


def test_owner_bank_change_can_be_followed_by_accounts_only_seeing_the_new_value(people):
    o, a = people["owner"], people["accounts"]
    pid = _full(o)["id"]
    o.put(f"/api/parties/{pid}", json={**BASE, "bank_account_no": "11112222333344", "bank_ifsc": "SBIN0001234"})
    # the old value is now a change for Accounts
    r = a.put(f"/api/parties/{pid}", json={**BASE, **BANK})
    assert r.status_code == 403
    assert _get(a, pid)["bank_account_no"] == "11112222333344"


@pytest.mark.skipif(not ON_POSTGRES, reason="two real transactions at once need PostgreSQL")
def test_accounts_and_owner_editing_at_the_same_time_never_let_accounts_change_the_bank(people):
    o = people["owner"]
    pid = _full(o)["id"]
    results = {}
    accs = [client_as("acc") for _ in range(4)]

    def acc_attempt(i):
        results[i] = accs[i].put(f"/api/parties/{pid}", json={**BASE, "bank_ifsc": "SBIN000999%d" % i}).status_code

    def owner_edit():
        results["o"] = o.put(f"/api/parties/{pid}", json={**BASE, "city": "Pune"}).status_code

    threads = [threading.Thread(target=acc_attempt, args=(i,)) for i in range(4)] + [threading.Thread(target=owner_edit)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [results[i] for i in range(4)] == [403] * 4 and results["o"] == 200
    p = _get(o, pid)
    assert p["bank_ifsc"] == "HDFC0001234" and p["city"] == "Pune"


# ---------- 2. validation edge cases ----------

def test_control_gstin_ok():
    assert party_rules.clean_details({"gstin": _gstin("27AAPFU0939F1Z")})["gstin"] == GSTIN


@pytest.mark.parametrize("first14", [
    "27AAPFU09391F1",    # 10th to 13th characters are not 4 digits then a letter
    "27AAPF10939F1Z",    # a digit among the 5 PAN letters
    "2AAAPFU0939F1Z",    # state code not two digits
    "27AAPFU0939F10",    # 14th character must be Z
    "27AAPFU0939F01",    # 13th character (entity number) cannot be 0
])
def test_a_gstin_with_a_valid_checksum_but_wrong_structure_is_refused(first14):
    with pytest.raises(Exception, match="GSTIN must be 15 characters"):
        party_rules.clean_details({"gstin": _gstin(first14)})


@pytest.mark.parametrize("code", ["25", "28", "39", "40", "50", "60", "70", "80", "90", "96", "98", "99", "00"])
def test_gstin_with_an_unused_state_code_is_refused_even_with_a_right_checksum(code):
    g = _gstin(code + "AAPFU0939F1Z")
    with pytest.raises(Exception, match="not a GST state code"):
        party_rules.clean_details({"gstin": g})


def test_gstin_for_the_other_territory_97_is_accepted():
    g = _gstin("97AAPFU0939F1Z")
    assert party_rules.clean_details({"gstin": g})["state_code"] == "97"


def test_gstin_lower_case_padded_and_hyphenated_is_tidied_and_look_alikes_are_refused(people):
    o = people["owner"]
    assert party_rules.clean_details({"gstin": "  27aapfu0939f1zv\t"})["gstin"] == GSTIN
    assert party_rules.clean_details({"gstin": "27-AAPFU-0939-F1ZV"})["gstin"] == GSTIN
    assert party_rules.clean_details({"gstin": "27 AAPF U0939 F1ZV"})["gstin"] == GSTIN
    for bad in ("27ААPFU0939F1ZV",           # Cyrillic A
                "２７AAPFU0939F1ZV",          # full-width digits
                "27AAPFU0939F1ZV​",     # zero-width space
                "27AAPFU0939F1ZＶ"):          # full-width V
        r = _post(o, gstin=bad)
        assert r.status_code == 422, (bad, r.status_code, r.text[:150])
    assert o.get("/api/parties").json() == []


@pytest.mark.parametrize("odd", ["27AAPFU0939F1ZV".replace("S", "ſ"), "27AAPFU0939ﬀ1ZV", "27AAPFU0939F1Zß"])
def test_unicode_that_changes_length_or_folds_into_ascii_when_upper_cased_is_not_stored_as_given(odd):
    """str.upper() turns ſ into S and ß into SS. Whatever is stored must be plain ASCII and a valid GSTIN, or refused."""
    try:
        out = party_rules.clean_details({"gstin": odd})
    except Exception:
        return
    assert out["gstin"].isascii() and len(out["gstin"]) == 15


@pytest.mark.parametrize("days, ok", [(0, True), (365, True), (1, True), ("30", True), (" 45 ", True), (-1, False), (366, False),
                                      (1.5, False), ("1.5", False), ("30 days", False), ("abc", False)])
def test_payment_days_rules_through_the_api(people, days, ok):
    r = _post(people["owner"], payment_days=days)
    assert (r.status_code == 201) is ok, (days, r.status_code, r.text[:200])
    if ok and days != "":
        assert r.json()["payment_days"] == int(str(days).strip())
    if not ok:
        assert r.status_code == 422 and isinstance(r.json()["detail"], str)


def test_payment_days_empty_string_is_refused_in_plain_words_while_null_clears(people):
    """Observation: unlike every text detail, "" is not accepted for payment_days (the schema wants a whole number or null)."""
    o = people["owner"]
    r = _post(o, payment_days="")
    assert r.status_code == 422 and r.json()["detail"] == "Payment days must be a whole number"
    pid = _post(o, payment_days=5).json()["id"]
    assert o.put(f"/api/parties/{pid}", json={**BASE, "payment_days": None}).json()["payment_days"] is None


def test_payment_days_zero_is_kept_as_zero_not_empty(people):
    p = _post(people["owner"], payment_days=0).json()
    assert p["payment_days"] == 0 and _get(people["owner"], p["id"])["payment_days"] == 0
    ws = openpyxl.load_workbook(io.BytesIO(people["owner"].get("/api/parties/export").content)).active
    header = [c.value for c in ws[1]]
    assert ws.cell(row=2, column=header.index("Payment Days") + 1).value == 0


@pytest.mark.xfail(strict=True, reason="Minor: payment_days uses Python int(), so an import cell '1_0' becomes 10 and '٣٠' becomes 30")
@pytest.mark.parametrize("bad", ["1_0", "٣٠"])
def test_payment_days_python_int_quirks_are_refused(bad):
    with pytest.raises(Exception):
        party_rules.clean_details({"payment_days": bad})


@pytest.mark.parametrize("bad", ["0x10", "1e2", "30.0", "--5"])
def test_payment_days_other_odd_forms_are_refused(bad):
    with pytest.raises(Exception):
        party_rules.clean_details({"payment_days": bad})


@pytest.mark.parametrize("pin, ok", [("411019", True), ("411 019", True), (" 411019 ", True), ("411-019", True),
                                     ("011019", False), ("41101", False), ("4110190", False), ("41101a", False),
                                     ("４１１０１９", False)])
def test_pincode(people, pin, ok):
    r = _post(people["owner"], pincode=pin)
    assert (r.status_code == 201) is ok, (pin, r.text[:150])
    if ok:
        assert r.json()["pincode"] == "411019"


@pytest.mark.parametrize("pan", ["ABCPD1234E", "ABCFD1234E", "ABCCD1234E", "ABCHD1234E", "ABCXD1234E", "abcpd1234e", " abcpd 1234e "])
def test_any_well_formed_pan_is_accepted_whatever_its_4th_letter(people, pan):
    r = _post(people["owner"], pan=pan)
    assert r.status_code == 201, r.text
    assert r.json()["pan"] == "ABCPD1234E" if pan.strip().upper().replace(" ", "") == "ABCPD1234E" else True


@pytest.mark.parametrize("pan", ["ABCP1234E", "ABCPD12345", "1BCPD1234E", "ABCPD1234EE", "ABCPD1234"])
def test_a_badly_formed_pan_is_refused(people, pan):
    assert _post(people["owner"], pan=pan).status_code == 422


def test_ifsc_with_letter_o_for_zero_is_refused_and_lower_case_is_tidied(people):
    o = people["owner"]
    r = _post(o, bank_account_no="50100123456789", bank_ifsc="HDFCO001234")
    assert r.status_code == 422 and "IFSC must be" in r.json()["detail"]
    r = _post(o, bank_account_no="50100123456789", bank_ifsc="hdfc0001234")
    assert r.status_code == 201 and r.json()["bank_ifsc"] == "HDFC0001234"


@pytest.mark.parametrize("udyam, ok", [("udyam-mh-26-0001234", True), ("UDYAM-MH-26-0001234", True), ("UDYAM MH 26 0001234", False),
                                       (" UDYAM-MH-26-0001234 ", True), ("UDYAM-MH-26-000123", False), ("UDYAM-M1-26-0001234", False)])
def test_udyam(people, udyam, ok):
    r = _post(people["owner"], udyam_no=udyam)
    assert (r.status_code == 201) is ok, (udyam, r.text[:150])
    if ok:
        assert r.json()["udyam_no"] == "UDYAM-MH-26-0001234"


@pytest.mark.parametrize("cat, ok", [("Small", True), ("small", True), ("SMALL", True), ("sMALL", True), (" micro ", True),
                                     ("Medium", True), ("Large", False), ("Smal", False), ("", True)])
def test_msme_category_any_case(people, cat, ok):
    r = _post(people["owner"], msme_category=cat)
    assert (r.status_code == 201) is ok, (cat, r.text[:150])
    if ok and cat:
        assert r.json()["msme_category"] == cat.strip().capitalize()


def test_state_codes_given_as_text(people):
    o = people["owner"]
    for given, stored in (("23", "23"), ("Madhya Pradesh", "23"), ("madhya pradesh", "23"), ("7", "07"), ("MADHYA-PRADESH", "23")):
        r = o.post("/api/parties", json={**BASE, "party_code": f"S{given[:3]}".replace(" ", "").replace("-", ""),
                                         "state_code": given})
        assert r.status_code in (201, 409), (given, r.text[:150])
        if r.status_code == 201:
            assert r.json()["state_code"] == stored, given
    assert _post(o, state_code="99").status_code == 422
    assert _post(o, state_code="Atlantis", party_code="ZZ").status_code == 422


def test_gstin_given_without_a_state_fills_state_and_pan_and_a_clash_changes_nothing(people):
    o = people["owner"]
    p = _post(o, gstin=GSTIN).json()
    assert (p["state_code"], p["pan"], p["state"]) == ("27", PAN, "Maharashtra")
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "state_code": "23"})
    assert r.status_code == 422 and _get(o, p["id"])["state_code"] == "27"
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "pan": "ABCDE1234F"})
    assert r.status_code == 422 and _get(o, p["id"])["pan"] == PAN
    # changing the GSTIN of a party that already has state and PAN: the old state clashes
    other = _gstin("23AAPFU0939F1Z")
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "gstin": other})
    assert r.status_code == 422
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "gstin": other, "state_code": "", "pan": ""})
    assert r.status_code == 200 and _get(o, p["id"])["state_code"] == "23"


def test_very_long_text_fields_are_refused_in_plain_words(people):
    o = people["owner"]
    for field, n in (("address", 501), ("city", 81), ("payment_terms", 201)):
        r = _post(o, **{field: "x" * n})
        assert r.status_code == 422, field
        assert isinstance(r.json()["detail"], str)
    assert _post(o, address="x" * 500, city="c" * 80, payment_terms="p" * 200).status_code == 201


def test_whitespace_only_values_are_stored_empty(people):
    p = _post(people["owner"], address="   \n  ", city="\t", payment_terms=" ").json()
    assert (p["address"], p["city"], p["payment_terms"]) == ("", "", "")


# ---------- 3. uniqueness ----------

def test_gstin_uniqueness_in_every_spelling_and_status(people):
    o = people["owner"]
    first = _post(o, gstin=GSTIN).json()
    for spelling in (GSTIN.lower(), f" {GSTIN} ", "27-AAPFU-0939-F1ZV"):
        r = o.post("/api/parties", json={**BASE, "party_code": "DUP", "party_name": "Dup", "gstin": spelling})
        assert r.status_code == 409, spelling
    # an inactive party's GSTIN still blocks
    o.post(f"/api/parties/{first['id']}/status", json={"status": "Inactive"})
    assert o.post("/api/parties", json={**BASE, "party_code": "DUP", "party_name": "Dup", "gstin": GSTIN}).status_code == 409
    # clearing frees it, re-adding to the same party works, deleting frees it too
    assert o.put(f"/api/parties/{first['id']}", json={**BASE, "gstin": "", "state_code": "", "pan": ""}).status_code == 200
    assert o.post("/api/parties", json={**BASE, "party_code": "DUP", "party_name": "Dup", "gstin": GSTIN}).status_code == 201
    dup = [p for p in o.get("/api/parties").json() if p["party_code"] == "DUP"][0]
    assert o.put(f"/api/parties/{first['id']}", json={**BASE, "gstin": GSTIN}).status_code == 409
    assert o.delete(f"/api/parties/{dup['id']}").status_code == 204
    assert o.put(f"/api/parties/{first['id']}", json={**BASE, "gstin": GSTIN}).status_code == 200
    # a party keeps its own GSTIN on edit
    assert o.put(f"/api/parties/{first['id']}", json={**BASE, "gstin": GSTIN.lower(), "city": "Pune"}).status_code == 200


def test_a_refused_duplicate_changes_nothing_and_leaves_the_code_free(people):
    o = people["owner"]
    _post(o, gstin=GSTIN)
    r = o.post("/api/parties", json={**BASE, "party_code": "TWO", "party_name": "Two", "gstin": GSTIN})
    assert r.status_code == 409
    assert [p["party_code"] for p in o.get("/api/parties").json()] == ["FML"]
    assert o.post("/api/parties", json={**BASE, "party_code": "TWO", "party_name": "Two"}).status_code == 201
    # a rejected update leaves the other fields alone too
    two = [p for p in o.get("/api/parties").json() if p["party_code"] == "TWO"][0]
    r = o.put(f"/api/parties/{two['id']}", json={**BASE, "party_code": "TWO", "party_name": "Renamed", "gstin": GSTIN})
    assert r.status_code == 409 and _get(o, two["id"])["party_name"] == "Two"


def test_import_refuses_a_duplicate_gstin_in_the_file_and_against_existing(people):
    o = people["owner"]
    _post(o, gstin=GSTIN)
    h = ["Party Code", "Party Name", "Party Type", "GSTIN"]
    r = _import(o, h, ["N1", "New", "Customer", GSTIN])
    assert r["error_count"] == 1 and "already used" in r["errors"][0]["message"]
    other = _gstin("23AAPFU0939F1Z")
    r = _import(o, h, ["N2", "A", "Customer", other], ["N3", "B", "Customer", other])
    assert r["error_count"] >= 1
    assert [p["party_code"] for p in o.get("/api/parties").json()] == ["FML"]
    # updating an existing party to someone else's GSTIN
    _post(o, party_code="E2", party_name="E2")
    r = _import(o, ["Party Code", "GSTIN"], ["E2", GSTIN])
    assert r["error_count"] == 1
    assert [p["gstin"] for p in o.get("/api/parties").json() if p["party_code"] == "E2"] == [""]


@pytest.mark.skipif(not ON_POSTGRES, reason="two real transactions at once need PostgreSQL")
def test_two_people_saving_the_same_gstin_at_once_get_one_party(people):
    o = people["owner"]
    clients = [client_as("acc") for _ in range(6)]
    codes = [f"C{i}" for i in range(6)]
    out = {}

    def go(i):
        out[i] = clients[i].post("/api/parties", json={**BASE, "party_code": codes[i], "party_name": f"P{i}",
                                                       "gstin": GSTIN}).status_code

    threads = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out.values()) == [201] + [409] * 5, out
    assert len([p for p in o.get("/api/parties").json() if p["gstin"] == GSTIN]) == 1


@pytest.mark.skipif(not ON_POSTGRES, reason="two real transactions at once need PostgreSQL")
def test_concurrent_updates_to_the_same_gstin_end_with_one_winner(people):
    o = people["owner"]
    ids = [_post(o, party_code=f"U{i}", party_name=f"U{i}").json()["id"] for i in range(5)]
    clients = [client_as("acc") for _ in range(5)]
    out = {}

    def go(i):
        out[i] = clients[i].put(f"/api/parties/{ids[i]}", json={**BASE, "party_code": f"U{i}", "party_name": f"U{i}",
                                                              "gstin": GSTIN}).status_code

    threads = [threading.Thread(target=go, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out.values()) == [200] + [409] * 4, out
    assert len([p for p in o.get("/api/parties").json() if p["gstin"] == GSTIN]) == 1


def test_the_database_itself_refuses_two_equal_gstins_but_allows_many_empty_ones(people):
    from sqlalchemy.exc import IntegrityError

    from app.models import Party

    o = people["owner"]
    for i in range(3):
        assert _post(o, party_code=f"E{i}", party_name=f"E{i}").status_code == 201  # three empty GSTINs
    db = database.write_session()
    try:
        _post(o, party_code="G1", party_name="G1", gstin=GSTIN)
        db.add(Party(party_code="G2", party_code_key="g2", party_name="G2", party_type="Customer", gstin=GSTIN))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        db.close()


# ---------- 4. import ----------

def test_import_aliases_for_every_new_column(people):
    o = people["owner"]
    header = ["Code", "Name", "Type", "GST No", "Pin Code", "Credit Days", "Address", "City", "State", "MSME", "Udyam",
              "PAN No", "Payment Terms", "Bank Account Name", "Bank", "Bank Account Number", "IFSC Code", "Bank Branch"]
    row = ["A1", "Alias One", "Customer", GSTIN, "411 019", 30, "Plot 1", "Pune", "Maharashtra", "small",
           "udyam-mh-26-0001234", PAN, "Net 30", "Alias One", "HDFC Bank", "50100123456789", "HDFC0001234", "Pune"]
    r = _import(o, header, row)
    assert r["error_count"] == 0 and r["created"] == 1, r
    p = o.get("/api/parties").json()[0]
    assert (p["gstin"], p["pincode"], p["payment_days"], p["state_code"], p["msme_category"], p["udyam_no"], p["pan"],
            p["payment_terms"], p["bank_account_name"], p["bank_ifsc"], p["address"]) == (
        GSTIN, "411019", 30, "27", "Small", "UDYAM-MH-26-0001234", PAN, "Net 30", "Alias One", "HDFC0001234", "Plot 1")


@pytest.mark.parametrize("gst_header", ["GSTIN/UIN", "GST Number", "gstin", "GST NO"])
@pytest.mark.parametrize("days_header", ["Payment Terms (Days)", "payment days", "CREDIT DAYS"])
def test_import_header_spellings(people, gst_header, days_header):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", gst_header, days_header], ["H1", "H", "Customer", GSTIN, 15])
    assert r["error_count"] == 0, r
    p = o.get("/api/parties").json()[0]
    assert p["gstin"] == GSTIN and p["payment_days"] == 15


def test_import_payment_terms_text_and_terms_in_days_are_different_columns(people):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "Payment Terms (Days)", "Payment Terms"],
                ["T1", "T", "Customer", 45, "45 days from invoice"])
    assert r["error_count"] == 0
    p = o.get("/api/parties").json()[0]
    assert p["payment_days"] == 45 and p["payment_terms"] == "45 days from invoice"


@pytest.mark.parametrize("spelling", ["Madhya Pradesh", "madhya pradesh", "MADHYA  PRADESH", "Madhya-Pradesh", "23", 23, "Jammu & Kashmir",
                                      "Jammu and Kashmir", "Dadra and Nagar Haveli and Daman and Diu", "26", "7"])
def test_import_state_spellings(people, spelling):
    r = _import(people["owner"], ["Party Code", "Party Name", "Party Type", "State"], ["S1", "S", "Customer", spelling])
    assert r["error_count"] == 0, (spelling, r)


@pytest.mark.parametrize("spelling", ["MP", "M.P.", "Atlantis", "25", "99", "Daman and Diu", "Orissa"])
def test_import_state_that_is_not_recognised_is_a_row_error_and_saves_nothing(people, spelling):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "State"], ["S1", "S", "Customer", spelling])
    assert r["error_count"] == 1 and "State" in r["errors"][0]["message"], (spelling, r)
    assert o.get("/api/parties").json() == []


def test_import_state_clashing_with_gstin_is_a_row_error(people):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "GSTIN", "State"], ["S1", "S", "Customer", GSTIN, "Madhya Pradesh"])
    assert r["error_count"] == 1 and "starts with 27" in r["errors"][0]["message"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "GSTIN", "State Code"], ["S1", "S", "Customer", GSTIN, "27"])
    assert r["error_count"] == 0


def test_old_format_import_changes_nothing_that_exists(people):
    o = people["owner"]
    p = _full(o, city="Pune", payment_days=30)
    before = _get(o, p["id"])
    r = _import(o, ["Party Code", "Party Name", "Party Type"], ["FML", "Force Motors Ltd", "Customer"])
    assert (r["created"], r["updated"], r["unchanged"], r["error_count"]) == (0, 0, 1, 0), r
    assert _get(o, p["id"]) == before
    # even a changed name only changes the name
    r = _import(o, ["Party Code", "Party Name", "Party Type"], ["FML", "Force Motors Limited", "Customer"])
    assert r["updated"] == 1
    after = _get(o, p["id"])
    assert after["party_name"] == "Force Motors Limited"
    assert {k: v for k, v in after.items() if k not in ("party_name", "updated_at")} == {
        k: v for k, v in before.items() if k not in ("party_name", "updated_at")}
    # Accounts too
    a = people["accounts"]
    assert _import(a, ["Party Code", "Party Name", "Party Type"], ["FML", "Force Motors Limited", "Customer"])["unchanged"] == 1


def test_import_blank_cells_do_not_clear_existing_details(people):
    o = people["owner"]
    p = _full(o, city="Pune", payment_days=30)
    r = _import(o, ["Party Code", "GSTIN", "City", "Payment Days", "IFSC"], ["FML", None, "", None, None])
    assert r["error_count"] == 0 and r["unchanged"] == 1
    after = _get(o, p["id"])
    assert after["gstin"] == GSTIN and after["city"] == "Pune" and after["payment_days"] == 30 and after["bank_ifsc"] == "HDFC0001234"


def test_import_error_rows_save_nothing_and_a_dry_run_saves_nothing(people):
    o = people["owner"]
    h = ["Party Code", "Party Name", "Party Type", "GSTIN", "Pincode", "Payment Days"]
    good = ["OK1", "Good", "Customer", GSTIN, "411019", 30]
    r = _import(o, h, good, ["BAD", "Bad", "Customer", None, "12", None], ["BAD2", "Bad2", "Customer", None, None, 400])
    assert r["error_count"] == 2 and o.get("/api/parties").json() == []
    r = _import(o, h, good, dry=True)
    assert r["error_count"] == 0 and r["created"] == 1 and o.get("/api/parties").json() == []
    assert "party.import" not in {e["action"] for e in o.get("/api/audit", params={"limit": 500}).json()["entries"]}
    assert _import(o, h, good)["created"] == 1
    # dry run of an update changes nothing either
    r = _import(o, ["Party Code", "City", "IFSC", "Account No"], ["OK1", "Delhi", "HDFC0001234", "50100123456789"], dry=True)
    assert r["updated"] == 1 and _get(o, o.get("/api/parties").json()[0]["id"])["city"] == ""


def test_import_same_code_twice_and_codes_that_differ_only_in_case(people):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type"], ["x1", "A", "Customer"], ["X1", "B", "Customer"])
    assert r["error_count"] == 1 and "twice" in r["errors"][0]["message"]


def test_import_numeric_cells_for_account_pincode_and_days(people):
    o = people["owner"]
    r = _import(o, ["Party Code", "Party Name", "Party Type", "Pincode", "Payment Days", "Account No", "IFSC"],
                ["N1", "N", "Customer", 411019, 30.0, 50100123456789, "HDFC0001234"])
    assert r["error_count"] == 0, r
    p = o.get("/api/parties").json()[0]
    assert (p["pincode"], p["payment_days"], p["bank_account_no"]) == ("411019", 30, "50100123456789")


def test_import_fractional_or_text_payment_days_are_row_errors(people):
    o = people["owner"]
    for bad in (1.5, "30 days", -1, 366):
        r = _import(o, ["Party Code", "Party Name", "Party Type", "Payment Days"], ["N1", "N", "Customer", bad])
        assert r["error_count"] == 1, bad
    assert o.get("/api/parties").json() == []


def test_a_large_import(people):
    o = people["owner"]
    rows = []
    for i in range(1500):
        g = _gstin(f"27AAPFU{i:04d}F1Z")
        rows.append([f"L{i:05d}", f"Large {i}", "Customer", g, "Pune", "411019", 30])
    h = ["Party Code", "Party Name", "Party Type", "GSTIN", "City", "Pincode", "Payment Days"]
    assert _import(o, h, *rows, dry=True)["error_count"] == 0
    r = _import(o, h, *rows)
    assert r["created"] == 1500 and r["error_count"] == 0
    assert len(o.get("/api/parties").json()) == 1500
    assert _import(o, h, *rows)["unchanged"] == 1500


def test_import_in_csv_with_new_columns(people):
    o = people["owner"]
    csv = f"Party Code,Party Name,Party Type,GSTIN,City\nC1,Csv Co,Customer,{GSTIN},Pune\n".encode()
    r = o.post("/api/parties/import", files={"file": ("p.csv", csv)}, params={"dry_run": False})
    assert r.status_code == 200 and r.json()["created"] == 1, r.text
    assert o.get("/api/parties").json()[0]["gstin"] == GSTIN


# ---------- 5. export ----------

def _export(c):
    ws = openpyxl.load_workbook(io.BytesIO(c.get("/api/parties/export").content)).active
    header = [x.value for x in ws[1]]
    return ws, header


def test_export_owner_has_bank_columns_accounts_does_not_and_nothing_bank_is_in_accounts_file(people):
    o, a = people["owner"], people["accounts"]
    _full(o)
    ws, header = _export(o)
    assert {"Account Holder", "Bank Name", "Account Number", "IFSC", "Bank Branch"} <= set(header)
    ws, header = _export(a)
    assert not ({"Account Holder", "Bank Name", "Account Number", "IFSC", "Bank Branch"} & set(header))
    raw = a.get("/api/parties/export").content
    import zipfile

    z = zipfile.ZipFile(io.BytesIO(raw))
    blob = b"".join(z.read(n) for n in z.namelist())
    for secret in (b"50100123456789", b"HDFC0001234", b"HDFC Bank"):
        assert secret not in blob


def test_export_cells_are_typed_sensibly(people):
    o = people["owner"]
    _full(o, payment_days=30, pincode="411019", city="Pune")
    ws, header = _export(o)
    row = dict(zip(header, [c.value for c in ws[2]]))
    assert row["Payment Days"] == 30 and isinstance(row["Payment Days"], int)
    for k in ("Pincode", "Account Number", "GSTIN", "IFSC"):
        assert isinstance(row[k], str), k
    assert row["Account Number"] == "50100123456789" and row["Pincode"] == "411019"


@pytest.mark.parametrize("evil", ["=1+1", "+1+1", "-2+3", "@SUM(A1)", "=HYPERLINK(\"http://x\",\"y\")"])
def test_export_does_not_turn_user_text_into_a_formula(people, evil):
    o = people["owner"]
    r = _post(o, party_name=evil, address=evil, city=evil, payment_terms=evil, contact_person=evil, bank_account_name=evil,
              bank_account_no="50100123456789", bank_ifsc="HDFC0001234")
    assert r.status_code == 201, r.text
    raw = o.get("/api/parties/export").content
    wb = openpyxl.load_workbook(io.BytesIO(raw))
    ws = wb.active
    formulas = [(c.coordinate, c.value) for row in ws.iter_rows() for c in row if c.data_type == "f"]
    assert formulas == [], f"a cell written from user text is a live formula in Excel: {formulas}"


# ---------- 6. audit ----------

def test_no_full_account_number_anywhere_in_the_audit_table(people):
    o, a = people["owner"], people["accounts"]
    p = _full(o)
    o.put(f"/api/parties/{p['id']}", json={**BASE, "bank_account_no": "11112222333344", "bank_ifsc": "SBIN0001234", "city": "X"})
    o.post(f"/api/parties/{p['id']}/status", json={"status": "Inactive"})
    a.put(f"/api/parties/{p['id']}", json={**BASE, "bank_account_no": "77778888999900"})    # refused
    _import(o, ["Party Code", "Party Name", "Party Type", "Account No", "IFSC"], ["IMP", "Imp", "Supplier", "22223333444455", "ICIC0001234"])
    _import(o, ["Party Code", "Account No"], ["IMP", "66667777888899"])
    _import(o, ["Party Code", "Account No"], ["IMP", "12345678901234"], dry=True)
    o.delete(f"/api/parties/{p['id']}")
    blob = _all_audit_text()
    for full in ("50100123456789", "11112222333344", "77778888999900", "22223333444455", "66667777888899", "12345678901234"):
        assert full not in blob, full
    api = o.get("/api/audit", params={"limit": 500}).text
    for full in ("50100123456789", "11112222333344", "22223333444455", "66667777888899"):
        assert full not in api
    for last4 in ("6789", "3344", "4455", "8899"):
        assert "••••" + last4 in blob, last4


def test_the_mask_is_the_same_everywhere_and_an_empty_number_is_not_masked_as_dots(people):
    o = people["owner"]
    p = _post(o).json()
    o.put(f"/api/parties/{p['id']}", json={**BASE, **BANK})
    o.put(f"/api/parties/{p['id']}", json={**BASE, "bank_account_name": "", "bank_name": "", "bank_account_no": "", "bank_ifsc": "", "bank_branch": ""})
    entries = [e for e in o.get("/api/audit", params={"limit": 500}).json()["entries"] if e["action"] == "party.update"]
    changes = [e["details"]["changed"].get("bank_account_no") for e in entries]
    assert ["", "••••6789"] in changes and ["••••6789", ""] in changes
    created = [e for e in o.get("/api/audit", params={"limit": 500}).json()["entries"] if e["action"] == "party.create"][0]
    assert created["details"]["bank_account_no"] == ""


def test_a_short_stored_account_number_never_appears_whole():
    from app.routers.parties import _mask

    assert _mask("") == "" and _mask(None) == ""
    assert _mask("50100123456789") == "••••6789" and "5010" not in _mask("50100123456789")
    assert _mask("123456789") == "••••6789"


def test_audit_summaries_read_in_plain_words(people):
    o = people["owner"]
    p = _full(o)
    o.put(f"/api/parties/{p['id']}", json={**BASE, "gstin": "", "state_code": "", "pan": "", "payment_days": 30, "city": "Pune",
                                           "bank_account_no": "11112222333344"})
    upd = [e for e in o.get("/api/audit", params={"limit": 500}).json()["entries"] if e["action"] == "party.update"][0]
    s = upd["summary"]
    assert "Edited party FML" in s and "GSTIN:" in s and "Payment days: (empty) -> 30" in s and "City: (empty) -> Pune" in s
    assert "Bank account number: ••••6789 -> ••••3344" in s
    assert "bank_account_no" not in s and "state_code" not in s and "payment_days" not in s
    assert "50100123456789" not in s


def test_a_refused_change_by_accounts_leaves_no_audit_row_for_a_change(people):
    o, a = people["owner"], people["accounts"]
    p = _full(o)
    n = len(o.get("/api/audit", params={"limit": 500}).json()["entries"])
    assert a.put(f"/api/parties/{p['id']}", json={**BASE, "bank_ifsc": "SBIN0001234"}).status_code == 403
    assert len(o.get("/api/audit", params={"limit": 500}).json()["entries"]) == n


# ---------- 7. roles ----------

ROUTES = [("GET", "/api/parties"), ("GET", "/api/parties/1"), ("GET", "/api/parties/export"), ("POST", "/api/parties"),
          ("PUT", "/api/parties/1"), ("POST", "/api/parties/1/status"), ("DELETE", "/api/parties/1"),
          ("POST", "/api/parties/import")]


@pytest.mark.parametrize("role", ["floor", "viewer"])
def test_floor_and_viewer_get_403_on_every_parties_route(people, role):
    _full(people["owner"])
    c = people[role]
    for method, url in ROUTES:
        if url.endswith("/import"):
            r = c.request(method, url, files=_xlsx(["Party Code", "IFSC"], ["FML", "SBIN0001234"]))
        else:
            r = c.request(method, url, json={**BASE, "status": "Active"} if method in ("POST", "PUT") else None)
        assert r.status_code == 403, (role, method, url, r.status_code)
    assert _get(people["owner"], 1)["bank_ifsc"] == "HDFC0001234"


def test_floor_and_viewer_see_no_party_data_in_dashboard_meta_or_audit_of_other_routes(people):
    _full(people["owner"], city="Pune")
    for role in ("floor", "viewer"):
        c = people[role]
        blobs = [c.get("/api/dashboard").text, c.get("/api/meta").text, c.get("/api/parts").text,
                 c.get("/api/inventory/transactions?limit=500").text]
        for blob in blobs:
            for secret in ("50100123456789", "HDFC0001234", GSTIN, "Force Motors", "bank_account_no", PAN):
                assert secret not in blob, (role, secret)


def test_the_states_list_is_the_same_for_every_role(people):
    sizes = {role: len(people[role].get("/api/meta").json()["states"]) for role in people}
    assert set(sizes.values()) == {len(party_rules.STATES)}
    for role in people:
        m = people[role].get("/api/meta").json()
        assert all(set(s) == {"code", "name"} for s in m["states"])
        assert m["msme_categories"] == ["Micro", "Small", "Medium"]


def test_accounts_can_create_and_edit_everything_but_bank_details(people):
    a = people["accounts"]
    r = _post(a, gstin=GSTIN, pan=PAN, state_code="27", msme_category="Micro", udyam_no="UDYAM-MH-26-0001234",
              address="A", city="Pune", pincode="411019", payment_days=30, payment_terms="Net 30")
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = a.put(f"/api/parties/{pid}", json={**BASE, "gstin": "", "state_code": "", "pan": "", "city": "Delhi", "payment_days": None})
    assert r.status_code == 200 and r.json()["city"] == "Delhi" and r.json()["payment_days"] is None
    assert a.post(f"/api/parties/{pid}/status", json={"status": "Inactive"}).status_code == 200


def test_nobody_logged_in_gets_401_on_parties(anon):
    for method, url in ROUTES[:4]:
        assert anon.request(method, url).status_code in (401, 403)


# ---------- 9. old clients ----------

def test_old_post_and_put_with_only_the_old_fields(people):
    o = people["owner"]
    p = o.post("/api/parties", json={"party_code": "OLD", "party_name": "Old", "party_type": "Customer", "phone": "98765 43210",
                                     "email": "a@b.in", "contact_person": "Ravi", "status": "Active", "extra": {}})
    assert p.status_code == 201
    assert (p.json()["gstin"], p.json()["bank_name"], p.json()["payment_days"]) == ("", "", None)
    pid = p.json()["id"]
    o.put(f"/api/parties/{pid}", json={**BASE, "party_code": "OLD", "gstin": GSTIN, "payment_days": 20, **BANK, "city": "Pune"})
    r = o.put(f"/api/parties/{pid}", json={"party_code": "OLD", "party_name": "Old2", "party_type": "Supplier"})
    assert r.status_code == 200
    now = r.json()
    assert (now["gstin"], now["payment_days"], now["city"], now["bank_account_no"]) == (GSTIN, 20, "Pune", "50100123456789")
    # Accounts with an old client: also fine
    r = people["accounts"].put(f"/api/parties/{pid}", json={"party_code": "OLD", "party_name": "Old3", "party_type": "Supplier"})
    assert r.status_code == 200 and r.json()["bank_ifsc"] == "HDFC0001234"


def test_unknown_fields_are_ignored(people):
    o = people["owner"]
    r = _post(o, nonsense="x", gst_number=GSTIN, id=999, created_at="2000-01-01")
    assert r.status_code == 201 and r.json()["gstin"] == "" and r.json()["id"] != 999


def test_explicit_nulls_on_a_new_party_mean_empty(people):
    r = _post(people["owner"], gstin=None, pan=None, payment_days=None, bank_name=None, address=None, city=None)
    assert r.status_code == 201
    assert r.json()["gstin"] == "" and r.json()["address"] == "" and r.json()["payment_days"] is None


def test_null_clears_a_detail_on_the_owners_put_and_missing_leaves_it(people):
    o = people["owner"]
    p = _post(o, city="Pune", address="A", payment_terms="T", payment_days=5).json()
    r = o.put(f"/api/parties/{p['id']}", json={**BASE, "city": None, "address": None, "payment_days": None})
    assert (r.json()["city"], r.json()["address"], r.json()["payment_days"], r.json()["payment_terms"]) == ("", "", None, "T")


# ---------- 8. migration 0008 ----------

NEW_COLUMNS = {"gstin", "pan", "state_code", "msme_category", "udyam_no", "address", "city", "pincode", "payment_days",
               "payment_terms", "bank_account_name", "bank_name", "bank_account_no", "bank_ifsc", "bank_branch"}


def _stop():
    database.state.engine.dispose()
    if database.state.write_engine is not database.state.engine:
        database.state.write_engine.dispose()


def _cols(url, table="parties"):
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        return {c["name"] for c in insp.get_columns(table)}, {i["name"] for i in insp.get_indexes(table)}
    finally:
        eng.dispose()


def test_migration_0008_down_keeps_parties_and_up_again_gives_empty_details(people):
    from alembic import command

    o = people["owner"]
    _post(o, party_code="K1", party_name="Keep One")
    _post(o, party_code="K2", party_name="Keep Two", party_type="Supplier")
    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0007")
    cols, idx = _cols(url)
    assert not (NEW_COLUMNS & cols) and "uq_parties_gstin" not in idx
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            rows = conn.execute(text("select party_code, party_name, party_type from parties order by party_code")).all()
    finally:
        eng.dispose()
    assert [tuple(r) for r in rows] == [("K1", "Keep One", "Customer"), ("K2", "Keep Two", "Supplier")]
    command.upgrade(cfg, "head")
    cols, idx = _cols(url)
    assert NEW_COLUMNS <= cols and "uq_parties_gstin" in idx
    database.configure(url)
    from conftest import log_in
    from fastapi.testclient import TestClient

    log_in(o, "owner")
    parties = o.get("/api/parties").json()
    assert [p["party_code"] for p in parties] == ["K1", "K2"]
    for p in parties:
        assert (p["gstin"], p["pan"], p["state_code"], p["bank_account_no"], p["address"], p["payment_days"]) == ("", "", "", "", "", None)
    # the unique index still ignores empty GSTINs and still refuses a repeat
    assert _post(o, party_code="K3", party_name="K3", gstin=GSTIN).status_code == 201
    assert o.post("/api/parties", json={**BASE, "party_code": "K4", "party_name": "K4", "gstin": GSTIN}).status_code == 409


def test_migration_0008_upgrade_from_0007_keeps_existing_parties_with_their_extra_columns(people):
    from alembic import command

    o = people["owner"]
    assert o.post("/api/fields", json={"entity": "party", "label": "Preferred Transporter", "type": "text"}).status_code == 201
    _post(o, party_code="K1", party_name="Keep One", extra={"preferred_transporter": "VRL"})
    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0007")
    command.upgrade(cfg, "0008")
    database.configure(url)
    from conftest import log_in

    log_in(o, "owner")
    p = o.get("/api/parties").json()[0]
    assert p["party_code"] == "K1" and p["extra"] == {"preferred_transporter": "VRL"} and p["gstin"] == ""


def test_migration_0008_upgrade_with_two_old_parties_that_have_no_gstin_makes_no_clash(people):
    from alembic import command

    o = people["owner"]
    for i in range(3):
        _post(o, party_code=f"N{i}", party_name=f"N{i}")
    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0007")
    command.upgrade(cfg, "head")  # the unique index must not choke on several empty GSTINs
    cols, idx = _cols(url)
    assert "uq_parties_gstin" in idx


def test_models_and_migrations_agree_on_the_gstin_index(empty_client):
    eng = create_engine(database.state.url)
    try:
        idx = [i for i in inspect(eng).get_indexes("parties") if i["name"] == "uq_parties_gstin"]
    finally:
        eng.dispose()
    assert len(idx) == 1 and idx[0]["unique"] and idx[0]["column_names"] == ["gstin"]


# ---------- 10. a custom column that already has a now-reserved name ----------

def _plant_custom_column(label):
    from app.models import CustomField

    db = database.write_session()
    try:
        db.add(CustomField(entity="party", field_key=label.lower().replace(" ", "_"), label=label, field_type="text",
                           sort_order=99, active=True))
        db.commit()
    finally:
        db.close()


def test_a_custom_column_that_was_called_gstin_before_the_upgrade(people):
    """Simulated: the row is put in directly (the API now refuses the name). The screen data, export and import must
    still work; what happens to the old column is documented by the asserts."""
    o = people["owner"]
    _plant_custom_column("GSTIN")
    # Party Master data and the field list still load
    assert o.get("/api/parties").status_code == 200
    fields = o.get("/api/fields", params={"entity": "party"})
    assert fields.status_code == 200
    # creating/editing with the old custom key in extra
    r = _post(o, gstin=GSTIN, extra={"gstin": "OLD-CUSTOM-VALUE"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["gstin"] == GSTIN and p["extra"].get("gstin") == "OLD-CUSTOM-VALUE"
    # export: a second column called GSTIN appears; the first (real) one holds the real GSTIN
    ws, header = _export(o)
    assert header.count("GSTIN") == 2
    first = [c.value for c in ws[2]][header.index("GSTIN")]
    assert first == GSTIN
    # import: the header GSTIN goes to the real column, never to the custom one
    r = _import(o, ["Party Code", "Party Name", "Party Type", "GSTIN"], ["IMP", "Imp", "Customer", _gstin("23AAPFU0939F1Z")])
    assert r["error_count"] == 0, r
    imp = [x for x in o.get("/api/parties").json() if x["party_code"] == "IMP"][0]
    assert imp["gstin"].startswith("23") and imp["extra"] == {}
    # the old custom value on existing parties is untouched by an import that has the header
    _import(o, ["Party Code", "GSTIN"], ["FML", GSTIN])
    assert _get(o, p["id"])["extra"].get("gstin") == "OLD-CUSTOM-VALUE"


def test_a_custom_column_with_a_reserved_name_cannot_be_renamed_to_another_reserved_one_or_edited_into_trouble(people):
    o = people["owner"]
    _plant_custom_column("Bank")
    fields = o.get("/api/fields", params={"entity": "party"}).json()
    field = [f for f in fields if f["label"] == "Bank"][0]
    r = o.put(f"/api/fields/{field['id']}", json={"label": "IFSC"})
    assert r.status_code == 409
    r = o.put(f"/api/fields/{field['id']}", json={"label": "Bank Group"})
    assert r.status_code == 200
