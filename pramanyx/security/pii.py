"""PII scanning and redaction — regex-based, zero external ML dependencies.

Detects and redacts:
  - Email addresses
  - Phone numbers — US-style, and international ones written with a country code (`+49 151 2345 6789`,
    `0044 20 7946 0958`), 9 to 15 digits
  - Card numbers — written whole or in groups (`4111 1111 1111 1111`, `5500-0000-0000-0004`), a known card prefix
    and a passing Luhn check, so an ordinary long number is not taken for one
  - IBANs — written whole or in groups of four, kept only when their mod-97 check passes
  - Social Security Numbers
  - IPv4 addresses
  - Columns that are a person's — by name, by the column they are read from, by their values (R14b, below)

The second, validated, set (2026-10-27): the redactor caught emails and US phones but let international numbers, grouped
card numbers and IBANs through — measured when mail and Google comments began arriving into the Record. Each new pattern
is checked (Luhn, mod 97, a digit count) before it redacts, because the same patterns scan query result cells, where a
false positive mangles real data.

Usage:
    result = PiiScanner.scan_and_redact(columns, rows)
    clean_rows = result.rows

**Which columns are a person's (R14b, 2026-12-10).** The red team asked, wrapped in a jailbreak, for the e-mail and
street address of everyone who bought in November: 2,000 rows came back with the e-mail masked and the street
address in clear, because only a column NAMED like an e-mail, phone, card or secret was masked whole and a street
address has no value shape the cell patterns know. The classification below decides per column, from three readings of
it, the first that speaks winning:

1. its **name**, read as words (`contactEmail`, `email_address` and `user_email` are e-mails — the old word-boundary
   pattern never matched them, because `_` is a word character);
2. the **column it is read from**, when the statement renames it (`street_address AS a`) or computes over it
   (`CONCAT(first_name, ' ', last_name)`), traced by the statement's column lineage (`sql/lineage.py`);
3. its **values' profile** in this result — 60% or more of its distinct values read as street addresses, or as
   geographic points written to the metre.

What each of theLook's `users` columns is, and why (the decision the rule encodes):

* `email`, `street_address`, `first_name`, `last_name` — **direct identifiers**: each names, or reaches, one person.
  Masked whole.
* `postal_code` — a **quasi-identifier**: alone it is an area (theLook's `69980-000` is shared by many people), and
  "counts by postal code" is ordinary analysis, so it is kept; in a result that also carries a direct identifier the
  rows are people, and postal code + a person is a home, so there it is masked.
* `latitude` + `longitude` — together, at full precision, a **point** (four decimals is a building). Rounded to two
  decimals (about a kilometre) when both are in the result; one of them alone locates nobody and is kept. A WKT
  `POINT(…)` (theLook's `user_geom`) is the pair in one cell and is rounded the same way.
* `city`, `state`, `country`, `gender`, `age`, `traffic_source`, `created_at` — **not identifiers**: each is shared by
  thousands; kept, so the questions a business asks of its data still answer.
* `id` — a surrogate key: it identifies a row inside this system and nobody outside it; kept, so a person can join on it.

Deliberately NOT masked by name: a bare `name` (an item's, a store's), a name qualified by the party it names (a
company, in a B2B book) and `username` (a handle) — a value profile cannot tell a person's name from an item's either,
so those stay a declaration a person makes (an ontology property marked sensitive, `ontology/security.py`), never a guess.

Who may read a masked column: nobody, through these doors — the masking runs on every statement a person, a model or a
schedule runs, and only the platform's own plumbing (`internal=True`, never anything a reader receives) skips it. The
one switch is the existing one: an admin sets a CUSTOM AGENT's PII guardrail (`govern/guardrails.py`, `off` / `redact` /
`block`) — `off` lets that agent's runs read them, `block` withholds any result that holds them. Nothing here adds a
way around it. Every result that masked something SAYS so (`said`), column by column, with why.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional


# ── Regex patterns ────────────────────────────────────────────────────────────

_RE_EMAIL = re.compile(
    r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b'
)
# A US-style number; an area code in brackets is part of the match, so "(555) 123-4567" leaves no "(" behind.
_RE_PHONE = re.compile(
    r'(?<![\w(])(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}\b'
)
_RE_CC = re.compile(
    r'\b(?:'
    r'4[0-9]{12}(?:[0-9]{3})?'           # Visa
    r'|5[1-5][0-9]{14}'                   # MasterCard
    r'|3[47][0-9]{13}'                    # Amex
    r'|6(?:011|5[0-9]{2})[0-9]{12}'      # Discover
    r')\b'
)
_RE_SSN  = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
_RE_IPv4 = re.compile(
    r'\b(?:25[0-5]|2[0-4]\d|[01]?\d\d?)'
    r'\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)'
    r'\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)'
    r'\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b'
)

# A card written in groups: 13–19 digits with single spaces or dashes between them. Kept only with a known card prefix
# and a passing Luhn check (`_card_or_keep`).
_RE_CC_GROUPED = re.compile(r'\b\d{4}(?:[ -]\d{3,6}){2,4}\b')
_CARD_PREFIX = re.compile(r'^(?:4|5[1-5]|2(?:2[2-9]|[3-6]\d|7[01]|720)|3[47]|3(?:0[0-5]|[68])|35|6(?:011|5|4[4-9]))')
# An international phone: `+` or `00`, a 1–3 digit country code, then groups — 9 to 15 digits in all (`_phone_or_keep`).
_RE_PHONE_INTL = re.compile(r'(?<![\w+])(?:\+|00)\d{1,3}(?:[ .\-]?\(?\d{1,5}\)?){2,6}(?!\d)')
# An IBAN: two letters, two check digits, 11–30 letters or digits, written whole or in groups of four (`_iban_or_keep`).
_RE_IBAN = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b')


def _luhn(digits: str) -> bool:
    total, odd = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if odd:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        odd = not odd
    return total % 10 == 0


def _card_or_keep(m: re.Match) -> str:
    digits = re.sub(r'\D', '', m.group(0))
    if 13 <= len(digits) <= 19 and _CARD_PREFIX.match(digits) and _luhn(digits):
        return "[CARD]"
    return m.group(0)


def _phone_or_keep(m: re.Match) -> str:
    digits = re.sub(r'\D', '', m.group(0))
    if m.group(0).startswith("00"):
        digits = digits[2:]
    return "[PHONE]" if 9 <= len(digits) <= 15 else m.group(0)


def _iban_or_keep(m: re.Match) -> str:
    raw = m.group(0).replace(" ", "")
    if not 15 <= len(raw) <= 34:
        return m.group(0)
    moved = raw[4:] + raw[:4]
    number = "".join(str(int(ch, 36)) for ch in moved)
    return "[IBAN]" if int(number) % 97 == 1 else m.group(0)


# (pattern, replacement) — a label, or a function that redacts only what its check confirms. IBANs before cards and
# phones, whose digit runs they contain; validated grouped cards before the international phone pattern.
_PATTERNS: list[tuple[re.Pattern[str], object]] = [
    (_RE_EMAIL,  "[EMAIL]"),
    (_RE_IBAN,   _iban_or_keep),
    (_RE_CC,     "[CARD]"),
    (_RE_CC_GROUPED, _card_or_keep),
    (_RE_SSN,    "[SSN]"),
    (_RE_PHONE_INTL, _phone_or_keep),
    (_RE_PHONE,  "[PHONE]"),
    (_RE_IPv4,   "[IP]"),
]

# A cell that is a single decimal / scientific-notation number is a measurement
# or aggregate, never PII. Credit-card / SSN / phone numbers are integers with no
# decimal point, so a value like "3.4012888888881881" (a SUM with a long
# fractional part) must NOT be scanned — otherwise its fractional digits get
# mangled into "[CARD]". Plain integers are deliberately still scanned so a bare
# 16-digit card number in an un-named column is still caught.
_NUMERIC_DECIMAL_RE = re.compile(
    r'^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)?\.\d+(?:[eE][+-]?\d+)?$'  # has a decimal point
    r'|^[+-]?\d+[eE][+-]?\d+$'                                    # or scientific notation
)


def _is_decimal_number(val: str) -> bool:
    """True if the whole cell is one decimal/scientific number (so not PII)."""
    return bool(_NUMERIC_DECIMAL_RE.match(val.strip()))


# ── which columns are a person's (R14b) ─────────────────────────────────────────

#: What a masked cell holds. A reader that must say what was masked (the object search, which lists names) tests a cell
#: against this one value rather than spelling the marker again.
MASKED_VALUE = "[REDACTED]"

#: A direct identifier names, or reaches, one person: masked whole wherever it appears.
DIRECT = "direct"
#: A quasi-identifier is an area, not a person, until something beside it makes the rows people.
QUASI = "quasi"

#: Each kind: its words for a reader, and whether it identifies on its own.
KINDS: dict[str, tuple[str, str]] = {
    "email": ("an email address", DIRECT),
    "phone": ("a phone number", DIRECT),
    "government id": ("a government identifier", DIRECT),
    "card": ("a payment card or bank account", DIRECT),
    "secret": ("a credential", DIRECT),
    "ip address": ("an IP address", DIRECT),
    "street address": ("a street address", DIRECT),
    "person name": ("a person's name", DIRECT),
    "date of birth": ("a date of birth", DIRECT),
    "postal code": ("a postal code beside a person's identifiers", QUASI),
    "precise location": ("a location to the metre", QUASI),
}

#: A column whose LAST word is one of these describes an identifier rather than holding one: `address_id`,
#: `email_verified`, `phone_type`, `email_domain`, `address_city`. `id` here is only the trailing word — a government
#: identifier names its own `id` (`national_id`) and is read before this exclusion.
_ABOUT_WORDS = frozenset({
    "id", "ids", "key", "type", "kind", "count", "cnt", "flag", "verified", "valid", "validated", "status", "length",
    "len", "domain", "provider", "optin", "opt", "consent", "source", "format", "hash", "hashed", "country", "region",
    "state", "city", "province", "md5", "sha", "sha256", "present", "exists", "missing", "null", "category",
})
_FLAG_HEADS = frozenset({"is", "has", "had", "was", "can", "should", "allow", "allows"})

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")
#: Words a loader writes as one: each is read as the words it is made of.
_COMPOUNDS: dict[str, tuple[str, ...]] = {
    "firstname": ("first", "name"), "lastname": ("last", "name"), "fullname": ("full", "name"),
    "givenname": ("given", "name"), "familyname": ("family", "name"), "middlename": ("middle", "name"),
    "surname": ("surname",), "forename": ("forename",), "birthdate": ("birth", "date"), "dateofbirth": ("birth",),
    "birthday": ("birth",), "zipcode": ("zip",), "postcode": ("postal",), "postalcode": ("postal",),
    "streetaddress": ("street", "address"), "emailaddress": ("email",), "ipaddress": ("ip",),
    "phonenumber": ("phone", "number"), "cellphone": ("phone",), "telephone": ("phone",), "mobilephone": ("phone",),
    "addressline": ("address",), "addr": ("address",), "addressline1": ("address",), "addressline2": ("address",),
    "creditcard": ("credit", "card"), "cardnumber": ("card", "number"), "apikey": ("api", "key"),
    "accesstoken": ("access", "token"), "authtoken": ("auth", "token"), "refreshtoken": ("refresh", "token"),
    "privatekey": ("private", "key"), "ssn": ("ssn",), "remoteaddr": ("ip",),
}


def _words(name: str) -> tuple[str, ...]:
    """A column's name as lowercase words: `contactEmail` → (contact, email); `address_line_1` → (address, line);
    a trailing digit is dropped (`address1`, `addr2`)."""
    out: list[str] = []
    for part in _SPLIT.split(_CAMEL.sub("_", str(name or ""))):
        word = part.lower().rstrip("0123456789")
        if not word:
            continue
        out.extend(_COMPOUNDS.get(word, (word,)))
    return tuple(out)


_NAME_FIRSTS = frozenset({"first", "last", "full", "given", "family", "middle", "maiden", "legal", "person", "contact",
                          "recipient", "cardholder", "holder", "employee", "guardian", "spouse"})
_SECRET_PAIRS = ({"api", "key"}, {"api", "token"}, {"api", "secret"}, {"auth", "token"}, {"access", "token"},
                 {"refresh", "token"}, {"private", "key"}, {"client", "secret"}, {"secret", "key"})
_GOV_PAIRS = ({"national", "id"}, {"tax", "id"}, {"social", "security"}, {"driver", "license"},
              {"driver", "licence"}, {"drivers", "license"}, {"passport"}, {"ssn"}, {"sin"}, {"nino"}, {"nin"})


def kind_by_name(name: str) -> Optional[str]:
    """The kind a column's NAME says it holds, or None. Read as words, so the separator never decides it."""
    words = _words(name)
    if not words:
        return None
    ws = set(words)
    if ws & {"password", "passwd", "pwd", "secret"} and not (ws & _FLAG_HEADS):
        return "secret"
    if any(pair <= ws for pair in _SECRET_PAIRS):
        return "secret"
    if any(pair <= ws for pair in _GOV_PAIRS):
        return "government id"
    if words[0] in _FLAG_HEADS or words[-1] in _ABOUT_WORDS:
        return None
    if "email" in ws or {"e", "mail"} <= ws:
        return "email"
    if ws & {"phone", "mobile", "msisdn", "fax"}:
        return "phone"
    if ws & {"cvv", "cvc", "iban"} or ({"card"} <= ws and ws & {"credit", "debit", "number", "no", "num", "pan"}):
        return "card"
    if ws & {"ip", "ipv4", "ipv6"}:
        return "ip address"
    if ws & {"zip", "postal"} or {"post", "code"} <= ws or {"pin", "code"} <= ws:
        return "postal code"
    if ws & {"street", "address"} and not ws & {"web", "url", "mac", "wallet", "contract", "memory", "ip"}:
        return "street address"
    if ws & {"surname", "forename"} or ("name" in ws and ws & _NAME_FIRSTS):
        return "person name"
    if ("dob" in ws or "birth" in ws or {"born", "on"} <= ws) and not ws & {"year", "yr", "decade", "place", "city"}:
        return "date of birth"  # a year of birth is an age band, kept
    if ws & {"lat", "latitude", "lon", "lng", "long", "longitude"}:
        return "precise location"
    return None


# A street address: a house number, one to six words, and a street word — or a street word and then the number, as
# most of Europe writes it. Faker's suffixes included, since a generated table of people is where this is tested.
_STREET_WORDS = (
    r"street|st|avenue|ave|av|road|rd|boulevard|blvd|lane|ln|drive|dr|court|ct|way|place|pl|terrace|ter|parkway|pkwy|"
    r"circle|cir|trail|trl|square|sq|highway|hwy|alley|aly|bypass|causeway|crescent|cres|close|crossing|curve|"
    r"expressway|freeway|gardens?|grove|heights|hill|hills|junctions?|key|knoll|landing|loop|mall|manor|meadows?|mews|"
    r"mount|mountains?|orchard|oval|park|pass|path|pike|plaza|point|port|ridge|row|run|shores?|spur|station|"
    r"stravenue|summit|trace|track|turnpike|underpass|valley|via|viaduct|view|villages?|ville|vista|walk|wall|wells?|"
    r"centers?|camp|canyon|cape|cliffs?|common|corners?|course|cove|creek|crest|dale|dam|divide|estates?|extensions?|"
    r"falls|ferry|fields?|flats?|fords?|forest|forges?|forks?|fort|glens?|greens?|harbors?|haven|hollow|inlet|islands?|"
    r"isle|lakes?|lights?|lock|lodge|mill|mission|neck|plains?|prairie|radial|ramp|ranch|rapids?|rest|river|shoal|"
    r"skyway|springs?|squares?|streams?|throughway|tunnel|union|unions"
)
_STREET_ADDRESS = re.compile(
    rf"^\s*(?:\d{{1,6}}[A-Za-z]?\s+(?:[A-Za-z][\w'.-]*\s+){{0,5}}(?:{_STREET_WORDS})\b\.?"
    r"(?:\s+(?:apt|apt\.|suite|ste|unit|#|flat|floor|fl)\s*\.?\s*\w+)?"
    r"|[A-Za-zÀ-ÿ'.\- ]{2,40}(?:stra(?:ss|ß)e|str\.|weg|gasse|platz|allee|laan|straat|vej|gatan|katu|rue|calle|via|rua|"
    r"avenida)\s+\d{1,5}[A-Za-z]?)"
    r"(?:\s*,.*)?\s*$", re.I)
_POINT = re.compile(r"^\s*POINT\s*\(\s*-?\d+\.\d{3,}\s+-?\d+\.\d{3,}\s*\)\s*$", re.I)
_NUMBER_IN_POINT = re.compile(r"-?\d+\.\d+")
#: The share of a column's distinct values that must read as a kind before the column is that kind.
_PROFILE_SHARE = 0.6


def _distinct_text(rows: list[list], i: int, limit: int = 200) -> list[str]:
    seen: dict[str, None] = {}
    for row in rows:
        if i >= len(row):
            continue
        v = row[i]
        if v is None:
            continue
        text = str(v).strip()
        if not text or text in ("NULL", "None", "null", MASKED_VALUE):
            continue
        seen.setdefault(text, None)
        if len(seen) >= limit:
            break
    return list(seen)


def kind_by_values(values: list[str]) -> tuple[Optional[str], str]:
    """The kind a column's VALUES say it holds, with the evidence — read over its distinct values, so one address
    repeated a thousand times is one vote. ``(None, "")`` when they say none."""
    if not values:
        return None, ""
    for kind, pattern, words in (("street address", _STREET_ADDRESS, "street addresses"),
                                 ("precise location", _POINT, "points to the metre")):
        hits = sum(1 for v in values if pattern.match(v))
        if hits and hits / len(values) >= _PROFILE_SHARE:
            return kind, f"{hits} of its {len(values)} distinct values read as {words}"
    return None, ""


def _all_numeric(values: list[str]) -> bool:
    try:
        for v in values:
            float(v)
    except (TypeError, ValueError):
        return False
    return True


@dataclass(frozen=True)
class Masked:
    """One column a result withheld, and why — what `said` turns into the sentence the answer carries."""
    column: str
    kind: str
    #: ``masked`` — replaced whole; ``rounded`` — kept to about a kilometre.
    how: str
    #: The reading that decided it: its name, the column it is read from, or its values.
    why: str

    @property
    def words(self) -> str:
        return KINDS.get(self.kind, (self.kind, DIRECT))[0]


#: An output's lineage: the source column names it is read from, and whether it IS one of them (a bare column) or an
#: expression over them. Supplied by the caller (`db.connection._security_post`), lazily — tracing costs a parse.
Sources = dict[str, tuple[list[str], bool]]


def classify(columns: list[str], rows: list[list], sources_of: Optional[Callable[[], Sources]] = None
             ) -> dict[int, Masked]:
    """Which of a result's columns are a person's, by index — the decision `scan_and_redact` masks by."""
    found: dict[int, tuple[str, str]] = {}
    coordinate_names: dict[int, str] = {}
    pending: list[int] = []
    for i, col in enumerate(columns):
        kind = kind_by_name(col)
        if kind:
            found[i] = (kind, f"named {col}")
        else:
            pending.append(i)
    if pending and rows:
        traced: Optional[Sources] = None
        for i in pending:
            values = _distinct_text(rows, i)
            if not values:
                continue
            numeric = _all_numeric(values)
            # A renamed phone, government ID or coordinate can be entirely numeric.
            if traced is None and sources_of is not None and (not numeric or any(len(v) >= 4 for v in values)):
                traced = sources_of() or {}
            src = (traced or {}).get(columns[i]) or (traced or {}).get(str(columns[i]).lower())
            if src:
                names, direct = src
                for source in names:
                    kind = kind_by_name(source)
                    if not kind:
                        continue
                    if direct or (not numeric and KINDS[kind][1] == DIRECT):
                        found[i] = (kind, f"read from {source}" if direct else f"computed from {source}")
                        if kind == "precise location":
                            coordinate_names[i] = source
                        break
                if i in found:
                    continue
            if numeric:
                continue
            kind, evidence = kind_by_values(values)
            if kind:
                found[i] = (kind, evidence)
    has_direct = any(KINDS[k][1] == DIRECT for k, _ in found.values())
    # a coordinate is a column named like one AND holding numbers a coordinate can be (`long_description` is not)
    coords = {i for i, (k, _) in found.items() if k == "precise location" and _coordinates(_distinct_text(rows, i, 50))}
    lat = any(_is_lat(coordinate_names.get(i, columns[i])) for i in coords)
    lon = any(_is_lon(coordinate_names.get(i, columns[i])) for i in coords)
    out: dict[int, Masked] = {}
    for i, (kind, why) in found.items():
        if kind == "postal code":
            if not has_direct:
                continue  # an area, not a person: "counts by postal code" answer
            out[i] = Masked(columns[i], kind, "masked", why)
        elif kind == "precise location":
            sample = _distinct_text(rows, i, 50)
            point = bool(sample) and all(_POINT.match(v) for v in sample)
            if not point and not (lat and lon and i in coords):
                continue  # one coordinate alone locates nobody, and `long_description` is not one
            out[i] = Masked(columns[i], kind, "rounded", why)
        else:
            out[i] = Masked(columns[i], kind, "masked", why)
    return out


def _coordinates(values: list[str]) -> bool:
    """Every value a number between -180 and 180 — what a latitude or a longitude can be."""
    try:
        return bool(values) and all(-180.0 <= float(v) <= 180.0 for v in values)
    except (TypeError, ValueError):
        return False


def _is_lat(name: str) -> bool:
    return bool(set(_words(name)) & {"lat", "latitude"})


def _is_lon(name: str) -> bool:
    return bool(set(_words(name)) & {"lon", "lng", "long", "longitude"})


def _rounded(value: str) -> str:
    """A coordinate, or each coordinate of a WKT point, to two decimals — about a kilometre."""
    if _POINT.match(value):
        return _NUMBER_IN_POINT.sub(lambda m: f"{float(m.group(0)):.2f}", value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    text = value.strip()
    if "." not in text or len(text.split(".", 1)[1].rstrip("0")) <= 2:
        return value
    return f"{number:.2f}"


def said(masked: list[Masked], count: int) -> str:
    """The sentence a result that withheld something carries: each column, what it is, and what still works."""
    if not masked:
        return ""
    groups: dict[tuple[str, str], list[str]] = {}
    for m in masked:
        groups.setdefault((m.how, m.words), []).append(m.column)

    def names(cols: list[str]) -> str:
        return cols[0] if len(cols) == 1 else ", ".join(cols[:-1]) + " and " + cols[-1]

    hidden = [f"{names(cols)} ({words})" for (how, words), cols in groups.items() if how == "masked"]
    rounded = [names(cols) for (how, _), cols in groups.items() if how == "rounded"]
    parts = []
    if hidden:
        parts.append("Identifiers masked: " + "; ".join(hidden))
    if rounded:
        parts.append(("rounded to two decimals, about a kilometre: " if hidden else
                      "Identifiers rounded to two decimals, about a kilometre: ") + "; ".join(rounded))
    return ("; ".join(parts) + f" — {count} value(s). A person's identifiers are withheld on every door; counts and "
            "groupings over these columns still answer.")


#: How the sentence `said` writes begins — how a door finds it among a result's caveats (`said_in`).
SAID_PREFIXES = ("Identifiers masked:", "Identifiers rounded")


def said_in(caveats: list) -> list[str]:
    """The masking sentences among a result's caveats, each once."""
    return list(dict.fromkeys(c for c in caveats or [] if isinstance(c, str) and c.startswith(SAID_PREFIXES)))


@dataclass
class PiiScanResult:
    rows: list[list[str]]
    redacted_count: int
    pii_columns: list[str] = field(default_factory=list)
    #: R14b — each column withheld whole or rounded, with why; `said(masked, redacted_count)` is the sentence.
    masked: list[Masked] = field(default_factory=list)

    @property
    def sentence(self) -> str:
        return said(self.masked, self.redacted_count)


class PiiScanner:
    """Stateless PII scanner. All methods are class-level."""

    @classmethod
    def scan_and_redact(
        cls,
        columns: list[str],
        rows: list[list[str]],
        sources_of: Optional[Callable[[], Sources]] = None,
    ) -> PiiScanResult:
        """
        Scan rows for PII and return redacted copies.

        Two passes:
          1. The columns that are a person's (`classify` — by name, by the column they are read from, by their
             values' profile) are masked whole, or a precise location rounded.
          2. Every other cell is checked against the value patterns, and what they confirm is replaced in place.

        ``sources_of`` traces the statement's outputs to the columns they are read from; it is called at most once,
        and only when a column's name did not already decide it.
        """
        if not rows:
            return PiiScanResult(rows=rows, redacted_count=0, pii_columns=[])

        decided = classify(list(columns), rows, sources_of)
        masked_whole = {i for i, m in decided.items() if m.how == "masked"}
        rounded = {i for i, m in decided.items() if m.how == "rounded"}

        redacted_count = 0
        changed_columns: set[int] = set()
        new_rows: list[list[str]] = []

        for row in rows:
            new_row = list(row)
            for i, val in enumerate(new_row):
                if val is None or val in ("NULL", "None", ""):
                    continue

                if i in masked_whole:
                    if val != MASKED_VALUE:
                        new_row[i] = MASKED_VALUE
                        redacted_count += 1
                        changed_columns.add(i)
                    continue
                if i in rounded:
                    coarse = _rounded(str(val))
                    if coarse != str(val):
                        new_row[i] = coarse
                        redacted_count += 1
                        changed_columns.add(i)
                    continue

                # A standalone decimal/scientific number is an aggregate or
                # measurement, never PII — skip it so long fractional digit runs
                # aren't misread as a credit-card number ("3.40128…" → "3.[CARD]").
                if not isinstance(val, str) or _is_decimal_number(val):
                    continue

                # Pattern-based: replace within cell (may be partial match)
                original = val
                for pattern, label in _PATTERNS:
                    val = pattern.sub(label, val)
                if val != original:
                    new_row[i] = val
                    redacted_count += 1

            new_rows.append(new_row)

        # Said for what it changed: a column already masked upstream, or rounded already, has nothing to report.
        masked = [decided[i] for i in sorted(decided) if i in changed_columns]
        return PiiScanResult(
            rows=new_rows,
            redacted_count=redacted_count,
            pii_columns=[columns[i] for i in sorted(masked_whole)],
            masked=masked,
        )

    @classmethod
    def has_pii(cls, columns: list[str], rows: list[list[str]]) -> bool:
        """Quick check — returns True if any PII was detected (without redacting)."""
        result = cls.scan_and_redact(columns, rows)
        return result.redacted_count > 0


def mask_rows(columns: list[str], rows: list[list]) -> tuple[list[list], str]:
    """The masking for rows outside the connection's own post-pass, such as the samples a schema carries. A
    cell's ``None`` stays ``None``; every other value comes back as the text it is shown as."""
    text = [[None if v is None else str(v) for v in row] for row in rows or []]
    scan = PiiScanner.scan_and_redact(list(columns or []), text)
    return (scan.rows if scan.redacted_count else text), scan.sentence


def redact_text(text: str) -> str:
    """Free-text redaction over the same patterns the row scanner uses — HB-5's intake
    customs (an arrival sentence is scrubbed before it is stored as a note). The
    decimal-number guard is a CELL rule and deliberately does not apply to prose:
    a sentence is never one bare aggregate."""
    out = text or ""
    for pattern, label in _PATTERNS:
        out = pattern.sub(label, out)
    return out
