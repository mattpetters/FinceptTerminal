#pragma once
// Headless end-to-end check for the economic calendar pipeline.
//
// Runs the whole path the app runs: FredCalendarService registers with
// DataHub, DataHub drives fred_calendar.py through PythonRunner, the payload
// is published on `econ:calendar:upcoming`, and a real EconomicCalendarWidget
// subscribes and paints it. Then it renders to a PNG.
//
// Rendering is the point. Two earlier column fixes in this codebase passed a
// hand-rolled metrics check and were still visibly truncated in the grab —
// the item delegate paints with the stylesheet's font, not the widget's
// QFont. Anything that claims text fits has to be checked against pixels.
//
// Requires FRED_API_KEY, from SecureStorage or the environment. Without one
// the script reports MISSING_API_KEY and this returns non-zero.
//
//   QT_QPA_PLATFORM=offscreen FINCEPT_SELFTEST_PNG_DIR=/tmp/cal \
//     ./FinceptTerminal --selftest-calendar

namespace fincept::services {

int run_calendar_selftest();

} // namespace fincept::services
