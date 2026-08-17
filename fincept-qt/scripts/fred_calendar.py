"""
FRED Economic Calendar
======================

Free replacement for the metered `api.fincept.in/macro/upcoming-events` feed.

Emits the *exact* JSON shape `EconomicCalendarWidget::populate()` parses, so
swapping the producer needs no consumer changes:

    event, category, country, date, time, reference_period, actual, forecast,
    consensus, previous, revised_from, sentiment, symbol, importance,
    url, chart_url

Why this file exists
--------------------
The upstream endpoint bills credits on a 5-minute TTL, so an idle terminal
quietly drains the balance. FRED is free, unmetered, and is the primary
source for most US releases anyway — the vendor feed is itself downstream
of the same statistical agencies.

Where the data comes from
-------------------------
Three FRED endpoints, no name guessing anywhere:

  1. ``fred/series/release``      series id  -> owning release (id + name)
  2. ``fred/release/dates``       release id -> scheduled dates, incl. future
  3. ``fred/series/observations`` series id  -> latest values

Only *series IDs* are hardcoded (see ``TRACKED``). Everything else — release
names, release ids, schedule dates, units, titles — is read back from FRED.
A wrong series id therefore fails loudly with a FRED error rather than
silently producing a plausible-looking wrong row. Run ``verify`` to check
every id against the live API.

Known gaps vs. the vendor feed
------------------------------
* ``consensus`` / ``forecast`` — survey medians are a commercial product.
  FRED has no equivalent. Left empty; the widget renders "--".
* ``time`` — ``fred/release/dates`` carries a calendar date with no
  time-of-day. Left empty rather than hardcoding release clocks.
* ``sentiment`` — a beat/miss judgement needs a consensus to compare
  against. Left empty rather than inventing one from the prior print.
* ISM/PMI surveys are proprietary and are not redistributed by FRED —
  confirmed by scanning every scheduled release over a 45-day window.
* FOMC rate decisions have no usable schedule. FRED's "FOMC Press Release"
  release (id 101) answers ``release/dates`` with all seven days of every
  week, and FEDFUNDS belongs to H.15, which publishes each business day.
  ``is_event_cadence`` rejects both; meeting dates need another source.

``revised_from`` IS populated, from ALFRED vintages: observations are
fetched across all realtime windows, and the previous period rendered from
its second-newest vintage is compared against its current one. Where the
two differ, the figure was restated and the old reading is reported.
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import requests

FRED_API_BASE = "https://api.stlouisfed.org/fred"

session = requests.Session()
session.mount(
    "https://",
    requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=3),
)


# ── Tracked releases ──────────────────────────────────────────────────────
#
# `series` is the only hardcoded identifier. `event` is the trader-facing
# name (FRED's own series title is verbose: "All Employees, Total Nonfarm").
# `importance` follows the vendor's 1-3 scale, which the widget colours as
# LOW / MED(amber) / HIGH(red).
#
# `transform` decides what number a trader actually reads:
#   level       — print the observation as-is (Unemployment Rate: 4.2%)
#   chg         — period-over-period change (Nonfarm Payrolls: +119K)
#   pct_mom     — percent change vs prior period (Retail Sales: +0.6%)
#   pct_yoy     — percent change vs 12 periods back (CPI: 2.7%)
#   pct_qoq_saar— quarterly change, annualised (US GDP convention)
#
# yoy needs 13 observations, so `fetch_observations` pulls 14.

# Single source of truth so a new transform can't be added to TRACKED
# without format_value learning to render it.
TRANSFORMS = ("level", "chg", "pct_mom", "pct_yoy", "pct_qoq_saar")

TRACKED: List[Dict[str, Any]] = [
    # Labour
    {"series": "PAYEMS", "event": "Non Farm Payrolls", "category": "Labour",
     "importance": 3, "transform": "chg", "unit": "K", "scale": 1.0},
    {"series": "UNRATE", "event": "Unemployment Rate", "category": "Labour",
     "importance": 3, "transform": "level", "unit": "%"},
    {"series": "CES0500000003", "event": "Average Hourly Earnings", "category": "Labour",
     "importance": 2, "transform": "pct_mom", "unit": "%"},
    {"series": "ICSA", "event": "Initial Jobless Claims", "category": "Labour",
     "importance": 2, "transform": "level", "unit": "K", "scale": 0.001},
    {"series": "JTSJOL", "event": "JOLTs Job Openings", "category": "Labour",
     "importance": 2, "transform": "level", "unit": "M", "scale": 0.001},
    # Prices
    {"series": "CPIAUCSL", "event": "Inflation Rate YoY", "category": "Prices",
     "importance": 3, "transform": "pct_yoy", "unit": "%"},
    {"series": "CPILFESL", "event": "Core Inflation Rate YoY", "category": "Prices",
     "importance": 3, "transform": "pct_yoy", "unit": "%"},
    {"series": "PCEPILFE", "event": "Core PCE Price Index YoY", "category": "Prices",
     "importance": 3, "transform": "pct_yoy", "unit": "%"},
    {"series": "PPIFIS", "event": "PPI Final Demand MoM", "category": "Prices",
     "importance": 2, "transform": "pct_mom", "unit": "%"},
    # Growth
    {"series": "GDPC1", "event": "GDP Growth Rate QoQ", "category": "GDP",
     "importance": 3, "transform": "pct_qoq_saar", "unit": "%"},
    {"series": "INDPRO", "event": "Industrial Production MoM", "category": "Production",
     "importance": 2, "transform": "pct_mom", "unit": "%"},
    {"series": "RSAFS", "event": "Retail Sales MoM", "category": "Consumer",
     "importance": 3, "transform": "pct_mom", "unit": "%"},
    {"series": "DGORDER", "event": "Durable Goods Orders MoM", "category": "Production",
     "importance": 2, "transform": "pct_mom", "unit": "%"},
    # Housing
    {"series": "HOUST", "event": "Housing Starts", "category": "Housing",
     "importance": 2, "transform": "level", "unit": "M", "scale": 0.001},
    {"series": "PERMIT", "event": "Building Permits", "category": "Housing",
     "importance": 1, "transform": "level", "unit": "M", "scale": 0.001},
    {"series": "EXHOSLUSM495S", "event": "Existing Home Sales", "category": "Housing",
     "importance": 2, "transform": "level", "unit": "M", "scale": 0.000001},
    # External
    # No Fed rate decision here on purpose: FEDFUNDS belongs to the H.15
    # release, which publishes every business day, and FRED's "FOMC Press
    # Release" release reports all seven days of the week. Neither yields
    # meeting dates — see the FOMC note in the module docstring.
    {"series": "BOPGSTB", "event": "Balance of Trade", "category": "Trade",
     "importance": 2, "transform": "level", "unit": "B", "scale": 0.001},
    {"series": "UMCSENT", "event": "Michigan Consumer Sentiment", "category": "Consumer",
     "importance": 2, "transform": "level", "unit": ""},
]

DEFAULT_COUNTRY = "US"


# ── FRED transport ────────────────────────────────────────────────────────


def _api_key() -> str:
    return os.environ.get("FRED_API_KEY", "").strip()


def fred_get(endpoint: str, params: Dict[str, Any]) -> Dict:
    """One FRED call. Returns the decoded body, or {"error", "error_code"}.

    Mirrors fred_data.py's error vocabulary so the C++ side can treat both
    scripts identically (MISSING_API_KEY / INVALID_API_KEY / RATE_LIMITED).
    """
    key = _api_key()
    if not key:
        return {
            "error": "FRED API key not configured. Set FRED_API_KEY.",
            "error_code": "MISSING_API_KEY",
        }

    q = dict(params)
    q["api_key"] = key
    q["file_type"] = "json"

    try:
        r = session.get(f"{FRED_API_BASE}/{endpoint}", params=q, timeout=15)
        if r.status_code in (401, 403):
            return {
                "error": f"FRED rejected the API key (HTTP {r.status_code}).",
                "error_code": "INVALID_API_KEY",
            }
        if r.status_code == 429:
            try:
                retry = int(r.headers.get("Retry-After", "60"))
            except (TypeError, ValueError):
                retry = 60
            return {
                "error": f"FRED rate limit hit. Retry in ~{retry}s.",
                "error_code": "RATE_LIMITED",
                "retry_after": retry,
            }
        if r.status_code == 400:
            # FRED puts the reason in the body — surface it verbatim, since
            # "series does not exist" is exactly the signal a bad id in
            # TRACKED should produce.
            try:
                detail = r.json().get("error_message", r.text[:200])
            except ValueError:
                detail = r.text[:200]
            return {"error": f"FRED rejected the request: {detail}", "error_code": "BAD_REQUEST"}
        r.raise_for_status()
        return r.json()
    except requests.exceptions.RequestException as e:
        return {"error": str(e), "error_code": "HTTP_ERROR"}


# ── Pure helpers (unit-tested without network) ────────────────────────────


def format_value(raw_values: List[str], transform: str, unit: str, scale: float = 1.0) -> str:
    """Turn a descending-by-date observation list into one display string.

    `raw_values[0]` is the most recent. FRED writes "." for a missing
    observation; those are dropped by the caller before we get here.

    Returns "" when there isn't enough history for the transform — an empty
    cell renders as "--", which is honest, unlike a zero.
    """
    def num(i: int) -> Optional[float]:
        if i >= len(raw_values):
            return None
        try:
            return float(raw_values[i])
        except (TypeError, ValueError):
            return None

    cur = num(0)
    if cur is None:
        return ""

    if transform == "level":
        v = cur * scale
        # Levels span 4.2 (%) to 53,732 (index). Pick precision by magnitude
        # so neither end reads as noise or as false precision.
        if abs(v) >= 1000:
            body = f"{v:,.0f}"
        elif abs(v) >= 10:
            body = f"{v:.1f}"
        else:
            body = f"{v:.2f}"
        return f"{body}{unit}"

    if transform == "chg":
        prev = num(1)
        if prev is None:
            return ""
        d = _strip_negative_zero((cur - prev) * scale, 0)
        return f"{d:,.0f}{unit}" if d == 0 else f"{d:+,.0f}{unit}"

    if transform == "pct_mom":
        prev = num(1)
        if prev is None or prev == 0:
            return ""
        return _signed_pct((cur / prev - 1.0) * 100.0, unit)

    if transform == "pct_qoq_saar":
        # US GDP is quoted at a seasonally-adjusted annual rate: a 0.4%
        # quarterly move is reported as ~1.6%. Printing the raw quarterly
        # change under a "GDP Growth Rate" header would understate every
        # release by a factor of four.
        prev = num(1)
        if prev is None or prev <= 0 or cur <= 0:
            return ""
        return _signed_pct(((cur / prev) ** 4 - 1.0) * 100.0, unit)

    if transform == "pct_yoy":
        prior = num(12)
        if prior is None or prior == 0:
            return ""
        return f"{_strip_negative_zero((cur / prior - 1.0) * 100.0, 1):.1f}{unit}"

    return ""


def _strip_negative_zero(v: float, places: int) -> float:
    """Turn a value that rounds to zero into a true zero.

    Without this, -0.004 formats as "-0.0%", which reads as a broken cell
    rather than as flat.
    """
    return 0.0 if round(v, places) == 0 else v


def _signed_pct(v: float, unit: str) -> str:
    v = _strip_negative_zero(v, 1)
    # A rounded-to-zero move is flat, not a gain — "+0.0%" would be as
    # misleading as "-0.0%".
    return f"{v:.1f}{unit}" if v == 0 else f"{v:+.1f}{unit}"


def reference_period(obs_date: str, frequency: str) -> str:
    """Render an observation date as the period a trader names it by.

    Monthly CPI for 2026-07-01 is "Jul"; quarterly GDP for 2026-04-01 is
    "Q2"; weekly claims keep the day ("Aug/08"). Falls back to the raw
    date if it doesn't parse.
    """
    try:
        d = datetime.strptime(obs_date, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return obs_date or ""

    months = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    f = (frequency or "").lower()
    if f.startswith("q"):
        return f"Q{(d.month - 1) // 3 + 1}"
    if f.startswith("a"):
        return str(d.year)
    if f.startswith("w") or f.startswith("d"):
        return f"{months[d.month]}/{d.day:02d}"
    return months[d.month]


def advance_period(obs_date: str, frequency: str, steps: int = 1) -> str:
    """Step an observation date forward by whole periods of its frequency.

    An upcoming release reports the period *after* the last published one:
    on 2026-08-18 Industrial Production prints July, while FRED's newest
    observation is still June. Without this the calendar labels every
    unreleased row with the period that already came out.

    Caveat: this assumes the series is exactly one period behind. A series
    running a longer lag will still be labelled one step short.
    """
    d = _parse(obs_date)
    if d is None:
        return obs_date or ""
    f = (frequency or "").lower()

    if f.startswith("q"):
        months = 3 * steps
    elif f.startswith("a"):
        return d.replace(year=d.year + steps).isoformat()
    elif f.startswith("w") or f.startswith("d"):
        return (d + timedelta(days=(7 if f.startswith("w") else 1) * steps)).isoformat()
    else:
        months = steps

    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    # Observation dates are period starts, so day-of-month clamping never
    # bites here; guard anyway rather than raise on a 31st.
    day = min(d.day, 28)
    return date(year, month + 1, day).isoformat()


# How many scheduled dates a genuine event release can have in a 30-day
# window, by series frequency. FRED answers `release/dates` for *every*
# release, including continuously-updated data products: H.15 publishes
# every business day and the FOMC Press Release release reports all seven
# days of the week. A monthly series sitting on a daily release is a data
# product, not a calendar event, and would otherwise spam the panel with a
# new row every single day.
MAX_DATES_PER_30D = {"d": 40, "w": 8, "m": 3, "q": 2, "a": 1}


def is_event_cadence(frequency: str, n_dates: int, window_days: int) -> bool:
    """True when a release schedule is sparse enough to be an event."""
    f = (frequency or "m").lower()[:1]
    allowed = MAX_DATES_PER_30D.get(f, 3)
    scaled = allowed * max(window_days, 1) / 30.0
    return n_dates <= max(1.0, scaled)


def pick_release_date(dates: List[str], today: date, back_days: int) -> Optional[str]:
    """Choose which scheduled date represents this event right now.

    Prefers the next upcoming release — that is what a calendar is for.
    Falls back to a very recent past release so today's and yesterday's
    prints stay on screen with their actuals, the way the vendor feed
    behaves. Returns None when neither exists in the window.
    """
    upcoming = sorted(d for d in dates if _parse(d) and _parse(d) >= today)
    if upcoming:
        return upcoming[0]
    recent = sorted(
        (d for d in dates if _parse(d) and today - _parse(d) <= timedelta(days=back_days)),
        reverse=True,
    )
    return recent[0] if recent else None


def _parse(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def build_event(spec: Dict[str, Any], meta: Dict[str, Any], observations: List[Dict[str, str]],
                release_date: str, today: date) -> Dict[str, Any]:
    """Assemble one calendar row in the widget's schema.

    Splitting actual from previous hinges on whether the release has
    happened yet. For a future date nothing has printed, so the newest
    observation IS the previous value and `actual` stays empty. For a date
    at or before today the newest observation is the actual and the split
    shifts by one.
    """
    current_obs, prior_obs = split_vintages(observations)

    def usable(rows):
        return ([o["value"] for o in rows if o.get("value") not in (".", "", None)],
                [o["date"] for o in rows if o.get("value") not in (".", "", None)])

    values, obs_dates = usable(current_obs)
    prior_values, _ = usable(prior_obs)

    rd = _parse(release_date)
    released = rd is not None and rd <= today

    transform = spec.get("transform", "level")
    unit = spec.get("unit", "")
    scale = float(spec.get("scale", 1.0))

    freq = meta.get("frequency_short", "")
    newest = obs_dates[0] if obs_dates else ""

    if released:
        actual = format_value(values, transform, unit, scale)
        previous = format_value(values[1:], transform, unit, scale)
        prior_previous = format_value(prior_values[1:], transform, unit, scale)
        ref_src = newest
    else:
        actual = ""
        previous = format_value(values, transform, unit, scale)
        prior_previous = format_value(prior_values, transform, unit, scale)
        # Nothing has printed, so the row is about the period *after* the
        # newest observation — see advance_period().
        ref_src = advance_period(newest, freq) if newest else ""

    # Only a genuine restatement is worth a column. When nothing was revised
    # the two renderings are identical and this stays empty ("--").
    revised_from = prior_previous if prior_previous and prior_previous != previous else ""

    series_id = spec["series"]
    return {
        "event": spec["event"],
        "category": spec.get("category", ""),
        "country": spec.get("country", DEFAULT_COUNTRY),
        "date": release_date,
        # FRED schedules are date-only — no time-of-day is published.
        "time": "",
        "reference_period": reference_period(ref_src, freq),
        "actual": actual,
        "forecast": "",
        "consensus": "",
        "previous": previous,
        "revised_from": revised_from,
        "sentiment": "",
        "symbol": series_id,
        "importance": int(spec.get("importance", 1)),
        "url": f"https://fred.stlouisfed.org/series/{series_id}",
        "chart_url": f"https://fredgraph.stlouisfed.org/graph/fredgraph.png?id={series_id}",
        "source": meta.get("release_name", "FRED"),
    }


def sort_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Soonest first; break ties with the louder release on top."""
    return sorted(events, key=lambda e: (e.get("date", "9999-99-99"), -int(e.get("importance", 0))))


# ── Network composition ───────────────────────────────────────────────────


def fetch_series_release(series_id: str) -> Dict:
    r = fred_get("series/release", {"series_id": series_id})
    if "error" in r:
        return r
    releases = r.get("releases") or []
    if not releases:
        return {"error": f"No release for series {series_id}", "error_code": "NO_RELEASE"}
    return {"id": releases[0].get("id"), "name": releases[0].get("name", "")}


def fetch_series_meta(series_id: str) -> Dict:
    r = fred_get("series", {"series_id": series_id})
    if "error" in r:
        return r
    items = r.get("seriess") or []
    if not items:
        return {"error": f"No metadata for series {series_id}", "error_code": "NO_SERIES"}
    s = items[0]
    return {
        "title": s.get("title", ""),
        "frequency_short": s.get("frequency_short", ""),
        "units_short": s.get("units_short", ""),
    }


def fetch_release_dates(release_id: int, today: date, ahead_days: int, back_days: int) -> Dict:
    """Scheduled dates around today, future ones included.

    `include_release_dates_with_no_data=true` is what makes future dates
    appear at all — a not-yet-published release has, by definition, no
    data attached, and FRED filters those out by default.
    """
    start = (today - timedelta(days=back_days)).isoformat()
    end = (today + timedelta(days=ahead_days)).isoformat()
    r = fred_get(
        "release/dates",
        {
            "release_id": release_id,
            "realtime_start": start,
            "realtime_end": end,
            "include_release_dates_with_no_data": "true",
            "sort_order": "asc",
            "limit": 1000,
        },
    )
    if "error" in r:
        return r
    return {"dates": [d.get("date", "") for d in r.get("release_dates", [])]}


def fetch_observations(series_id: str, today: Optional[date] = None) -> Dict:
    """Observations including every vintage (i.e. ALFRED, not just FRED).

    The wide realtime window is what makes `revised_from` possible: without
    it FRED collapses each observation to its current value and the fact
    that June payrolls were restated from 158,984 to 158,881 is invisible.

    Four years of history at up to a handful of vintages each fits well
    inside the row limit, and yoy only needs to reach 13 periods back.
    """
    today = today or date.today()
    r = fred_get(
        "series/observations",
        {
            "series_id": series_id,
            "realtime_start": "1776-07-04",  # FRED's own "beginning of time"
            "realtime_end": "9999-12-31",
            "observation_start": (today - timedelta(days=4 * 365)).isoformat(),
            "sort_order": "desc",
            "limit": 400,
        },
    )
    if "error" in r:
        return r
    return {"observations": r.get("observations", [])}


def split_vintages(observations: List[Dict[str, str]]):
    """Split an all-vintages response into current and pre-revision series.

    ALFRED returns one row per (observation date, vintage). Grouping by
    observation date and taking the newest vintage reproduces exactly what
    a plain FRED query returns; taking the second-newest reconstructs what
    the number looked like before its most recent restatement.

    Both are returned descending by observation date, the order every
    transform in this module expects.
    """
    by_date: Dict[str, List[Dict[str, str]]] = {}
    for o in observations:
        d = o.get("date", "")
        if not d:
            continue
        by_date.setdefault(d, []).append(o)

    current: List[Dict[str, str]] = []
    prior: List[Dict[str, str]] = []
    for d in sorted(by_date, reverse=True):
        vintages = sorted(by_date[d], key=lambda o: o.get("realtime_start", ""))
        current.append({"date": d, "value": vintages[-1].get("value", "")})
        # No second vintage means the figure has never been revised, so its
        # pre-revision value is itself.
        older = vintages[-2] if len(vintages) >= 2 else vintages[-1]
        prior.append({"date": d, "value": older.get("value", "")})
    return current, prior


def build_calendar(ahead_days: int = 30, back_days: int = 3, limit: int = 25) -> Dict:
    """Fetch and assemble the whole calendar.

    Fans out per series, then dedupes release-date lookups — Nonfarm
    Payrolls and the Unemployment Rate share the Employment Situation
    release, so without the cache we'd fetch the same schedule twice.
    """
    if not _api_key():
        return {
            "error": "FRED API key not configured. Set FRED_API_KEY.",
            "error_code": "MISSING_API_KEY",
            "events": [],
        }

    today = date.today()
    warnings: List[str] = []

    with ThreadPoolExecutor(max_workers=6) as pool:
        releases = list(pool.map(lambda s: fetch_series_release(s["series"]), TRACKED))
        metas = list(pool.map(lambda s: fetch_series_meta(s["series"]), TRACKED))
        observations = list(pool.map(lambda s: fetch_observations(s["series"]), TRACKED))

    # A key/auth/rate failure hits every series identically. Report it once
    # as the operation's error instead of 19 identical warnings.
    for r in releases:
        if r.get("error_code") in ("MISSING_API_KEY", "INVALID_API_KEY", "RATE_LIMITED"):
            return {"error": r["error"], "error_code": r["error_code"], "events": []}

    release_ids = {r["id"] for r in releases if "id" in r and r["id"] is not None}
    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = sorted(release_ids)
        schedules = dict(
            zip(ids, pool.map(lambda i: fetch_release_dates(i, today, ahead_days, back_days), ids))
        )

    events: List[Dict[str, Any]] = []
    for spec, rel, meta, obs in zip(TRACKED, releases, metas, observations):
        sid = spec["series"]
        if "error" in rel:
            warnings.append(f"{sid}: {rel['error']}")
            continue
        sched = schedules.get(rel["id"], {})
        if "error" in sched:
            warnings.append(f"{sid}: {sched['error']}")
            continue

        dates = sched.get("dates", [])
        if not dates:
            # FRED knows the release but publishes no schedule for it
            # (Existing Home Sales is one). Worth surfacing — otherwise the
            # row just vanishes and looks like a bug in this script.
            warnings.append(f"{sid}: no release schedule published by FRED")
            continue

        freq = meta.get("frequency_short", "") if "error" not in meta else ""
        if not is_event_cadence(freq, len(dates), ahead_days + back_days):
            warnings.append(
                f"{sid}: '{rel.get('name', '')}' publishes {len(dates)} times in the "
                f"window — a continuously-updated product, not a calendar event"
            )
            continue

        chosen = pick_release_date(dates, today, back_days)
        if not chosen:
            # Nothing scheduled in the window. Normal for an annual series;
            # not an error.
            continue
        if "error" in obs:
            warnings.append(f"{sid}: {obs['error']}")
            continue

        meta_ok = dict(meta) if "error" not in meta else {}
        meta_ok["release_name"] = rel.get("name", "")
        events.append(build_event(spec, meta_ok, obs.get("observations", []), chosen, today))

    events = sort_events(events)[:limit]
    out: Dict[str, Any] = {"events": events, "count": len(events), "source": "FRED"}
    if warnings:
        out["warnings"] = warnings
    return out


def discover(ahead_days: int = 30) -> Dict:
    """Every release FRED has scheduled in the window.

    Tuning aid: shows what is available so TRACKED can be widened against
    real data rather than guesswork.
    """
    today = date.today()
    r = fred_get(
        "releases/dates",
        {
            "realtime_start": today.isoformat(),
            "realtime_end": (today + timedelta(days=ahead_days)).isoformat(),
            "include_release_dates_with_no_data": "true",
            "sort_order": "asc",
            "limit": 1000,
        },
    )
    if "error" in r:
        return r
    rows = [
        {"date": d.get("date"), "release_id": d.get("release_id"), "name": d.get("release_name", "")}
        for d in r.get("release_dates", [])
    ]
    return {"count": len(rows), "releases": rows}


def verify() -> Dict:
    """Check every hardcoded series id against the live API.

    The point of this command: TRACKED is the only place this module
    asserts anything, so it is the only place that can be silently wrong.
    """
    if not _api_key():
        return {"error": "FRED API key not configured. Set FRED_API_KEY.",
                "error_code": "MISSING_API_KEY"}

    def check(spec: Dict[str, Any]) -> Dict[str, Any]:
        sid = spec["series"]
        meta = fetch_series_meta(sid)
        rel = fetch_series_release(sid)
        obs = fetch_observations(sid)
        ok = "error" not in meta and "error" not in rel and "error" not in obs
        row: Dict[str, Any] = {"series": sid, "event": spec["event"], "ok": ok}
        if ok:
            row.update(
                {
                    "fred_title": meta.get("title", ""),
                    "frequency": meta.get("frequency_short", ""),
                    "units": meta.get("units_short", ""),
                    "release": rel.get("name", ""),
                    "release_id": rel.get("id"),
                    "latest": (obs.get("observations") or [{}])[0].get("date", ""),
                    "sample": format_value(
                        [o.get("value", "") for o in obs.get("observations", [])
                         if o.get("value") not in (".", "", None)],
                        spec.get("transform", "level"),
                        spec.get("unit", ""),
                        float(spec.get("scale", 1.0)),
                    ),
                }
            )
        else:
            row["error"] = (meta.get("error") or rel.get("error") or obs.get("error"))
        return row

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(check, TRACKED))

    bad = [r for r in rows if not r["ok"]]
    return {"checked": len(rows), "failed": len(bad), "results": rows}


def main(args: Optional[List[str]] = None) -> None:
    if args is None:
        args = sys.argv[1:]

    command = args[0] if args else "calendar"

    if command == "calendar":
        ahead = int(args[1]) if len(args) > 1 else 30
        back = int(args[2]) if len(args) > 2 else 3
        limit = int(args[3]) if len(args) > 3 else 25
        result = build_calendar(ahead, back, limit)
    elif command == "discover":
        result = discover(int(args[1]) if len(args) > 1 else 30)
    elif command == "verify":
        result = verify()
    else:
        print(json.dumps({"error": f"Unknown command: {command}"}))
        sys.exit(1)

    print(json.dumps(result, indent=2))
    if "error" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
