"""
Strutture dati condivise dai parser di estratto conto.

Sono dataclass "pure": nessuna dipendenza dal DB, dalle config o da Qt.
Questo mantiene i parser testabili in isolamento e permette di
aggiungere un nuovo formato bancario senza toccare nulla a valle.
"""

from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class StatementDirection(Enum):
    """Verso del movimento rispetto al conto dell'utente."""

    USCITA = "USCITA"
    ENTRATA = "ENTRATA"


@dataclass
class StatementTransaction:
    """
    Un singolo movimento normalizzato.

    ``amount`` e' SEMPRE positivo: il segno e' portato da ``direction``.
    Cosi' a valle non serve mai ricordarsi la convenzione di segno del
    formato di origine (Revolut usa importi negativi, WeBank due colonne
    distinte USCITE/ENTRATE).
    """

    operation_date: date
    """Data usata come ``DATA_PAGAMENTO`` della spesa: e' la data in cui
    il denaro lascia effettivamente il conto (Revolut: "Data di
    completamento"; WeBank: "DATA CONTABILE"). E' la data che riconcilia
    con il saldo, ed e' comunque correggibile dall'utente in preview."""

    amount: float
    """Importo lordo del movimento, sempre positivo, al netto di
    eventuali commissioni (che vivono in ``fee``)."""

    direction: StatementDirection

    merchant: str = ""
    """Esercente / controparte, gia' ripulito. E' la chiave principale
    per l'autofill dalle spese note."""

    raw_description: str = ""
    """Descrizione integrale come appare nel file, utile all'utente per
    capire un movimento ambiguo (finisce nel tooltip della preview)."""

    operation_type: str = ""
    """Tipo operazione dichiarato dalla banca (es. "Pagamento con
    carta", "PAGAMENTO POS", "SDD CORE", "BONIFICO")."""

    value_date: date | None = None
    """Data valuta / data di inizio operazione, quando disponibile."""

    fee: float = 0.0
    """Commissione applicata dalla banca sul movimento."""

    currency: str = "EUR"

    suggested_category_key: str | None = None
    """Chiave del catalogo ``expenses_category`` dedotta dal tipo di
    operazione (es. F24 -> TASSE). E' solo un suggerimento: viene
    sovrascritto da un eventuale match con una spesa nota."""

    source_reference: str = ""
    """Riferimento della banca (RIF./CRO/mandato SDD): non e' univoco tra
    banche diverse, quindi non lo usiamo come identificatore, ma aiuta
    l'utente a ritrovare il movimento."""

    @property
    def total(self) -> float:
        """Importo effettivamente addebitato: movimento + commissione."""
        return round(self.amount + self.fee, 2)

    @property
    def is_expense(self) -> bool:
        return self.direction is StatementDirection.USCITA


@dataclass
class ParsedStatement:
    """Esito completo del parsing di un file di estratto conto."""

    source_key: str
    """Identificatore stabile del formato ("revolut", "webank"). Viene
    persistito nello storico import, quindi non va rinominato alla
    leggera."""

    source_label: str
    file_path: str
    file_name: str
    transactions: list[StatementTransaction] = field(default_factory=list)
    period_start: date | None = None
    period_end: date | None = None
    account_hint: str | None = None
    """Indizio sul conto di origine (IBAN parziale, nome prodotto):
    usato per pre-selezionare il CONTO nella preview."""

    issues: list[str] = field(default_factory=list)
    """Anomalie non bloccanti incontrate durante il parsing (righe
    scartate, campi mancanti, ...). Vengono mostrate all'utente come
    avvisi: un file parzialmente illeggibile non deve far fallire
    l'intero import."""

    @property
    def expenses(self) -> list[StatementTransaction]:
        return [t for t in self.transactions if t.is_expense]

    @property
    def incomes(self) -> list[StatementTransaction]:
        return [t for t in self.transactions if not t.is_expense]

    def effective_period(self) -> tuple[date | None, date | None]:
        """
        Periodo di riferimento del file.

        Si preferiscono le date dichiarate nell'intestazione del
        documento; se assenti (o incoerenti) si ricade sul minimo/massimo
        delle date dei movimenti, cosi' il controllo di sovrapposizione
        tra import funziona anche su file dal layout inatteso.
        """
        dates = [t.operation_date for t in self.transactions if t.operation_date]
        min_tx = min(dates) if dates else None
        max_tx = max(dates) if dates else None

        start = self.period_start or min_tx
        end = self.period_end or max_tx

        # Coerenza: il periodo dichiarato deve contenere i movimenti.
        if start and min_tx and min_tx < start:
            start = min_tx
        if end and max_tx and max_tx > end:
            end = max_tx
        if start and end and start > end:
            start, end = end, start
        return start, end
