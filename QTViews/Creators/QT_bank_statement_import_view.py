"""
Anteprima e conferma dell'import da estratto conto bancario.

Il dialog e' l'unico punto di contatto tra l'utente e la pipeline di
import: sceglie il file, vede i movimenti gia' tradotti in record con
tutti i campi precompilati, corregge quello che serve e salva.

Impianto della finestra:

- **intestazione** — file selezionato, formato riconosciuto, periodo di
  riferimento, conto di origine;
- **banner di avviso** — sovrapposizione con import precedenti e
  anomalie di parsing (entrambi non bloccanti: informano, non impediscono);
- **due schede di anteprima** — *Spese* e *Stipendi*. Sono separate
  perche' finiscono in tabelle diverse del database e hanno campi
  diversi: la spesa ha fornitore, categoria, IVA e deducibilita', lo
  stipendio ha solo utente, importo, data e conto. Ogni riga ha un
  bottone per spostarla nell'altra scheda, cosi' una classificazione
  automatica sbagliata si corregge con un click;
- **riepilogo e salvataggio**.

Le righe riconosciute come duplicate arrivano deselezionate ma restano
visibili e riattivabili: la decisione finale resta all'utente, perche'
due movimenti identici nello stesso giorno sono perfettamente possibili.

La finestra non contiene logica di dominio: parsing, classificazione,
autofill, anti-duplicati e salvataggio vivono in
``Controllerss/Bank_statement_import_controller.py``.
"""

import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from BankStatementServices import StatementParserRegistry
from BankStatementServices.Statement_draft_mapper import DraftStatus
from QTViews.CustomWidgets.QT_no_wheel_widgets import (
    QTNoWheelComboBox,
    QTNoWheelDateEdit,
)
from Utils.Import_fingerprint import ImportFingerprintIndex

if TYPE_CHECKING:
    from App_context import AppContext


class QTBankStatementImportViewH(QDialog):
    """Dialog di anteprima e conferma dell'import da estratto conto."""

    # --- colonne della tabella spese -----------------------------------
    COL_SELECT = 0
    COL_STATUS = 1
    COL_DATE = 2
    COL_SUPPLIER = 3
    COL_NAME = 4
    COL_CATEGORY = 5
    COL_AMOUNT = 6
    COL_IVA = 7
    COL_DEDUCIBILE = 8
    COL_USER_DEDUZIONE = 9
    COL_ACCOUNT = 10
    COL_REMEMBER = 11
    COL_MOVE = 12

    EXPENSE_HEADERS = (
        "",
        "Stato",
        "Data",
        "Fornitore",
        "Nome spesa",
        "Categoria",
        "Importo (€)",
        "IVA",
        "Deduc.",
        "Deduzione a carico",
        "Conto",
        "Ricorda",
        "",
    )

    # --- colonne della tabella stipendi ---------------------------------
    SAL_SELECT = 0
    SAL_STATUS = 1
    SAL_DATE = 2
    SAL_USER = 3
    SAL_NAME = 4
    SAL_AMOUNT = 5
    SAL_ACCOUNT = 6
    SAL_MOVE = 7

    SALARY_HEADERS = (
        "",
        "Stato",
        "Data",
        "Utente",
        "Nome stipendio",
        "Importo (€)",
        "Conto",
        "",
    )

    STATUS_COLORS = {
        DraftStatus.NUOVA: None,
        DraftStatus.GIA_IN_ARCHIVIO: "#e39e27",
        DraftStatus.GIA_IMPORTATA: "#e39e27",
    }

    NO_USER = ""

    def __init__(self, app_context: "AppContext", parent=None, on_expenses_imported=None):
        super().__init__(parent)

        self.app_context = app_context
        self.import_controller = app_context.bank_statement_import_controller
        self.on_expenses_imported = on_expenses_imported

        self._registry = StatementParserRegistry()
        self._preview = None
        self._expense_index: ImportFingerprintIndex | None = None
        self._salary_index: ImportFingerprintIndex | None = None
        self._loading = False

        self.setWindowTitle("Importa da estratto conto")
        self.resize(1560, 840)
        self.setModal(True)

        self._build_ui()
        self._update_enabled_state()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        self._build_file_row(root)
        self._build_info_panel(root)
        self._build_warning_banner(root)
        self._build_toolbar(root)
        self._build_tabs(root)
        self._build_bottom_bar(root)

    def _build_file_row(self, root: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(8)

        row.addWidget(QLabel("File estratto conto"))

        self.file_edit = QLineEdit()
        self.file_edit.setReadOnly(True)
        self.file_edit.setPlaceholderText(
            "Seleziona il CSV di Revolut o il PDF di WeBank esportato dall'app della banca…"
        )
        row.addWidget(self.file_edit, stretch=1)

        self.browse_button = QPushButton("Scegli file…")
        self.browse_button.setMinimumWidth(130)
        self.browse_button.clicked.connect(self._choose_file)
        row.addWidget(self.browse_button)

        root.addLayout(row)

    def _build_info_panel(self, root: QVBoxLayout):
        self.info_frame = QFrame()
        self.info_frame.setFrameShape(QFrame.StyledPanel)
        self.info_frame.setStyleSheet(
            "QFrame { background-color: palette(alternate-base); border-radius: 6px; }"
        )
        grid = QGridLayout(self.info_frame)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(24)

        self.info_labels = {}
        fields = (
            ("format", "Formato"),
            ("period", "Periodo"),
            ("movements", "Movimenti"),
            ("account", "Conto di origine"),
        )
        for column, (key, caption) in enumerate(fields):
            title = QLabel(caption.upper())
            title_font: QFont = title.font()
            title_font.setPointSize(max(title_font.pointSize() - 1, 7))
            title.setFont(title_font)
            title.setStyleSheet("color: palette(mid);")
            value = QLabel("—")
            value_font: QFont = value.font()
            value_font.setBold(True)
            value.setFont(value_font)
            grid.addWidget(title, 0, column)
            grid.addWidget(value, 1, column)
            self.info_labels[key] = value
        grid.setColumnStretch(len(fields), 1)

        root.addWidget(self.info_frame)

    def _build_warning_banner(self, root: QVBoxLayout):
        self.warning_label = QLabel("")
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "QLabel { background-color: rgba(227, 158, 39, 0.18); "
            "border-left: 4px solid #e39e27; border-radius: 4px; padding: 8px; }"
        )
        self.warning_label.setVisible(False)
        root.addWidget(self.warning_label)

    def _build_toolbar(self, root: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(8)

        self.select_all_button = QPushButton("Seleziona tutte")
        self.select_all_button.setToolTip("Agisce sulla scheda attualmente aperta.")
        self.select_all_button.clicked.connect(lambda: self._set_all_selected(True))
        row.addWidget(self.select_all_button)

        self.select_none_button = QPushButton("Deseleziona tutte")
        self.select_none_button.setToolTip("Agisce sulla scheda attualmente aperta.")
        self.select_none_button.clicked.connect(lambda: self._set_all_selected(False))
        row.addWidget(self.select_none_button)

        self.select_new_button = QPushButton("Solo le nuove")
        self.select_new_button.setToolTip(
            "Seleziona solo i movimenti che non risultano gia' presenti in archivio."
        )
        self.select_new_button.clicked.connect(self._select_only_new)
        row.addWidget(self.select_new_button)

        row.addSpacing(16)
        self.hide_duplicates_check = QCheckBox("Nascondi i duplicati")
        self.hide_duplicates_check.toggled.connect(self._apply_filters)
        row.addWidget(self.hide_duplicates_check)

        row.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Cerca controparte, nome, descrizione…")
        self.search_edit.setMaximumWidth(360)
        self.search_edit.textChanged.connect(self._apply_filters)
        row.addWidget(self.search_edit)

        root.addLayout(row)

    def _build_tabs(self, root: QVBoxLayout):
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda _index: self._apply_filters())

        self.expense_table = self._make_table(self.EXPENSE_HEADERS)
        header: QHeaderView = self.expense_table.horizontalHeader()
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.Stretch)
        for column, width in {
            self.COL_SELECT: 34,
            self.COL_STATUS: 125,
            self.COL_DATE: 105,
            self.COL_SUPPLIER: 200,
            self.COL_CATEGORY: 180,
            self.COL_AMOUNT: 95,
            self.COL_IVA: 70,
            self.COL_DEDUCIBILE: 70,
            self.COL_USER_DEDUZIONE: 150,
            self.COL_ACCOUNT: 125,
            self.COL_REMEMBER: 75,
            self.COL_MOVE: 120,
        }.items():
            self.expense_table.setColumnWidth(column, width)
        self.tabs.addTab(self.expense_table, "Spese")

        self.salary_table = self._make_table(self.SALARY_HEADERS)
        header = self.salary_table.horizontalHeader()
        header.setSectionResizeMode(self.SAL_NAME, QHeaderView.Stretch)
        for column, width in {
            self.SAL_SELECT: 34,
            self.SAL_STATUS: 125,
            self.SAL_DATE: 105,
            self.SAL_USER: 220,
            self.SAL_AMOUNT: 110,
            self.SAL_ACCOUNT: 150,
            self.SAL_MOVE: 130,
        }.items():
            self.salary_table.setColumnWidth(column, width)
        self.tabs.addTab(self.salary_table, "Stipendi")

        root.addWidget(self.tabs, stretch=1)

    def _make_table(self, headers) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.verticalHeader().setVisible(False)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(38)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        return table

    def _build_bottom_bar(self, root: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(12)

        self.summary_label = QLabel("Nessun file caricato.")
        self.summary_label.setStyleSheet("color: palette(mid);")
        row.addWidget(self.summary_label, stretch=1)

        self.cancel_button = QPushButton("Annulla")
        self.cancel_button.setMinimumSize(120, 38)
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)

        self.save_button = QPushButton("Salva le righe selezionate")
        self.save_button.setMinimumSize(210, 38)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save_selected)
        row.addWidget(self.save_button)

        root.addLayout(row)

    # ------------------------------------------------------------------
    # Caricamento file
    # ------------------------------------------------------------------

    def _choose_file(self):
        start_dir = os.path.dirname(self.file_edit.text()) or os.path.expanduser("~")
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleziona l'estratto conto",
            start_dir,
            self._registry.file_dialog_filter(),
        )
        if file_path:
            self.load_file(file_path)

    def load_file(self, file_path: str):
        """Legge il file e popola la preview. Punto di ingresso pubblico."""
        try:
            preview = self.import_controller.prepare_import(file_path)
        except Exception as exc:
            QMessageBox.critical(self, "Import non riuscito", str(exc))
            return

        self._preview = preview
        self._expense_index = self.import_controller.build_expense_index()
        self._salary_index = self.import_controller.build_salary_index()
        self.file_edit.setText(file_path)

        self._populate_info(preview)
        self._populate_warnings(preview)
        self._populate_tables()
        self._update_enabled_state()
        self._update_summary()

    def _populate_info(self, preview):
        statement = preview.statement
        start, end = statement.effective_period()
        period = (
            f"{start.strftime('%d/%m/%Y')} → {end.strftime('%d/%m/%Y')}"
            if start and end
            else "non determinato"
        )
        self.info_labels["format"].setText(statement.source_label)
        self.info_labels["period"].setText(period)
        self.info_labels["movements"].setText(
            f"{len(preview.drafts)} spese  ·  {len(preview.salary_drafts)} stipendi  ·  "
            f"{len(statement.incomes)} entrate escluse"
        )
        self.info_labels["account"].setText(statement.account_hint or "—")

    def _populate_warnings(self, preview):
        messages = []

        for entry in preview.overlapping_imports:
            messages.append(
                f"⚠ Il periodo si sovrappone all'import del "
                f"{str(entry.get('imported_at', ''))[:10]} "
                f"(«{entry.get('file_name', '')}», periodo "
                f"{entry.get('period_start', '?')} → {entry.get('period_end', '?')}, "
                f"{entry.get('saved_expenses', 0)} righe salvate). "
                "Controlla le righe segnalate come duplicate."
            )

        if preview.duplicates_count:
            messages.append(
                f"ℹ {preview.duplicates_count} movimenti risultano gia' a sistema: "
                "sono stati deselezionati automaticamente."
            )

        if preview.salary_drafts:
            messages.append(
                f"ℹ {len(preview.salary_drafts)} movimenti sono stati riconosciuti come "
                "stipendi verso utenti del sistema e spostati nella scheda «Stipendi». "
                "Usa il bottone su ogni riga per correggere la classificazione."
            )

        for issue in preview.statement.issues[:8]:
            messages.append(f"• {issue}")
        remaining = len(preview.statement.issues) - 8
        if remaining > 0:
            messages.append(f"• … e altre {remaining} segnalazioni di lettura.")

        if messages:
            self.warning_label.setText("\n".join(messages))
            self.warning_label.setVisible(True)
        else:
            self.warning_label.clear()
            self.warning_label.setVisible(False)

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------

    def _populate_tables(self):
        self._loading = True
        try:
            preview = self._preview

            self.expense_table.setRowCount(0)
            self.expense_table.setRowCount(len(preview.drafts))
            for row, draft in enumerate(preview.drafts):
                self._build_expense_row(row, draft, preview)

            self.salary_table.setRowCount(0)
            self.salary_table.setRowCount(len(preview.salary_drafts))
            for row, draft in enumerate(preview.salary_drafts):
                self._build_salary_row(row, draft, preview)
        finally:
            self._loading = False

        self.tabs.setTabText(0, f"Spese ({len(self._preview.drafts)})")
        self.tabs.setTabText(1, f"Stipendi ({len(self._preview.salary_drafts)})")
        self._apply_filters()

    # --- riga spesa ----------------------------------------------------

    def _build_expense_row(self, row: int, draft, preview):
        table = self.expense_table

        table.setCellWidget(row, self.COL_SELECT, self._checkbox(draft.selected))

        table.setItem(row, self.COL_STATUS, self._status_item(draft))

        # Tutti gli editor della tabella ignorano la rotella del mouse:
        # scorrendo l'elenco non si devono alterare i valori delle celle
        # che passano sotto il cursore (vedi QT_no_wheel_widgets).
        date_edit = QTNoWheelDateEdit()
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("dd/MM/yyyy")
        if draft.expense_date:
            date_edit.setDate(QDate(draft.expense_date.year, draft.expense_date.month, draft.expense_date.day))
        date_edit.dateChanged.connect(lambda _v, r=row: self._on_expense_identity_changed(r))
        table.setCellWidget(row, self.COL_DATE, date_edit)

        # Editabile a testo libero: l'import puo' proporre un fornitore
        # non ancora in anagrafica, che verra' creato al salvataggio.
        supplier_combo = QTNoWheelComboBox()
        supplier_combo.setEditable(True)
        supplier_combo.setInsertPolicy(QComboBox.NoInsert)
        values = list(preview.supplier_names)
        if draft.supplier and draft.supplier not in values:
            values.insert(0, draft.supplier)
        supplier_combo.addItems(values)
        supplier_combo.setCurrentText(draft.supplier)
        completer = supplier_combo.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.PopupCompletion)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
        if draft.supplier_is_new:
            supplier_combo.setToolTip(
                f"«{draft.supplier}» non e' ancora in anagrafica: verra' creato al salvataggio."
            )
            supplier_combo.setStyleSheet("QComboBox { color: #3a9a5c; }")
        supplier_combo.currentTextChanged.connect(lambda _v, r=row: self._on_expense_identity_changed(r))
        table.setCellWidget(row, self.COL_SUPPLIER, supplier_combo)

        name_edit = QLineEdit(draft.expense_name)
        name_edit.setToolTip(self._expense_tooltip(draft))
        table.setCellWidget(row, self.COL_NAME, name_edit)

        table.setCellWidget(row, self.COL_CATEGORY, self._combo(preview.category_values, draft.category))

        amount_edit = QLineEdit(f"{draft.tot_amount:.2f}")
        amount_edit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        amount_edit.editingFinished.connect(lambda r=row: self._on_expense_identity_changed(r))
        table.setCellWidget(row, self.COL_AMOUNT, amount_edit)

        table.setCellWidget(
            row, self.COL_IVA, self._combo([f"{r:g}" for r in preview.iva_rates], f"{draft.iva_rate:g}")
        )

        deducibile_combo = self._combo(["No", "Si"], draft.deducibile or "No")
        table.setCellWidget(row, self.COL_DEDUCIBILE, deducibile_combo)

        user_combo = self._combo([self.NO_USER] + preview.deductible_user_names, draft.user_deduzione or "")
        user_combo.setEnabled((draft.deducibile or "No") == "Si")
        deducibile_combo.currentTextChanged.connect(
            lambda value, combo=user_combo: self._on_deducibile_changed(value, combo)
        )
        table.setCellWidget(row, self.COL_USER_DEDUZIONE, user_combo)

        table.setCellWidget(row, self.COL_ACCOUNT, self._combo(preview.account_names, draft.account))

        remember_check = self._checkbox(draft.remember, track=False)
        remember_check.setToolTip(
            "Memorizza fornitore, nome, categoria, IVA, deducibilita' e conto tra le "
            "spese note: i prossimi import con lo stesso esercente si compileranno da soli."
        )
        table.setCellWidget(row, self.COL_REMEMBER, remember_check)

        move_button = QPushButton("→ Stipendio")
        move_button.setToolTip(
            "Sposta la riga nella scheda Stipendi: verra' salvata nella tabella "
            "stipendi invece che tra le spese.\n"
            "Categoria, IVA e deducibilita' non hanno equivalente e verranno perse."
            + (f"\n\n{draft.salary_hint}" if draft.salary_hint else "")
        )
        if draft.salary_hint:
            # Il movimento somiglia a uno stipendio ma sotto la soglia di
            # promozione automatica: lo evidenziamo senza forzare la mano.
            move_button.setStyleSheet("QPushButton { color: #e39e27; font-weight: bold; }")
        move_button.clicked.connect(lambda _checked=False, r=row: self._promote_row(r))
        table.setCellWidget(row, self.COL_MOVE, move_button)

    # --- riga stipendio -------------------------------------------------

    def _build_salary_row(self, row: int, draft, preview):
        table = self.salary_table

        table.setCellWidget(row, self.SAL_SELECT, self._checkbox(draft.selected))
        table.setItem(row, self.SAL_STATUS, self._status_item(draft))

        date_edit = QTNoWheelDateEdit()
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("dd/MM/yyyy")
        if draft.salary_date:
            date_edit.setDate(QDate(draft.salary_date.year, draft.salary_date.month, draft.salary_date.day))
        date_edit.dateChanged.connect(lambda _v, r=row: self._on_salary_identity_changed(r))
        table.setCellWidget(row, self.SAL_DATE, date_edit)

        user_combo = self._combo([self.NO_USER] + preview.all_user_names, draft.user or "")
        user_combo.currentTextChanged.connect(lambda _v, r=row: self._on_salary_user_changed(r))
        table.setCellWidget(row, self.SAL_USER, user_combo)

        name_edit = QLineEdit(draft.salary_name)
        name_edit.setToolTip(self._salary_tooltip(draft))
        table.setCellWidget(row, self.SAL_NAME, name_edit)

        amount_edit = QLineEdit(f"{draft.amount:.2f}")
        amount_edit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        amount_edit.editingFinished.connect(lambda r=row: self._on_salary_identity_changed(r))
        table.setCellWidget(row, self.SAL_AMOUNT, amount_edit)

        table.setCellWidget(row, self.SAL_ACCOUNT, self._combo(preview.account_names, draft.account))

        move_button = QPushButton("→ Spesa")
        move_button.setToolTip(
            "Riporta la riga tra le spese: verra' salvata nella tabella spese, "
            "con fornitore, categoria e IVA ricalcolati dai default."
        )
        move_button.clicked.connect(lambda _checked=False, r=row: self._demote_row(r))
        table.setCellWidget(row, self.SAL_MOVE, move_button)

    # --- widget di supporto ---------------------------------------------

    def _status_item(self, draft) -> QTableWidgetItem:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemIsEnabled)
        self._apply_status_to_item(item, draft)
        return item

    def _apply_status_to_item(self, item: QTableWidgetItem, draft):
        label = draft.status.label
        color = self.STATUS_COLORS.get(draft.status)
        if draft.status is DraftStatus.NUOVA and getattr(draft, "autofill_source", ""):
            label = "Nuova · autofill"
        item.setText(label)
        if color:
            item.setForeground(QColor(color))
        elif getattr(draft, "autofill_source", ""):
            item.setForeground(QColor("#3a9a5c"))
        else:
            item.setForeground(QColor())
        item.setToolTip(
            self._salary_tooltip(draft) if hasattr(draft, "salary_name") else self._expense_tooltip(draft)
        )

    def _checkbox(self, checked: bool, track: bool = True) -> QWidget:
        """Checkbox centrata dentro una cella."""
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignCenter)
        check = QCheckBox()
        check.setChecked(bool(checked))
        if track:
            check.toggled.connect(lambda _state: self._update_summary())
        layout.addWidget(check)
        container.setProperty("checkbox", check)
        return container

    @staticmethod
    def _combo(values, current) -> QComboBox:
        combo = QTNoWheelComboBox()
        combo.addItems([str(value) for value in values])
        if current is not None:
            text = str(current)
            index = combo.findText(text)
            if index >= 0:
                combo.setCurrentIndex(index)
            elif text:
                combo.insertItem(0, text)
                combo.setCurrentIndex(0)
        return combo

    @staticmethod
    def _on_deducibile_changed(value: str, user_combo: QComboBox):
        enabled = value == "Si"
        user_combo.setEnabled(enabled)
        if not enabled:
            user_combo.setCurrentIndex(0)

    def _expense_tooltip(self, draft) -> str:
        lines = []
        if draft.duplicate_hint:
            lines.append(draft.duplicate_hint)
        if draft.autofill_source:
            lines.append(f"Compilata dalla spesa nota: {draft.autofill_source}")
        if draft.salary_hint:
            lines.append(f"⚠ {draft.salary_hint}")
        lines.extend(self._transaction_lines(draft.transaction))
        lines.extend(draft.notes)
        return "\n".join(lines)

    def _salary_tooltip(self, draft) -> str:
        lines = []
        if draft.duplicate_hint:
            lines.append(draft.duplicate_hint)
        if draft.detection_reason:
            lines.append(draft.detection_reason)
        lines.extend(self._transaction_lines(draft.transaction))
        lines.extend(draft.notes)
        return "\n".join(lines)

    @staticmethod
    def _transaction_lines(transaction) -> list:
        lines = []
        if transaction.operation_type:
            lines.append(f"Operazione: {transaction.operation_type}")
        if transaction.raw_description:
            lines.append(f"Descrizione banca: {transaction.raw_description}")
        if transaction.source_reference:
            lines.append(f"Riferimento: {transaction.source_reference}")
        return lines

    # ------------------------------------------------------------------
    # Accesso ai widget di riga
    # ------------------------------------------------------------------

    @staticmethod
    def _checkbox_of(table: QTableWidget, row: int, column: int) -> QCheckBox | None:
        container = table.cellWidget(row, column)
        return container.property("checkbox") if container is not None else None

    def _row_checkbox(self, row: int, column: int) -> QCheckBox | None:
        """Compatibilita' con i chiamanti che lavorano sulla tabella spese."""
        return self._checkbox_of(self.expense_table, row, column)

    def _sync_draft(self, row: int):
        """Riporta nella bozza spesa quanto l'utente ha scritto nella riga."""
        table = self.expense_table
        draft = self._preview.drafts[row]

        check = self._checkbox_of(table, row, self.COL_SELECT)
        if check is not None:
            draft.selected = check.isChecked()
        remember = self._checkbox_of(table, row, self.COL_REMEMBER)
        if remember is not None:
            draft.remember = remember.isChecked()

        date_edit: QDateEdit = table.cellWidget(row, self.COL_DATE)
        if date_edit is not None:
            draft.expense_date = date_edit.date().toPython()

        supplier_combo: QComboBox = table.cellWidget(row, self.COL_SUPPLIER)
        if supplier_combo is not None:
            draft.supplier = supplier_combo.currentText().strip()

        name_edit: QLineEdit = table.cellWidget(row, self.COL_NAME)
        if name_edit is not None:
            draft.expense_name = name_edit.text().strip()

        category_combo: QComboBox = table.cellWidget(row, self.COL_CATEGORY)
        if category_combo is not None:
            draft.category = category_combo.currentText().strip()

        amount_edit: QLineEdit = table.cellWidget(row, self.COL_AMOUNT)
        if amount_edit is not None:
            draft.tot_amount = self._parse_amount_field(amount_edit.text(), draft.tot_amount)

        iva_combo: QComboBox = table.cellWidget(row, self.COL_IVA)
        if iva_combo is not None:
            try:
                draft.iva_rate = float(iva_combo.currentText().replace(",", "."))
            except ValueError:
                pass

        deducibile_combo: QComboBox = table.cellWidget(row, self.COL_DEDUCIBILE)
        if deducibile_combo is not None:
            draft.deducibile = deducibile_combo.currentText().strip() or "No"

        user_combo: QComboBox = table.cellWidget(row, self.COL_USER_DEDUZIONE)
        if user_combo is not None:
            draft.user_deduzione = user_combo.currentText().strip() if draft.deducibile == "Si" else ""

        account_combo: QComboBox = table.cellWidget(row, self.COL_ACCOUNT)
        if account_combo is not None:
            draft.account = account_combo.currentText().strip()

        return draft

    def _sync_salary_draft(self, row: int):
        """Riporta nella bozza stipendio quanto l'utente ha scritto."""
        table = self.salary_table
        draft = self._preview.salary_drafts[row]

        check = self._checkbox_of(table, row, self.SAL_SELECT)
        if check is not None:
            draft.selected = check.isChecked()

        date_edit: QDateEdit = table.cellWidget(row, self.SAL_DATE)
        if date_edit is not None:
            draft.salary_date = date_edit.date().toPython()

        user_combo: QComboBox = table.cellWidget(row, self.SAL_USER)
        if user_combo is not None:
            draft.user = user_combo.currentText().strip()

        name_edit: QLineEdit = table.cellWidget(row, self.SAL_NAME)
        if name_edit is not None:
            draft.salary_name = name_edit.text().strip()

        amount_edit: QLineEdit = table.cellWidget(row, self.SAL_AMOUNT)
        if amount_edit is not None:
            draft.amount = self._parse_amount_field(amount_edit.text(), draft.amount)

        account_combo: QComboBox = table.cellWidget(row, self.SAL_ACCOUNT)
        if account_combo is not None:
            draft.account = account_combo.currentText().strip()

        return draft

    def _sync_all(self):
        for row in range(self.expense_table.rowCount()):
            self._sync_draft(row)
        for row in range(self.salary_table.rowCount()):
            self._sync_salary_draft(row)

    @staticmethod
    def _parse_amount_field(text: str, fallback: float) -> float:
        from BankStatementServices.Statement_parsing_utils import parse_amount

        value = parse_amount(text)
        if value is None:
            return fallback
        return abs(round(value, 2))

    # ------------------------------------------------------------------
    # Reazioni all'editing
    # ------------------------------------------------------------------

    def _on_expense_identity_changed(self, row: int):
        """
        Fornitore, data o importo sono cambiati: cambia l'identita' della
        spesa, quindi va rifatto il controllo anti-duplicati sulla riga.
        """
        if self._loading or self._preview is None:
            return
        draft = self._sync_draft(row)
        self.import_controller.recompute_status(draft, self._expense_index)
        item = self.expense_table.item(row, self.COL_STATUS)
        if item is not None:
            self._apply_status_to_item(item, draft)
        self._update_summary()

    def _on_salary_identity_changed(self, row: int):
        if self._loading or self._preview is None:
            return
        draft = self._sync_salary_draft(row)
        self.import_controller.recompute_status(draft, self._salary_index)
        item = self.salary_table.item(row, self.SAL_STATUS)
        if item is not None:
            self._apply_status_to_item(item, draft)
        self._update_summary()

    def _on_salary_user_changed(self, row: int):
        """Cambiando utente si riallinea il nome proposto dello stipendio."""
        if self._loading or self._preview is None:
            return
        from BankStatementServices.Statement_draft_mapper import StatementDraftMapper

        draft = self._sync_salary_draft(row)
        name_edit: QLineEdit = self.salary_table.cellWidget(row, self.SAL_NAME)
        if name_edit is not None and draft.user:
            proposed = StatementDraftMapper.build_salary_name(draft.user, draft.salary_date)
            name_edit.setText(proposed)
            draft.salary_name = proposed
        self._on_salary_identity_changed(row)

    # ------------------------------------------------------------------
    # Promozione / retrocessione
    # ------------------------------------------------------------------

    def _promote_row(self, row: int):
        """Sposta una spesa nella scheda stipendi."""
        if self._preview is None or not (0 <= row < len(self._preview.drafts)):
            return
        self._sync_all()
        draft = self._preview.drafts[row]
        try:
            salary = self.import_controller.promote_to_salary(draft)
        except Exception as exc:
            QMessageBox.critical(self, "Operazione non riuscita", str(exc))
            return

        self._preview.drafts.pop(row)
        self._preview.salary_drafts.append(salary)
        self._populate_tables()
        self._update_summary()
        self.tabs.setCurrentIndex(1)
        if not salary.user:
            QMessageBox.information(
                self,
                "Utente da selezionare",
                "La riga e' stata spostata tra gli stipendi, ma non e' stato "
                "riconosciuto automaticamente un utente: selezionalo nella colonna "
                "«Utente» prima di salvare.",
            )

    def _demote_row(self, row: int):
        """Riporta uno stipendio nella scheda spese."""
        if self._preview is None or not (0 <= row < len(self._preview.salary_drafts)):
            return
        self._sync_all()
        draft = self._preview.salary_drafts[row]
        try:
            expense = self.import_controller.demote_to_expense(
                draft, self._preview.default_account
            )
        except Exception as exc:
            QMessageBox.critical(self, "Operazione non riuscita", str(exc))
            return

        self._preview.salary_drafts.pop(row)
        self._preview.drafts.append(expense)
        self._populate_tables()
        self._update_summary()
        self.tabs.setCurrentIndex(0)

    # ------------------------------------------------------------------
    # Selezione e filtri
    # ------------------------------------------------------------------

    def _current_table(self) -> QTableWidget:
        return self.salary_table if self.tabs.currentIndex() == 1 else self.expense_table

    def _current_drafts(self) -> list:
        if self._preview is None:
            return []
        return self._preview.salary_drafts if self.tabs.currentIndex() == 1 else self._preview.drafts

    def _select_column(self) -> int:
        return self.SAL_SELECT if self.tabs.currentIndex() == 1 else self.COL_SELECT

    def _set_all_selected(self, selected: bool):
        table = self._current_table()
        column = self._select_column()
        for row in range(table.rowCount()):
            if table.isRowHidden(row):
                continue
            check = self._checkbox_of(table, row, column)
            if check is not None:
                check.setChecked(selected)
        self._update_summary()

    def _select_only_new(self):
        table = self._current_table()
        column = self._select_column()
        for row, draft in enumerate(self._current_drafts()):
            check = self._checkbox_of(table, row, column)
            if check is not None:
                check.setChecked(not draft.status.is_duplicate)
        self._update_summary()

    def _apply_filters(self):
        if self._preview is None:
            return
        needle = self.search_edit.text().strip().casefold()
        hide_duplicates = self.hide_duplicates_check.isChecked()

        for table, drafts, haystack_of in (
            (self.expense_table, self._preview.drafts, self._expense_haystack),
            (self.salary_table, self._preview.salary_drafts, self._salary_haystack),
        ):
            for row, draft in enumerate(drafts):
                hidden = hide_duplicates and draft.status.is_duplicate
                if not hidden and needle:
                    hidden = needle not in haystack_of(draft)
                table.setRowHidden(row, hidden)
        self._update_summary()

    @staticmethod
    def _expense_haystack(draft) -> str:
        return " ".join(
            (
                draft.supplier,
                draft.expense_name,
                draft.category,
                draft.transaction.merchant,
                draft.transaction.raw_description,
            )
        ).casefold()

    @staticmethod
    def _salary_haystack(draft) -> str:
        return " ".join(
            (
                draft.user,
                draft.salary_name,
                draft.transaction.merchant,
                draft.transaction.raw_description,
            )
        ).casefold()

    def _selected_counts(self) -> tuple[int, float, int, float]:
        n_expenses = n_salaries = 0
        tot_expenses = tot_salaries = 0.0

        for row, draft in enumerate(self._preview.drafts):
            check = self._checkbox_of(self.expense_table, row, self.COL_SELECT)
            if check is not None and check.isChecked():
                n_expenses += 1
                amount_edit: QLineEdit = self.expense_table.cellWidget(row, self.COL_AMOUNT)
                tot_expenses += self._parse_amount_field(
                    amount_edit.text() if amount_edit else "", draft.tot_amount
                )

        for row, draft in enumerate(self._preview.salary_drafts):
            check = self._checkbox_of(self.salary_table, row, self.SAL_SELECT)
            if check is not None and check.isChecked():
                n_salaries += 1
                amount_edit: QLineEdit = self.salary_table.cellWidget(row, self.SAL_AMOUNT)
                tot_salaries += self._parse_amount_field(
                    amount_edit.text() if amount_edit else "", draft.amount
                )

        return n_expenses, tot_expenses, n_salaries, tot_salaries

    def _update_summary(self):
        if self._preview is None:
            self.summary_label.setText("Nessun file caricato.")
            return
        n_exp, tot_exp, n_sal, tot_sal = self._selected_counts()
        self.summary_label.setText(
            f"Spese selezionate {n_exp}/{len(self._preview.drafts)} — {tot_exp:.2f} €"
            f"   ·   Stipendi selezionati {n_sal}/{len(self._preview.salary_drafts)} — {tot_sal:.2f} €"
            f"   ·   {self._preview.duplicates_count} gia' presenti"
        )

    def _update_enabled_state(self):
        has_preview = self._preview is not None and bool(self._preview.all_drafts)
        for widget in (
            self.select_all_button,
            self.select_none_button,
            self.select_new_button,
            self.hide_duplicates_check,
            self.search_edit,
            self.save_button,
        ):
            widget.setEnabled(has_preview)

    # ------------------------------------------------------------------
    # Salvataggio
    # ------------------------------------------------------------------

    def _save_selected(self):
        if self._preview is None:
            return

        self._sync_all()

        selected_expenses = [d for d in self._preview.drafts if d.selected]
        selected_salaries = [d for d in self._preview.salary_drafts if d.selected]
        if not selected_expenses and not selected_salaries:
            QMessageBox.information(
                self, "Nessuna riga selezionata", "Seleziona almeno una riga da importare."
            )
            return

        invalid = self._validate(selected_expenses, selected_salaries)
        if invalid:
            QMessageBox.critical(self, "Dati non validi", "\n".join(invalid[:12]))
            return

        duplicates = [
            d for d in (selected_expenses + selected_salaries) if d.status.is_duplicate
        ]
        new_suppliers = sorted({d.supplier for d in selected_expenses if d.supplier_is_new})

        confirmation = []
        if selected_expenses:
            confirmation.append(f"Spese da salvare: {len(selected_expenses)}.")
        if selected_salaries:
            confirmation.append(f"\nStipendi da salvare: {len(selected_salaries)}.")
        if duplicates:
            confirmation.append(
                f"\n\n⚠ {len(duplicates)} righe risultano gia' presenti in archivio e "
                "verranno salvate comunque come nuovi record."
            )
        if new_suppliers:
            preview_names = ", ".join(new_suppliers[:6])
            more = f" e altri {len(new_suppliers) - 6}" if len(new_suppliers) > 6 else ""
            confirmation.append(f"\n\nVerranno creati i fornitori: {preview_names}{more}.")
        confirmation.append("\n\nProcedere?")

        answer = QMessageBox.question(
            self,
            "Conferma import",
            "".join(confirmation),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return

        result = self.import_controller.save_drafts(
            self._preview, selected_expenses, selected_salaries
        )

        if result.has_errors:
            details = "\n".join(f"• {name}: {message}" for name, message in result.errors[:12])
            more = len(result.errors) - 12
            if more > 0:
                details += f"\n… e altri {more} errori."
            QMessageBox.warning(
                self,
                "Import completato con errori",
                f"Spese salvate: {result.saved}.\nStipendi salvati: {result.saved_salaries}.\n"
                f"Non salvate: {len(result.errors)}.\n\n{details}",
            )
        else:
            message = f"Spese importate: {result.saved}."
            if result.saved_salaries:
                message += f"\nStipendi importati: {result.saved_salaries}."
            if result.remembered:
                message += f"\nProfili memorizzati tra le spese note: {result.remembered}."
            if result.created_suppliers:
                message += f"\nFornitori creati: {len(result.created_suppliers)}."
            QMessageBox.information(self, "Import completato", message)

        if result.total_saved and self.on_expenses_imported is not None:
            self.on_expenses_imported(result.total_saved)

        if result.total_saved:
            self.accept()

    def _validate(self, expense_drafts, salary_drafts) -> list:
        errors = []
        for draft in expense_drafts:
            label = draft.expense_name or draft.transaction.merchant or "(senza nome)"
            problem = self.import_controller._validate_expense_draft(draft)
            if problem:
                errors.append(f"• [Spesa] {label}: {problem}")
        for draft in salary_drafts:
            label = draft.salary_name or draft.user or draft.transaction.merchant or "(senza nome)"
            problem = self.import_controller._validate_salary_draft(draft)
            if problem:
                errors.append(f"• [Stipendio] {label}: {problem}")
        return errors
