"""
Finnhub Earnings Calendar
=========================

Free earnings calendar with real analyst consensus, emitted in the *same*
schema as `fred_calendar.py` so it reuses EconomicCalendarWidget unchanged:

    event, category, country, date, time, reference_period, actual, forecast,
    consensus, previous, revised_from, sentiment, symbol, importance,
    url, chart_url

Why this exists
---------------
`fred_calendar.py` leaves `consensus`, `time` and `sentiment` empty because
FRED publishes none of them. Finnhub's `/calendar/earnings` is free and
carries all three for equities:

  * ``epsEstimate``  — consensus, "sourced from both sell-side and buy-side
                       analysts" per Finnhub's own docs
  * ``hour``         — ``bmo`` (before open) / ``amc`` (after close)
  * beat/miss        — computable, because there is finally a consensus to
                       compare an actual against

So economic releases and earnings releases fill the same table, and the
columns that stay "--" for the former are populated for the latter.

Cost: $0. Finnhub's only paid tier is $3,500/month with nothing in between,
and it is not needed for any of this.

Free-tier limits that shape the design
--------------------------------------
* 60 API calls/minute (``x-ratelimit-*`` headers on every response).
* Earnings calendar covers ~1 month forward, US only.
* ``/stock/earnings`` (EPS surprises, 4 quarters) is free and supplies the
  ``previous`` column — but it costs one call per symbol, so it only runs
  for the handful of rows that survive ranking.
* Candles, price targets, EPS/revenue *estimate* history and the economic
  calendar are all 403 on free. Do not add them.
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import requests

FINNHUB_API_BASE = "https://finnhub.io/api/v1"

session = requests.Session()
session.mount(
    "https://",
    requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=3),
)

# Revenue-estimate thresholds for the IMP column, in USD, against a single
# QUARTER's consensus revenue. Consensus revenue is the only size signal the
# free tier exposes (market cap is not), and it ranks a mega-cap print above
# a micro-cap one, which is what the column is for.
#
# Calibrated against quarterly, not annual, figures: $5B/quarter is ~$20B/yr,
# roughly S&P 100 scale, and $500M/quarter is ~$2B/yr, solid mid-cap. An
# earlier $10B/quarter bar for HIGH admitted only the ~30 largest companies
# on earth and rendered Adobe ($6.8B/q) as merely MED, which is wrong for a
# print the whole tech complex trades around.
#
# Anything without an estimate lands at 1 — no coverage, low salience.
IMPORTANCE_HIGH_USD = 5_000_000_000
IMPORTANCE_MED_USD = 500_000_000


def _api_key() -> str:
    return os.environ.get("FINNHUB_API_KEY", "").strip()


def finnhub_get(endpoint: str, params: Dict[str, Any]) -> Dict:
    """One Finnhub call. Returns the body, or {"error", "error_code"}.

    403 is called out separately: on the free tier it means "this endpoint
    is premium", not "your key is bad". Collapsing the two sends people to
    regenerate a working key.
    """
    key = _api_key()
    if not key:
        return {"error": "Finnhub API key not configured. Set FINNHUB_API_KEY.",
                "error_code": "MISSING_API_KEY"}

    q = dict(params)
    q["token"] = key
    try:
        r = session.get(f"{FINNHUB_API_BASE}/{endpoint}", params=q, timeout=20)
        if r.status_code == 401:
            return {"error": "Finnhub rejected the API key.", "error_code": "INVALID_API_KEY"}
        if r.status_code == 403:
            return {"error": f"/{endpoint} requires a paid Finnhub plan.",
                    "error_code": "PREMIUM_REQUIRED"}
        if r.status_code == 429:
            try:
                retry = int(r.headers.get("Retry-After", "60"))
            except (TypeError, ValueError):
                retry = 60
            return {"error": f"Finnhub rate limit hit. Retry in ~{retry}s.",
                    "error_code": "RATE_LIMITED", "retry_after": retry}
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, dict) else {"data": body}
    except requests.exceptions.RequestException as e:
        return {"error": str(e), "error_code": "HTTP_ERROR"}


# ── Pure helpers (unit-tested without network) ────────────────────────────


def format_eps(value: Optional[float]) -> str:
    """EPS to the two decimals the whole market quotes it in.

    None means no coverage and renders "--"; a genuine 0.00 estimate is a
    real forecast (a company expected to break even) and is kept.
    """
    if value is None:
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return ""


def format_revenue(value: Optional[float]) -> str:
    """Revenue in the B/M/K units earnings coverage actually uses."""
    if value is None:
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    for cutoff, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= cutoff:
            return f"{v / cutoff:.2f}{suffix}"
    return f"{v:.0f}"


def importance_for(revenue_estimate: Optional[float]) -> int:
    """1/2/3 to match the widget's LOW/MED/HIGH colouring."""
    if revenue_estimate is None:
        return 1
    try:
        v = abs(float(revenue_estimate))
    except (TypeError, ValueError):
        return 1
    if v >= IMPORTANCE_HIGH_USD:
        return 3
    if v >= IMPORTANCE_MED_USD:
        return 2
    return 1


def format_hour(hour: str) -> str:
    """Finnhub's release-timing code as the abbreviation desks actually use.

    Not a clock time — "before the open" is the real precision available and
    inventing 09:30 would be wrong.

    BMO/AMC rather than "Pre-Mkt"/"After-Mkt" for two reasons: they are the
    standard notation on every earnings sheet, and the widget appends this
    to the date column via `time.left(5)` on the assumption of an HH:MM
    clock, which rendered "Pre-Mkt" as "Pre-M" and then clipped it.
    """
    return {"bmo": "BMO", "amc": "AMC", "dmh": "MID"}.get((hour or "").lower(), "")


def reference_period(quarter: Optional[int], year: Optional[int]) -> str:
    """Fiscal period as "Q3 26".

    Two-digit year because the REF column is 40px and a full "Q3 2026"
    overflowed it — the rendered table showed "Q3 202". Abbreviating the
    year is also how fiscal periods are normally written, so nothing is
    lost; the full date is in its own column either way.
    """
    if not quarter or not year:
        return ""
    return f"Q{int(quarter)} {int(year) % 100:02d}"


def sentiment_for(actual: Optional[float], consensus: Optional[float]) -> str:
    """Beat/miss — only where a consensus genuinely exists.

    This is the field fred_calendar.py must leave empty: without a
    consensus, a beat/miss judgement is a guess. Here there is one, so the
    verdict is real. An in-line print is "neutral", not a beat.
    """
    if actual is None or consensus is None:
        return ""
    try:
        a, c = float(actual), float(consensus)
    except (TypeError, ValueError):
        return ""
    if a > c:
        return "positive"
    if a < c:
        return "negative"
    return "neutral"


def rank_releases(rows: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Soonest first, loudest first within a day, capped at `limit`.

    Finnhub returns ~450 rows for a three-week window, the vast majority
    micro-caps with no analyst coverage at all. Sorting by date alone would
    fill the panel with tickers nobody is trading around.
    """
    def key(r):
        return (r.get("date") or "9999-99-99",
                -importance_for(r.get("revenueEstimate")),
                -(r.get("revenueEstimate") or 0))
    return sorted(rows, key=key)[:limit]


def build_event(row: Dict[str, Any], previous_eps: Optional[float] = None) -> Dict[str, Any]:
    """One calendar row in the shared widget schema."""
    symbol = (row.get("symbol") or "").upper()
    eps_est = row.get("epsEstimate")
    eps_act = row.get("epsActual")
    rev_est = row.get("revenueEstimate")

    # Revenue rides in the tooltip-bound category rather than stealing a
    # numeric column — the table's ACT/CONS/PREV columns are EPS, and
    # mixing units inside one column is how a reader misprices a print.
    category = "Earnings"
    if rev_est is not None:
        category = f"Earnings · Rev cons {format_revenue(rev_est)}"

    return {
        "event": f"{symbol} Earnings",
        "category": category,
        "country": "US",
        "date": row.get("date") or "",
        "time": format_hour(row.get("hour", "")),
        "reference_period": reference_period(row.get("quarter"), row.get("year")),
        "actual": format_eps(eps_act),
        # Finnhub exposes one consensus number, not a separate house
        # forecast. Leave `forecast` empty rather than duplicating it.
        "forecast": "",
        "consensus": format_eps(eps_est),
        "previous": format_eps(previous_eps),
        "revised_from": "",
        "sentiment": sentiment_for(eps_act, eps_est),
        "symbol": symbol,
        "importance": importance_for(rev_est),
        "url": f"https://finnhub.io/quote/{symbol}",
        "chart_url": "",
        "source": "Finnhub",
    }


# ── Network composition ───────────────────────────────────────────────────


def fetch_calendar(from_date: str, to_date: str) -> Dict:
    r = finnhub_get("calendar/earnings", {"from": from_date, "to": to_date})
    if "error" in r:
        return r
    return {"rows": r.get("earningsCalendar", []) or []}


def previous_eps_from_surprises(rows: List[Dict[str, Any]], quarter: Optional[int],
                                year: Optional[int]) -> Optional[float]:
    """Most recent reported EPS *excluding the quarter being reported*.

    /stock/earnings is keyed by (year, quarter) and, once a company has
    reported, its newest row IS the quarter on the calendar. Taking the
    newest actual therefore echoed the ACT column straight into PREV —
    Lowe's showed 4.40 against 4.40 rather than 4.40 against last
    quarter's 3.03.

    Matching on quarter identity rather than list position, so a row that
    is out of order or a company that has not reported yet both resolve
    correctly.
    """
    for item in rows:
        if item.get("actual") is None:
            continue
        if quarter is not None and year is not None:
            if item.get("quarter") == quarter and item.get("year") == year:
                continue
        return item["actual"]
    return None


def fetch_previous_eps(symbol: str, quarter: Optional[int] = None,
                       year: Optional[int] = None) -> Optional[float]:
    """PREV column for one symbol. One call; only for ranked rows."""
    r = finnhub_get("stock/earnings", {"symbol": symbol})
    if "error" in r:
        return None
    rows = r.get("data") if isinstance(r.get("data"), list) else []
    return previous_eps_from_surprises(rows, quarter, year)


def build_earnings_calendar(ahead_days: int = 21, back_days: int = 1,
                            limit: int = 25, enrich: bool = True) -> Dict:
    if not _api_key():
        return {"error": "Finnhub API key not configured. Set FINNHUB_API_KEY.",
                "error_code": "MISSING_API_KEY", "events": []}

    today = date.today()
    cal = fetch_calendar((today - timedelta(days=back_days)).isoformat(),
                         (today + timedelta(days=ahead_days)).isoformat())
    if "error" in cal:
        return {**cal, "events": []}

    ranked = rank_releases(cal["rows"], limit)

    previous: Dict[str, Optional[float]] = {}
    if enrich and ranked:
        # Bounded by `limit`, and 6 at a time keeps a burst well inside the
        # free tier's 60 calls/minute.
        targets = [(r.get("symbol"), r.get("quarter"), r.get("year"))
                   for r in ranked if r.get("symbol")]
        with ThreadPoolExecutor(max_workers=6) as pool:
            resolved = pool.map(lambda t: fetch_previous_eps(*t), targets)
            previous = {t[0]: v for t, v in zip(targets, resolved)}

    events = [build_event(r, previous.get(r.get("symbol"))) for r in ranked]
    return {"events": events, "count": len(events), "source": "Finnhub",
            "universe": len(cal["rows"])}


def main(args: Optional[List[str]] = None) -> None:
    if args is None:
        args = sys.argv[1:]
    command = args[0] if args else "calendar"

    if command == "calendar":
        ahead = int(args[1]) if len(args) > 1 else 21
        back = int(args[2]) if len(args) > 2 else 1
        limit = int(args[3]) if len(args) > 3 else 25
        enrich = (args[4].lower() != "false") if len(args) > 4 else True
        result = build_earnings_calendar(ahead, back, limit, enrich)
    else:
        print(json.dumps({"error": f"Unknown command: {command}"}))
        sys.exit(1)

    print(json.dumps(result, indent=2))
    if "error" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
