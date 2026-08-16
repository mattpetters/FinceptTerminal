#pragma once
// Headless render check for font-driven column scaling.
//
// Renders a real DataTable at several base font sizes and reports, per size,
// the resolved column widths and whether any cell text had to be elided.
// Catches the regression where text scales with the Font Size setting but the
// columns do not, so values render as "7785..." and headers as "SYMBO".
//
// Run: QT_QPA_PLATFORM=offscreen ./FinceptTerminal --selftest-column-scale
// Set FINCEPT_SELFTEST_PNG_DIR to also write a PNG per size for eyeballing.

namespace fincept::ui {
int run_column_scale_selftest();
}
