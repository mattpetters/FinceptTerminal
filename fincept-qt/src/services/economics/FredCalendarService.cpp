#include "services/economics/FredCalendarService.h"

#include "core/logging/Logger.h"
#include "datahub/DataHub.h"
#include "datahub/TopicPolicy.h"
#include "python/PythonRunner.h"
#include "storage/repositories/SettingsRepository.h"

#include <QJsonDocument>
#include <QJsonObject>
#include <QPointer>

namespace fincept::services {

namespace {
constexpr const char* kTopic = "econ:calendar:upcoming";
constexpr const char* kScript = "fred_calendar.py";

// Window the panel shows. `back_days` keeps a release that already printed
// on screen with its actual, which is what makes the top of the list useful
// on the morning after a CPI or payrolls print.
constexpr const char* kAheadDays = "30";
constexpr const char* kBackDays = "3";
constexpr const char* kLimit = "25";

constexpr const char* kSourceKey = "econ.calendar_source";
constexpr const char* kSourceFred = "fred";
constexpr const char* kSourceVendor = "fincept";
} // namespace

FredCalendarService& FredCalendarService::instance() {
    static FredCalendarService s;
    return s;
}

const char* FredCalendarService::topic() {
    return kTopic;
}

const char* FredCalendarService::source_setting_key() {
    return kSourceKey;
}

QString FredCalendarService::source() {
    // Default FRED. An unset key or a read failure must not silently select
    // the source that bills credits — same reasoning as CreditGuard.
    const auto r = SettingsRepository::instance().get(QString::fromLatin1(kSourceKey),
                                                     QString::fromLatin1(kSourceFred));
    if (r.is_err())
        return QString::fromLatin1(kSourceFred);
    const QString v = r.value().trimmed();
    return v.isEmpty() ? QString::fromLatin1(kSourceFred) : v;
}

void FredCalendarService::set_source(const QString& value) {
    SettingsRepository::instance().set(QString::fromLatin1(kSourceKey), value, "econ");
}

bool FredCalendarService::vendor_source_selected() {
    return source().compare(QLatin1String(kSourceVendor), Qt::CaseInsensitive) == 0;
}

FredCalendarService::FredCalendarService(QObject* parent) : QObject(parent) {}

void FredCalendarService::ensure_registered_with_hub() {
    if (hub_registered_)
        return;
    auto& hub = fincept::datahub::DataHub::instance();
    hub.register_producer(this);

    fincept::datahub::TopicPolicy policy;
    // 30 min. Release schedules are published days ahead and the numbers
    // only change when one lands. The vendor producer sat on 5 minutes
    // because each refresh was billable, not because the data moved.
    policy.ttl_ms = 30 * 60 * 1000;
    policy.min_interval_ms = 5 * 60 * 1000;
    // Up to 19 series x 3 FRED calls, fanned out 6 at a time, plus Python
    // process start. 30s is not enough on a cold interpreter.
    policy.refresh_timeout_ms = 90 * 1000;
    hub.set_policy(QString::fromLatin1(kTopic), policy);

    hub_registered_ = true;
    LOG_INFO("FredCalendarService", QString("Registered with DataHub (%1) — free FRED source")
                                        .arg(QString::fromLatin1(kTopic)));
}

QStringList FredCalendarService::topic_patterns() const {
    return {QString::fromLatin1(kTopic)};
}

void FredCalendarService::refresh(const QStringList& topics) {
    if (!topics.contains(QString::fromLatin1(kTopic)))
        return;

    if (in_flight_) {
        // PythonRunner queues rather than drops, and its concurrency cap is
        // 3 across every Python-backed feature. Letting calendar refreshes
        // stack would starve the rest of them.
        LOG_DEBUG("FredCalendarService", "Refresh already running — skipping");
        return;
    }
    in_flight_ = true;

    QPointer<FredCalendarService> self = this;
    python::PythonRunner::instance().run(
        QString::fromLatin1(kScript),
        {QStringLiteral("calendar"), QString::fromLatin1(kAheadDays), QString::fromLatin1(kBackDays),
         QString::fromLatin1(kLimit)},
        [self](python::PythonResult py) {
            if (!self)
                return;
            self->in_flight_ = false;

            auto& hub = fincept::datahub::DataHub::instance();
            const QString topic = QString::fromLatin1(kTopic);

            if (!py.success) {
                // The script exits non-zero and prints {"error", "error_code"}
                // for a missing/invalid key or a rate limit. PythonRunner's
                // expect_json check surfaces that envelope in py.error, so the
                // panel shows the real reason rather than a bare exit code.
                const QString msg =
                    py.error.isEmpty() ? QString("fred_calendar.py exited with code %1").arg(py.exit_code) : py.error;
                LOG_WARN("FredCalendarService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            const QString json_str = python::extract_json(py.output);
            if (json_str.isEmpty()) {
                const QString msg = QStringLiteral("No JSON output from fred_calendar.py");
                LOG_WARN("FredCalendarService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            QJsonParseError perr{};
            const auto doc = QJsonDocument::fromJson(json_str.toUtf8(), &perr);
            if (perr.error != QJsonParseError::NoError || !doc.isObject()) {
                const QString msg = QStringLiteral("Malformed calendar JSON: ") + perr.errorString();
                LOG_WARN("FredCalendarService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            const auto root = doc.object();
            const QJsonArray events = root.value(QStringLiteral("events")).toArray();

            // Per-series problems are non-fatal by design: a release with no
            // published schedule, or one that turns out to publish daily, is
            // dropped and reported rather than faked. Log them so a shrinking
            // calendar is diagnosable without re-running the script by hand.
            const auto warnings = root.value(QStringLiteral("warnings")).toArray();
            for (const auto& w : warnings)
                LOG_DEBUG("FredCalendarService", QStringLiteral("skipped — ") + w.toString());

            LOG_INFO("FredCalendarService", QString("Published %1 events (%2 skipped)")
                                                .arg(events.size())
                                                .arg(warnings.size()));
            hub.publish(topic, QVariant::fromValue(events));
        });
}

} // namespace fincept::services
