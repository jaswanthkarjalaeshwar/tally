"""Small shared helpers: ids, numbers, time parsing, statistics."""

import datetime as _dt
import hashlib
import json
import math
import re

_UTC = _dt.timezone.utc


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8", "replace")
    return hashlib.sha256(data).hexdigest()


def stable_id(prefix, *parts):
    """Deterministic id: prefix plus the first 12 hex chars of sha256 over the parts."""
    key = "\x1f".join("" if p is None else str(p) for p in parts)
    return prefix + sha256_hex(key)[:12]


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def as_count(value):
    """Return a non-negative int for numeric token counts, else None.

    Booleans, negative numbers, NaN and non-numeric values are rejected so
    that a malformed field stays unknown instead of becoming zero.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value) or value < 0:
            return None
        return int(round(value))
    return None


def as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return float(value)
    return None


def add_opt(a, b):
    """Add two optional counts; unknown plus unknown stays unknown."""
    if a is None:
        return b
    if b is None:
        return a
    return a + b


_ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(\.\d+)?)?"
    r"(Z|z|[+-]\d{2}:?\d{2})?$"
)


def parse_iso(value):
    """Parse an ISO 8601 timestamp into epoch seconds (float), or None."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    m = _ISO_RE.match(value.strip())
    if not m:
        return None
    year, mon, day, hh, mm = (int(m.group(i)) for i in range(1, 6))
    ss = int(m.group(6) or 0)
    frac = m.group(7)
    micro = 0
    if frac:
        digits = (frac[1:] + "000000")[:6]
        micro = int(digits)
    tz = m.group(8)
    try:
        if tz is None or tz in ("Z", "z"):
            tzinfo = _UTC
        else:
            sign = 1 if tz[0] == "+" else -1
            t = tz[1:].replace(":", "")
            offset = _dt.timedelta(hours=int(t[:2]), minutes=int(t[2:4]))
            tzinfo = _dt.timezone(sign * offset)
        dt = _dt.datetime(year, mon, day, hh, mm, ss, micro, tzinfo=tzinfo)
    except ValueError:
        return None
    return dt.timestamp()


def parse_epoch(value, unit="ms"):
    """Parse an epoch number (ms or s) into epoch seconds, rejecting absurd values."""
    num = as_number(value)
    if num is None:
        return None
    secs = num / 1000.0 if unit == "ms" else num
    # Accept 2000-01-01 .. 2100-01-01 only; anything else is treated as unknown.
    if secs < 946684800 or secs > 4102444800:
        return None
    return secs


def parse_time(value):
    """Accept ISO strings or epoch milliseconds/seconds (auto-detected)."""
    if isinstance(value, str):
        return parse_iso(value)
    num = as_number(value)
    if num is None:
        return None
    if num > 1e11:
        return parse_epoch(num, "ms")
    return parse_epoch(num, "s")


def iso(ts):
    """Epoch seconds to an ISO 8601 UTC string with millisecond precision."""
    if ts is None:
        return None
    dt = _dt.datetime.fromtimestamp(ts, tz=_UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (dt.microsecond // 1000)


def iso_date(ts):
    if ts is None:
        return None
    return _dt.datetime.fromtimestamp(ts, tz=_UTC).strftime("%Y-%m-%d")


def parse_date(value):
    """Parse YYYY-MM-DD into epoch seconds at UTC midnight."""
    if not isinstance(value, str):
        return None
    try:
        dt = _dt.datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=_UTC)
    except ValueError:
        return None
    return dt.timestamp()


def now_ts():
    return _dt.datetime.now(tz=_UTC).timestamp()


def round_or_none(value, digits=4):
    if value is None:
        return None
    return round(value, digits)


def ratio(num, den, digits=4):
    if num is None or den is None or den == 0:
        return None
    return round(num / den, digits)


def percentile(sorted_values, q):
    """Linear-interpolated percentile of an already sorted list (q in 0..1)."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_values[lo]
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def describe(values):
    """Summary statistics for a list of numbers (no claims about distribution)."""
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    if n == 0:
        return {"n": 0, "min": None, "max": None, "mean": None, "median": None,
                "p10": None, "p90": None, "stdev": None}
    mean = sum(vals) / n
    stdev = None
    if n >= 2:
        stdev = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1))
    return {
        "n": n,
        "min": vals[0],
        "max": vals[-1],
        "mean": round(mean, 4),
        "median": round(percentile(vals, 0.5), 4),
        "p10": round(percentile(vals, 0.1), 4),
        "p90": round(percentile(vals, 0.9), 4),
        "stdev": round(stdev, 4) if stdev is not None else None,
    }


def approx_tokens_from_chars(chars):
    """Character counts to a token range. Heuristic: 3 to 4 characters per token."""
    if chars is None:
        return None
    return {"low": int(chars // 4), "high": int(math.ceil(chars / 3.0))}


def json_text_len(value):
    """Length of a JSON value rendered compactly; used for tool input sizes."""
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError):
        return 0
