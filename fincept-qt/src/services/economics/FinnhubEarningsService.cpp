#include "services/economics/FinnhubEarningsService.h"

#include "core/logging/Logger.h"
#include "datahub/DataHub.h"
#include "datahub/TopicPolicy.h"
#include "python/PythonRunner.h"

#include <QJsonDocument>
#include <QJsonObject>
#include <QPointer>

namespace fincept::services {

namespace {
// Prefixed because CMake's unity build concatenates this file with the
// sibling calendar services into one translation unit, where two anonymous
// namespaces both declaring `kEarnTopic` collide.
constexpr const char* kEarnTopic = "econ:calendar:earnings";
constexpr const char* kEarnScript = "finnhub_calendar.py";

// Finnhub's free earnings calendar covers roughly a month forward (US), so
// asking for more than that returns nothing extra. `back_days` keeps the
// prints from the last session on screen with their actuals and beat/miss.
constexpr const char* kEarnAheadDays = "21";
constexpr const char* kEarnBackDays = "1";
constexpr const char* kEarnLimit = "25";
} // namespace

FinnhubEarningsService& FinnhubEarningsService::instance() {
    static FinnhubEarningsService s;
    return s;
}

const char* FinnhubEarningsService::topic() {
    return kEarnTopic;
}

FinnhubEarningsService::FinnhubEarningsService(QObject* parent) : QObject(parent) {}

void FinnhubEarningsService::ensure_registered_with_hub() {
    if (hub_registered_)
        return;
    auto& hub = fincept::datahub::DataHub::instance();
    hub.register_producer(this);

    fincept::datahub::TopicPolicy policy;
    policy.ttl_ms = 30 * 60 * 1000;
    policy.min_interval_ms = 5 * 60 * 1000;
    // One calendar call plus one per ranked row, fanned out 6 at a time,
    // behind a possibly-cold Python interpreter.
    policy.refresh_timeout_ms = 90 * 1000;
    hub.set_policy(QString::fromLatin1(kEarnTopic), policy);

    hub_registered_ = true;
    LOG_INFO("FinnhubEarningsService",
             QString("Registered with DataHub (%1) — free Finnhub source").arg(QString::fromLatin1(kEarnTopic)));
}

QStringList FinnhubEarningsService::topic_patterns() const {
    return {QString::fromLatin1(kEarnTopic)};
}

void FinnhubEarningsService::refresh(const QStringList& topics) {
    if (!topics.contains(QString::fromLatin1(kEarnTopic)))
        return;

    if (in_flight_) {
        LOG_DEBUG("FinnhubEarningsService", "Refresh already running — skipping");
        return;
    }
    in_flight_ = true;

    QPointer<FinnhubEarningsService> self = this;
    python::PythonRunner::instance().run(
        QString::fromLatin1(kEarnScript),
        {QStringLiteral("calendar"), QString::fromLatin1(kEarnAheadDays), QString::fromLatin1(kEarnBackDays),
         QString::fromLatin1(kEarnLimit)},
        [self](python::PythonResult py) {
            if (!self)
                return;
            self->in_flight_ = false;

            auto& hub = fincept::datahub::DataHub::instance();
            const QString topic = QString::fromLatin1(kEarnTopic);

            if (!py.success) {
                // The script exits non-zero with {"error", "error_code"} and
                // distinguishes PREMIUM_REQUIRED from INVALID_API_KEY, so a
                // paywalled endpoint does not read as a broken key.
                const QString msg = py.error.isEmpty()
                                        ? QString("finnhub_calendar.py exited with code %1").arg(py.exit_code)
                                        : py.error;
                LOG_WARN("FinnhubEarningsService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            const QString json_str = python::extract_json(py.output);
            if (json_str.isEmpty()) {
                const QString msg = QStringLiteral("No JSON output from finnhub_calendar.py");
                LOG_WARN("FinnhubEarningsService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            QJsonParseError perr{};
            const auto doc = QJsonDocument::fromJson(json_str.toUtf8(), &perr);
            if (perr.error != QJsonParseError::NoError || !doc.isObject()) {
                const QString msg = QStringLiteral("Malformed earnings JSON: ") + perr.errorString();
                LOG_WARN("FinnhubEarningsService", msg);
                hub.publish_error(topic, msg);
                return;
            }

            const auto root = doc.object();
            const QJsonArray events = root.value(QStringLiteral("events")).toArray();
            LOG_INFO("FinnhubEarningsService", QString("Published %1 of %2 releases in the window")
                                                   .arg(events.size())
                                                   .arg(root.value(QStringLiteral("universe")).toInt()));
            hub.publish(topic, QVariant::fromValue(events));
        });
}

} // namespace fincept::services
