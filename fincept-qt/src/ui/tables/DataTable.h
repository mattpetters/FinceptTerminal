#pragma once
#include <QStringList>
#include <QTableWidget>
#include <QVector>

namespace fincept::ui {

/// Reusable data table with alternating rows.
class DataTable : public QTableWidget {
    Q_OBJECT
  public:
    explicit DataTable(QWidget* parent = nullptr);

    void set_headers(const QStringList& headers);
    void set_data(const QVector<QStringList>& rows);
    void add_row(const QStringList& row);
    void clear_data();
    /// Design-time widths, measured against the 14px base font. Stored and
    /// re-applied whenever the font changes, so columns keep pace with text.
    void set_column_widths(const QVector<int>& widths);

    // Color a specific cell
    void set_cell_color(int row, int col, const QString& color);

    /// Set a numeric sort key on a cell without changing its display text.
    /// Call after add_row() for columns that should sort numerically
    /// (price, change, volume, etc.).
    void set_cell_numeric(int row, int col, double value);

  protected:
    /// Re-apply column widths when the font changes under us.
    void changeEvent(QEvent* e) override;

  private:
    /// Widen each column until its content actually fits the current font.
    /// Scaling the design width alone is not enough: the widths were tight at
    /// 14px, and glyph advance grows slightly faster than the linear ratio, so
    /// a purely scaled column still elides ("-107.58" -> "-107...").
    void fit_columns_to_font();

    QVector<int> design_widths_;
    bool refit_queued_ = false;
};

} // namespace fincept::ui
