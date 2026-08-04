"""
Controller dell'import semi-automatico da estratto conto.

Orchestra i servizi che compongono la funzione:

- ``BankStatementServices`` legge il file e produce i movimenti;
- ``StatementDraftMapper`` li classifica e trasforma in bozze gia'
  compilate (default di configurazione + autofill dalle spese note);
- ``ExpenseController`` / ``SalaryController`` salvano le bozze
  confermate dall'utente, ciascuna nella propria tabella.

**Due destinazioni, non una.** Un bonifico a una partita IVA del gruppo
non e' una spesa ma uno stipendio: il mapper lo riconosce e produce un
``SalaryDraft`` invece di un ``ExpenseDraft``. La preview mostra due
elenchi distinti e permette di spostare una riga dall'uno all'altro; il
salvataggio instrada ogni bozza sul controller giusto.

In mezzo il controller mette i due controlli anti-duplicato richiesti:

1. **per singolo movimento** — fingerprint ``controparte + data +
   importo`` confrontato con quanto gia' presente in archivio (vedi
   ``Utils/Import_fingerprint.py``). Spese e stipendi hanno indici
   separati, perche' vivono in tabelle diverse;
2. **per finestra temporale** — sovrapposizione del periodo del file con
   quelli gia' importati, letta da ``bank_import_history.json``.

Il controller non conosce Qt: la view gli chiede una preview e gli
restituisce le bozze confermate.
"""

from dataclasses import dataclass, field

from BankStatementServices import parse_statement
from BankStatementServices.Known_expenses_service import KnownExpensesService
from BankStatementServices.Statement_draft_mapper import (
    DraftStatus,
    ExpenseDraft,
    SalaryDraft,
    StatementDraftMapper,
)
from BankStatementServices.Statement_models import ParsedStatement
from Gestionale_Enums import (
    AUTO_CREATED_SUPPLIER_NOTE,
    DBAccountsColumns,
    DBExpensesColumns,
    DBSalariesColumns,
    DBSuppliersColumns,
    DBUsersColumns,
    RegimeFiscale,
)
from Utils.Import_fingerprint import ImportFingerprintIndex


@dataclass
class ImportPreview:
    """Tutto cio' che serve alla view per mostrare l'anteprima."""

    statement: ParsedStatement
    drafts: list = field(default_factory=list)
    """Bozze di spesa."""

    salary_drafts: list = field(default_factory=list)
    """Bozze di stipendio."""

    overlapping_imports: list = field(default_factory=list)
    supplier_names: list = field(default_factory=list)
    account_names: list = field(default_factory=list)
    category_values: list = field(default_factory=list)
    iva_rates: list = field(default_factory=list)
    deductible_user_names: list = field(default_factory=list)
    all_user_names: list = field(default_factory=list)
    default_account: str = ""

    @property
    def all_drafts(self) -> list:
        return list(self.drafts) + list(self.salary_drafts)

    @property
    def duplicates_count(self) -> int:
        return sum(1 for draft in self.all_drafts if draft.status.is_duplicate)

    @property
    def new_count(self) -> int:
        return sum(1 for draft in self.all_drafts if not draft.status.is_duplicate)


@dataclass
class ImportResult:
    """Esito del salvataggio."""

    saved: int = 0
    """Spese salvate."""

    saved_salaries: int = 0
    skipped: int = 0
    remembered: int = 0
    created_suppliers: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    """Lista di ``(nome, messaggio)`` per le righe non salvate."""

    @property
    def total_saved(self) -> int:
        return self.saved + self.saved_salaries

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)


class BankStatementImportController:

    INVOICE_PLACEHOLDER = "Fattura non ancora emessa"

    def __init__(
        self,
        expense_controller,
        supplier_controller,
        salary_controller,
        expenses_query_service,
        suppliers_query_service,
        account_query_service,
        user_query_service,
        salary_query_service,
        known_expenses_service: KnownExpensesService,
        bank_import_history_manager,
        catalogo_elenchi: dict,
        fiscal_settings,
    ):
        self.expense_controller = expense_controller
        self.supplier_controller = supplier_controller
        self.salary_controller = salary_controller
        self.expenses_query_service = expenses_query_service
        self.suppliers_query_service = suppliers_query_service
        self.account_query_service = account_query_service
        self.user_query_service = user_query_service
        self.salary_query_service = salary_query_service
        self.known_expenses_service = known_expenses_service
        self.bank_import_history_manager = bank_import_history_manager
        self.catalogo_elenchi = catalogo_elenchi or {}
        self.fiscal_settings = fiscal_settings

        self._mapper: StatementDraftMapper | None = None

    # ------------------------------------------------------------------
    # Preview
    # ------------------------------------------------------------------

    def prepare_import(self, file_path: str) -> ImportPreview:
        """
        Legge il file e prepara le bozze di spesa e di stipendio.

        Solleva ``ValueError`` se il formato non e' riconosciuto o il file
        non contiene movimenti leggibili: sono i due casi in cui non c'e'
        proprio nulla da mostrare all'utente.
        """
        statement = parse_statement(file_path)

        # Le spese note possono essere cambiate dall'ultimo import
        # (anche da un salvataggio manuale): rileggiamo sempre.
        self.known_expenses_service.reload()

        suppliers = self.suppliers_query_service.retrieve_suppliers_map_list(year=-1)
        accounts = self.account_query_service.retrieve_accounts_map_list()
        supplier_names = [s[DBSuppliersColumns.NAME.value] for s in suppliers]
        account_names = [a[DBAccountsColumns.NAME.value] for a in accounts]
        all_user_names = self._user_names(only_deductible=False)

        self._mapper = StatementDraftMapper(
            catalogo_elenchi=self.catalogo_elenchi,
            fiscal_settings=self.fiscal_settings,
            known_expenses_service=self.known_expenses_service,
            supplier_names=supplier_names,
            account_names=account_names,
            user_names=all_user_names,
            account_by_user=self._account_by_user(accounts),
        )
        expense_drafts, salary_drafts = self._mapper.build_drafts(statement)

        self._flag_duplicates(expense_drafts, salary_drafts, statement)

        period_start, period_end = statement.effective_period()
        overlaps = self.bank_import_history_manager.find_overlaps(
            source_key=statement.source_key,
            period_start=period_start,
            period_end=period_end,
            account=statement.account_hint or "",
        )

        return ImportPreview(
            statement=statement,
            drafts=expense_drafts,
            salary_drafts=salary_drafts,
            overlapping_imports=overlaps,
            supplier_names=sorted(supplier_names, key=str.casefold),
            account_names=account_names,
            category_values=self._category_values(),
            iva_rates=self._iva_rates(),
            deductible_user_names=self._user_names(only_deductible=True),
            all_user_names=all_user_names,
            default_account=self._mapper.default_account_for(statement),
        )

    # ------------------------------------------------------------------
    # Promozione / retrocessione dalla preview
    # ------------------------------------------------------------------

    def promote_to_salary(self, draft: ExpenseDraft) -> SalaryDraft:
        """Trasforma una bozza di spesa in bozza di stipendio."""
        if self._mapper is None:
            raise RuntimeError("Nessun import in corso.")
        salary = self._mapper.promote_to_salary(draft)
        self.recompute_status(salary)
        return salary

    def demote_to_expense(self, draft: SalaryDraft, default_account: str = "") -> ExpenseDraft:
        """Riporta una bozza di stipendio tra le spese."""
        if self._mapper is None:
            raise RuntimeError("Nessun import in corso.")
        expense = self._mapper.demote_to_expense(draft, default_account)
        self.recompute_status(expense)
        return expense

    # ------------------------------------------------------------------
    # Anti-duplicati
    # ------------------------------------------------------------------

    def _flag_duplicates(self, expense_drafts: list, salary_drafts: list, statement: ParsedStatement):
        """
        Marca le bozze gia' presenti in archivio o gia' importate.

        Le righe duplicate vengono deselezionate ma restano visibili: se
        l'utente sa che si tratta di movimenti realmente distinti puo'
        rimetterle in gioco con la spunta.
        """
        already_imported = self.bank_import_history_manager.known_fingerprints(statement.source_key)

        for drafts, index, label in (
            (expense_drafts, self.build_expense_index(), "spesa"),
            (salary_drafts, self.build_salary_index(), "stipendio"),
        ):
            for draft in drafts:
                fingerprint = draft.fingerprint
                if index.consume(fingerprint):
                    existing = index.sample_for(fingerprint) or {}
                    draft.status = DraftStatus.GIA_IN_ARCHIVIO
                    draft.selected = False
                    name = existing.get(
                        DBExpensesColumns.NAME.value if label == "spesa" else DBSalariesColumns.NAME.value,
                        "",
                    )
                    draft.duplicate_hint = (
                        f"Gia' presente in archivio: «{name}»" if name
                        else f"Un {label} con stessa controparte, data e importo e' gia' in archivio."
                    )
                elif fingerprint in already_imported:
                    draft.status = DraftStatus.GIA_IMPORTATA
                    draft.selected = False
                    draft.duplicate_hint = (
                        "Questo movimento risulta gia' importato da un estratto conto "
                        "precedente (il record potrebbe essere stato cancellato a mano)."
                    )

    def build_expense_index(self) -> ImportFingerprintIndex:
        expenses = self.expenses_query_service.retrieve_expenses_map_list(year=-1)
        suppliers_by_id = {
            supplier[DBSuppliersColumns.ID.value]: supplier
            for supplier in self.suppliers_query_service.retrieve_suppliers_map_list(year=-1)
        }
        return ImportFingerprintIndex.from_expenses(expenses, suppliers_by_id)

    def build_salary_index(self) -> ImportFingerprintIndex:
        salaries = self.salary_query_service.retrieve_salaries_map_list(year=-1)
        users_by_id = {
            user[DBUsersColumns.ID.value]: user
            for user in self.user_query_service.retrieve_users_map_list()
        }
        return ImportFingerprintIndex.from_salaries(salaries, users_by_id)

    # Nome storico mantenuto per i chiamanti esistenti.
    _build_fingerprint_index = build_expense_index

    def recompute_status(self, draft, index: ImportFingerprintIndex = None) -> DraftStatus:
        """
        Ricalcola lo stato di una bozza dopo una modifica dell'utente.

        Serve alla preview: se l'utente cambia controparte, data o
        importo, l'identita' del movimento cambia e con essa l'esito del
        controllo anti-duplicati.
        """
        is_salary = isinstance(draft, SalaryDraft)
        if index is None:
            index = self.build_salary_index() if is_salary else self.build_expense_index()

        if index.matches(draft.fingerprint):
            draft.status = DraftStatus.GIA_IN_ARCHIVIO
            existing = index.sample_for(draft.fingerprint) or {}
            name = existing.get(
                DBSalariesColumns.NAME.value if is_salary else DBExpensesColumns.NAME.value, ""
            )
            draft.duplicate_hint = (
                f"Gia' presente in archivio: «{name}»" if name
                else "Movimento gia' presente in archivio."
            )
        else:
            draft.status = DraftStatus.NUOVA
            draft.duplicate_hint = ""
        return draft.status

    # ------------------------------------------------------------------
    # Salvataggio
    # ------------------------------------------------------------------

    def save_drafts(self, preview: ImportPreview, drafts: list = None, salary_drafts: list = None) -> ImportResult:
        """
        Salva le bozze selezionate e aggiorna spese note + storico import.

        Ogni riga e' indipendente: un errore su una non interrompe le
        altre, viene solo raccolto in ``ImportResult.errors``.
        """
        result = ImportResult()

        expense_candidates = [
            d for d in (drafts if drafts is not None else preview.drafts) if d.selected
        ]
        salary_candidates = [
            d for d in (salary_drafts if salary_drafts is not None else preview.salary_drafts)
            if d.selected
        ]
        if not expense_candidates and not salary_candidates:
            return result

        saved_fingerprints = []
        self._save_expenses(expense_candidates, result, saved_fingerprints)
        self._save_salaries(salary_candidates, result, saved_fingerprints)

        result.skipped = len(preview.all_drafts) - result.total_saved

        if saved_fingerprints:
            period_start, period_end = preview.statement.effective_period()
            self.bank_import_history_manager.record_import(
                source_key=preview.statement.source_key,
                source_label=preview.statement.source_label,
                file_name=preview.statement.file_name,
                period_start=period_start,
                period_end=period_end,
                account=preview.statement.account_hint or "",
                saved_expenses=result.total_saved,
                skipped_duplicates=preview.duplicates_count,
                fingerprints=saved_fingerprints,
            )

        if result.remembered:
            self.known_expenses_service.reload()

        return result

    def _save_expenses(self, candidates: list, result: ImportResult, saved_fingerprints: list):
        if not candidates:
            return
        existing_names = self._existing_expense_names()

        for draft in candidates:
            try:
                # Validazione PRIMA di toccare l'anagrafica: creare il
                # fornitore per una riga che poi non si salva lascerebbe
                # spazzatura in archivio.
                problem = self._validate_expense_draft(draft)
                if problem:
                    result.errors.append((draft.expense_name or "(senza nome)", problem))
                    continue

                created_supplier = self._ensure_supplier(draft.supplier)
                if created_supplier:
                    result.created_suppliers.append(draft.supplier)

                expense_data = draft.to_expense_data(self.INVOICE_PLACEHOLDER)
                expense_data[DBExpensesColumns.NAME.value] = self._unique_name(
                    draft.expense_name, existing_names, prefix=draft.supplier
                )

                success, message = self.expense_controller.save_expense(expense_data)
                if not success:
                    result.errors.append((draft.expense_name, message))
                    continue

                result.saved += 1
                saved_fingerprints.append(draft.fingerprint)

                if draft.remember:
                    self._remember_draft(draft)
                    result.remembered += 1
            except Exception as exc:
                result.errors.append((draft.expense_name, str(exc)))

    def _save_salaries(self, candidates: list, result: ImportResult, saved_fingerprints: list):
        if not candidates:
            return
        existing_names = self._existing_salary_names()

        for draft in candidates:
            try:
                problem = self._validate_salary_draft(draft)
                if problem:
                    result.errors.append((draft.salary_name or "(senza nome)", problem))
                    continue

                salary_data = draft.to_salary_data()
                salary_data[DBSalariesColumns.NAME.value] = self._unique_name(
                    draft.salary_name, existing_names
                )

                success, message = self.salary_controller.save_salary(salary_data)
                if not success:
                    result.errors.append((draft.salary_name, message))
                    continue

                result.saved_salaries += 1
                saved_fingerprints.append(draft.fingerprint)
            except Exception as exc:
                result.errors.append((draft.salary_name, str(exc)))

    # ------------------------------------------------------------------
    # Validazione
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_expense_draft(draft: ExpenseDraft) -> str:
        """Messaggio d'errore se la bozza non e' salvabile, "" se lo e'."""
        if not draft.supplier:
            return "fornitore mancante."
        if not draft.expense_name:
            return "nome spesa mancante."
        if not draft.category:
            return "categoria mancante."
        if not draft.account:
            return "conto corrente mancante: creane uno nella tab Conti prima di importare."
        if draft.expense_date is None:
            return "data di pagamento mancante."
        if not draft.tot_amount or draft.tot_amount <= 0:
            return "importo non valido."
        if draft.deducibile == "Si" and not draft.user_deduzione:
            return "spesa deducibile senza utente su cui imputare la deduzione."
        return ""

    @staticmethod
    def _validate_salary_draft(draft: SalaryDraft) -> str:
        if not draft.user:
            return "utente mancante: indica a chi e' intestato lo stipendio."
        if not draft.salary_name:
            return "nome stipendio mancante."
        if not draft.account:
            return "conto corrente mancante: creane uno nella tab Conti prima di importare."
        if draft.salary_date is None:
            return "data mancante."
        if not draft.amount or draft.amount <= 0:
            return "importo non valido."
        return ""

    # ------------------------------------------------------------------
    # Spese note
    # ------------------------------------------------------------------

    def _remember_draft(self, draft: ExpenseDraft):
        self.known_expenses_service.known_expenses_manager.remember(
            merchant=draft.transaction.merchant or draft.supplier,
            supplier=draft.supplier,
            expense_name=draft.expense_name,
            category=draft.category,
            iva_rate=draft.iva_rate,
            deducibile=draft.deducibile,
            account=draft.account,
            amount=draft.tot_amount,
            user_deduzione=draft.user_deduzione,
        )

    # ------------------------------------------------------------------
    # Anagrafiche
    # ------------------------------------------------------------------

    def _ensure_supplier(self, supplier_name: str) -> bool:
        """
        Crea il fornitore se manca in anagrafica.

        ``ExpenseController.save_expense`` risolve il fornitore per nome e
        si aspetta di trovarlo: senza questo passaggio l'import di un
        esercente nuovo fallirebbe.
        Restituisce True se il fornitore e' stato creato adesso.
        """
        if not supplier_name:
            raise ValueError("Fornitore mancante: indica un fornitore per la spesa.")
        if self.suppliers_query_service.retrieve_supplier_map_by_name(supplier_name) is not None:
            return False

        # Il catalogo e' una lista di coppie (chiave, descrizione). Sulla
        # colonna CATEGORIA si salva la DESCRIZIONE, non la chiave: e' la
        # convenzione del creator manuale dei fornitori, che scrive il
        # testo mostrato nel combo.
        sectors = self.catalogo_elenchi.get("clients_business_sectors") or []
        default_sector = sectors[0][1] if sectors else ""
        success, message = self.supplier_controller.save_supplier(
            {
                DBSuppliersColumns.NAME.value: supplier_name,
                DBSuppliersColumns.CATEGORIA.value: default_sector,
                DBSuppliersColumns.NOTE.value: AUTO_CREATED_SUPPLIER_NOTE,
            }
        )
        if not success:
            raise ValueError(f"Creazione fornitore '{supplier_name}' fallita: {message}")
        return True

    def _existing_expense_names(self) -> set:
        return {
            expense.get(DBExpensesColumns.NAME.value)
            for expense in self.expenses_query_service.retrieve_expenses_map_list(year=-1)
        }

    def _existing_salary_names(self) -> set:
        return {
            salary.get(DBSalariesColumns.NAME.value)
            for salary in self.salary_query_service.retrieve_salaries_map_list(year=-1)
        }

    @staticmethod
    def _unique_name(name: str, existing_names: set, prefix: str = "") -> str:
        """
        Rende univoco il nome finale del record.

        Le colonne NOME di ``expenses`` e ``salaries`` hanno vincolo
        UNIQUE. Per le spese il controller compone il nome finale come
        ``"<fornitore> - <nome>"``, quindi il confronto va fatto sulla
        stringa completa: ``prefix`` serve a questo. Due movimenti
        identici nello stesso giorno (due pedaggi, due caffe') altrimenti
        collidono; qui si aggiunge un progressivo, tenendo conto anche
        dei record salvati poco fa nello stesso import.
        """
        base = name or "Movimento da estratto conto"
        compose = (lambda value: f"{prefix} - {value}") if prefix else (lambda value: value)

        candidate = base
        counter = 2
        while compose(candidate) in existing_names:
            candidate = f"{base} #{counter}"
            counter += 1
        existing_names.add(compose(candidate))
        return candidate

    # ------------------------------------------------------------------
    # Opzioni per i combo della preview
    # ------------------------------------------------------------------

    def _category_values(self) -> list:
        categories = dict(self.catalogo_elenchi.get("expenses_category", []))
        return [value for key, value in categories.items() if key != "ADD_CATEGORY"]

    def _iva_rates(self) -> list:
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

    def _user_names(self, only_deductible: bool) -> list:
        users = self.user_query_service.retrieve_users_map_list()
        names = []
        for user in users:
            if only_deductible and user.get(DBUsersColumns.REGIME_FISCALE.value) != RegimeFiscale.ORDINARIO.value:
                continue
            names.append(
                f"{user[DBUsersColumns.FIRST_NAME.value]} {user[DBUsersColumns.LAST_NAME.value]}"
            )
        return names

    def _account_by_user(self, accounts: list) -> dict:
        """Mappa ``nome utente -> nome conto`` dall'anagrafica utenti.

        Serve al mapper per pre-selezionare, su uno stipendio, il conto
        associato all'utente invece di quello di default della banca.
        """
        accounts_by_id = {a[DBAccountsColumns.ID.value]: a[DBAccountsColumns.NAME.value] for a in accounts}
        mapping = {}
        for user in self.user_query_service.retrieve_users_map_list():
            account_name = accounts_by_id.get(user.get(DBUsersColumns.CONTO_CORRENTE_ID.value))
            if account_name:
                full_name = (
                    f"{user[DBUsersColumns.FIRST_NAME.value]} {user[DBUsersColumns.LAST_NAME.value]}"
                )
                mapping[full_name] = account_name
        return mapping
