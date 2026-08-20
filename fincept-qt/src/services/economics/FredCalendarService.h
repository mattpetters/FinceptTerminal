#pragma once
// FredCalendarService — DataHub producer for the upcoming macro/economic
// events feed, sourced free from FRED instead of the metered vendor API.
//
// Topic: `econ:calendar:upcoming`. Payload: `QJsonArray` in the schema
// EconomicCalendarWidget parses. Interchangeable with MacroCalendarService,
// which publishes the identical shape from `api.fincept.in/macro/
// upcoming-events` at a cost of credits per refresh.
//
// Exactly one of the two registers at startup — see `source()`. Registering
// both would put two producers on one topic, and
// DataHub::rebuild_pattern_index() sorts by prefix length with no tiebreak,
// so which one won would be unspecified.
//
// The work happens in `scripts/fred_calendar.py`; this class is the hub
// adapter. PythonRunner injects FRED_API_KEY from SecureStorage, so the key
// never reaches argv.
//
// TTL: 30 min. Economic releases are scheduled days in advance and the
// values only move when one lands — the vendor producer's 5-minute TTL was
// a billing artefact, not a data requirement.

#include "datahub/Producer.h"

#include <QJsonArray>
#include <QObject>
#include <QString>
#include <QStringList>

namespace fincept::services {

class FredCalendarService : public QObject, public fincept::datahub::Producer {
    Q_OBJECT
  public:
    static FredCalendarService& instance();

    /// The topic both calendar producers publish on.
    static const char* topic();

    // ── Source selection ──────────────────────────────────────────────────
    // Which producer main() registers for `topic()`. Lives here rather than
    // in a config class of its own so the setting key has exactly one
    // definition; main.cpp and the Settings UI are the only readers.

    /// Setting key, for the Settings UI to bind against.
    static const char* source_setting_key();

    /// "fred" (default, free) or "fincept" (the metered vendor endpoint).
    /// Defaults to FRED: an unset key or a read failure must not select the
    /// source that bills credits.
    static QString source();
    static void set_source(const QString& value);

    /// True when the vendor endpoint is the configured source.
    static bool vendor_source_selected();

    /// Register with the hub + install the topic policy. Idempotent.
    void ensure_registered_with_hub();

    // ── fincept::datahub::Producer ────────────────────────────────────────
    QStringList topic_patterns() const override;
    void refresh(const QStringList& topics) override;
    int max_requests_per_sec() const override { return 1; }

  private:
    explicit FredCalendarService(QObject* parent = nullptr);
    Q_DISABLE_COPY(FredCalendarService)

    bool hub_registered_ = false;
    /// PythonRunner caps concurrency at 3 across every Python-backed
    /// feature. A calendar refresh that is still running must not queue
    /// another and starve the rest.
    bool in_flight_ = false;
};

} // namespace fincept::services
