"""
Identificatore canonico dei movimenti importati, per riconoscere i doppioni.

Il problema: importando un estratto conto bisogna capire in fretta se un
movimento e' GIA' a sistema, senza poter contare su un id della banca
(Revolut e WeBank non espongono un identificativo stabile e comune, e
comunque i record inseriti a mano non ne avrebbero uno).

La soluzione adottata e' un **fingerprint deterministico** calcolato
sugli attributi che identificano il movimento nel mondo reale:

- spesa:    fornitore normalizzato + data di pagamento + importo lordo
- stipendio: utente normalizzato   + data             + importo

Il fingerprint e' *ricalcolabile* da qualunque riga gia' presente nel
DB: non richiede quindi nessuna colonna aggiuntiva, nessuna migrazione
e resta valido anche per i record inseriti prima di questa funzione.

Un dettaglio importante: due movimenti identici nello stesso giorno sono
legittimi (due pedaggi da 3,50 € allo stesso casello). Per questo il
confronto NON e' un test di appartenenza a un insieme, ma un conteggio:
``ImportFingerprintIndex`` sa quanti record con un dato fingerprint
esistono gia' e ne "consuma" uno per volta, cosi' la seconda occorrenza
importata viene riconosciuta come nuova invece che come duplicato.

Spese e stipendi hanno indici separati: sono tabelle diverse e un
movimento promosso da spesa a stipendio deve essere confrontato con gli
stipendi, non con le spese.
"""

import hashlib
from collections import Counter
from datetime import date, datetime

from Gestionale_Enums import (
    DBExpensesColumns,
    DBSalariesColumns,
    DBSuppliersColumns,
    DBUsersColumns,
)


_UNKNOWN_SUPPLIER = "__SENZA_FORNITORE__"


def _normalize_supplier(supplier_name) -> str:
    from BankStatementServices.Statement_parsing_utils import merchant_match_key

    key = merchant_match_key(supplier_name or "")
    return key or _UNKNOWN_SUPPLIER


def _normalize_date(value) -> str:
    """Data in ISO ``YYYY-MM-DD``, indipendente dal formato di origine."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = str(value).strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    # Formato inatteso: meglio un fingerprint stabile sulla stringa
    # grezza che nessun fingerprint.
    return text


def _normalize_amount(value) -> str:
    try:
        return f"{round(float(value), 2):.2f}"
    except (TypeError, ValueError):
        return "0.00"


def build_expense_fingerprint(supplier_name, expense_date, tot_amount) -> str:
    """
    Fingerprint di una spesa: 16 caratteri esadecimali.

    Deterministico e indipendente dalla sorgente: la stessa spesa
    inserita a mano o importata da estratto conto produce lo stesso
    valore.
    """
    canonical = "|".join(
        (
            _normalize_supplier(supplier_name),
            _normalize_date(expense_date),
            _normalize_amount(tot_amount),
        )
    )
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def build_salary_fingerprint(user_name, salary_date, amount) -> str:
    """
    Fingerprint di uno stipendio: 16 caratteri esadecimali.

    Stessa costruzione della spesa, con l'utente al posto del fornitore.
    Il prefisso di dominio evita che una spesa e uno stipendio con gli
    stessi valori collidano tra loro.
    """
    canonical = "|".join(
        (
            "SALARY",
            _normalize_supplier(user_name),
            _normalize_date(salary_date),
            _normalize_amount(amount),
        )
    )
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


class ImportFingerprintIndex:
    """
    Indice dei fingerprint dei record gia' presenti in archivio.

    Costruito una volta per sessione di import (una sola lettura del DB),
    poi interrogato in O(1) per ogni riga della preview.
    """

    def __init__(self, counts: Counter | None = None):
        self._counts: Counter = counts if counts is not None else Counter()
        self._consumed: Counter = Counter()
        self._samples: dict = {}

    # ------------------------------------------------------------------
    # Costruzione
    # ------------------------------------------------------------------

    @classmethod
    def from_expenses(cls, expenses: list, suppliers_by_id: dict) -> "ImportFingerprintIndex":
        """
        Costruisce l'indice dalle spese del DB.

        :param expenses: lista di mappe spesa (``DBExpensesColumns``).
        :param suppliers_by_id: mappa ``supplier_id -> mappa fornitore``.
        """
        index = cls()
        for expense in expenses or []:
            supplier = suppliers_by_id.get(expense.get(DBExpensesColumns.SUPPLIER_ID.value))
            supplier_name = supplier.get(DBSuppliersColumns.NAME.value) if supplier else ""
            fingerprint = build_expense_fingerprint(
                supplier_name,
                expense.get(DBExpensesColumns.DATE.value),
                expense.get(DBExpensesColumns.TOT_AMOUNT.value),
            )
            index._counts[fingerprint] += 1
            index._samples.setdefault(fingerprint, expense)
        return index

    @classmethod
    def from_salaries(cls, salaries: list, users_by_id: dict) -> "ImportFingerprintIndex":
        """
        Costruisce l'indice dagli stipendi del DB.

        :param salaries: lista di mappe stipendio (``DBSalariesColumns``).
        :param users_by_id: mappa ``user_id -> mappa utente``.
        """
        index = cls()
        for salary in salaries or []:
            user = users_by_id.get(salary.get(DBSalariesColumns.USER_ID.value))
            user_name = (
                f"{user.get(DBUsersColumns.FIRST_NAME.value, '')} "
                f"{user.get(DBUsersColumns.LAST_NAME.value, '')}"
                if user
                else ""
            )
            fingerprint = build_salary_fingerprint(
                user_name,
                salary.get(DBSalariesColumns.DATE.value),
                salary.get(DBSalariesColumns.AMOUNT.value),
            )
            index._counts[fingerprint] += 1
            index._samples.setdefault(fingerprint, salary)
        return index

    # ------------------------------------------------------------------
    # Interrogazione
    # ------------------------------------------------------------------

    def available(self, fingerprint: str) -> int:
        """Quante occorrenze non ancora "consumate" restano a archivio."""
        return self._counts.get(fingerprint, 0) - self._consumed.get(fingerprint, 0)

    def matches(self, fingerprint: str) -> bool:
        return self.available(fingerprint) > 0

    def consume(self, fingerprint: str) -> bool:
        """
        Segna una occorrenza come "gia' spiegata" da una riga in import.

        Restituisce True se c'era davvero un duplicato da consumare: cosi'
        la prima di due spese identiche viene marcata come duplicata e la
        seconda resta importabile.
        """
        if self.available(fingerprint) <= 0:
            return False
        self._consumed[fingerprint] += 1
        return True

    def register(self, fingerprint: str, expense_map=None):
        """Aggiunge un fingerprint appena salvato, mantenendo l'indice
        valido anche dopo i salvataggi della sessione corrente."""
        self._counts[fingerprint] += 1
        self._consumed[fingerprint] += 1
        if expense_map is not None:
            self._samples.setdefault(fingerprint, expense_map)

    def sample_for(self, fingerprint: str):
        """Una spesa di esempio con quel fingerprint (per i messaggi)."""
        return self._samples.get(fingerprint)
