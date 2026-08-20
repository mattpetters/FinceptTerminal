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
    // Scales every length that has to grow with the text: the font itself, the
    // box metrics that constrain it, and the padding around it. A rule like
    // `min-height: 24px; max-height: 24px` clips descenders at a 20px font no
    // matter how correct the font-size is, so scaling font-size alone is not
    // enough — that pair is exactly what cropped the dock tab labels.
    //
    // Values below 4px are left alone: those are hairlines, 1px borders and
    // `height: 0` resets, none of which should grow.
    static const QRegularExpression re(QStringLiteral(
        "(font-size|min-height|max-height|min-width|max-width|height|width|padding|margin)"
        ":\\s*([0-9]+px(?:\\s+[0-9]+px){0,3})"));
    static const QRegularExpression num(QStringLiteral("([0-9]+)px"));

    QString out;
    out.reserve(qss.size());
    qsizetype last = 0;
    auto it = re.globalMatch(qss);
    while (it.hasNext()) {
        const auto m = it.next();
        out += qss.mid(last, m.capturedStart() - last);

        QString values = m.captured(2);
        QString scaled;
        qsizetype vlast = 0;
        auto vit = num.globalMatch(values);
        while (vit.hasNext()) {
            const auto vm = vit.next();
            scaled += values.mid(vlast, vm.capturedStart() - vlast);
            const int v = vm.captured(1).toInt();
            scaled += (v < 4 ? QString::number(v) : QString::number(scaled_px(v))) + QStringLiteral("px");
            vlast = vm.capturedEnd();
        }
        scaled += values.mid(vlast);

        out += m.captured(1) + QStringLiteral(": ") + scaled;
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
