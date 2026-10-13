"""Party details: GST, MSME, address, payment terms and bank details (Aadish, 13 Oct 2026).

What is checked here is only what a number or a code has to look like, never what a business detail should be:
* GSTIN: 15 characters, the state code in front, the PAN inside, and the last character a checksum of the others,
  so a mistyped GSTIN is caught when it is entered, not when an invoice is refused;
* PAN, IFSC, Udyam number, pincode, account number: their published formats;
* the state is filled in from the GSTIN, and a GSTIN and a state that disagree are refused.
Bank details can be changed by the owner only (routers/parties.py asks permissions).

Known limits of the formats (reviewer, 13 Oct 2026): the GSTIN pattern expects ordinary taxpayers (a Z in the 14th place;
TDS/TCS deductors, UIN and OIDAR numbers have other shapes and are not parties you invoice); state codes 25 and 28 (the old
Daman and Diu, and Andhra Pradesh before the split) are not accepted unless Aadish says some of his parties have them;
UDYAM numbers only, not the older "UAM" Udyog Aadhaar numbers; the state code 96 (foreign country, export customers) is not
in the table because an export customer has no GSTIN and the state is optional.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .common import Invalid

# GST state and union territory codes (the two digits a GSTIN starts with). Checked 13 Oct 2026 against Masters India
# and Zoho Books: 26 is Dadra and Nagar Haveli and Daman and Diu (25, the old Daman and Diu, is no longer used).
STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory",
}
MSME_CATEGORIES = ["Micro", "Small", "Medium"]

BANK_FIELDS = ("bank_account_name", "bank_name", "bank_account_no", "bank_ifsc", "bank_branch")
DETAIL_FIELDS = (
    "gstin", "pan", "state_code", "msme_category", "udyam_no", "address", "city", "pincode",
    "payment_days", "payment_terms",
) + BANK_FIELDS

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
UDYAM_RE = re.compile(r"^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$")
PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
ACCOUNT_RE = re.compile(r"^[0-9]{9,18}$")
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_LENGTH = {"address": 500, "city": 80, "payment_terms": 200, "bank_account_name": 120, "bank_name": 120,
              "bank_branch": 120}


def gstin_check_character(first14: str) -> str:
    """The 15th character of a GSTIN: a checksum (base 36, weights 1 and 2) of the first 14."""
    total = 0
    for i, char in enumerate(first14):
        value = _ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += value // 36 + value % 36
    return _ALPHABET[(36 - total % 36) % 36]


def state_code_from_name(name: str) -> str:
    """'Madhya Pradesh' or 'mp'-style spellings of the full name, or a code like '23', to the 2-digit code; '' if unknown."""
    key = re.sub(r"[^a-z]", "", str(name).lower().replace("&", "and"))
    text = str(name).strip()
    if text in STATES:
        return text
    if text.isdigit() and text.zfill(2) in STATES:
        return text.zfill(2)
    for code, full in STATES.items():
        if re.sub(r"[^a-z]", "", full.lower()) == key:
            return code
    return ""


def _text(value: Any) -> str:
    return "" if value is None else re.sub(r"\s+", " ", str(value)).strip()


def _compact(value: Any) -> str:
    return re.sub(r"[\s\-]", "", _text(value))


def clean_details(data: Mapping[str, Any], current: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Check and tidy the detail fields in `data` against what is stored (`current`). Returns the cleaned values of
    the fields in `data`, plus the state and the PAN when they follow from a GSTIN that was just given.
    Raises Invalid with a plain message naming the field."""
    now = {f: (current or {}).get(f) for f in DETAIL_FIELDS}
    out: dict[str, Any] = {}
    for field in DETAIL_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if field == "payment_days":
            if value in (None, ""):
                out[field] = None
            else:
                if not re.fullmatch(r"-?[0-9]+", str(value).strip()):  # ASCII digits only: not "1_0", not Arabic-Indic digits
                    raise Invalid("Payment days must be a whole number of days")
                days = int(str(value).strip())
                if not 0 <= days <= 365:
                    raise Invalid("Payment days must be from 0 to 365")
                out[field] = days
            continue
        if field == "gstin":
            value = _compact(value).upper()
        elif field == "udyam_no":
            value = re.sub(r"\s+", "", _text(value)).upper()  # keeps its hyphens: UDYAM-MP-00-0000000
        elif field in ("pan", "bank_ifsc"):
            value = _compact(value).upper()
        elif field == "bank_account_no":
            value = _compact(value)
        elif field == "pincode":
            value = _compact(value)
        elif field == "state_code":
            raw = _text(value)
            value = "" if not raw else (state_code_from_name(raw) or raw)
        elif field == "msme_category":
            raw = _text(value).capitalize()
            value = raw
        else:
            value = _text(value)
        if field in MAX_LENGTH and len(value) > MAX_LENGTH[field]:
            raise Invalid(f"{_label(field)} is too long (max {MAX_LENGTH[field]} characters)")
        out[field] = value
    final = {**now, **out}

    gstin = final.get("gstin") or ""
    if gstin:
        if not GSTIN_RE.match(gstin):
            raise Invalid("GSTIN must be 15 characters: 2 digits for the state, the 10-character PAN, then 3 more")
        if gstin[:2] not in STATES:
            raise Invalid(f"GSTIN starts with {gstin[:2]}, which is not a GST state code")
        if gstin_check_character(gstin[:14]) != gstin[14]:
            raise Invalid("This GSTIN doesn't look right (its last character doesn't match the others). Please check it")
    state = final.get("state_code") or ""
    if state and state not in STATES:
        raise Invalid("State isn't a GST state or union territory")
    if gstin and state and gstin[:2] != state:
        raise Invalid(f"The GSTIN starts with {gstin[:2]} ({STATES[gstin[:2]]}) but the state is {state} ({STATES[state]})")
    if gstin and not state:
        out["state_code"] = final["state_code"] = gstin[:2]
    pan = final.get("pan") or ""
    if pan and not PAN_RE.match(pan):
        raise Invalid("PAN must be 10 characters: 5 letters, 4 digits, 1 letter")
    if gstin and pan and pan != gstin[2:12]:
        raise Invalid("The PAN doesn't match the one inside the GSTIN")
    if gstin and not pan:
        out["pan"] = final["pan"] = gstin[2:12]

    category = final.get("msme_category") or ""
    if category and category not in MSME_CATEGORIES:
        raise Invalid(f"MSME category must be {', '.join(MSME_CATEGORIES[:-1])} or {MSME_CATEGORIES[-1]}")
    udyam = final.get("udyam_no") or ""
    if udyam and not UDYAM_RE.match(udyam):
        raise Invalid("Udyam number must look like UDYAM-MP-00-0000000")
    pincode = final.get("pincode") or ""
    if pincode and not PINCODE_RE.match(pincode):
        raise Invalid("Pincode must be 6 digits")

    account, ifsc = final.get("bank_account_no") or "", final.get("bank_ifsc") or ""
    if account and not ACCOUNT_RE.match(account):
        raise Invalid("Bank account number must be 9 to 18 digits")
    if ifsc and not IFSC_RE.match(ifsc):
        raise Invalid("IFSC must be 11 characters: 4 letters, a 0, then 6 letters or digits")
    if any(final.get(f) for f in BANK_FIELDS) and not (account and ifsc):
        raise Invalid("Bank details need at least the account number and the IFSC")
    return out


def _label(field: str) -> str:
    return {"address": "Address", "city": "City", "payment_terms": "Payment terms", "bank_account_name": "Account holder",
            "bank_name": "Bank name", "bank_branch": "Bank branch"}.get(field, field)


def state_name(code: str) -> str:
    return STATES.get(code or "", "")
