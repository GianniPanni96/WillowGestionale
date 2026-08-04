"""
Traduzione da movimento bancario a bozza salvabile.

E' il punto in cui il mondo "estratto conto" incontra il dominio del
gestionale. Ogni uscita viene classificata e diventa una bozza di uno
dei due tipi:

- ``ExpenseDraft``  -> tabella ``expenses``;
- ``SalaryDraft``   -> tabella ``salaries``.

**Perche' due tipi.** Un bonifico a una partita IVA del gruppo non e'
una spesa: e' uno stipendio, e le due tabelle hanno colonne diverse
(la spesa ha fornitore, categoria, IVA e deducibilita'; lo stipendio ha
solo utente, importo, data e conto). Trattarli come un'unica riga
significherebbe o sporcare le spese con record che non lo sono, o
inventare campi finti per gli stipendi.

**Come si classifica.** Se il nome della controparte corrisponde a un
utente del sistema il movimento e' con ogni probabilita' uno stipendio;
la confidenza sale se l'uscita e' avvenuta per bonifico (un pagamento
POS a nome di un utente sarebbe piu' verosimilmente una spesa anticipata).
La classificazione e' solo una proposta: l'anteprima permette sempre di
promuovere una spesa a stipendio e viceversa.

L'ordine di precedenza dei valori proposti per una spesa e':

1. la **spesa nota** che ha fatto match sull'esercente (e sull'importo);
2. il **dato dedotto dal movimento** (data, importo, esercente,
   categoria suggerita dal tipo operazione);
3. il **default di configurazione** (aliquota IVA ordinaria, categoria
   di default, primo conto disponibile).

Nessun campo viene lasciato vuoto se esiste un default sensato: la
preview serve a correggere, non a compilare da zero.
"""

from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from BankStatementServices.Known_expenses_service import KnownExpenseMatch, KnownExpensesService
from BankStatementServices.Statement_models import StatementTransaction
from BankStatementServices.Statement_parsing_utils import (
    collapse_spaces,
    merchant_match_key,
    merchant_similarity,
    normalize_key,
)
from Gestionale_Enums import DBExpensesColumns, DBSalariesColumns
from Utils.Import_fingerprint import build_expense_fingerprint, build_salary_fingerprint


class DraftStatus(Enum):
    """Esito del controllo anti-duplicati per una riga di preview."""

    NUOVA = "NUOVA"
    GIA_IN_ARCHIVIO = "GIA_IN_ARCHIVIO"
    GIA_IMPORTATA = "GIA_IMPORTATA"

    @property
    def label(self) -> str:
        return {
            DraftStatus.NUOVA: "Nuova",
            DraftStatus.GIA_IN_ARCHIVIO: "Gia' in archivio",
            DraftStatus.GIA_IMPORTATA: "Gia' importata",
        }[self]

    @property
    def is_duplicate(self) -> bool:
        return self is not DraftStatus.NUOVA


@dataclass
class _BaseDraft:
    """Parte comune alle due bozze: cio' che serve alla preview."""

    transaction: StatementTransaction

    selected: bool = True
    """Spunta "importa questa riga"."""

    status: DraftStatus = DraftStatus.NUOVA
    duplicate_hint: str = ""
    notes: list = field(default_factory=list)


@dataclass
class ExpenseDraft(_BaseDraft):
    """
    Riga della preview spese: una spesa candidata, modificabile.

    I nomi dei campi restano quelli del dominio (fornitore, categoria,
    ...); la conversione nel dizionario atteso da
    ``ExpenseController.save_expense`` avviene in ``to_expense_data``.
    """

    supplier: str = ""
    expense_name: str = ""
    category: str = ""
    expense_date: date | None = None
    tot_amount: float = 0.0
    iva_rate: float = 0.0
    deducibile: str = "No"
    user_deduzione: str = ""
    user_anticipo: str = ""
    account: str = ""

    remember: bool = False
    """Spunta "ricorda questa spesa": al salvataggio il profilo finisce
    tra le spese note e alimentera' l'autofill dei prossimi import."""

    autofill_source: str = ""
    """Descrizione leggibile dell'origine dell'autofill (nome della
    spesa nota agganciata), vuota se i campi sono solo default."""

    supplier_is_new: bool = False
    """True se il fornitore proposto non esiste ancora in anagrafica e
    verra' creato al salvataggio."""

    salary_hint: str = ""
    """Valorizzato quando il movimento somiglia a uno stipendio ma e'
    rimasto tra le spese: spiega all'utente perche' potrebbe volerlo
    promuovere."""

    # ------------------------------------------------------------------

    @property
    def fingerprint(self) -> str:
        return build_expense_fingerprint(self.supplier, self.expense_date, self.tot_amount)

    def to_expense_data(self, invoice_placeholder: str = "Fattura non ancora emessa") -> dict:
        """Dizionario nel formato atteso da ``ExpenseController.save_expense``."""
        return {
            "NOME FORNITORE": self.supplier,
            DBExpensesColumns.CATEGORY.value: self.category,
            DBExpensesColumns.NAME.value: self.expense_name,
            DBExpensesColumns.DATE.value: self.expense_date.isoformat() if self.expense_date else "",
            DBExpensesColumns.DEDUCIBILE.value: self.deducibile,
            "DEDUZIONE A CARICO": self.user_deduzione or None,
            "ALIQUOTA IVA": self.iva_rate,
            DBExpensesColumns.TOT_AMOUNT.value: f"{self.tot_amount:.2f}",
            "QUALCUNO HA ANTICIPATO?": self.user_anticipo or "",
            "FATTURA ASSOCIATA": invoice_placeholder,
            "CONTO": self.account,
        }


@dataclass
class SalaryDraft(_BaseDraft):
    """
    Riga della preview stipendi.

    Molto piu' scarna della spesa: la tabella ``salaries`` ha solo nome,
    utente, data, importo e conto. Niente IVA, categoria o deducibilita',
    che per uno stipendio non hanno significato.
    """

    user: str = ""
    salary_name: str = ""
    salary_date: date | None = None
    amount: float = 0.0
    account: str = ""

    detection_reason: str = ""
    """Perche' il movimento e' stato classificato come stipendio: viene
    mostrato in preview cosi' l'utente puo' valutare se accettare la
    proposta o riportarlo tra le spese."""

    confidence: float = 0.0
    """Confidenza della classificazione, in [0, 1]."""

    # ------------------------------------------------------------------

    @property
    def fingerprint(self) -> str:
        return build_salary_fingerprint(self.user, self.salary_date, self.amount)

    def to_salary_data(self) -> dict:
        """Dizionario nel formato atteso da ``SalaryController.save_salary``."""
        return {
            "NOME UTENTE": self.user,
            DBSalariesColumns.NAME.value: self.salary_name,
            DBSalariesColumns.DATE.value: self.salary_date.isoformat() if self.salary_date else "",
            DBSalariesColumns.AMOUNT.value: f"{self.amount:.2f}",
            "CONTO": self.account,
        }


class StatementDraftMapper:
    """Costruisce le bozze (spese e stipendi) a partire dai movimenti."""

    DEFAULT_CATEGORY_KEY = "CONSUMABLE_FOR_STUDIO"

    # Soglia oltre la quale un fornitore gia' in anagrafica viene
    # riutilizzato invece di proporne uno nuovo.
    SUPPLIER_MATCH_THRESHOLD = 0.82

    # Somiglianza minima col nome di un utente per prendere in
    # considerazione l'ipotesi "stipendio".
    USER_SIMILARITY_FLOOR = 0.6

    # Confidenza oltre la quale il movimento finisce d'ufficio nella
    # tabella stipendi. Alta di proposito: uno scambio spesa/stipendio e'
    # piu' fastidioso di una mancata proposta, perche' il record va a
    # finire in una tabella diversa.
    SALARY_CONFIDENCE_THRESHOLD = 0.85

    # Tipi di operazione che rendono l'ipotesi "stipendio" piu' solida:
    # uno stipendio si paga con bonifico, non con la carta.
    TRANSFER_OPERATION_HINTS = ("BONIFICO", "PAGAMENTO", "VS DISP", "DISPOSIZIONE", "SEPA")

    # Indizi per pre-selezionare il conto corrente in base alla banca.
    ACCOUNT_HINTS = {
        "revolut": ("revolut",),
        "webank": ("webank", "we bank", "banco bpm", "bpm", "banco"),
    }

    def __init__(
        self,
        catalogo_elenchi: dict,
        fiscal_settings,
        known_expenses_service: KnownExpensesService,
        supplier_names: list,
        account_names: list,
        user_names: list = None,
        account_by_user: dict = None,
    ):
        self.catalogo_elenchi = catalogo_elenchi or {}
        self.fiscal_settings = fiscal_settings
        self.known_expenses_service = known_expenses_service
        self.supplier_names = list(supplier_names or [])
        self.account_names = list(account_names or [])
        self.user_names = list(user_names or [])
        self.account_by_user = dict(account_by_user or {})

        self._categories = dict(self.catalogo_elenchi.get("expenses_category", []))
        self._category_values = {
            value for key, value in self._categories.items() if key != "ADD_CATEGORY"
        }
        self._supplier_index = {
            merchant_match_key(name): name for name in self.supplier_names if name
        }

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    def build_drafts(self, statement, only_expenses: bool = True) -> tuple[list, list]:
        """
        Bozze per i movimenti di un estratto conto.

        Restituisce ``(spese, stipendi)``. Le entrate sono escluse per
        default: un accredito non e' ne' una spesa ne' uno stipendio in
        uscita, e finirebbe per sporcare l'archivio.
        """
        transactions = statement.expenses if only_expenses else statement.transactions
        default_account = self._default_account(statement)

        expense_drafts, salary_drafts = [], []
        for transaction in transactions:
            user, confidence, reason = self._classify_as_salary(transaction)
            if user and confidence >= self.SALARY_CONFIDENCE_THRESHOLD:
                salary_drafts.append(
                    self.build_salary_draft(transaction, user, default_account, confidence, reason)
                )
            else:
                draft = self.build_expense_draft(transaction, default_account)
                # Somiglianza rilevata ma sotto soglia: non promuoviamo
                # d'ufficio, lo segnaliamo cosi' l'utente puo' decidere.
                if user:
                    draft.salary_hint = reason
                expense_drafts.append(draft)

        return expense_drafts, salary_drafts

    def default_account_for(self, statement) -> str:
        return self._default_account(statement)

    # ------------------------------------------------------------------
    # Classificazione spesa / stipendio
    # ------------------------------------------------------------------

    def _classify_as_salary(self, transaction) -> tuple[str, float, str]:
        """
        Valuta se il movimento sia uno stipendio a un utente del gruppo.

        Restituisce ``(nome utente, confidenza, motivazione)``; il nome e'
        vuoto se nessun utente somiglia alla controparte.

        La confidenza parte dalla somiglianza col nome dell'utente e
        cresce se l'uscita e' un bonifico: gli stipendi alle partite IVA
        del gruppo si pagano cosi', mentre un pagamento POS intestato a
        una persona e' piu' probabilmente una spesa anticipata.
        """
        if not self.user_names or not transaction.merchant:
            return "", 0.0, ""

        best_user, best_similarity = "", 0.0
        for user_name in self.user_names:
            similarity = merchant_similarity(transaction.merchant, user_name)
            if similarity > best_similarity:
                best_user, best_similarity = user_name, similarity

        if not best_user or best_similarity < self.USER_SIMILARITY_FLOOR:
            return "", 0.0, ""

        is_transfer = self._looks_like_transfer(transaction)
        confidence = max(0.0, min(best_similarity + (0.1 if is_transfer else -0.15), 1.0))

        reason = (
            f"La controparte «{transaction.merchant}» corrisponde all'utente "
            f"{best_user} del sistema"
        )
        if is_transfer:
            reason += f", e l'uscita e' un {transaction.operation_type or 'bonifico'}"
        else:
            reason += (
                f", ma l'operazione e' «{transaction.operation_type or 'non specificata'}», "
                "non un bonifico"
            )
        reason += f" (confidenza {confidence:.0%})."

        return best_user, confidence, reason

    def _looks_like_transfer(self, transaction) -> bool:
        operation = normalize_key(transaction.operation_type)
        if not operation:
            return False
        # "PAGAMENTO CON CARTA" contiene "PAGAMENTO" ma e' l'opposto di un
        # bonifico: le operazioni con carta vanno escluse esplicitamente.
        if "CARTA" in operation or "POS" in operation:
            return False
        return any(hint in operation for hint in self.TRANSFER_OPERATION_HINTS)

    # ------------------------------------------------------------------
    # Bozza stipendio
    # ------------------------------------------------------------------

    def build_salary_draft(
        self,
        transaction: StatementTransaction,
        user: str,
        default_account: str = "",
        confidence: float = 0.0,
        reason: str = "",
    ) -> SalaryDraft:
        salary_date = transaction.operation_date
        draft = SalaryDraft(
            transaction=transaction,
            user=user,
            salary_name=self.build_salary_name(user, salary_date),
            salary_date=salary_date,
            amount=round(transaction.total, 2),
            account=self._account_for_user(user) or default_account,
            detection_reason=reason,
            confidence=confidence,
        )
        if transaction.fee:
            draft.notes.append(
                f"L'importo include {transaction.fee:.2f} € di commissioni bancarie."
            )
        return draft

    @staticmethod
    def build_salary_name(user: str, salary_date: date | None) -> str:
        """Nome coerente con il creator manuale: "<utente> - <mm/aaaa>"."""
        if not user:
            return ""
        period = salary_date.strftime("%m/%Y") if salary_date else ""
        return f"{user} - {period}" if period else user

    def _account_for_user(self, user: str) -> str:
        """Conto associato all'utente in anagrafica, se noto."""
        target = normalize_key(user)
        for user_name, account_name in self.account_by_user.items():
            if normalize_key(user_name) == target:
                return self._find_account(account_name)
        return ""

    # ------------------------------------------------------------------
    # Bozza spesa
    # ------------------------------------------------------------------

    def build_expense_draft(
        self, transaction: StatementTransaction, default_account: str = ""
    ) -> ExpenseDraft:
        match = self.known_expenses_service.find_best_match(
            transaction.merchant, transaction.total
        )

        draft = ExpenseDraft(
            transaction=transaction,
            expense_date=transaction.operation_date,
            tot_amount=transaction.total,
        )

        self._apply_supplier(draft, transaction, match)
        self._apply_category(draft, transaction, match)
        self._apply_amounts(draft, transaction, match)
        self._apply_flags(draft, match, default_account)
        self._apply_name(draft, transaction, match)

        if match is not None:
            draft.autofill_source = (
                f"{match.profile.merchant} — {match.profile.expense_name}"
                if match.profile.expense_name
                else match.profile.merchant
            )
            if not match.is_strong:
                draft.notes.append(
                    "Autofill da una spesa nota con esercente solo parzialmente "
                    "simile: verifica i campi proposti."
                )
        if transaction.fee:
            draft.notes.append(
                f"L'importo include {transaction.fee:.2f} € di commissioni bancarie."
            )
        return draft

    # ------------------------------------------------------------------
    # Conversioni spesa <-> stipendio (promozione dalla preview)
    # ------------------------------------------------------------------

    def promote_to_salary(self, draft: ExpenseDraft) -> SalaryDraft:
        """
        Converte una bozza di spesa in bozza di stipendio.

        Data, importo e conto — i dati oggettivi che l'utente puo' aver
        gia' corretto — vengono conservati; i campi specifici della spesa
        (categoria, IVA, deducibilita') non hanno equivalente e si
        perdono. L'utente viene proposto dal riconoscimento automatico;
        se nessuno somiglia, resta da scegliere in preview.
        """
        user, confidence, reason = self._classify_as_salary(draft.transaction)
        salary = self.build_salary_draft(
            draft.transaction, user, draft.account, confidence, reason
        )
        salary.salary_date = draft.expense_date
        salary.amount = draft.tot_amount
        salary.account = draft.account or salary.account
        salary.salary_name = self.build_salary_name(user, salary.salary_date)
        salary.selected = draft.selected
        salary.notes = list(draft.notes)
        if not user:
            salary.detection_reason = (
                "Promossa manualmente a stipendio: seleziona l'utente a cui e' intestata."
            )
        return salary

    def demote_to_expense(self, draft: SalaryDraft, default_account: str = "") -> ExpenseDraft:
        """
        Converte una bozza di stipendio in bozza di spesa.

        La spesa viene ricostruita dal movimento originale (cosi' torna a
        beneficiare di autofill e default), conservando data, importo e
        conto eventualmente corretti dall'utente.
        """
        expense = self.build_expense_draft(draft.transaction, draft.account or default_account)
        expense.expense_date = draft.salary_date
        expense.tot_amount = draft.amount
        if draft.account:
            expense.account = draft.account
        expense.selected = draft.selected
        expense.notes = list(draft.notes)
        if draft.user:
            expense.salary_hint = (
                "Riportata manualmente tra le spese: la controparte corrisponde "
                f"all'utente {draft.user}."
            )
        return expense

    # ------------------------------------------------------------------
    # Campi della spesa
    # ------------------------------------------------------------------

    def _apply_supplier(self, draft: ExpenseDraft, transaction, match: KnownExpenseMatch | None):
        # 1. Fornitore della spesa nota, se esiste ancora in anagrafica.
        if match is not None and match.profile.supplier:
            existing = self._find_supplier(match.profile.supplier)
            if existing:
                draft.supplier = existing
                return
            draft.supplier = match.profile.supplier
            draft.supplier_is_new = True
            return

        # 2. Fornitore gia' in anagrafica simile all'esercente.
        existing = self._find_supplier(transaction.merchant)
        if existing:
            draft.supplier = existing
            return

        # 3. Nuovo fornitore intestato all'esercente.
        draft.supplier = collapse_spaces(transaction.merchant) or "Fornitore da definire"
        draft.supplier_is_new = True

    def _apply_category(self, draft: ExpenseDraft, transaction, match: KnownExpenseMatch | None):
        if match is not None and match.profile.category in self._category_values:
            draft.category = match.profile.category
            return
        suggested = self._categories.get(transaction.suggested_category_key or "")
        if suggested and suggested in self._category_values:
            draft.category = suggested
            return
        draft.category = self._categories.get(self.DEFAULT_CATEGORY_KEY) or (
            next(iter(sorted(self._category_values)), "")
        )

    def _apply_amounts(self, draft: ExpenseDraft, transaction, match: KnownExpenseMatch | None):
        draft.tot_amount = round(transaction.total, 2)
        if match is not None and match.profile.iva_rate is not None:
            draft.iva_rate = match.profile.iva_rate
            return
        draft.iva_rate = self._default_iva_rate()

    def _apply_flags(self, draft: ExpenseDraft, match: KnownExpenseMatch | None, default_account: str):
        if match is not None:
            draft.deducibile = match.profile.deducibile or "No"
            draft.user_deduzione = match.profile.user_deduzione or ""
            account = self._find_account(match.profile.account)
            draft.account = account or default_account
        else:
            draft.deducibile = "No"
            draft.account = default_account
        if draft.deducibile != "Si":
            draft.user_deduzione = ""

    def _apply_name(self, draft: ExpenseDraft, transaction, match: KnownExpenseMatch | None):
        """
        Nome spesa proposto.

        Il suffisso con la data serve a due cose: rendere il nome
        parlante nell'elenco spese e ridurre le collisioni sul vincolo
        UNIQUE della colonna NOME (l'unicita' definitiva la garantisce
        comunque il controller in fase di salvataggio).
        """
        base = ""
        if match is not None and match.profile.expense_name:
            base = match.profile.expense_name
        if not base:
            base = self._describe_operation(transaction)

        suffix = transaction.operation_date.strftime("%d-%m-%Y") if transaction.operation_date else ""
        base = collapse_spaces(base)
        if suffix and suffix not in base:
            base = f"{base} {suffix}" if base else suffix
        draft.expense_name = base

    def _describe_operation(self, transaction) -> str:
        """Etichetta breve del movimento, quando non c'e' una spesa nota."""
        operation = collapse_spaces(transaction.operation_type)
        readable = {
            "SDD": "Addebito diretto",
            "BONIFICO": "Bonifico",
            "F24": "Delega F24",
            "IMPOSTA": "Imposta",
            "PAGAMENTO POS": "Pagamento POS",
            "PAGAMENTO INTERNET": "Pagamento online",
        }.get(normalize_key(operation), operation)
        return readable or "Spesa da estratto conto"

    # ------------------------------------------------------------------
    # Lookup anagrafiche
    # ------------------------------------------------------------------

    def _find_supplier(self, name: str) -> str:
        """Fornitore in anagrafica corrispondente al nome, o "" se nessuno."""
        if not name:
            return ""
        key = merchant_match_key(name)
        if not key:
            return ""
        exact = self._supplier_index.get(key)
        if exact:
            return exact

        best_name, best_score = "", 0.0
        for supplier_name in self._supplier_index.values():
            score = merchant_similarity(name, supplier_name)
            if score > best_score:
                best_name, best_score = supplier_name, score
        return best_name if best_score >= self.SUPPLIER_MATCH_THRESHOLD else ""

    def _find_account(self, name: str) -> str:
        if not name:
            return ""
        target = normalize_key(name)
        for account in self.account_names:
            if normalize_key(account) == target:
                return account
        for account in self.account_names:
            account_key = normalize_key(account)
            if target and (target in account_key or account_key in target):
                return account
        return ""

    def _default_account(self, statement) -> str:
        """Conto corrente da pre-selezionare, dedotto dalla banca del file."""
        if not self.account_names:
            return ""
        hints = self.ACCOUNT_HINTS.get(statement.source_key, ())
        for hint in hints:
            hint_key = normalize_key(hint)
            for account in self.account_names:
                if hint_key and hint_key in normalize_key(account):
                    return account
        guessed = self._find_account(statement.account_hint or "")
        return guessed or self.account_names[0]

    def _default_iva_rate(self) -> float:
        try:
            return float(self.fiscal_settings.aliquota_iva.aliquota_iva_ordinaria)
        except (AttributeError, TypeError, ValueError):
            return 0.22
