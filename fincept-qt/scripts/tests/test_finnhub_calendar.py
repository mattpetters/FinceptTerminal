"""Tests for the Finnhub earnings calendar producer.

No network — the fan-out test stubs `finnhub_calendar.finnhub_get`.

The schema test is load-bearing: it pins the emitted keys to the same set
`fred_calendar.py` emits, which is what lets both feed one widget.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import finnhub_calendar as fh  # noqa: E402

WIDGET_FIELDS = {
    "event", "category", "country", "date", "time", "reference_period",
    "actual", "forecast", "consensus", "previous", "revised_from",
    "sentiment", "symbol", "importance", "url", "chart_url",
}

# Real payload shape, copied from a live /calendar/earnings response.
ADBE = {"symbol": "ADBE", "date": "2026-09-10", "hour": "amc", "quarter": 3,
        "year": 2026, "epsEstimate": 6.1999, "epsActual": None,
        "revenueEstimate": 6822313594, "revenueActual": None}
NOCOV = {"symbol": "ADNH", "date": "2026-09-10", "hour": "", "quarter": 2,
         "year": 2026, "epsEstimate": None, "epsActual": None,
         "revenueEstimate": None, "revenueActual": None}


# ── formatting ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("v,expected", [
    (6.1999, "6.20"), (-0.5, "-0.50"), (0, "0.00"), (None, ""), ("bad", ""),
])
def test_format_eps(v, expected):
    assert fh.format_eps(v) == expected


def test_zero_eps_estimate_is_a_real_forecast_not_missing_data():
    # A company expected to break even genuinely has a 0.00 estimate.
    # Only None means "no analyst coverage".
    assert fh.format_eps(0) == "0.00"
    assert fh.format_eps(None) == ""


@pytest.mark.parametrize("v,expected", [
    (6822313594, "6.82B"), (118274030, "118.27M"), (5400, "5.40K"),
    (250, "250"), (None, ""),
])
def test_format_revenue(v, expected):
    assert fh.format_revenue(v) == expected


@pytest.mark.parametrize("rev,imp", [
    (50e9, 3),      # mega-cap quarter
    (6.82e9, 3),    # Adobe — a print the tech complex trades around
    (5e9, 3),       # exactly at the HIGH bar
    (1e9, 2),
    (500e6, 2),     # exactly at the MED bar
    (100e6, 1),
    (None, 1), ("bad", 1),
])
def test_importance_tiers(rev, imp):
    assert fh.importance_for(rev) == imp


@pytest.mark.parametrize("hour,expected", [
    ("bmo", "BMO"), ("amc", "AMC"), ("AMC", "AMC"),
    ("", ""), (None, ""), ("weird", ""),
])
def test_format_hour(hour, expected):
    assert fh.format_hour(hour) == expected


def test_timing_label_survives_the_widget_left5_truncation():
    # The date column appends this via time.left(5), assuming an HH:MM
    # clock. "Pre-Mkt" became "Pre-M" and then clipped.
    for code in ("bmo", "amc", "dmh"):
        label = fh.format_hour(code)
        assert len(label) <= 5 and label[:5] == label


@pytest.mark.parametrize("q,y,expected", [
    (3, 2026, "Q3 26"), (4, 2027, "Q4 27"), (1, 2000, "Q1 00"),
    (None, 2026, ""), (3, None, ""),
])
def test_reference_period(q, y, expected):
    assert fh.reference_period(q, y) == expected


# ── sentiment ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("actual,cons,expected", [
    (6.50, 6.20, "positive"),
    (5.90, 6.20, "negative"),
    (6.20, 6.20, "neutral"),   # in line is not a beat
    (None, 6.20, ""),          # not reported yet
    (6.50, None, ""),          # no consensus -> no verdict
])
def test_sentiment_needs_both_sides(actual, cons, expected):
    assert fh.sentiment_for(actual, cons) == expected


# ── ranking ───────────────────────────────────────────────────────────────


def test_rank_puts_soonest_first_then_largest():
    rows = [
        {"symbol": "SMALL", "date": "2026-09-01", "revenueEstimate": 50e6},
        {"symbol": "MEGA", "date": "2026-09-01", "revenueEstimate": 90e9},
        {"symbol": "EARLY", "date": "2026-08-25", "revenueEstimate": 10e6},
    ]
    assert [r["symbol"] for r in fh.rank_releases(rows, 10)] == ["EARLY", "MEGA", "SMALL"]


def test_rank_caps_the_universe():
    # ~450 rows come back for a three-week window, mostly uncovered
    # micro-caps; the panel must not drown in them.
    rows = [{"symbol": f"S{i}", "date": "2026-09-01", "revenueEstimate": i} for i in range(500)]
    assert len(fh.rank_releases(rows, 25)) == 25


def test_rank_survives_missing_dates():
    rows = [{"symbol": "A", "revenueEstimate": 1e9}, {"symbol": "B", "date": "2026-09-01"}]
    assert [r["symbol"] for r in fh.rank_releases(rows, 10)] == ["B", "A"]


# ── build_event ───────────────────────────────────────────────────────────


def test_build_event_emits_the_shared_widget_schema():
    ev = fh.build_event(ADBE)
    assert WIDGET_FIELDS.issubset(ev.keys()), WIDGET_FIELDS - set(ev.keys())


def test_build_event_fills_the_columns_fred_cannot():
    # The whole point: consensus and release timing are populated here,
    # where fred_calendar.py must leave them empty.
    ev = fh.build_event(ADBE)
    assert ev["consensus"] == "6.20"
    assert ev["time"] == "AMC"
    assert ev["reference_period"] == "Q3 26"
    assert ev["importance"] == 3


def test_build_event_reports_a_beat_once_the_number_lands():
    ev = fh.build_event({**ADBE, "epsActual": 6.50})
    assert ev["actual"] == "6.50"
    assert ev["sentiment"] == "positive"


def test_build_event_carries_previous_from_the_surprises_endpoint():
    ev = fh.build_event(ADBE, previous_eps=5.87)
    assert ev["previous"] == "5.87"


def test_build_event_importance_is_an_int():
    # The widget calls e["importance"].toInt(0); a JSON string yields 0 and
    # silently downgrades every row to "--".
    assert isinstance(fh.build_event(ADBE)["importance"], int)


def test_build_event_keeps_revenue_out_of_the_eps_columns():
    # ACT/CONS/PREV are EPS. Mixing revenue into them misprices the print.
    ev = fh.build_event(ADBE)
    assert "6.82B" in ev["category"]
    assert "B" not in ev["consensus"]


def test_build_event_handles_a_company_with_no_coverage():
    ev = fh.build_event(NOCOV)
    assert ev["consensus"] == ""
    assert ev["sentiment"] == ""
    assert ev["importance"] == 1
    assert WIDGET_FIELDS.issubset(ev.keys())


# ── build_earnings_calendar (stubbed transport) ───────────────────────────


class FakeFinnhub:
    def __init__(self, cal_error=None):
        self.calls = []
        self.cal_error = cal_error

    def __call__(self, endpoint, params):
        self.calls.append((endpoint, params))
        if endpoint == "calendar/earnings":
            if self.cal_error:
                return self.cal_error
            return {"earningsCalendar": [
                {**ADBE, "symbol": f"S{i}", "revenueEstimate": (i + 1) * 1e9}
                for i in range(40)
            ]}
        if endpoint == "stock/earnings":
            return {"data": [{"actual": 5.87, "estimate": 5.5}]}
        raise AssertionError(f"unexpected endpoint {endpoint}")


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")
    fake = FakeFinnhub()
    monkeypatch.setattr(fh, "finnhub_get", fake)
    return fake


def test_build_calendar_returns_widget_schema(stub):
    out = fh.build_earnings_calendar(limit=10)
    assert out["count"] == 10
    assert out["universe"] == 40
    for ev in out["events"]:
        assert WIDGET_FIELDS.issubset(ev.keys())


def test_build_calendar_enriches_previous_only_for_ranked_rows(stub):
    # One /stock/earnings call per surviving row — never per universe row,
    # which would blow the 60/min free limit instantly.
    fh.build_earnings_calendar(limit=5)
    assert len([c for c in stub.calls if c[0] == "stock/earnings"]) == 5


def test_build_calendar_can_skip_enrichment(stub):
    fh.build_earnings_calendar(limit=5, enrich=False)
    assert not [c for c in stub.calls if c[0] == "stock/earnings"]


def test_premium_403_is_reported_distinctly_from_a_bad_key(monkeypatch):
    # On the free tier 403 means "premium endpoint", not "bad key". Telling
    # someone their working key is invalid sends them to regenerate it.
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")
    monkeypatch.setattr(fh, "finnhub_get", FakeFinnhub(
        cal_error={"error": "premium", "error_code": "PREMIUM_REQUIRED"}))
    out = fh.build_earnings_calendar()
    assert out["error_code"] == "PREMIUM_REQUIRED"
    assert out["events"] == []


def test_no_key_reports_it_without_calling_out(monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    calls = []
    monkeypatch.setattr(fh, "finnhub_get", lambda e, p: calls.append(e))
    out = fh.build_earnings_calendar()
    assert out["error_code"] == "MISSING_API_KEY"
    assert calls == []


def test_output_is_json_serializable(stub):
    json.dumps(fh.build_earnings_calendar(limit=5))


def test_schema_matches_the_fred_calendar_exactly():
    # Both producers feed one widget; a drift here breaks the other panel.
    import fred_calendar as fc
    fred_ev = fc.build_event(
        {"series": "UNRATE", "event": "U", "category": "L", "importance": 3,
         "transform": "level", "unit": "%"},
        {"frequency_short": "M", "release_name": "R"},
        [{"date": "2026-07-01", "value": "4.2"}], "2026-09-04", fc.date.today())
    finnhub_ev = fh.build_event(ADBE)
    assert set(fred_ev) == set(finnhub_ev)


# ── previous EPS must not echo the actual ─────────────────────────────────


# Real /stock/earnings shape for LOW: the newest row IS the quarter that
# appears on the calendar, which is what made PREV duplicate ACT.
LOW_SURPRISES = [
    {"symbol": "LOW", "actual": 4.40, "estimate": 4.2878, "year": 2027, "quarter": 2},
    {"symbol": "LOW", "actual": 3.03, "estimate": 3.0023, "year": 2027, "quarter": 1},
    {"symbol": "LOW", "actual": 1.98, "estimate": 1.9634, "year": 2026, "quarter": 4},
]


def test_previous_skips_the_quarter_being_reported():
    # Lowe's showed "ACT 4.40 / PREV 4.40" before this: the surprises feed
    # is keyed by (year, quarter) and its newest row is the print itself.
    assert fh.previous_eps_from_surprises(LOW_SURPRISES, quarter=2, year=2027) == 3.03


def test_previous_uses_the_newest_actual_when_not_yet_reported():
    # A company that has not reported has no row for the target quarter, so
    # the newest actual genuinely is the previous one.
    assert fh.previous_eps_from_surprises(LOW_SURPRISES, quarter=3, year=2027) == 4.40


def test_previous_matches_on_identity_not_position():
    # Same quarter, out of order — position-based skipping would take 4.40.
    shuffled = [LOW_SURPRISES[1], LOW_SURPRISES[0], LOW_SURPRISES[2]]
    assert fh.previous_eps_from_surprises(shuffled, quarter=2, year=2027) == 3.03


def test_previous_ignores_quarters_with_no_reported_actual():
    rows = [{"actual": None, "year": 2027, "quarter": 1}] + LOW_SURPRISES
    assert fh.previous_eps_from_surprises(rows, quarter=2, year=2027) == 3.03


def test_previous_is_none_when_there_is_no_history():
    assert fh.previous_eps_from_surprises([], 2, 2027) is None
    assert fh.previous_eps_from_surprises(LOW_SURPRISES[:1], 2, 2027) is None


def test_previous_without_a_target_quarter_takes_the_newest():
    assert fh.previous_eps_from_surprises(LOW_SURPRISES, None, None) == 4.40


def test_reported_row_shows_actual_and_a_distinct_previous():
    ev = fh.build_event({**ADBE, "epsActual": 6.50},
                        previous_eps=fh.previous_eps_from_surprises(
                            [{"actual": 6.50, "year": 2026, "quarter": 3},
                             {"actual": 5.87, "year": 2026, "quarter": 2}],
                            quarter=3, year=2026))
    assert ev["actual"] == "6.50"
    assert ev["previous"] == "5.87"
    assert ev["actual"] != ev["previous"]
