#pragma once
// FinnhubEarningsService — DataHub producer for the upcoming *earnings*
// calendar, sourced free from Finnhub.
//
// Topic: `econ:calendar:earnings`. Payload: `QJsonArray` in the same schema
// FredCalendarService publishes on `econ:calendar:upcoming`, so the existing
// EconomicCalendarWidget renders it without modification.
//
// Why a sibling topic rather than a second source for the same one: these
// are different questions. "What macro data lands this week" and "who
// reports this week" belong side by side on a dashboard, not toggled
// between. One topic per question, one producer per topic.
//
// What this fills that FRED cannot: `consensus` (Finnhub's epsEstimate is a
// real sell-side + buy-side analyst consensus), `time` (bmo/amc release
// timing), and `sentiment` (a beat/miss verdict is only honest when there
// is a consensus to compare the actual against).
//
// Cost: $0 on Finnhub's free tier. Their only paid plan is $3,500/month and
// nothing here needs it. The free tier allows 60 calls/minute; the producer
// spends one call for the calendar plus one per ranked row.
//
// TTL: 30 min, matching the macro calendar — scheduled days ahead, and the
// numbers only move when a company reports.

#include "datahub/Producer.h"

#include <QJsonArray>
#include <QObject>
#include <QString>
#include <QStringList>

namespace fincept::services {

class FinnhubEarningsService : public QObject, public fincept::datahub::Producer {
    Q_OBJECT
  public:
    static FinnhubEarningsService& instance();

    /// Topic this producer owns.
    static const char* topic();

    void ensure_registered_with_hub();

    // ── fincept::datahub::Producer ────────────────────────────────────────
    QStringList topic_patterns() const override;
    void refresh(const QStringList& topics) override;
    int max_requests_per_sec() const override { return 1; }

  private:
    explicit FinnhubEarningsService(QObject* parent = nullptr);
    Q_DISABLE_COPY(FinnhubEarningsService)

    bool hub_registered_ = false;
    /// PythonRunner caps concurrency at 3 across every Python-backed
    /// feature; a refresh still running must not queue another.
    bool in_flight_ = false;
};

} // namespace fincept::services
