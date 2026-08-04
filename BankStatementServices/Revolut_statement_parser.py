"""
Parser dell'estratto conto Revolut (CSV).

Formato di riferimento (export italiano):

    Tipo,Prodotto,Data di inizio,Data di completamento,Descrizione,
    Importo,Costo,Valuta,State,Saldo
    Pagamento con carta,Attuale,2026-05-04 17:34:08,2026-05-05 13:47:04,
    Acqua & Sapone,-1.9,0,EUR,COMPLETATO,5213.47

Scelte di robustezza:

- le colonne sono cercate per ALIAS normalizzati (italiano + inglese),
  mai per indice: se Revolut riordina o rinomina le colonne il parser
  regge;
- il delimitatore e' sniffato, l'encoding e' provato in cascata;
- il verso del movimento viene dal SEGNO dell'importo, non dal tipo
  operazione (che e' testo libero e cambia nel tempo);
- le righe senza data o senza importo non fanno fallire l'import:
  finiscono in ``issues`` e vengono saltate.
"""

from BankStatementServices.Base_statement_parser import BaseStatementParser
from BankStatementServices.Statement_models import (
    ParsedStatement,
    StatementDirection,
    StatementTransaction,
)
from BankStatementServices.Statement_parsing_utils import (
    clean_merchant,
    collapse_spaces,
    normalize_key,
    parse_amount,
    parse_statement_date,
    pick_column,
    read_csv_rows,
    read_text_file,
    title_case_merchant,
)


class RevolutStatementParser(BaseStatementParser):
    source_key = "revolut"
    source_label = "Revolut (CSV)"
    supported_extensions = (".csv",)

    # Alias delle colonne: ogni tupla e' "lo stesso dato scritto in modi
    # diversi". Basta aggiungere una voce per supportare un nuovo export.
    COL_TYPE = ("Tipo", "Type")
    COL_PRODUCT = ("Prodotto", "Product")
    COL_START_DATE = ("Data di inizio", "Started Date", "Data inizio")
    COL_END_DATE = ("Data di completamento", "Completed Date", "Data completamento")
    COL_DESCRIPTION = ("Descrizione", "Description")
    COL_AMOUNT = ("Importo", "Amount")
    COL_FEE = ("Costo", "Fee", "Commissione")
    COL_CURRENCY = ("Valuta", "Currency")
    COL_STATE = ("State", "Stato", "Status")

    # Stati che consideriamo "movimento avvenuto".
    COMPLETED_STATES = {"COMPLETATO", "COMPLETED", "COMPLETATA", "SETTLED"}
    # Stati esplicitamente scartati (annullati/rifiutati).
    DISCARDED_STATES = {"ANNULLATO", "CANCELLED", "CANCELED", "REVERTED", "DECLINED", "RIFIUTATO", "FAILED"}

    # Prefissi che Revolut antepone alla controparte nei bonifici.
    _COUNTERPART_PREFIXES = (
        "PAGAMENTO A FAVORE DI ",
        "PAGAMENTO DA ",
        "PAYMENT TO ",
        "PAYMENT FROM ",
        "BONIFICO A ",
        "BONIFICO DA ",
        "TO ",
        "FROM ",
    )

    # ------------------------------------------------------------------
    # Riconoscimento
    # ------------------------------------------------------------------

    def sniff(self, file_path: str) -> float:
        if not self.matches_extension(file_path):
            return 0.0
        try:
            head = read_text_file(file_path)[:4096]
        except Exception:
            return 0.0
        if not head.strip():
            return 0.0

        header_line = head.splitlines()[0] if head.splitlines() else ""
        header_key = normalize_key(header_line)

        score = 0.0
        # Le tre colonne che identificano l'export Revolut.
        for aliases, weight in (
            (self.COL_TYPE, 0.15),
            (self.COL_DESCRIPTION, 0.2),
            (self.COL_AMOUNT, 0.2),
            (self.COL_STATE, 0.15),
            (self.COL_PRODUCT, 0.15),
            (self.COL_FEE, 0.15),
        ):
            if any(normalize_key(alias) in header_key for alias in aliases):
                score += weight

        body_key = normalize_key(head)
        if "PAGAMENTO CON CARTA" in body_key or "CARD PAYMENT" in body_key:
            score += 0.2
        if "COMPLETATO" in body_key or "COMPLETED" in body_key:
            score += 0.1

        return min(score, 1.0)

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def parse(self, file_path: str) -> ParsedStatement:
        statement = self._new_statement(file_path)

        header, records = read_csv_rows(file_path)
        if not records:
            raise ValueError("Il file CSV non contiene righe di movimento.")

        products = set()

        for index, record in enumerate(records, start=2):
            transaction = self._parse_record(record, index, statement)
            if transaction is not None:
                statement.transactions.append(transaction)
            product = pick_column(record, *self.COL_PRODUCT)
            if product:
                products.add(product)

        if not statement.transactions:
            raise ValueError(
                "Nessun movimento leggibile nel CSV: le colonne attese "
                "(data, descrizione, importo) non sono state trovate."
            )

        # Revolut non dichiara il periodo nel CSV: lo deriviamo dai
        # movimenti (``effective_period`` fa poi da rete di sicurezza).
        dates = [t.operation_date for t in statement.transactions]
        statement.period_start = min(dates)
        statement.period_end = max(dates)
        statement.account_hint = "Revolut" + (f" — {', '.join(sorted(products))}" if products else "")

        return statement

    # ------------------------------------------------------------------
    # Riga singola
    # ------------------------------------------------------------------

    def _parse_record(self, record: dict, line_number: int, statement: ParsedStatement):
        state = pick_column(record, *self.COL_STATE)
        state_key = normalize_key(state)
        if state_key and state_key in self.DISCARDED_STATES:
            return None
        # Stato sconosciuto ma non esplicitamente fallito: lo teniamo e
        # avvisiamo, cosi' un nuovo stato Revolut non fa sparire righe.
        if state_key and state_key not in self.COMPLETED_STATES:
            statement.issues.append(
                f"Riga {line_number}: stato '{state}' non riconosciuto, movimento importato comunque."
            )

        amount_raw = pick_column(record, *self.COL_AMOUNT)
        amount = parse_amount(amount_raw)
        if amount is None:
            statement.issues.append(f"Riga {line_number}: importo '{amount_raw}' non interpretabile, riga saltata.")
            return None
        if amount == 0:
            return None

        operation_date = parse_statement_date(pick_column(record, *self.COL_END_DATE))
        value_date = parse_statement_date(pick_column(record, *self.COL_START_DATE))
        if operation_date is None:
            operation_date = value_date
        if operation_date is None:
            statement.issues.append(f"Riga {line_number}: data non interpretabile, riga saltata.")
            return None

        fee = parse_amount(pick_column(record, *self.COL_FEE)) or 0.0
        currency = pick_column(record, *self.COL_CURRENCY) or "EUR"
        operation_type = collapse_spaces(pick_column(record, *self.COL_TYPE))
        description = collapse_spaces(pick_column(record, *self.COL_DESCRIPTION))

        direction = StatementDirection.USCITA if amount < 0 else StatementDirection.ENTRATA

        return StatementTransaction(
            operation_date=operation_date,
            value_date=value_date,
            amount=abs(amount),
            fee=abs(fee),
            direction=direction,
            merchant=self._extract_merchant(description),
            raw_description=description,
            operation_type=operation_type,
            currency=currency.upper(),
            suggested_category_key=None,
        )

    def _extract_merchant(self, description: str) -> str:
        """
        L'esercente Revolut e' la descrizione stessa per i pagamenti con
        carta; per bonifici e ricariche va tolto il prefisso di cortesia
        ("Pagamento a favore di TIZIO" -> "TIZIO").
        """
        if not description:
            return ""

        upper = description.upper()
        for prefix in self._COUNTERPART_PREFIXES:
            if upper.startswith(prefix):
                description = description[len(prefix):]
                break

        cleaned = clean_merchant(description, drop_trailing_noise=False)
        if cleaned.isupper():
            cleaned = title_case_merchant(cleaned)
        return cleaned
