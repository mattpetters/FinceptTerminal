#include "ui/theme/Theme.h"

#include "ui/theme/ThemeManager.h"

#include <QApplication>
#include <QRegularExpression>

namespace fincept::ui {

static bool s_rtl = false;

bool is_rtl() {
    return s_rtl;
}

void set_rtl(bool rtl) {
    s_rtl = rtl;
    qApp->setLayoutDirection(rtl ? Qt::RightToLeft : Qt::LeftToRight);
    // Re-apply current theme so RTL direction change is reflected
    ThemeManager::instance().apply_theme(ThemeManager::instance().current_theme_name());
}

QString change_color(double value) {
    return value >= 0 ? QString(ThemeManager::instance().tokens().positive)
                      : QString(ThemeManager::instance().tokens().negative);
}

QString scaled_font_size(int design_px) {
    // Reference base the existing stylesheets were authored against.
    constexpr int kDesignBase = 14;
    constexpr int kFloorPx = 7;
    const int base = ThemeManager::instance().font_size_px();
    if (base <= 0 || design_px <= 0)
        return QString::number(design_px) + QStringLiteral("px");
    const int scaled = qRound(design_px * static_cast<double>(base) / kDesignBase);
    return QString::number(qMax(kFloorPx, scaled)) + QStringLiteral("px");
}

QString scale_qss_font_sizes(const QString& qss) {
    static const QRegularExpression re(QStringLiteral("font-size:\\s*(\\d+)px"));
    QString out;
    out.reserve(qss.size());
    qsizetype last = 0;
    auto it = re.globalMatch(qss);
    while (it.hasNext()) {
        const auto m = it.next();
        out += qss.mid(last, m.capturedStart() - last);
        out += QStringLiteral("font-size: ") + scaled_font_size(m.captured(1).toInt());
        last = m.capturedEnd();
    }
    out += qss.mid(last);
    return out;
}

int scaled_px(int design_px) {
    constexpr int kDesignBase = 14;
    const int base = ThemeManager::instance().font_size_px();
    if (base <= 0 || design_px <= 0)
        return design_px;
    return qRound(design_px * static_cast<double>(base) / kDesignBase);
}

void apply_global_stylesheet() {
    // Re-apply whatever theme is active rather than forcing Obsidian, which
    // would silently revert a Kanagawa selection whenever this is called.
    ThemeManager::instance().apply_theme(ThemeManager::instance().current_theme_name());
}

} // namespace fincept::ui
