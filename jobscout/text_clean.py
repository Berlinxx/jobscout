"""HTML/text cleanup for job descriptions (stdlib only)."""

import html
import re

_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HEADING_RE = re.compile(r"</?h[1-6]\b[^>]*>", re.IGNORECASE)
_LI_OPEN_RE = re.compile(r"<li\b[^>]*>", re.IGNORECASE)
_LI_CLOSE_RE = re.compile(r"</li\s*>", re.IGNORECASE)
_BLOCK_RE = re.compile(
    r"</?(?:p|div|section|article|header|footer|blockquote|table|tr|ul|ol)\b[^>]*>",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]*>")
_INLINE_WS_RE = re.compile(r"[ \t\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


_MOJIBAKE_MAP = (
    ("â€™", "'"),
    ("â€˜", "'"),
    ("â€œ", '"'),
    ("â€\x9d", '"'),
    ("â€”", "—"),
    ("â€“", "–"),
    ("â€¢", "•"),
    ("â€¦", "…"),
    ("Â ", " "),
)


def _fix_mojibake(text):
    """Fix common UTF-8-decoded-as-cp1252 sequences in legacy stored text."""
    for bad, good in _MOJIBAKE_MAP:
        if bad in text:
            text = text.replace(bad, good)
    return text


def _unescape_stable(text, passes=3):
    """Undo single- and multi-encoded entities (&amp;nbsp; -> &nbsp; -> space)."""
    for _ in range(passes):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    return text


def clean_job_description(raw, max_chars=4000):
    """Return readable plain text from (possibly double-encoded) HTML."""
    text = str(raw or "")
    text = _unescape_stable(text)
    text = _fix_mojibake(text)

    # Remove script/style blocks, including their inner text.
    text = _SCRIPT_STYLE_RE.sub(" ", text)

    # Convert structural tags to line breaks / bullets before stripping tags.
    text = _BR_RE.sub("\n", text)
    text = _HEADING_RE.sub("\n", text)
    text = _LI_OPEN_RE.sub("\n• ", text)
    text = _LI_CLOSE_RE.sub("\n", text)
    text = _BLOCK_RE.sub("\n", text)

    text = _TAG_RE.sub(" ", text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines = [_INLINE_WS_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()

    try:
        limit = max(0, int(max_chars))
    except (TypeError, ValueError):
        limit = 4000
    if len(text) > limit:
        clipped = text[:limit]
        cut = clipped.rfind(" ")
        if cut > limit * 0.6:
            clipped = clipped[:cut]
        text = clipped.rstrip()
    return text


_CURRENCY_SYMBOLS = {
    "USD": "$",
    "PHP": "₱",
    "EUR": "€",
    "GBP": "£",
    "AUD": "A$",
    "CAD": "C$",
    "SGD": "S$",
    "NZD": "NZ$",
}

_PERIOD_SUFFIXES = {
    "YEAR": "/yr",
    "YEARLY": "/yr",
    "ANNUAL": "/yr",
    "ANNUALLY": "/yr",
    "YR": "/yr",
    "MONTH": "/mo",
    "MONTHLY": "/mo",
    "MO": "/mo",
    "HOUR": "/hr",
    "HOURLY": "/hr",
    "HR": "/hr",
    "WEEK": "/wk",
    "WEEKLY": "/wk",
    "DAY": "/day",
    "DAILY": "/day",
}

_SALARY_TEXT_RE = re.compile(
    r"(?P<curr>₱|PHP\s*|\$|USD\s*|€|EUR\s*|£|GBP\s*)"
    r"(?P<min>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?P<min_k>[kK])?"
    r"(?:\s*(?:-|–|—|to)\s*"
    r"(?:₱|PHP\s*|\$|USD\s*|€|EUR\s*|£|GBP\s*)?"
    r"(?P<max>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?P<max_k>[kK])?)?"
    r"(?:\s*(?:/|per\s+)?(?P<period>yr|year|yearly|annual|annually|mo|month|monthly|hr|hour|hourly|wk|week|weekly))?",
    re.IGNORECASE,
)


def _format_amount(value) -> str:
    try:
        num = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return ""
    if num <= 0:
        return ""
    if num >= 1000 and num % 1000 == 0:
        return f"{int(num // 1000)}k"
    if num >= 1000:
        k = num / 1000.0
        return f"{k:.1f}k".replace(".0k", "k")
    if num.is_integer():
        return str(int(num))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def format_salary_range(min_val, max_val, currency="", period="") -> str:
    """Format numeric min/max salary values cleanly (e.g., '$60k–$80k/yr', '350k–550k/yr')."""
    sym = _CURRENCY_SYMBOLS.get(str(currency or "").strip().upper(), str(currency or "").strip())
    suf = _PERIOD_SUFFIXES.get(str(period or "").strip().upper(), "")
    lo = _format_amount(min_val) if min_val not in (None, "", 0, "0") else ""
    hi = _format_amount(max_val) if max_val not in (None, "", 0, "0") else ""
    if lo and hi and lo != hi:
        return f"{sym}{lo}–{sym}{hi}{suf}"
    if lo:
        return f"{sym}{lo}{suf}"
    if hi:
        return f"{sym}{hi}{suf}"
    return ""


def extract_salary_text(text: str) -> str:
    """Extract an explicit salary range/amount from unstructured text, or '' if unclear."""
    if not text:
        return ""
    for match in _SALARY_TEXT_RE.finditer(str(text)):
        curr_raw = match.group("curr").strip().upper()
        if curr_raw in ("₱", "PHP"):
            curr = "₱"
        elif curr_raw in ("$", "USD"):
            curr = "$"
        elif curr_raw in ("€", "EUR"):
            curr = "€"
        elif curr_raw in ("£", "GBP"):
            curr = "£"
        else:
            curr = curr_raw
        min_raw = match.group("min").replace(",", "")
        max_raw = (match.group("max") or "").replace(",", "")
        try:
            min_num = float(min_raw) * (1000 if match.group("min_k") else 1)
            max_num = (
                float(max_raw) * (1000 if match.group("max_k") else 1)
                if max_raw else 0.0
            )
        except ValueError:
            continue
        period_raw = (match.group("period") or "").strip().upper()
        period_suffix = _PERIOD_SUFFIXES.get(period_raw, "")
        # Require either a period, a range, or a realistic salary magnitude to avoid noise.
        if not period_suffix and not max_num and min_num < 1000:
            continue
        return format_salary_range(min_num, max_num, curr, period_raw)
    return ""


_PHP_RATES_CACHE = None

_FX_SYMBOL_TO_CODE = {
    "$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "A$": "AUD",
    "AUD": "AUD",
    "C$": "CAD",
    "CAD": "CAD",
    "S$": "SGD",
    "SGD": "SGD",
    "NZ$": "NZD",
    "NZD": "NZD",
}

_FX_SALARY_RE = re.compile(
    r"^\s*(?P<curr>A\$|C\$|S\$|NZ\$|\$|€|£|USD|EUR|GBP|AUD|CAD|SGD|NZD)\s*"
    r"(?P<min>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?P<min_k>[kK])?"
    r"(?:\s*(?:-|–|—|to)\s*"
    r"(?:A\$|C\$|S\$|NZ\$|\$|€|£|USD|EUR|GBP|AUD|CAD|SGD|NZD)?\s*"
    r"(?P<max>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?P<max_k>[kK])?)?"
    r"(?P<unit>\s*/\s*(?:yr|mo|hr|wk|day))?",
    re.IGNORECASE,
)


def get_php_rates() -> dict:
    """Fetch PHP base FX rates from open.er-api.com (cached in memory per session)."""
    global _PHP_RATES_CACHE
    if _PHP_RATES_CACHE is not None:
        return _PHP_RATES_CACHE
    try:
        import requests
        resp = requests.get("https://open.er-api.com/v6/latest/PHP", timeout=8)
        resp.raise_for_status()
        payload = resp.json()
        rates = payload.get("rates") if isinstance(payload, dict) else None
        if isinstance(rates, dict) and rates:
            _PHP_RATES_CACHE = rates
            return _PHP_RATES_CACHE
    except Exception:
        pass
    _PHP_RATES_CACHE = {}
    return _PHP_RATES_CACHE


def _format_php_amount(amount: float) -> str:
    if amount >= 1_000_000:
        return f"₱{amount / 1_000_000:.2f}M".replace(".00M", "M")
    if amount >= 10_000:
        return f"₱{round(amount / 1000)}k"
    return f"₱{round(amount):,}"


def append_php_conversion(salary_text: str, rates: dict | None = None) -> str:
    """Append approximate PHP conversion in parentheses after a non-PHP salary."""
    raw = str(salary_text or "").strip()
    if not raw or "₱" in raw or "PHP" in raw.upper() or "(≈" in raw:
        return raw
    active_rates = rates if rates is not None else (_PHP_RATES_CACHE or {})
    if not active_rates:
        return raw
    match = _FX_SALARY_RE.match(raw)
    if not match:
        return raw
    code = _FX_SYMBOL_TO_CODE.get(match.group("curr").strip().upper())
    if not code:
        return raw
    rate = active_rates.get(code)
    try:
        rate_f = float(rate)
    except (TypeError, ValueError):
        return raw
    if rate_f <= 0:
        return raw
    try:
        min_val = float(match.group("min").replace(",", "")) * (1000 if match.group("min_k") else 1)
        max_raw = match.group("max")
        max_val = (
            float(max_raw.replace(",", "")) * (1000 if match.group("max_k") else 1)
            if max_raw else 0.0
        )
    except ValueError:
        return raw
    unit = (match.group("unit") or "").replace(" ", "").lower()
    # Sanity guard: '$' annual amounts >= 300k without explicit 'USD' are often mislabeled PHP salaries.
    if match.group("curr").strip() == "$" and unit == "/yr" and min_val >= 300000:
        return raw
    php_min = min_val / rate_f
    if max_val > 0 and max_val != min_val:
        php_max = max_val / rate_f
        return f"{raw} (≈ {_format_php_amount(php_min)}–{_format_php_amount(php_max)}{unit})"
    return f"{raw} (≈ {_format_php_amount(php_min)}{unit})"
