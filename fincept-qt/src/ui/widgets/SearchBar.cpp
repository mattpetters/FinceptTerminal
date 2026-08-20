#include "ui/widgets/SearchBar.h"

#include "ui/theme/Theme.h"

namespace fincept::ui {

SearchBar::SearchBar(QWidget* parent) : QWidget(parent) {
    setFixedHeight(fincept::ui::scaled_px(32));
    setStyleSheet("background: transparent;");

    auto* hl = new QHBoxLayout(this);
    hl->setContentsMargins(0, 0, 0, 0);
    hl->setSpacing(0);

    input_ = new QLineEdit;
    input_->setPlaceholderText(tr("Enter command or search..."));
    input_->setStyleSheet(QString("QLineEdit { background: %1; color: %2; border: 1px solid %3; "
                                  "padding:" + fincept::ui::pxs(4) + " " + fincept::ui::pxs(12) + "; font-size:" + fincept::ui::fs(13) + "; } "
                                  "QLineEdit:focus { border-color: %4; }")
                              .arg(colors::PANEL(), colors::WHITE(), colors::BORDER(), colors::ORANGE()));

    connect(input_, &QLineEdit::returnPressed, this, [this]() { emit search_submitted(input_->text()); });
    connect(input_, &QLineEdit::textChanged, this, &SearchBar::text_changed);

    hl->addWidget(input_);
}

QString SearchBar::text() const {
    return input_->text();
}
void SearchBar::clear() {
    input_->clear();
}

void SearchBar::changeEvent(QEvent* event) {
    if (event->type() == QEvent::LanguageChange)
        retranslateUi();
    QWidget::changeEvent(event);
}

void SearchBar::retranslateUi() {
    if (input_)
        input_->setPlaceholderText(tr("Enter command or search..."));
}

} // namespace fincept::ui
