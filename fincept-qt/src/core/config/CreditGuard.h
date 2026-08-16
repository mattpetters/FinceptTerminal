#pragma once
#include <QString>

namespace fincept {

/// Guard for Fincept API endpoints that spend the account's credit balance.
///
/// A handful of backend endpoints are metered — the Profile > Usage page bills
/// them per request (e.g. /macro/upcoming-events at ~0.7 CR, /news/analyze at
/// 10 CR). Several of those sit behind background producers on a TTL, so a
/// terminal left open drains the balance with no user action and nothing in
/// the UI indicating it.
///
/// Callers must consult allowed() before issuing a metered request. Default is
/// OFF: nothing spends credits unless it is switched on deliberately in
/// Settings.
class CreditGuard {
  public:
    /// Settings key backing the toggle.
    static const char* setting_key();

    /// True when metered endpoints may be called. Defaults to false.
    static bool allowed();

    /// Persist the toggle.
    static void set_allowed(bool on);

    /// Log a skipped call once per endpoint so the behaviour is observable
    /// rather than silent.
    static void log_skip(const QString& endpoint);
};

} // namespace fincept
