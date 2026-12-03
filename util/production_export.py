"""
util/production_export.py  -  Excel export of the production records for a date range.

    ProductionRecords:  [Export] clicked
        -> export_production_range(self, date_from, date_to)
              1. password dialog                      (EXPORT_PASSWORD)
              2. query tbl_production01 / 02 / _encode / _quantity for the date range
              3. "Save as" dialog, the file name already holds the date range
              4. Excel file in the same layout as production.xlsx, every column as wide as its longest value

Needs:  pip install openpyxl
"""
import datetime
import os
import re
from decimal import Decimal

from PyQt6.QtCore import Qt, QStandardPaths, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QVBoxLayout)
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------
EXPORT_PASSWORD = "**ITADMIN**"

COMPANY_NAME = "MASTERBATCH PHILS., INC."
TITLE_PREFIX = "DELIVERY RECORD DATA FROM"            # line 2 of the sheet:  <TITLE_PREFIX> 11/01/26 - 11/30/26
DATE_FIELD = "p1.prod_date"                           # the date the range is applied to
MAX_COLUMN_WIDTH = 255                                # Excel's own limit

HEADERS = ["PRODID-01", "PRODID-02", "CUSTOMER", "PRODCODE", "DOSAGE", "SEQ", "MATCODE", "WT",
           "DELETED-1", "DELETED-2", "CONFIRMATION DATE", "PER BATCH", "QTY PER BATCH", "FID"]
DELETED_COLUMNS = (8, 9)          # indexes of DELETED-1 / DELETED-2 (never blank, always TRUE / FALSE)
DATE_COLUMN = 10                  # index of CONFIRMATION DATE

# One row per material line (tbl_production02) of every production in the range.
# tbl_production_encode and tbl_production_quantity hold one row per production (prod_id is UNIQUE there),
# so the joins never multiply rows; a production without them simply gets blank cells.
SQL = """
    SELECT p1.prod_id,                   -- PRODID-01
           p2.prod_id,                   -- PRODID-02
           p1.customer,                  -- CUSTOMER
           p1.prod_code,                 -- PRODCODE
           p1.ld,                        -- DOSAGE
           p2.sequence_no,               -- SEQ
           p2.material_code,             -- MATCODE
           p2.total_weight,              -- WT
           p1.is_deleted,                -- DELETED-1
           p2.is_deleted,                -- DELETED-2
           enc.confirmation_encoded_on,  -- CONFIRMATION DATE
           p1.note,                      -- PER BATCH
           q.quantity_batch,             -- QTY PER BATCH
           p1.form_id                    -- FID
    FROM   {schema}.tbl_production01 p1
    LEFT JOIN {schema}.tbl_production02 p2        ON p2.prod_id  = p1.prod_id
    LEFT JOIN {schema}.tbl_production_encode enc  ON enc.prod_id = p1.prod_id
    LEFT JOIN {schema}.tbl_production_quantity q  ON q.prod_id   = p1.prod_id
    WHERE  {date_field} BETWEEN %s AND %s
    ORDER  BY p1.prod_id, p2.sequence_no
"""


# --------------------------------------------------------------------------
# password
# --------------------------------------------------------------------------
def password_ok(text):
    return text == EXPORT_PASSWORD


class PasswordDialog(QDialog):
    """Asks for the export password. Stays open (with a message) until it is right or the user cancels."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export - Password Required")
        self.setModal(True)
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        title = QLabel("Enter the password to export")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        hint = QLabel("The production export is protected.")
        hint.setStyleSheet("color: #6c757d;")
        layout.addWidget(title)
        layout.addWidget(hint)

        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText("Password")
        self.edit.setMinimumHeight(32)
        self.edit.returnPressed.connect(self._check)
        layout.addWidget(self.edit)

        self.error = QLabel("")
        self.error.setStyleSheet("color: #dc3545; font-weight: 600;")
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton("Export")
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._check)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_btn)
        layout.addLayout(buttons)

        self.edit.setFocus()

    def _check(self):
        if password_ok(self.edit.text()):
            self.accept()
            return
        self.error.setText("Wrong password. Please try again.")
        self.error.show()
        self.edit.clear()
        self.edit.setFocus()


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------
def _schema():
    schema = os.environ.get("PRODUCTION_SCHEMA", "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
        raise RuntimeError("PRODUCTION_SCHEMA is not set in .env (or it is not a valid schema name).")
    return schema


def _get_connection():
    try:
        from db.connection import get_connection        # <<< CHANGE this line to the module that holds YOUR get_connection()
    except ImportError as e:
        raise RuntimeError("production_export.py cannot find get_connection(): change the import in "
                           f"_get_connection() to the module where it lives.\n({e})")
    return get_connection()


def fetch_rows(date_from, date_to):
    """Raw database rows (tuples, in HEADERS order) for the productions between the two dates, both included."""
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(SQL.format(schema=_schema(), date_field=DATE_FIELD), (date_from, date_to))
            return cur.fetchall()
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def _clean(value):
    """Database value -> Excel value. Text is trimmed (no padding spaces), empty text becomes an empty cell."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime.datetime):
        return value.date()
    return value


def clean_row(db_row):
    row = [_clean(v) for v in db_row]
    for i in DELETED_COLUMNS:
        row[i] = bool(row[i])
    return row


# --------------------------------------------------------------------------
# excel
# --------------------------------------------------------------------------
def _display_len(value):
    """How many characters a cell needs on screen."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return 5                                   # TRUE / FALSE
    if isinstance(value, (datetime.date, datetime.datetime)):
        return 10
    if isinstance(value, float):
        return len(f"{value:.10g}")                # Excel's General format shows about this many digits
    return len(str(value))


def default_file_name(date_from, date_to):
    """Production 11-01-2026 to 11-30-2026.xlsx   (no / in a file name, so the dates use -)"""
    return f"Production {date_from:%m-%d-%Y} to {date_to:%m-%d-%Y}.xlsx"


def write_workbook(db_rows, date_from, date_to, path):
    """Same layout as production.xlsx: company line, title line with the range, headers, then the data.
    Every column is as wide as its longest value (header included, the two title lines are not counted)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    ws.append([COMPANY_NAME])
    ws.append([f"{TITLE_PREFIX} {date_from:%m/%d/%y} - {date_to:%m/%d/%y}"])
    ws.append(HEADERS)

    widest = [_display_len(h) for h in HEADERS]
    for db_row in db_rows:
        row = clean_row(db_row)
        ws.append(row)
        for i, value in enumerate(row):
            widest[i] = max(widest[i], _display_len(value))

    first_data_row = 4
    for cell_row in ws.iter_rows(min_row=first_data_row, min_col=DATE_COLUMN + 1, max_col=DATE_COLUMN + 1):
        for cell in cell_row:
            cell.number_format = "mm-dd-yy"

    for i, chars in enumerate(widest, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(chars + 2, MAX_COLUMN_WIDTH)

    wb.save(path)
    return len(db_rows)


# --------------------------------------------------------------------------
# entry point (called by the Export button)
# --------------------------------------------------------------------------
def _documents_dir():
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or os.path.expanduser("~")


def export_production_range(parent, date_from, date_to):
    """Export button: password -> query -> Save as -> Excel.  date_from / date_to are datetime.date."""
    if date_from > date_to:
        QMessageBox.warning(parent, "Export", "The 'From' date is later than the 'To' date.")
        return

    dialog = PasswordDialog(parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        rows = fetch_rows(date_from, date_to)
    except Exception as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.critical(parent, "Export Failed", f"Could not read the production records:\n{e}")
        return
    QApplication.restoreOverrideCursor()

    if not rows:
        QMessageBox.information(parent, "Export",
                                f"There are no production records from {date_from:%m/%d/%Y} to {date_to:%m/%d/%Y}.")
        return

    path, _ = QFileDialog.getSaveFileName(
        parent, "Save production export",
        os.path.join(_documents_dir(), default_file_name(date_from, date_to)),
        "Excel Files (*.xlsx)")
    if not path:
        return
    if not path.lower().endswith(".xlsx"):
        path += ".xlsx"

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        count = write_workbook(rows, date_from, date_to, path)
    except PermissionError:
        QApplication.restoreOverrideCursor()
        QMessageBox.critical(parent, "Export Failed",
                             "The file could not be saved. If it is open in Excel, close it and try again.")
        return
    except Exception as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.critical(parent, "Export Failed", f"Could not create the Excel file:\n{e}")
        return
    QApplication.restoreOverrideCursor()

    productions = len({r[0] for r in rows})
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle("Export Complete")
    box.setText(f"{productions} productions ({count} rows) exported.\n\n{path}")
    open_btn = box.addButton("Open Folder", QMessageBox.ButtonRole.ActionRole)
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is open_btn:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))