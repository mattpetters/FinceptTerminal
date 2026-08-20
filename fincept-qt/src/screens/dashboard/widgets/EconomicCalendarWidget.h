#pragma once
#include "screens/dashboard/widgets/BaseWidget.h"

#include <QHideEvent>
#include <QJsonArray>
#include <QLabel>
#include <QScrollArea>
#include <QShowEvent>
#include <QVBoxLayout>

namespace fincept::screens::widgets {

/// Release Calendar Widget — a table of upcoming releases with their
/// consensus, actual and prior readings.
///
/// Source-agnostic by construction: it renders whatever DataHub topic it is
/// pointed at, and three producers publish that one schema —
///   `econ:calendar:upcoming` — `FredCalendarService` (free, the default)
///                              or `MacroCalendarService` (metered vendor)
///   `econ:calendar:earnings` — `FinnhubEarningsService` (free)
/// Macro releases leave CONS/FCST empty because no free source publishes a
/// survey consensus; earnings fill them. Same columns either way, which is
/// the point of sharing the widget rather than forking a near-duplicate.
///
/// All cadence is owned by the hub scheduler.
class EconomicCalendarWidget : public BaseWidget {
    Q_OBJECT
  public:
    /// Defaults to the macro calendar, so existing call sites are unchanged.
    /// Pass a topic + title to point the same table at another feed.
    explicit EconomicCalendarWidget(QWidget* parent = nullptr);
    EconomicCalendarWidget(const QString& topic, const QString& title, QWidget* parent = nullptr);

  protected:
    void on_theme_changed() override;
    void showEvent(QShowEvent* e) override;
    void hideEvent(QHideEvent* e) override;
    void retranslateUi() override;

  private:
    void apply_styles();
    void clear_list();
    void show_status(const QString& text);
    void hub_subscribe();
    void hub_unsubscribe();
    void populate(const QJsonArray& events);

    QWidget* header_widget_ = nullptr;
    QFrame* header_sep_ = nullptr;
    QScrollArea* scroll_area_ = nullptr;
    QVBoxLayout* list_layout_ = nullptr;
    QLabel* status_label_ = nullptr;
    QVector<QLabel*> header_labels_;
    QJsonArray last_events_; // cached for theme-change re-populate
    bool hub_active_ = false;
    QString topic_;          // which feed this instance renders
    QString title_;          // kept so retranslateUi() does not reset it
};

} // namespace fincept::screens::widgets
