#include "services/economics/CalendarSelftest.h"

#include "datahub/DataHub.h"
#include "screens/dashboard/widgets/EconomicCalendarWidget.h"
#include "services/economics/FinnhubEarningsService.h"
#include "services/economics/FredCalendarService.h"

#include <QCoreApplication>
#include <QDir>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFontMetrics>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QObject>
#include <QSet>
#include <QStringList>
#include <QTextStream>
#include <QTimer>

namespace fincept::services {
namespace {

// Every key EconomicCalendarWidget::populate() reads off an event object.
// Sourced from the widget, not from any vendor's documentation — this is
// what makes the producer swap safe.
const QStringList kRequiredFields = {
    "event",   "category",    "country",  "date",     "time",       "reference_period",
    "actual",  "forecast",    "consensus", "previous", "revised_from",
    "sentiment", "symbol",    "importance", "url",     "chart_url",
};

/// Labels sized with setFixedWidth clip rather than elide, so a value wider
/// than its column is silently cut — "-107.58" renders as "-107.5". Compare
/// the advance against the width the label actually has.
bool clips(const QLabel* lbl) {
    if (lbl->text().isEmpty())
        return false;
    // setFixedWidth pins both bounds; anything else is free to grow.
    if (lbl->minimumWidth() != lbl->maximumWidth())
        return false;
    return lbl->fontMetrics().horizontalAdvance(lbl->text()) > lbl->width();
}

} // namespace

int run_calendar_selftest() {
    QTextStream out(stdout);
    const QString png_dir = qEnvironmentVariable("FINCEPT_SELFTEST_PNG_DIR");
    const QString topic = QString::fromLatin1(FredCalendarService::topic());

    out << "source setting  : " << FredCalendarService::source() << "\n";
    out << "topic           : " << topic << "\n";

    // Round-trip the source setting the Settings combo writes to, then put
    // it back. main() picks the producer from this, so a silent read/write
    // failure here would quietly re-enable the metered endpoint.
    int failures = 0;
    {
        const QString original = FredCalendarService::source();

        FredCalendarService::set_source(QStringLiteral("fincept"));
        if (!FredCalendarService::vendor_source_selected()) {
            out << "FAILED — source setting did not round-trip to \"fincept\"\n";
            ++failures;
        }
        FredCalendarService::set_source(QStringLiteral("fred"));
        if (FredCalendarService::vendor_source_selected()) {
            out << "FAILED — source setting did not round-trip back to \"fred\"\n";
            ++failures;
        }
        // An empty or unwritten value must resolve to the free source, not
        // the billed one — same default-safe rule as CreditGuard.
        FredCalendarService::set_source(QString());
        if (FredCalendarService::source() != QLatin1String("fred")) {
            out << "FAILED — an empty source setting does not fall back to FRED\n";
            ++failures;
        }

        FredCalendarService::set_source(original);
    }

    auto& hub = datahub::DataHub::instance();
    FredCalendarService::instance().ensure_registered_with_hub();
    FinnhubEarningsService::instance().ensure_registered_with_hub();

    // The widget subscribes on show(), exactly as it does on the dashboard.
    screens::widgets::EconomicCalendarWidget widget;
    widget.resize(760, 420);
    widget.show();

    QJsonArray events;
    QString error;
    QObject owner;

    QEventLoop loop;
    hub.subscribe(&owner, topic, [&](const QVariant& v) {
        if (v.canConvert<QJsonArray>())
            events = v.value<QJsonArray>();
        loop.quit();
    });
    hub.subscribe_errors(&owner, topic, [&](const QString& e) {
        error = e;
        loop.quit();
    });

    QElapsedTimer clock;
    clock.start();
    hub.request(topic, /*force=*/true);

    // 19 series x 3 FRED calls behind a cold Python interpreter. The hub's
    // own refresh_timeout_ms is 90s; give the loop a little more so a
    // producer timeout surfaces as its own error rather than as ours.
    QTimer::singleShot(100 * 1000, &loop, &QEventLoop::quit);
    loop.exec();

    const qint64 elapsed = clock.elapsed();
    out << "fetch           : " << elapsed << " ms\n";

    if (!error.isEmpty()) {
        out << "FAILED — producer error: " << error << "\n";
        out.flush();
        return 1;
    }
    if (events.isEmpty()) {
        out << "FAILED — no events published within the timeout\n";
        out.flush();
        return 1;
    }

    // ── Schema ────────────────────────────────────────────────────────────
    QSet<QString> missing;
    int bad_importance = 0;
    for (const auto& v : events) {
        const auto e = v.toObject();
        for (const auto& f : kRequiredFields)
            if (!e.contains(f))
                missing.insert(f);
        // The widget calls e["importance"].toInt(0); a JSON *string* yields
        // 0, which silently downgrades every row's severity to "--".
        if (!e.value(QStringLiteral("importance")).isDouble())
            ++bad_importance;
    }
    if (!missing.isEmpty()) {
        QStringList sorted(missing.begin(), missing.end());
        sorted.sort();
        out << "FAILED — events missing widget fields: " << sorted.join(", ") << "\n";
        ++failures;
    }
    if (bad_importance > 0) {
        out << "FAILED — " << bad_importance << " event(s) carry a non-numeric importance\n";
        ++failures;
    }

    // ── Render ────────────────────────────────────────────────────────────
    // Drain the widget's populate(), which runs off the hub callback, and
    // then let the frame settle. BaseWidget::set_loading(false) hides the
    // overlay through LoadingOverlay::finish() -> fade_out_and_hide(), a
    // QPropertyAnimation — a single processEvents() grabs mid-fade and the
    // PNG comes out with "LOADING." painted across the populated table.
    // Timer-driven work needs wall-clock, not just a queue flush.
    {
        QEventLoop settle;
        QTimer::singleShot(600, &settle, &QEventLoop::quit);
        settle.exec();
    }

    const auto labels = widget.findChildren<QLabel*>();
    QStringList clipped;
    for (const auto* lbl : labels)
        if (clips(lbl))
            clipped << QString("\"%1\" (%2px in %3px)")
                           .arg(lbl->text())
                           .arg(lbl->fontMetrics().horizontalAdvance(lbl->text()))
                           .arg(lbl->width());

    int revised = 0;
    for (const auto& v : events)
        if (!v.toObject().value(QStringLiteral("revised_from")).toString().isEmpty())
            ++revised;

    out << "events          : " << events.size() << "\n";
    out << "labels rendered : " << labels.size() << "\n";
    out << "with a revision : " << revised << "  (ALFRED vintages; shown in the row tooltip)\n";

    // A populated calendar paints roughly nine labels per row plus a header
    // row. Far fewer means the widget showed a status message ("No events
    // available") instead of the table, which the schema check alone would
    // not catch.
    if (labels.size() < events.size() * 4) {
        out << "FAILED — widget rendered " << labels.size()
            << " labels for " << events.size() << " events; it is showing a status message, not the table\n";
        ++failures;
    }

    if (!clipped.isEmpty()) {
        out << "FAILED — " << clipped.size() << " fixed-width cell(s) clip their text:\n";
        for (const auto& c : clipped)
            out << "    " << c << "\n";
        ++failures;
    }

    // First few rows, so a human reading CI output can sanity-check the
    // numbers against what the release calendar actually says.
    out << "\n";
    for (int i = 0; i < qMin(6, static_cast<int>(events.size())); ++i) {
        const auto e = events.at(i).toObject();
        out << QString("  %1  %2  ref=%3  act=%4  cons=%5  prev=%6  imp=%7\n")
                   .arg(e["date"].toString(), -11)
                   .arg(e["event"].toString(), -30)
                   .arg(e["reference_period"].toString(), -7)
                   .arg(e["actual"].toString().isEmpty() ? "--" : e["actual"].toString(), -8)
                   .arg(e["consensus"].toString().isEmpty() ? "--" : e["consensus"].toString(), -5)
                   .arg(e["previous"].toString().isEmpty() ? "--" : e["previous"].toString(), -9)
                   .arg(e["importance"].toInt());
    }
    out << "\n";

    if (!png_dir.isEmpty()) {
        QDir().mkpath(png_dir);
        const QString path = png_dir + "/economic-calendar.png";
        widget.grab().save(path);
        out << "wrote " << path << "\n";
    }

    // ── Earnings feed ─────────────────────────────────────────────────────
    // Same widget class, second topic. The assertion that matters here is
    // the one the macro calendar cannot satisfy: a populated consensus.
    {
        const QString etopic = QString::fromLatin1(FinnhubEarningsService::topic());
        out << "\nearnings topic  : " << etopic << "\n";

        screens::widgets::EconomicCalendarWidget ewidget(etopic, QStringLiteral("EARNINGS CALENDAR"));
        ewidget.resize(760, 420);
        ewidget.show();

        QJsonArray eevents;
        QString eerror;
        QObject eowner;
        QEventLoop eloop;
        hub.subscribe(&eowner, etopic, [&](const QVariant& v) {
            if (v.canConvert<QJsonArray>())
                eevents = v.value<QJsonArray>();
            eloop.quit();
        });
        hub.subscribe_errors(&eowner, etopic, [&](const QString& e) {
            eerror = e;
            eloop.quit();
        });
        hub.request(etopic, /*force=*/true);
        QTimer::singleShot(100 * 1000, &eloop, &QEventLoop::quit);
        eloop.exec();

        if (!eerror.isEmpty()) {
            out << "FAILED — earnings producer error: " << eerror << "\n";
            ++failures;
        } else if (eevents.isEmpty()) {
            out << "FAILED — no earnings events published within the timeout\n";
            ++failures;
        } else {
            int with_consensus = 0, with_time = 0, with_sentiment = 0, echoed_prev = 0;
            for (const auto& v : eevents) {
                const auto e = v.toObject();
                for (const auto& f : kRequiredFields)
                    if (!e.contains(f))
                        missing.insert(f);
                const QString act = e.value(QStringLiteral("actual")).toString();
                const QString prev = e.value(QStringLiteral("previous")).toString();
                if (!e.value(QStringLiteral("consensus")).toString().isEmpty())
                    ++with_consensus;
                if (!e.value(QStringLiteral("time")).toString().isEmpty())
                    ++with_time;
                if (!e.value(QStringLiteral("sentiment")).toString().isEmpty())
                    ++with_sentiment;
                // PREV echoing ACT means the surprises feed handed back the
                // very quarter being reported — the exact bug that shipped
                // Lowe's as "4.40 vs 4.40" instead of "4.40 vs 3.03".
                if (!act.isEmpty() && act == prev)
                    ++echoed_prev;
            }

            QCoreApplication::processEvents();
            {
                QEventLoop settle;
                QTimer::singleShot(600, &settle, &QEventLoop::quit);
                settle.exec();
            }

            const auto elabels = ewidget.findChildren<QLabel*>();
            int eclipped = 0;
            for (const auto* lbl : elabels)
                if (clips(lbl))
                    ++eclipped;

            out << "earnings events : " << eevents.size() << "\n";
            out << "  with consensus: " << with_consensus << "  (the column FRED cannot fill)\n";
            out << "  with timing   : " << with_time << "  (bmo/amc)\n";
            out << "  with beat/miss: " << with_sentiment << "\n";
            out << "  labels        : " << elabels.size() << ", clipped " << eclipped << "\n";

            if (with_consensus == 0) {
                out << "FAILED — no earnings row carries a consensus; the whole point of this feed\n";
                ++failures;
            }
            if (echoed_prev > 0) {
                out << "FAILED — " << echoed_prev
                    << " row(s) repeat ACT as PREV (previous-quarter lookup regressed)\n";
                ++failures;
            }
            if (eclipped > 0) {
                out << "FAILED — " << eclipped << " earnings cell(s) clip their text\n";
                ++failures;
            }

            for (int i = 0; i < qMin(5, static_cast<int>(eevents.size())); ++i) {
                const auto e = eevents.at(i).toObject();
                out << QString("  %1  %2  %3  act=%4  cons=%5  prev=%6  %7\n")
                           .arg(e["date"].toString(), -11)
                           .arg(e["event"].toString(), -16)
                           .arg(e["time"].toString(), -10)
                           .arg(e["actual"].toString().isEmpty() ? "--" : e["actual"].toString(), -7)
                           .arg(e["consensus"].toString().isEmpty() ? "--" : e["consensus"].toString(), -7)
                           .arg(e["previous"].toString().isEmpty() ? "--" : e["previous"].toString(), -7)
                           .arg(e["sentiment"].toString());
            }

            if (!png_dir.isEmpty()) {
                const QString path = png_dir + "/earnings-calendar.png";
                ewidget.grab().save(path);
                out << "wrote " << path << "\n";
            }
        }
    }

    out << (failures ? QString("\nFAILED (%1 check(s))\n").arg(failures)
                     : QStringLiteral("\nPASS — both calendars reached the widget and every cell fits\n"));
    out.flush();
    return failures ? 1 : 0;
}

} // namespace fincept::services
