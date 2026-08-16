#include "core/config/CreditGuard.h"

#include "core/logging/Logger.h"
#include "storage/repositories/SettingsRepository.h"

#include <QSet>

namespace fincept {

namespace {
constexpr const char* kKey = "api.allow_credit_spend";
} // namespace

const char* CreditGuard::setting_key() {
    return kKey;
}

bool CreditGuard::allowed() {
    // Default "false": a read failure or an unset key must not spend credits.
    const auto r = SettingsRepository::instance().get(QString::fromLatin1(kKey), "false");
    if (r.is_err())
        return false;
    return r.value().compare("true", Qt::CaseInsensitive) == 0;
}

void CreditGuard::set_allowed(bool on) {
    SettingsRepository::instance().set(QString::fromLatin1(kKey), on ? "true" : "false", "api");
}

void CreditGuard::log_skip(const QString& endpoint) {
    static QSet<QString> logged;
    if (logged.contains(endpoint))
        return;
    logged.insert(endpoint);
    LOG_INFO("CreditGuard", QString("Skipped %1 — it bills account credits and "
                                    "Settings > General > 'Allow credit-consuming API calls' is off")
                                .arg(endpoint));
}

} // namespace fincept
