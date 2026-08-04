"""
Finestra "Gestione inserimento da estratto conto".

Governa le **spese note**: i profili di compilazione che il gestionale
memorizza quando si salva una spesa con la spunta "Ricorda questa
spesa", e da cui viene precompilata l'anteprima di import di un
estratto conto.

Cosa puo' fare l'utente qui:

- correggere i campi di un profilo (fornitore, nome spesa, categoria,
  aliquota IVA, deducibilita', utente di deduzione, conto) — utile
  soprattutto per i profili nati da un import, dove l'esercente e' stato
  dedotto automaticamente dalla causale della banca;
- **attivare/disattivare** un profilo con la spunta "Attiva": un profilo
  disattivato resta in archivio ma non partecipa piu' all'autofill;
- eliminare i profili non piu' utili.

L'esercente e' il campo su cui avviene il riconoscimento in fase di
import, quindi e' mostrato per primo e con un tooltip esplicativo.

Le modifiche vivono in memoria fino a "Salva": alla conferma il file
``known_expenses.json`` viene riscritto per intero e il servizio di
autofill reindicizzato.
"""

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from Gestionale_Enums import DBAccountsColumns, DBSuppliersColumns, DBUsersColumns, RegimeFiscale
from QTViews.CustomWidgets.QT_no_wheel_widgets import QTNoWheelComboBox

if TYPE_CHECKING:
    from App_context import AppContext


class QTKnownExpensesDialog(QDialog):
    """Editor delle spese note usate per l'autofill dell'import."""

    COL_ENABLED = 0
    COL_MERCHANT = 1
    COL_SUPPLIER = 2
    COL_NAME = 3
    COL_CATEGORY = 4
    COL_IVA = 5
    COL_DEDUCIBILE = 6
    COL_USER_DEDUZIONE = 7
    COL_ACCOUNT = 8
    COL_USAGE = 9

    HEADERS = (
        "Attiva",
        "Esercente (chiave di riconoscimento)",
        "Fornitore",
        "Nome spesa",
        "Categoria",
        "IVA",
        "Deduc.",
        "Deduzione a carico",
        "Conto",
        "Utilizzi",
    )

    NO_USER = ""

    def __init__(self, app_context: "AppContext", parent=None):
        super().__init__(parent)

        self.app_context = app_context
        self.known_expenses_service = app_context.known_expenses_service
        self.suppliers_query_service = app_context.suppliers_query_service
        self.account_query_service = app_context.account_query_service
        self.user_query_service = app_context.user_query_service
        self.fiscal_settings = app_context.fiscal_settings
        self.catalogo_elenchi = app_context.catalogo_elenchi

        self.setWindowTitle("Gestione inserimento da estratto conto")
        self.resize(1320, 720)
        self.setModal(True)

        # ``key -> entry`` originale: conserva i campi che la tabella non
        # mostra (amounts, hits, last_used) per non perderli al salvataggio.
        self._entries: dict = dict(self.known_expenses_service.raw_entries())
        self._row_keys: list = []

        self._supplier_values = self._load_suppliers()
        self._account_values = self._load_accounts()
        self._category_values = self._load_categories()
        self._iva_values = self._load_iva_rates()
        self._user_values = self._load_deductible_users()

        self._build_ui()
        self._populate_table()

    # ------------------------------------------------------------------
    # Sorgenti dati
    # ------------------------------------------------------------------

    def _load_suppliers(self) -> list:
        suppliers = self.suppliers_query_service.retrieve_suppliers_map_list(year=-1)
        return sorted(
            (s[DBSuppliersColumns.NAME.value] for s in suppliers), key=str.casefold
        )

    def _load_accounts(self) -> list:
        accounts = self.account_query_service.retrieve_accounts_map_list()
        return [a[DBAccountsColumns.NAME.value] for a in accounts]

    def _load_categories(self) -> list:
        categories = dict(self.catalogo_elenchi.get("expenses_category", []))
        return [value for key, value in categories.items() if key != "ADD_CATEGORY"]

    def _load_iva_rates(self) -> list:
        aliquote = self.fiscal_settings.aliquota_iva
        values = [
            aliquote.no_iva,
            aliquote.aliquota_iva_ordinaria,
            aliquote.aliquota_iva_ridotta_1,
            aliquote.aliquota_iva_ridotta_2,
            aliquote.aliquota_iva_minima,
        ]
        unique = []
        for value in values:
            try:
                rate = float(value)
            except (TypeError, ValueError):
                continue
            if rate not in unique:
                unique.append(rate)
        return unique

    def _load_deductible_users(self) -> list:
        users = self.user_query_service.retrieve_users_map_list()
        return [
            f"{u[DBUsersColumns.FIRST_NAME.value]} {u[DBUsersColumns.LAST_NAME.value]}"
            for u in users
            if u.get(DBUsersColumns.REGIME_FISCALE.value) == RegimeFiscale.ORDINARIO.value
        ]

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel("Spese note")
        title_font = title.font()
        title_font.setPointSize(15)
        title_font.setBold(True)
        title.setFont(title_font)
        root.addWidget(title)

        intro = QLabel(
            "Queste sono le spese che il gestionale ha imparato a riconoscere: "
            "quando importi un estratto conto, i movimenti dello stesso esercente "
            "vengono precompilati con questi valori.\n"
            "Un profilo si aggiunge salvando una spesa con la spunta «Ricorda questa spesa». "
            "Togli la spunta «Attiva» per tenerlo in archivio escludendolo dall'autofill."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: palette(mid);")
        root.addWidget(intro)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.enable_all_button = QPushButton("Attiva tutte")
        self.enable_all_button.clicked.connect(lambda: self._set_all_enabled(True))
        toolbar.addWidget(self.enable_all_button)

        self.disable_all_button = QPushButton("Disattiva tutte")
        self.disable_all_button.clicked.connect(lambda: self._set_all_enabled(False))
        toolbar.addWidget(self.disable_all_button)

        self.delete_button = QPushButton("Elimina le righe selezionate")
        self.delete_button.setToolTip(
            "Rimuove definitivamente i profili selezionati.\n"
            "Per escluderli solo dall'autofill togli la spunta «Attiva»."
        )
        self.delete_button.clicked.connect(self._delete_selected)
        toolbar.addWidget(self.delete_button)

        toolbar.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Cerca esercente, fornitore, nome spesa…")
        self.search_edit.setMaximumWidth(340)
        self.search_edit.textChanged.connect(self._apply_filter)
        toolbar.addWidget(self.search_edit)

        root.addLayout(toolbar)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(38)

        header: QHeaderView = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.Stretch)
        widths = {
            self.COL_ENABLED: 60,
            self.COL_MERCHANT: 240,
            self.COL_SUPPLIER: 190,
            self.COL_CATEGORY: 190,
            self.COL_IVA: 75,
            self.COL_DEDUCIBILE: 75,
            self.COL_USER_DEDUZIONE: 160,
            self.COL_ACCOUNT: 130,
            self.COL_USAGE: 80,
        }
        for column, width in widths.items():
            self.table.setColumnWidth(column, width)

        root.addWidget(self.table, stretch=1)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.summary_label = QLabel("")
        self.summary_label.setStyleSheet("color: palette(mid);")
        bottom.addWidget(self.summary_label, stretch=1)

        cancel_button = QPushButton("Annulla")
        cancel_button.setMinimumSize(120, 38)
        cancel_button.clicked.connect(self.reject)
        bottom.addWidget(cancel_button)

        save_button = QPushButton("Salva")
        save_button.setMinimumSize(150, 38)
        save_button.setDefault(True)
        save_button.clicked.connect(self._save)
        bottom.addWidget(save_button)

        root.addLayout(bottom)

    # ------------------------------------------------------------------
    # Popolamento
    # ------------------------------------------------------------------

    def _populate_table(self):
        # Ordine stabile e utile: prima le piu' usate, poi alfabetico.
        ordered = sorted(
            self._entries.items(),
            key=lambda item: (-int(item[1].get("hits") or 0), str(item[1].get("merchant") or "").casefold()),
        )

        self._row_keys = []
        self.table.setRowCount(0)
        self.table.setRowCount(len(ordered))

        for row, (key, entry) in enumerate(ordered):
            self._row_keys.append(key)
            self._build_row(row, entry)

        self._update_summary()
        self._apply_filter()

    def _build_row(self, row: int, entry: dict):
        # --- attiva ----------------------------------------------------
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignCenter)
        enabled_check = QCheckBox()
        enabled_check.setChecked(bool(entry.get("enabled", True)))
        enabled_check.setToolTip(
            "Se disattiva, il profilo resta in archivio ma non viene usato\n"
            "per precompilare le spese durante l'import di un estratto conto."
        )
        enabled_check.toggled.connect(self._update_summary)
        layout.addWidget(enabled_check)
        container.setProperty("checkbox", enabled_check)
        self.table.setCellWidget(row, self.COL_ENABLED, container)

        # --- esercente -------------------------------------------------
        merchant_edit = QLineEdit(str(entry.get("merchant") or ""))
        merchant_edit.setToolTip(
            "Nome con cui l'esercente compare nell'estratto conto.\n"
            "E' la chiave con cui il movimento viene riconosciuto: modificalo\n"
            "solo se il riconoscimento automatico sbaglia."
        )
        self.table.setCellWidget(row, self.COL_MERCHANT, merchant_edit)

        # --- fornitore -------------------------------------------------
        # Editabile: un profilo puo' puntare a un fornitore non ancora in
        # anagrafica, che verra' creato al primo import che lo usa.
        supplier_combo = QTNoWheelComboBox()
        supplier_combo.setEditable(True)
        supplier_combo.setInsertPolicy(QComboBox.NoInsert)
        supplier_value = str(entry.get("supplier") or "")
        values = list(self._supplier_values)
        if supplier_value and supplier_value not in values:
            values.insert(0, supplier_value)
        supplier_combo.addItems(values)
        supplier_combo.setCurrentText(supplier_value)
        self.table.setCellWidget(row, self.COL_SUPPLIER, supplier_combo)

        # --- nome spesa ------------------------------------------------
        name_edit = QLineEdit(str(entry.get("expense_name") or ""))
        self.table.setCellWidget(row, self.COL_NAME, name_edit)

        # --- categoria -------------------------------------------------
        self.table.setCellWidget(
            row, self.COL_CATEGORY, self._combo(self._category_values, entry.get("category"))
        )

        # --- IVA -------------------------------------------------------
        iva_rate = entry.get("iva_rate")
        iva_text = f"{float(iva_rate):g}" if isinstance(iva_rate, (int, float)) else ""
        self.table.setCellWidget(
            row, self.COL_IVA, self._combo([f"{r:g}" for r in self._iva_values], iva_text)
        )

        # --- deducibile + utente ----------------------------------------
        deducibile_combo = self._combo(["No", "Si"], entry.get("deducibile") or "No")
        self.table.setCellWidget(row, self.COL_DEDUCIBILE, deducibile_combo)

        user_combo = self._combo(
            [self.NO_USER] + self._user_values, entry.get("user_deduzione") or self.NO_USER
        )
        user_combo.setEnabled((entry.get("deducibile") or "No") == "Si")
        deducibile_combo.currentTextChanged.connect(
            lambda value, combo=user_combo: self._on_deducibile_changed(value, combo)
        )
        self.table.setCellWidget(row, self.COL_USER_DEDUZIONE, user_combo)

        # --- conto -----------------------------------------------------
        self.table.setCellWidget(
            row, self.COL_ACCOUNT, self._combo(self._account_values, entry.get("account"))
        )

        # --- utilizzi (sola lettura) ------------------------------------
        hits = int(entry.get("hits") or 0)
        usage_item = QTableWidgetItem(str(hits))
        usage_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        usage_item.setTextAlignment(Qt.AlignCenter)
        last_used = str(entry.get("last_used") or "")
        amounts = [a for a in (entry.get("amounts") or []) if isinstance(a, (int, float))]
        tooltip = [f"Usata {hits} volte."]
        if last_used:
            tooltip.append(f"Ultimo utilizzo: {last_used}")
        if amounts:
            tooltip.append(
                "Importi memorizzati: "
                + ", ".join(f"{a:.2f} €" for a in amounts[-5:])
            )
        usage_item.setToolTip("\n".join(tooltip))
        self.table.setItem(row, self.COL_USAGE, usage_item)

    def _combo(self, values, current) -> QComboBox:
        combo = QTNoWheelComboBox()
        combo.addItems([str(value) for value in values])
        text = "" if current is None else str(current)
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

    # ------------------------------------------------------------------
    # Azioni
    # ------------------------------------------------------------------

    def _row_checkbox(self, row: int) -> QCheckBox | None:
        container = self.table.cellWidget(row, self.COL_ENABLED)
        return container.property("checkbox") if container is not None else None

    def _set_all_enabled(self, enabled: bool):
        for row in range(self.table.rowCount()):
            if self.table.isRowHidden(row):
                continue
            check = self._row_checkbox(row)
            if check is not None:
                check.setChecked(enabled)
        self._update_summary()

    def _delete_selected(self):
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            QMessageBox.information(
                self, "Nessuna riga selezionata", "Seleziona le righe da eliminare."
            )
            return

        answer = QMessageBox.question(
            self,
            "Conferma eliminazione",
            f"Eliminare definitivamente {len(rows)} profili di spesa nota?\n\n"
            "Le spese gia' registrate in archivio non vengono toccate: si perde "
            "solo la precompilazione automatica per questi esercenti.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        for row in rows:
            key = self._row_keys[row]
            self._entries.pop(key, None)
            self.table.removeRow(row)
            del self._row_keys[row]
        self._update_summary()

    def _apply_filter(self):
        needle = self.search_edit.text().strip().casefold()
        for row in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            haystack = " ".join(
                (
                    self._text_of(row, self.COL_MERCHANT),
                    self._text_of(row, self.COL_SUPPLIER),
                    self._text_of(row, self.COL_NAME),
                    self._text_of(row, self.COL_CATEGORY),
                )
            ).casefold()
            self.table.setRowHidden(row, needle not in haystack)

    def _text_of(self, row: int, column: int) -> str:
        widget = self.table.cellWidget(row, column)
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        return ""

    def _update_summary(self):
        total = self.table.rowCount()
        active = sum(
            1
            for row in range(total)
            if (self._row_checkbox(row) is not None and self._row_checkbox(row).isChecked())
        )
        self.summary_label.setText(
            f"{total} spese note — {active} attive per l'autofill, {total - active} disattivate"
            if total
            else "Nessuna spesa nota memorizzata: salva una spesa con la spunta "
                 "«Ricorda questa spesa» per iniziare."
        )

    # ------------------------------------------------------------------
    # Salvataggio
    # ------------------------------------------------------------------

    def _collect(self) -> tuple[dict, list]:
        """Ricostruisce la mappa completa dei profili dalla tabella.

        Restituisce ``(entries, errori)``. La chiave del profilo NON viene
        ricalcolata dall'esercente: cambiarla romperebbe la corrispondenza
        con i profili gia' in archivio senza dare alcun vantaggio, dato
        che il matching lavora sul campo ``merchant``.
        """
        entries: dict = {}
        errors: list = []

        for row, key in enumerate(self._row_keys):
            original = dict(self._entries.get(key) or {})

            merchant = self._text_of(row, self.COL_MERCHANT).strip()
            expense_name = self._text_of(row, self.COL_NAME).strip()
            if not merchant:
                errors.append(f"Riga {row + 1}: l'esercente non puo' essere vuoto.")
                continue
            if not expense_name:
                errors.append(f"Riga {row + 1} ({merchant}): il nome spesa non puo' essere vuoto.")
                continue

            deducibile = self._text_of(row, self.COL_DEDUCIBILE).strip() or "No"
            user_deduzione = (
                self._text_of(row, self.COL_USER_DEDUZIONE).strip() if deducibile == "Si" else ""
            )
            if deducibile == "Si" and not user_deduzione:
                errors.append(
                    f"Riga {row + 1} ({merchant}): spesa deducibile senza utente di deduzione."
                )
                continue

            try:
                iva_rate = float(self._text_of(row, self.COL_IVA).replace(",", "."))
            except ValueError:
                iva_rate = original.get("iva_rate")

            check = self._row_checkbox(row)

            original.update(
                {
                    "merchant": merchant,
                    "supplier": self._text_of(row, self.COL_SUPPLIER).strip(),
                    "expense_name": expense_name,
                    "category": self._text_of(row, self.COL_CATEGORY).strip(),
                    "iva_rate": iva_rate,
                    "deducibile": deducibile,
                    "user_deduzione": user_deduzione,
                    "account": self._text_of(row, self.COL_ACCOUNT).strip(),
                    "enabled": bool(check.isChecked()) if check is not None else True,
                }
            )
            entries[key] = original

        return entries, errors

    def _save(self):
        entries, errors = self._collect()
        if errors:
            QMessageBox.critical(
                self, "Dati non validi", "\n".join(f"• {error}" for error in errors[:12])
            )
            return

        try:
            self.known_expenses_service.replace_all(entries)
        except Exception as exc:
            QMessageBox.critical(self, "Errore", f"Salvataggio fallito: {exc}")
            return

        active = sum(1 for entry in entries.values() if entry.get("enabled", True))
        QMessageBox.information(
            self,
            "Modifiche salvate",
            f"Spese note salvate: {len(entries)} ({active} attive per l'autofill).",
        )
        self.accept()
