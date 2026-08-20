#pragma once
#include "ui/theme/ThemeManager.h"
#include "ui/theme/ThemeTokens.h"

#include <QColor>
#include <QString>

namespace fincept::ui {

// ── Color shim ────────────────────────────────────────────────────────────────
// ColorToken is a single type for all color names.
// It holds a pointer-to-member of ThemeTokens and resolves the live value
// from ThemeManager at the point of use.
//
// Supports all usage patterns:
//   .arg(colors::BG_BASE)              — implicit const char* via operator const char*
//   .arg(colors::BG_BASE, colors::X)   — multi-arg via operator const char* (Qt6 variadic)
//   QColor(colors::BG_BASE)            — via operator QColor (Qt accepts QString ctor)
//   cond ? colors::A : colors::B       — same type, works natively
//   colors::BG_BASE()                  — explicit call via operator()
//   QString var = colors::X            — via operator const char* -> QString(const char*)

struct ColorToken {
    using Field = const char* ThemeTokens::*;
    Field field_;

    constexpr explicit ColorToken(Field f) noexcept : field_(f) {}

    const char* get() const noexcept { return ThemeManager::instance().tokens().*field_; }

    operator const char*() const noexcept { return get(); }
    operator QColor() const { return QColor(get()); }
    operator QString() const { return QString::fromLatin1(get()); }
    const char* operator()() const noexcept { return get(); }
};

namespace colors {

inline constexpr ColorToken BG_BASE{&ThemeTokens::bg_base};
inline constexpr ColorToken BG_SURFACE{&ThemeTokens::bg_surface};
inline constexpr ColorToken BG_RAISED{&ThemeTokens::bg_raised};
inline constexpr ColorToken BG_HOVER{&ThemeTokens::bg_hover};

inline constexpr ColorToken BORDER_DIM{&ThemeTokens::border_dim};
inline constexpr ColorToken BORDER_MED{&ThemeTokens::border_med};
inline constexpr ColorToken BORDER_BRIGHT{&ThemeTokens::border_bright};

inline constexpr ColorToken TEXT_PRIMARY{&ThemeTokens::text_primary};
inline constexpr ColorToken TEXT_SECONDARY{&ThemeTokens::text_secondary};
inline constexpr ColorToken TEXT_TERTIARY{&ThemeTokens::text_tertiary};
inline constexpr ColorToken TEXT_DIM{&ThemeTokens::text_dim};

inline constexpr ColorToken AMBER{&ThemeTokens::accent};
inline constexpr ColorToken AMBER_DIM{&ThemeTokens::accent_dim};
inline constexpr ColorToken ORANGE{&ThemeTokens::accent};
inline constexpr ColorToken TEXT_ON_ACCENT{&ThemeTokens::text_on_accent};

inline constexpr ColorToken ICON_DIM{&ThemeTokens::icon_dim};
inline constexpr ColorToken ICON_HOVER{&ThemeTokens::icon_hover};

inline constexpr ColorToken POSITIVE{&ThemeTokens::positive};
inline constexpr ColorToken POSITIVE_DIM{&ThemeTokens::positive_dim};
inline constexpr ColorToken NEGATIVE{&ThemeTokens::negative};
inline constexpr ColorToken NEGATIVE_DIM{&ThemeTokens::negative_dim};
inline constexpr ColorToken WARNING{&ThemeTokens::warning};
inline constexpr ColorToken INFO{&ThemeTokens::info};
inline constexpr ColorToken CYAN{&ThemeTokens::cyan};

inline constexpr ColorToken ACCENT_BG{&ThemeTokens::accent_bg};
inline constexpr ColorToken POSITIVE_BG{&ThemeTokens::positive_bg};
inline constexpr ColorToken NEGATIVE_BG{&ThemeTokens::negative_bg};

// Legacy aliases
inline constexpr ColorToken GREEN{&ThemeTokens::positive};
inline constexpr ColorToken RED{&ThemeTokens::negative};
inline constexpr ColorToken WHITE{&ThemeTokens::text_primary};
inline constexpr ColorToken GRAY{&ThemeTokens::text_secondary};
inline constexpr ColorToken MUTED{&ThemeTokens::text_tertiary};
inline constexpr ColorToken DARK{&ThemeTokens::bg_base};
inline constexpr ColorToken PANEL{&ThemeTokens::bg_surface};
inline constexpr ColorToken HEADER{&ThemeTokens::bg_raised};
inline constexpr ColorToken BORDER{&ThemeTokens::border_dim};
inline constexpr ColorToken CARD_BG{&ThemeTokens::bg_surface};
inline constexpr ColorToken ROW_ALT{&ThemeTokens::row_alt};

} // namespace colors

/// Scale a design-time font size against the user's chosen base size.
///
/// Qt Style Sheets accept only `pt` and `px` for font-size — `em` is
/// explicitly unsupported — so a stylesheet written as `font-size: 9px`
/// stays 9px forever no matter what the user picks in Settings. Widgets
/// that hardcoded a size were therefore microscopic at a 20px base while
/// widgets that set no size at all inherited the app font correctly.
///
/// `design_px` is the value as authored against the 14px reference base,
/// so relative hierarchy is preserved: a 9px caption stays proportionally
/// smaller than 22px display text, both just grow together. Returns the
/// complete QSS value including the unit, e.g. `"13px"`.
///
/// Floored at 7px so nothing becomes unreadable at the smallest settings.
QString scaled_font_size(int design_px);

/// Shorthand for scaled_font_size — kept terse because it appears inline
/// in stylesheet string concatenations throughout the widgets.
inline QString fs(int design_px) { return scaled_font_size(design_px); }

/// Rescale every `font-size: Npx` inside an existing stylesheet string.
///
/// For QSS held in raw string literals (R"(...)"), where splicing a runtime
/// value into the literal is not possible. Wrap the whole sheet instead:
///   setStyleSheet(scale_qss_font_sizes(R"( ... )"));
/// Sizes are interpreted against the same 14px reference as fs().
QString scale_qss_font_sizes(const QString& qss);

/// Scale a design-time *dimension* (width, height, padding) the same way.
/// Use for chrome that must grow with the text it wraps. Do not use for
/// hairlines or icon boxes, which should stay at their literal pixel size.
/// Prefer deleting a fixed size outright when the widget can size itself.
int scaled_px(int design_px);

/// scaled_px as a QSS length, e.g. "24px". For splicing box metrics into
/// stylesheet literals the way fs() does for font sizes.
inline QString pxs(int design_px) { return QString::number(scaled_px(design_px)) + QStringLiteral("px"); }

/// Fonts — read from active theme tokens.
namespace fonts {

struct FontFamilyToken {
    const char* get() const noexcept { return ThemeManager::instance().tokens().font_family; }
    operator QString() const { return QString::fromLatin1(get()); }
    const char* operator()() const noexcept { return get(); }
};

inline constexpr FontFamilyToken DATA_FAMILY{};
inline constexpr FontFamilyToken UI_FAMILY{};


/// Runtime font size relative to the user-configured base size.
/// offset=0 → base, offset=-2 → base-2, offset=+2 → base+2. Min 7px.
///
/// Reads ThemeManager::font_size_px() — the size the user actually chose in
/// Settings → Appearance. It previously read tokens().font_size_base, which is
/// a fixed 14 baked into every ThemeTokens struct, so every caller of this
/// helper (and of the size constants below) rendered at 14px no matter what
/// the Font Size setting said. That is why whole screens stayed microscopic
/// while the widgets that set no size at all scaled correctly.
inline int font_px(int offset = 0) {
    int v = ThemeManager::instance().font_size_px() + offset;
    return v < 7 ? 7 : v;
}

/// Named steps on the type scale, expressed as offsets from the user's base
/// size rather than fixed pixel counts. They were constexpr ints (20/16/16/
/// 14/13/12) measured against a 14px base, which pinned roughly 350 call
/// sites to that base regardless of the Font Size setting.
inline int TITLE() { return font_px(+6); }
inline int HEADER() { return font_px(+2); }
inline int BODY() { return font_px(+2); }
inline int DATA() { return font_px(0); }
inline int SMALL() { return font_px(-1); }
inline int TINY() { return font_px(-2); }

} // namespace fonts

/// Returns "#16a34a" for positive values, "#dc2626" for negative.
QString change_color(double value);

/// Applies the default theme at startup (delegates to ThemeManager).
void apply_global_stylesheet();

bool is_rtl();
void set_rtl(bool rtl);

} // namespace fincept::ui
