"""
rules.py
Rule-based cleaning functions.

These handle problems that have ONE fixed correct answer
(Arabic digits, extra spaces, "N/A" values, phone and email formats).
Anything that needs understanding of meaning is left for the AI steps.

Each function takes a single value and returns the cleaned value.
"""

import re
import json
import unicodedata
import pandas as pd

# ---------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------

# Arabic-Indic (٠-٩) and Persian (۰-۹) digits -> Western digits (0-9)
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "0123456789" * 2)

# Values that look filled but actually mean "no value"
NULL_TOKENS = {
    "", "n/a", "na", "null", "none", "nan", "-", "--", ".",
    "test", "لا يوجد", "لايوجد", "مفيش",
}

# Arabic diacritics (tashkeel) + tatweel (ـ)
TASHKEEL = re.compile(r"[\u064B-\u0652\u0640]")

# Basic email shape: something@something.ext
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$")

# Egyptian mobile (010/011/012/015 + 8 digits) or landline (0 + area code + 7-8 digits)
PHONE_RE = re.compile(r"0(1[0125]\d{8}|[2-9]\d{7,8})")


# ---------------------------------------------------------------------
# Generic text cleaning (applied to every text column)
# ---------------------------------------------------------------------

def clean_text(v):
    """
    Generic cleaning for any value.
      - dict/list (JSON columns) -> JSON string
      - non-text values (numbers, dates) -> returned unchanged
      - text -> unicode-normalized, Arabic digits converted,
                extra whitespace removed, null-like values -> None
    """
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    if not isinstance(v, str):
        return v

    s = unicodedata.normalize("NFKC", v)   # unify different encodings of the same character
    s = s.translate(DIGITS)                # ٦ -> 6
    s = re.sub(r"\s+", " ", s).strip()     # collapse spaces, trim ends

    return None if s.lower() in NULL_TOKENS else s


# ---------------------------------------------------------------------
# Matching key (used ONLY for comparison, never stored as the display value)
# ---------------------------------------------------------------------

def match_key(v):
    """
    Build a normalized key so that spelling variants compare as equal.
      أحمد / احمد / إحمد  -> احمد
      مدرسة              -> مدرسه
      مُحَمَّد               -> محمد
      "Shirt - Blue!"    -> "shirt blue"
    """
    if not isinstance(v, str):
        return None

    s = TASHKEEL.sub("", v.lower())
    s = re.sub("[أإآ]", "ا", s)            # alef variants -> ا
    s = s.replace("ة", "ه")                # taa marbuta -> haa
    s = s.replace("ى", "ي")                # alef maqsura -> yaa
    s = re.sub(r"[^\w\s]", " ", s)         # punctuation -> space
    s = re.sub(r"\s+", " ", s).strip()

    return s or None


# ---------------------------------------------------------------------
# Column-specific rules
# ---------------------------------------------------------------------

def clean_phone(v):
    """
    Normalize any Egyptian phone format to 0XXXXXXXXXX.
    Returns None if the value is not a valid phone number.
      "+20 101 234 5678" -> "01012345678"
      "00201012345678"   -> "01012345678"
      "1012345678"       -> "01012345678"
      "Test" / "TEL"     -> None
    """
    if v is None or pd.isna(v):
        return None

    digits = re.sub(r"\D", "", str(v).translate(DIGITS))   # keep digits only

    if digits.startswith("0020"):                          # 0020 country prefix
        digits = digits[4:]
    elif digits.startswith("20") and len(digits) == 12:    # 20 country prefix
        digits = digits[2:]

    if len(digits) == 10 and digits.startswith("1"):       # missing leading zero
        digits = "0" + digits

    return digits if PHONE_RE.fullmatch(digits) else None


# Domains reserved for testing by RFC 2606 / RFC 6761 - never real addresses
RESERVED_EMAIL_TLDS = (".invalid", ".test", ".example", ".localhost")
RESERVED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net"}


def clean_email(v):
    """
    Lowercase and validate an email address.
    Returns None if the value is not a valid, real-looking email.
      " Ahmed@Gmail.COM "       -> "ahmed@gmail.com"
      "N/A" / "ahmed@"          -> None
      "test1@example.invalid"   -> None   (reserved test domain)
    """
    if not isinstance(v, str):
        return None

    s = v.strip().lower()
    if not EMAIL_RE.match(s):
        return None

    domain = s.split("@")[1]
    if domain.endswith(RESERVED_EMAIL_TLDS) or domain in RESERVED_EMAIL_DOMAINS:
        return None

    return s

# ---------------------------------------------------------------------
# Self-test: runs only when executing this file directly
# ---------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        ("clean_text",  clean_text,  "  عرض ٦   قطع  "),
        ("clean_text",  clean_text,  "N/A"),
        ("clean_text",  clean_text,  150),
        ("match_key",   match_key,   "مدرسة الإيمان"),
        ("match_key",   match_key,   "أحمد"),
        ("clean_phone", clean_phone, "+20 101 234 5678"),
        ("clean_phone", clean_phone, "٠١٠١٢٣٤٥٦٧٨"),
        ("clean_phone", clean_phone, "1012345678"),
        ("clean_phone", clean_phone, "Test"),
        ("clean_email", clean_email, " Ahmed@Gmail.COM "),
        ("clean_email", clean_email, "ahmed@"),
        ("clean_email", clean_email, "test1@example.invalid"),
    ]
    for name, fn, value in tests:
        print(f"{name:12} {value!r:25} -> {fn(value)!r}")