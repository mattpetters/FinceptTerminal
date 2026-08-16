#pragma once

#include "ui/charts/SeriesLayer.h"
#include "ui/theme/Theme.h"

namespace fincept::ui {

class EmaLayer : public SeriesLayer {
    Q_OBJECT
  public:
    explicit EmaLayer(int period = 21, const QColor& color = QColor(fincept::ui::colors::AMBER()), QObject* parent = nullptr);

    void compute(const QVector<CandleData>& candles) override;

    int period() const { return period_; }
    void set_period(int p);

  private:
    int period_;
};

} // namespace fincept::ui
