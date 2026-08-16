#include "ui/tables/ColumnScaleSelftest.h"

#include "ui/tables/DataTable.h"
#include "ui/theme/Theme.h"
#include "ui/theme/ThemeManager.h"

#include <QCoreApplication>
#include <QDir>
#include <QFontMetrics>
#include <QPixmap>
#include <QStringList>
#include <QTextStream>
#include <QVector>

namespace fincept::ui {
namespace {

// The exact headers, widths and sample values the dashboard's Global Indices
// widget uses, so this exercises the real path rather than a toy.
const QStringList kHeaders = {"SYMBOL", "PRICE", "CHG", "CHG%"};
const QVector<int> kWidths = {130, 100, 80, 70};
const QVector<QStringList> kRows = {
    {"S&P 500", "7785.76", "-13.23", "-0.17%"},
    {"DOW JONES", "53732.41", "-107.58", "-0.20%"},
    {"RUSSELL 2000", "3068.42", "+15.57", "+0.51%"},
    {"NIKKEI 225", "68713.80", "+405.20", "+0.59%"},
};

/// True when `text` does not fit `width` at the table's current font.
///
/// Uses QFontMetrics::elidedText — the same call the view makes — rather than
/// comparing advances against a guessed padding. An earlier version of this
/// check did the latter, under-estimated the padding, and reported PASS while
/// the rendered PNG plainly showed "-107...". Ask the toolkit, do not model it.
bool would_elide(const QFontMetrics& fm, const QString& text, int width) {
    // Matches the padding the styled item delegate reserves either side.
    const int avail = width - fincept::ui::scaled_px(12);
    return fm.elidedText(text, Qt::ElideRight, avail) != text;
}

} // namespace

int run_column_scale_selftest() {
    QTextStream out(stdout);
    const QString png_dir = qEnvironmentVariable("FINCEPT_SELFTEST_PNG_DIR");

    int failures = 0;
    for (int base : {12, 14, 18, 22}) {
        auto& tm = ThemeManager::instance();
        tm.apply_typography_and_density({}, base, "Default", {});

        DataTable table;
        table.set_headers(kHeaders);
        table.set_column_widths(kWidths);
        for (const auto& row : kRows)
            table.add_row(row);
        // add_row() coalesces the content-fitting pass onto the event loop so a
        // bulk append does not re-measure per row. Drain it here — without this
        // the test measures the pre-fit widths and happily reports PASS.
        QCoreApplication::processEvents();
        table.resize(600, 220);

        const QFontMetrics fm(table.font());
        QStringList widths;
        int elided = 0;
        for (int c = 0; c < kHeaders.size(); ++c) {
            const int w = table.columnWidth(c);
            widths << QString::number(w);
            if (would_elide(fm, kHeaders.at(c), w))
                ++elided;
            for (const auto& row : kRows)
                if (would_elide(fm, row.at(c), w))
                    ++elided;
        }

        const bool ok = (elided == 0);
        if (!ok)
            ++failures;
        // Diagnostic: what the widest cell in each column actually measures,
        // so a failure says *why* rather than just that it happened.
        QStringList need;
        for (int c = 0; c < kHeaders.size(); ++c) {
            int w = fm.horizontalAdvance(kHeaders.at(c));
            for (const auto& row : kRows)
                w = qMax(w, fm.horizontalAdvance(row.at(c)));
            need << QString::number(w);
        }
        out << QString("    widest-content=[%1]  (column must exceed this + padding)\n").arg(need.join(", "));

        out << QString("base=%1px  columns=[%2]  font=%3px  elided_cells=%4  %5\n")
                   .arg(base)
                   .arg(widths.join(", "))
                   .arg(fm.height())
                   .arg(elided)
                   .arg(ok ? "OK" : "FAIL — text does not fit its column");

        if (!png_dir.isEmpty()) {
            QDir().mkpath(png_dir);
            const QString path = QString("%1/columns-base-%2.png").arg(png_dir).arg(base);
            table.grab().save(path);
            out << "    wrote " << path << "\n";
        }
    }
    out << (failures ? QString("FAILED at %1 size(s)\n").arg(failures)
                     : QString("PASS — columns track the base font at every size\n"));
    out.flush();
    return failures ? 1 : 0;
}

} // namespace fincept::ui
