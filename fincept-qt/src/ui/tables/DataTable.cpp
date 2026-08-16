#include "ui/tables/DataTable.h"

#include "ui/theme/Theme.h"
#include <QEvent>
#include <QTimer>
#include <QFontMetrics>

#include <QHeaderView>

namespace fincept::ui {

namespace {
/// Uniform row height, applied once on the vertical header in the constructor
/// rather than per row. Kept in sync with the `height:" + fincept::ui::pxs(26) + "` item rule in the
/// stylesheet below.
constexpr int kRowHeightPx = 26;
} // namespace

DataTable::DataTable(QWidget* parent) : QTableWidget(parent) {
    setAlternatingRowColors(true);
    setSelectionBehavior(QAbstractItemView::SelectRows);
    setSelectionMode(QAbstractItemView::SingleSelection);
    setEditTriggers(QAbstractItemView::NoEditTriggers);
    setShowGrid(false);
    verticalHeader()->setVisible(false);
    // Row height is uniform, so set it once here rather than calling
    // setRowHeight() per row (each call triggers a geometry recalculation).
    // setSectionResizeMode(Fixed) also lets the view skip per-row height
    // queries entirely when laying out.
    verticalHeader()->setSectionResizeMode(QHeaderView::Fixed);
    verticalHeader()->setDefaultSectionSize(kRowHeightPx);
    horizontalHeader()->setStretchLastSection(true);
    horizontalHeader()->setDefaultAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    // NOTE: sorting is intentionally NOT enabled here.
    // Callers that need sorting (e.g. WatchlistScreen) opt in with
    // setSortingEnabled(true) after attaching numeric EditRole values.
    // Enabling it globally causes lexicographic sort on tables that only
    // use setText() — e.g. "$10" sorts before "$2", "100K" before "2M".
    setStyleSheet(QString("QTableWidget { background: %1; alternate-background-color: %2; "
                          "gridline-color: %3; border: none; }"
                          "QTableWidget::item { padding:" + fincept::ui::pxs(4) + " " + fincept::ui::pxs(8) + "; height:" + fincept::ui::pxs(26) + "; }"
                          "QTableWidget::item:selected { background: #111111; }")
                      .arg(colors::DARK(), colors::ROW_ALT(), colors::BORDER()));
}

void DataTable::set_headers(const QStringList& headers) {
    setColumnCount(headers.size());
    setHorizontalHeaderLabels(headers);
}

void DataTable::set_data(const QVector<QStringList>& rows) {
    // Size the model once, then fill. The previous form called add_row() per
    // row, and add_row() calls insertRow() — an O(n) model mutation that emits
    // rowsInserted every time, so the attached view ran a layout pass per row
    // and the whole fill was O(n²) in view work. This is the one shared table
    // abstraction in the codebase, so the pattern propagated by example.
    //
    // Bulk updates are also suppressed and re-enabled around the fill; without
    // it the viewport repaints on every setItem.
    const bool had_updates = updatesEnabled();
    setUpdatesEnabled(false);
    const bool was_sorting = isSortingEnabled();
    setSortingEnabled(false); // sorting during a fill reorders rows mid-insert

    setRowCount(rows.size());
    for (int r = 0; r < rows.size(); ++r) {
        const QStringList& row = rows[r];
        for (int c = 0; c < row.size() && c < columnCount(); ++c) {
            auto* item = new QTableWidgetItem(row[c]);
            item->setForeground(QColor(colors::WHITE()));
            setItem(r, c, item);
        }
    }

    setSortingEnabled(was_sorting);
    setUpdatesEnabled(had_updates);

    // Widths are configured before any data exists, so the content-aware pass
    // has to run again once there are rows to measure.
    fit_columns_to_font();
}

/// Appends a single row. Kept incremental for callers that genuinely add one
/// row at a time; prefer set_data() for a bulk fill — see the note there.
void DataTable::add_row(const QStringList& row) {
    int r = rowCount();
    insertRow(r);
    for (int c = 0; c < row.size() && c < columnCount(); ++c) {
        auto* item = new QTableWidgetItem(row[c]);
        item->setForeground(QColor(colors::WHITE()));
        setItem(r, c, item);
    }
    // Coalesced to one pass per event-loop turn: measuring every column on
    // every append would put back the O(n^2) view work set_data() removed.
    if (!refit_queued_) {
        refit_queued_ = true;
        QTimer::singleShot(0, this, [this]() {
            refit_queued_ = false;
            fit_columns_to_font();
        });
    }

    // Row height is a per-table constant, not a per-row property — it is set
    // once on the vertical header in the constructor. Calling setRowHeight()
    // here forced a geometry recalculation for every appended row.
}

void DataTable::clear_data() {
    setRowCount(0);
}

void DataTable::set_column_widths(const QVector<int>& widths) {
    design_widths_ = widths;
    fit_columns_to_font();
}

void DataTable::fit_columns_to_font() {
    if (design_widths_.isEmpty())
        return;

    // Ask Qt, do not model it. Two hand-rolled attempts measured with
    // QFontMetrics(font()) and then fontMetrics(); both under-reported and
    // declared columns wide enough while the render plainly elided. The item
    // delegate paints with the stylesheet's font, so only its own sizeHint is
    // guaranteed to agree with what appears on screen.
    resizeColumnsToContents();

    // Then enforce the design width as a floor, scaled to the base font, so
    // columns never collapse tighter than the layout was drawn for.
    for (int c = 0; c < columnCount(); ++c) {
        const int content = columnWidth(c);
        const int floor_w =
            (c < design_widths_.size()) ? fincept::ui::scaled_px(design_widths_.at(c)) : 0;
        setColumnWidth(c, qMax(content, floor_w));
    }
}

void DataTable::changeEvent(QEvent* e) {
    QTableWidget::changeEvent(e);
    // The app font changes globally when the user picks a new size in
    // Settings; without this the columns keep their previous widths.
    if (e->type() == QEvent::FontChange)
        fit_columns_to_font();
}

void DataTable::set_cell_color(int row, int col, const QString& color) {
    auto* it = item(row, col);
    if (it)
        it->setForeground(QColor(color));
}

void DataTable::set_cell_numeric(int row, int col, double value) {
    auto* it = item(row, col);
    if (it)
        it->setData(Qt::EditRole, value);
}

} // namespace fincept::ui
