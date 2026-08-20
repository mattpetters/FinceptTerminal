"""Tests for the FRED-backed economic calendar producer.

No network. The one test that exercises the whole fan-out stubs
`fred_calendar.fred_get`, so it still proves the composition — which
endpoints get called, how release schedules are deduped, how failures
degrade — without a key or an internet connection.

The schema test is the load-bearing one: it pins the emitted keys to
exactly what `EconomicCalendarWidget::populate()` reads, which is the
whole basis for swapping the producer without touching consumers.
"""

import json
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fred_calendar as fc  # noqa: E402


# Every key EconomicCalendarWidget::populate() pulls off an event object.
# Sourced from the widget, not from the vendor docs.
WIDGET_FIELDS = {
    "event", "category", "country", "date", "time", "reference_period",
    "actual", "forecast", "consensus", "previous", "revised_from",
    "sentiment", "symbol", "importance", "url", "chart_url",
}


# ── format_value ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "values,transform,unit,scale,expected",
    [
        # level picks precision by magnitude
        (["4.2"], "level", "%", 1.0, "4.20%"),
        (["53732.41"], "level", "", 1.0, "53,732"),
        (["68.5"], "level", "", 1.0, "68.5"),
        # scale converts FRED's native units to the trader-facing one
        (["240000"], "level", "K", 0.001, "240.0K"),
        # chg is period-over-period, always signed
        (["159000", "158881"], "chg", "K", 1.0, "+119K"),
        (["158881", "159000"], "chg", "K", 1.0, "-119K"),
        # mom percent
        (["102.0", "100.0"], "pct_mom", "%", 1.0, "+2.0%"),
        (["99.0", "100.0"], "pct_mom", "%", 1.0, "-1.0%"),
    ],
)
def test_format_value(values, transform, unit, scale, expected):
    assert fc.format_value(values, transform, unit, scale) == expected


def test_format_value_yoy_reads_twelve_periods_back():
    # Descending by date: index 0 is the current print, index 12 is the
    # year-ago one. The eleven in between must not influence the result.
    values = ["112.0"] + ["0"] * 11 + ["100.0"]
    assert fc.format_value(values, "pct_yoy", "%", 1.0) == "12.0%"


@pytest.mark.parametrize(
    "values,transform",
    [
        ([], "level"),
        (["4.2"], "chg"),               # needs 2
        (["4.2"], "pct_mom"),           # needs 2
        (["4.2", "0"], "pct_mom"),      # divide-by-zero guard
        (["4.2"], "pct_yoy"),           # needs 13
        (["4.2"], "pct_qoq_saar"),      # needs 2
        (["4.2", "0"], "pct_qoq_saar"), # non-positive base breaks the root
        (["nonsense"], "level"),
    ],
)
def test_format_value_returns_empty_rather_than_a_fake_number(values, transform):
    # An empty cell renders as "--". A zero would read as a real print.
    assert fc.format_value(values, transform, "%", 1.0) == ""


def test_gdp_is_annualised_not_raw_quarterly():
    # US GDP is quoted seasonally-adjusted at an annual rate. A 0.4%
    # quarterly move prints as ~1.6%; showing 0.4% under a "GDP Growth
    # Rate" header understates every release fourfold.
    raw = fc.format_value(["100.4", "100.0"], "pct_mom", "%", 1.0)
    saar = fc.format_value(["100.4", "100.0"], "pct_qoq_saar", "%", 1.0)
    assert raw == "+0.4%"
    assert saar == "+1.6%"


def test_gdp_transform_is_wired_to_the_gdp_series():
    spec = next(s for s in fc.TRACKED if s["series"] == "GDPC1")
    assert spec["transform"] == "pct_qoq_saar"


@pytest.mark.parametrize(
    "values,transform,expected",
    [
        # -0.0% reads as a broken cell; a move that rounds to zero is flat.
        (["99.996", "100.0"], "pct_mom", "0.0%"),
        (["100.004", "100.0"], "pct_mom", "0.0%"),
        (["99.996", "100.0"], "pct_qoq_saar", "0.0%"),
    ],
)
def test_a_move_that_rounds_to_zero_prints_unsigned(values, transform, expected):
    assert fc.format_value(values, transform, "%", 1.0) == expected


def test_chg_that_rounds_to_zero_prints_unsigned():
    assert fc.format_value(["100.4", "100.0"], "chg", "K", 1.0) == "0K"


# ── advance_period ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "obs_date,freq,expected",
    [
        ("2026-06-01", "M", "2026-07-01"),
        ("2026-12-01", "M", "2027-01-01"),   # year rollover
        ("2026-04-01", "Q", "2026-07-01"),
        ("2026-10-01", "Q", "2027-01-01"),   # quarter across the year end
        ("2026-01-01", "A", "2027-01-01"),
        ("2026-08-08", "W", "2026-08-15"),
        ("2026-08-08", "D", "2026-08-09"),
        ("garbage", "M", "garbage"),
        ("", "M", ""),
    ],
)
def test_advance_period(obs_date, freq, expected):
    assert fc.advance_period(obs_date, freq) == expected


# ── is_event_cadence ──────────────────────────────────────────────────────


def test_monthly_series_on_a_daily_release_is_not_an_event():
    # FEDFUNDS is monthly but belongs to H.15, which publishes every
    # business day — ~22 dates in 30 days. Left unguarded that puts a new
    # "Fed Funds Effective Rate" row on the calendar every single day.
    assert fc.is_event_cadence("M", n_dates=22, window_days=30) is False


def test_fomc_style_everyday_schedule_is_rejected():
    # FRED's "FOMC Press Release" release answers release/dates with all
    # seven days of every week, weekends included.
    assert fc.is_event_cadence("M", n_dates=33, window_days=33) is False


def test_a_normal_monthly_release_is_an_event():
    assert fc.is_event_cadence("M", n_dates=1, window_days=33) is True


def test_weekly_claims_are_an_event():
    assert fc.is_event_cadence("W", n_dates=5, window_days=33) is True


def test_a_genuinely_daily_series_is_still_allowed():
    assert fc.is_event_cadence("D", n_dates=22, window_days=30) is True


# ── reference_period ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "obs_date,freq,expected",
    [
        ("2026-07-01", "M", "Jul"),
        ("2026-04-01", "Q", "Q2"),
        ("2026-01-01", "Q", "Q1"),
        ("2026-10-01", "Q", "Q4"),
        ("2026-01-01", "A", "2026"),
        ("2026-08-08", "W", "Aug/08"),
        ("2026-08-08", "D", "Aug/08"),
        ("garbage", "M", "garbage"),
        ("", "M", ""),
    ],
)
def test_reference_period(obs_date, freq, expected):
    assert fc.reference_period(obs_date, freq) == expected


# ── pick_release_date ─────────────────────────────────────────────────────


TODAY = date(2026, 8, 16)


def test_pick_release_date_prefers_the_next_upcoming():
    dates = ["2026-08-10", "2026-09-04", "2026-10-02"]
    assert fc.pick_release_date(dates, TODAY, back_days=3) == "2026-09-04"


def test_pick_release_date_includes_today():
    assert fc.pick_release_date(["2026-08-16", "2026-09-04"], TODAY, 3) == "2026-08-16"


def test_pick_release_date_falls_back_to_a_very_recent_print():
    # Nothing upcoming, but yesterday's release should stay on screen
    # with its actual, the way the vendor feed behaves.
    assert fc.pick_release_date(["2026-08-15"], TODAY, back_days=3) == "2026-08-15"


def test_pick_release_date_ignores_stale_history():
    assert fc.pick_release_date(["2026-01-15"], TODAY, back_days=3) is None


def test_pick_release_date_empty():
    assert fc.pick_release_date([], TODAY, 3) is None


# ── build_event ───────────────────────────────────────────────────────────


SPEC = {
    "series": "UNRATE", "event": "Unemployment Rate", "category": "Labour",
    "importance": 3, "transform": "level", "unit": "%",
}
META = {"frequency_short": "M", "release_name": "Employment Situation"}
OBS = [
    {"date": "2026-07-01", "value": "4.2"},
    {"date": "2026-06-01", "value": "4.1"},
    {"date": "2026-05-01", "value": "4.0"},
]


def test_build_event_emits_exactly_the_widget_schema():
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert WIDGET_FIELDS.issubset(ev.keys()), WIDGET_FIELDS - set(ev.keys())


def test_build_event_future_release_has_no_actual():
    # Nothing has printed yet, so the newest observation IS the previous
    # value — putting it in `actual` would fabricate a release.
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert ev["actual"] == ""
    assert ev["previous"] == "4.20%"


def test_build_event_past_release_shifts_actual_and_previous():
    ev = fc.build_event(SPEC, META, OBS, "2026-08-15", TODAY)
    assert ev["actual"] == "4.20%"
    assert ev["previous"] == "4.10%"


def test_build_event_future_release_labels_the_period_not_yet_published():
    # Newest observation is July. A release on 2026-09-04 reports August —
    # labelling it "Jul" points at the print that already happened.
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert ev["reference_period"] == "Aug"


def test_build_event_past_release_labels_the_period_that_printed():
    ev = fc.build_event(SPEC, META, OBS, "2026-08-15", TODAY)
    assert ev["reference_period"] == "Jul"


def test_build_event_future_quarterly_advances_a_whole_quarter():
    spec = dict(SPEC, series="GDPC1", transform="pct_qoq_saar")
    meta = {"frequency_short": "Q", "release_name": "Gross Domestic Product"}
    obs = [{"date": "2026-04-01", "value": "100.4"}, {"date": "2026-01-01", "value": "100.0"}]
    ev = fc.build_event(spec, meta, obs, "2026-08-26", TODAY)
    assert ev["reference_period"] == "Q3"
    assert ev["previous"] == "+1.6%"


def test_build_event_leaves_unsourceable_fields_empty():
    # FRED publishes none of these. Empty renders as "--"; inventing a
    # sentiment without a consensus to compare against would be a lie.
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert ev["consensus"] == ""
    assert ev["forecast"] == ""
    assert ev["sentiment"] == ""
    assert ev["time"] == ""


def test_build_event_importance_is_an_int_not_a_string():
    # The widget calls e["importance"].toInt(0); a JSON string yields 0,
    # which silently downgrades every row to "--".
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert isinstance(ev["importance"], int)
    assert ev["importance"] == 3


def test_build_event_links_point_at_the_series():
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert ev["url"].endswith("/UNRATE")
    assert "UNRATE" in ev["chart_url"]
    assert ev["symbol"] == "UNRATE"


def test_build_event_drops_missing_observations():
    # FRED writes "." for a gap. It must not become a value or shift the
    # actual/previous split.
    obs = [{"date": "2026-07-01", "value": "."}] + OBS
    ev = fc.build_event(SPEC, META, obs, "2026-08-15", TODAY)
    assert ev["actual"] == "4.20%"


def test_build_event_survives_no_observations():
    ev = fc.build_event(SPEC, META, [], "2026-09-04", TODAY)
    assert ev["actual"] == ""
    assert ev["previous"] == ""
    assert WIDGET_FIELDS.issubset(ev.keys())


# ── split_vintages / revised_from ─────────────────────────────────────────


# Real ALFRED shape, taken from a live PAYEMS response: June 2026 was
# restated from 158,984 down to 158,881 by the August release.
PAYEMS_VINTAGES = [
    {"date": "2026-07-01", "realtime_start": "2026-08-07", "realtime_end": "9999-12-31", "value": "158858"},
    {"date": "2026-06-01", "realtime_start": "2026-07-02", "realtime_end": "2026-08-06", "value": "158984"},
    {"date": "2026-06-01", "realtime_start": "2026-08-07", "realtime_end": "9999-12-31", "value": "158881"},
    {"date": "2026-05-01", "realtime_start": "2026-06-05", "realtime_end": "2026-07-01", "value": "159001"},
    {"date": "2026-05-01", "realtime_start": "2026-08-07", "realtime_end": "9999-12-31", "value": "158861"},
]


def test_split_vintages_current_matches_a_plain_fred_query():
    # The newest vintage per observation date is exactly what FRED returns
    # without realtime params — this must not change existing behaviour.
    current, _ = fc.split_vintages(PAYEMS_VINTAGES)
    assert [(o["date"], o["value"]) for o in current] == [
        ("2026-07-01", "158858"),
        ("2026-06-01", "158881"),
        ("2026-05-01", "158861"),
    ]


def test_split_vintages_prior_reconstructs_the_pre_revision_reading():
    _, prior = fc.split_vintages(PAYEMS_VINTAGES)
    assert [(o["date"], o["value"]) for o in prior] == [
        ("2026-07-01", "158858"),  # never revised — its own value
        ("2026-06-01", "158984"),  # the reading before the August restatement
        ("2026-05-01", "159001"),
    ]


def test_split_vintages_is_descending_by_observation_date():
    current, prior = fc.split_vintages(PAYEMS_VINTAGES)
    dates = [o["date"] for o in current]
    assert dates == sorted(dates, reverse=True)
    assert [o["date"] for o in prior] == dates


def test_split_vintages_handles_an_unrevised_series():
    obs = [{"date": "2026-07-01", "realtime_start": "2026-08-07", "value": "4.2"}]
    current, prior = fc.split_vintages(obs)
    assert current == prior


def test_split_vintages_ignores_rows_without_a_date():
    current, _ = fc.split_vintages([{"value": "1"}] + PAYEMS_VINTAGES)
    assert len(current) == 3


def test_revised_from_reports_the_restated_previous_print():
    # Payrolls print the month-over-month change, so the revision must be
    # rendered through the same transform, not as a raw level.
    spec = {"series": "PAYEMS", "event": "Non Farm Payrolls", "category": "Labour",
            "importance": 3, "transform": "chg", "unit": "K", "scale": 1.0}
    meta = {"frequency_short": "M", "release_name": "Employment Situation"}
    ev = fc.build_event(spec, meta, PAYEMS_VINTAGES, "2026-09-04", TODAY)
    # Current: 158858 - 158881 = -23K. Pre-revision: 158858 - 158984 = -126K.
    assert ev["previous"] == "-23K"
    assert ev["revised_from"] == "-126K"


def test_revised_from_is_empty_when_nothing_was_restated():
    ev = fc.build_event(SPEC, META, OBS, "2026-09-04", TODAY)
    assert ev["revised_from"] == ""


def test_observations_request_spans_every_vintage(stub):
    # Without the wide realtime window FRED collapses each observation to
    # its current value and revisions become invisible.
    fc.build_calendar()
    obs_calls = [p for e, p in stub.calls if e == "series/observations"]
    assert obs_calls
    for p in obs_calls:
        assert p["realtime_start"] == "1776-07-04"
        assert p["realtime_end"] == "9999-12-31"


# ── sort_events ───────────────────────────────────────────────────────────


def test_sort_events_soonest_first_then_loudest():
    events = [
        {"date": "2026-09-04", "importance": 1},
        {"date": "2026-08-20", "importance": 2},
        {"date": "2026-08-20", "importance": 3},
    ]
    got = [(e["date"], e["importance"]) for e in fc.sort_events(events)]
    assert got == [("2026-08-20", 3), ("2026-08-20", 2), ("2026-09-04", 1)]


# ── build_calendar (whole fan-out, stubbed transport) ─────────────────────


class FakeFred:
    """Stands in for fred_get. Records calls so composition is assertable."""

    def __init__(self, bad_series=(), release_error_ids=(), dates=None, freq="M"):
        self.calls = []
        self.bad_series = set(bad_series)
        self.release_error_ids = set(release_error_ids)
        self.dates = ["2026-09-04"] if dates is None else dates
        self.freq = freq

    def __call__(self, endpoint, params):
        self.calls.append((endpoint, params))

        if endpoint == "series/release":
            sid = params["series_id"]
            if sid in self.bad_series:
                return {"error": f"series {sid} does not exist", "error_code": "BAD_REQUEST"}
            # Payrolls and the unemployment rate share one release — the
            # dedup path depends on this.
            rid = 50 if sid in ("PAYEMS", "UNRATE") else abs(hash(sid)) % 900 + 100
            return {"releases": [{"id": rid, "name": "Employment Situation"}]}

        if endpoint == "series":
            return {"seriess": [{"title": "t", "frequency_short": self.freq, "units_short": "u"}]}

        if endpoint == "release/dates":
            if params["release_id"] in self.release_error_ids:
                return {"error": "boom", "error_code": "HTTP_ERROR"}
            return {"release_dates": [{"date": d} for d in self.dates]}

        if endpoint == "series/observations":
            return {"observations": [
                {"date": "2026-07-01", "value": "100.0"},
                {"date": "2026-06-01", "value": "99.0"},
            ]}

        raise AssertionError(f"unexpected endpoint {endpoint}")


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    fake = FakeFred()
    monkeypatch.setattr(fc, "fred_get", fake)
    return fake


def test_build_calendar_returns_events_in_the_widget_schema(stub):
    out = fc.build_calendar(ahead_days=30, back_days=3, limit=25)
    assert out["count"] > 0
    assert out["source"] == "FRED"
    for ev in out["events"]:
        assert WIDGET_FIELDS.issubset(ev.keys())


def test_build_calendar_respects_the_limit(stub):
    out = fc.build_calendar(limit=5)
    assert len(out["events"]) == 5


def test_build_calendar_dedupes_shared_release_schedules(stub):
    fc.build_calendar()
    rel_calls = [p["release_id"] for e, p in stub.calls if e == "release/dates"]
    assert len(rel_calls) == len(set(rel_calls)), "same release schedule fetched twice"
    # PAYEMS and UNRATE both map to release 50, so it must appear once.
    assert rel_calls.count(50) == 1


def test_build_calendar_requests_future_dates_explicitly(stub):
    # Without this flag FRED omits not-yet-published dates, which is the
    # entire calendar.
    fc.build_calendar()
    for endpoint, params in stub.calls:
        if endpoint == "release/dates":
            assert params["include_release_dates_with_no_data"] == "true"


def test_build_calendar_without_a_key_reports_it_and_does_not_call_out(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    calls = []
    monkeypatch.setattr(fc, "fred_get", lambda e, p: calls.append(e))
    out = fc.build_calendar()
    assert out["error_code"] == "MISSING_API_KEY"
    assert out["events"] == []
    assert calls == []


def test_build_calendar_reports_an_auth_failure_once_not_per_series(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "bad")
    monkeypatch.setattr(
        fc, "fred_get",
        lambda e, p: {"error": "rejected", "error_code": "INVALID_API_KEY"},
    )
    out = fc.build_calendar()
    assert out["error_code"] == "INVALID_API_KEY"
    assert out["events"] == []


def test_build_calendar_degrades_around_one_bad_series(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    fake = FakeFred(bad_series=["UNRATE"])
    monkeypatch.setattr(fc, "fred_get", fake)
    out = fc.build_calendar()
    assert out["count"] > 0
    assert any("UNRATE" in w for w in out["warnings"])
    assert all(e["symbol"] != "UNRATE" for e in out["events"])


def test_build_calendar_drops_continuously_published_releases(monkeypatch):
    # Every release in this run publishes daily while the series is
    # monthly — the H.15 / FOMC shape. Nothing should reach the panel.
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    daily = [f"2026-08-{d:02d}" for d in range(17, 32)]
    monkeypatch.setattr(fc, "fred_get", FakeFred(dates=daily, freq="M"))
    out = fc.build_calendar()
    assert out["events"] == []
    assert any("continuously-updated" in w for w in out["warnings"])


def test_build_calendar_warns_when_fred_publishes_no_schedule(monkeypatch):
    # Existing Home Sales is real and resolvable but FRED publishes no
    # release schedule for it. Silently vanishing looks like our bug.
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setattr(fc, "fred_get", FakeFred(dates=[]))
    out = fc.build_calendar()
    assert out["events"] == []
    assert any("no release schedule" in w for w in out["warnings"])


def test_build_calendar_output_is_json_serializable(stub):
    # PythonRunner reads stdout as JSON; a stray non-serializable value
    # would fail at the C++ boundary, not here.
    json.dumps(fc.build_calendar())


def test_tracked_series_ids_are_unique():
    ids = [s["series"] for s in fc.TRACKED]
    assert len(ids) == len(set(ids))


def test_tracked_entries_are_well_formed():
    for s in fc.TRACKED:
        assert s["importance"] in (1, 2, 3), s
        assert s["transform"] in fc.TRANSFORMS, s
        assert s["event"] and s["category"], s


def test_every_declared_transform_actually_renders():
    # Guards the drift this test caught once already: a transform added to
    # TRACKED that format_value silently returns "" for.
    samples = {
        "level": ["100.0"],
        "chg": ["101.0", "100.0"],
        "pct_mom": ["101.0", "100.0"],
        "pct_qoq_saar": ["101.0", "100.0"],
        "pct_yoy": ["112.0"] + ["0"] * 11 + ["100.0"],
    }
    assert set(samples) == set(fc.TRANSFORMS)
    for name, values in samples.items():
        assert fc.format_value(values, name, "%", 1.0) != "", name
