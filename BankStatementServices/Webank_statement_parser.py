"""
Parser dell'estratto conto WeBank / Banco BPM (PDF).

Layout di riferimento (sezione movimenti, ripetuta su piu' pagine):

    ATM   DATA        DATA     DATA
    WEB   CONTABILE   VALUTA   DISPONIBILE   USCITE   ENTRATE   DESCRIZIONE DELLE OPERAZIONI
    APP   *1          *2       *3
    31/03/26                            5.647,88   SALDO INIZIALE A VOSTRO CREDITO
    02/04/26  02/04/26  02/04/26  -  92,45         SDD CORE: 071-2560021
                                                   VERISURE ITALIA SRL

Strategia di robustezza — due modalita', stessa pipeline a valle:

**Posizionale** (backend ``pdfplumber``, quello preferito): le colonne
non vengono dedotte da posizioni assolute cablate nel codice, ma
ricostruite ad ogni pagina dalla riga di intestazione. Da li' si
derivano:

- il confine destro della zona date (bordo sinistro di "USCITE");
- i centri delle due colonne importo (USCITE / ENTRATE), usati per
  attribuire ogni importo alla colonna giusta con una tolleranza
  proporzionale alla distanza tra le due colonne.

Ogni riga viene poi letta da sinistra a destra: finche' i token sono
date, segni o importi si resta nel "prefisso"; il primo token che non
lo e' apre la descrizione, e da li' in poi tutto e' descrizione. Cosi'
un importo scritto dentro la causale non puo' mai essere scambiato per
un movimento.

**Testuale** (fallback ``pypdf``, o PDF senza coordinate): le stesse
righe vengono riconosciute con una regex tollerante; il verso del
movimento viene dal segno meno che WeBank antepone agli addebiti.

Le descrizioni si sviluppano su piu' righe (e proseguono anche a
cavallo di pagina): il parser tiene aperto il movimento corrente finche'
non incontra la riga di un nuovo movimento o la fine della sezione.
"""

import re

from BankStatementServices.Base_statement_parser import BaseStatementParser
from BankStatementServices.Statement_models import (
    ParsedStatement,
    StatementDirection,
    StatementTransaction,
)
from BankStatementServices.Statement_parsing_utils import (
    PdfLine,
    PdfPage,
    clean_merchant,
    collapse_spaces,
    extract_pdf_pages,
    looks_like_amount,
    normalize_key,
    parse_amount,
    parse_statement_date,
    title_case_merchant,
)


class _OpenTransaction:
    """Movimento in costruzione: la descrizione arriva su piu' righe."""

    __slots__ = ("dates", "amount", "direction", "description_parts")

    def __init__(self, dates, amount, direction, first_description):
        self.dates = dates
        self.amount = amount
        self.direction = direction
        self.description_parts = [first_description] if first_description else []

    def add_description(self, text):
        if text:
            self.description_parts.append(text)


class WebankStatementParser(BaseStatementParser):
    source_key = "webank"
    source_label = "WeBank / Banco BPM (PDF)"
    supported_extensions = (".pdf",)

    # Intestazione della tabella movimenti: servono tutte per essere
    # sicuri di aver trovato la sezione giusta (e non, ad esempio, il
    # riassunto scalare che pure ha colonne numeriche).
    HEADER_TOKENS = ("USCITE", "ENTRATE", "DESCRIZIONE")

    # Righe che chiudono la sezione movimenti.
    SECTION_END_MARKERS = (
        "RIASSUNTO SCALARE",
        "DATA CONTABILE E IL GIORNO IN CUI LA BANCA REGISTRA",
        "SALDI PER VALUTA",
    )

    # Righe di cornice (intestazione/pie' di pagina) da ignorare sempre.
    _NOISE_LINE_PATTERNS = (
        re.compile(r"^INDEX\s*:", re.IGNORECASE),
        re.compile(r"^Data di riferimento", re.IGNORECASE),
        re.compile(r"^pagina\s+\d+\s+di\s+\d+", re.IGNORECASE),
        re.compile(r"^ATM\b.*\bDATA\b", re.IGNORECASE),
        re.compile(r"^WEB\b.*\bUSCITE\b", re.IGNORECASE),
        re.compile(r"^APP\b\s*(\*\d\s*)+$", re.IGNORECASE),
        re.compile(r"^\*\d\s+DATA\b", re.IGNORECASE),
        re.compile(r"^\d{2}[./]\d{2}[./]\d{4}\s+\d{5}/", re.IGNORECASE),
        re.compile(r"^:\s*OPERAZIONE\b", re.IGNORECASE),
    )

    _SALDO_LINE = re.compile(r"^SALDO\s+(INIZIALE|FINALE|CONTABILE|LIQUIDO)", re.IGNORECASE)

    # Riga movimento in modalita' testuale: 1-3 date, segno opzionale,
    # importo, causale.
    _TEXT_ROW = re.compile(
        r"^(?P<d1>\d{2}[/.]\d{2}[/.]\d{2,4})"
        r"(?:\s+(?P<d2>\d{2}[/.]\d{2}[/.]\d{2,4}))?"
        r"(?:\s+(?P<d3>\d{2}[/.]\d{2}[/.]\d{2,4}))?"
        r"\s+(?P<sign>-\s*)?"
        r"(?P<amount>\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})"
        r"(?:\s+(?P<desc>.*))?$"
    )

    _PERIOD_END = re.compile(r"\bAL\s+(\d{2}[./]\d{2}[./]\d{4})\b", re.IGNORECASE)

    # ------------------------------------------------------------------
    # Riconoscimento
    # ------------------------------------------------------------------

    def sniff(self, file_path: str) -> float:
        if not self.matches_extension(file_path):
            return 0.0
        try:
            pages = extract_pdf_pages(file_path)
        except Exception:
            return 0.0
        if not pages:
            return 0.0

        head = normalize_key("\n".join(page.text for page in pages[:3]))
        if not head:
            return 0.0

        score = 0.0
        if "ESTRATTO CONTO" in head:
            score += 0.3
        if "WEBANK" in head:
            score += 0.35
        if "BANCO BPM" in head or "BAPPIT" in head:
            score += 0.15
        if all(token in head for token in self.HEADER_TOKENS):
            score += 0.3
        if "DESCRIZIONE DELLE OPERAZIONI" in head:
            score += 0.15
        if "SALDO INIZIALE A VOSTRO" in head:
            score += 0.1
        return min(score, 1.0)

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def parse(self, file_path: str) -> ParsedStatement:
        statement = self._new_statement(file_path)
        pages = extract_pdf_pages(file_path)
        if not pages:
            raise ValueError("Il PDF non contiene pagine leggibili.")

        self._parse_document_metadata(pages, statement)

        open_transaction: _OpenTransaction | None = None
        section_closed = False
        movement_pages = 0

        for page in pages:
            if section_closed:
                break
            geometry = self._page_geometry(page)
            header_index = self._header_line_index(page)
            if header_index is None and geometry is None and movement_pages == 0:
                # Pagina di copertina / allegati: nessun movimento atteso.
                continue

            start_index = (header_index + 1) if header_index is not None else 0
            if header_index is None and open_transaction is None:
                # Nessuna intestazione e nessun movimento aperto: non e'
                # una pagina di movimenti.
                continue
            movement_pages += 1

            for line in page.lines[start_index:]:
                text = collapse_spaces(line.text)
                if not text:
                    continue
                if self._is_section_end(text):
                    section_closed = True
                    break
                if self._is_noise_line(text):
                    continue

                parsed_row = (
                    self._parse_positional_line(line, geometry)
                    if geometry is not None
                    else self._parse_text_line(text)
                )

                if parsed_row is None:
                    # Riga di sola descrizione: prosegue il movimento
                    # corrente (anche a cavallo di pagina).
                    if open_transaction is not None:
                        open_transaction.add_description(text)
                    continue

                dates, amount, direction, description = parsed_row
                self._close_transaction(open_transaction, statement)
                open_transaction = _OpenTransaction(dates, amount, direction, description)

        self._close_transaction(open_transaction, statement)

        if not statement.transactions:
            raise ValueError(
                "Nessun movimento riconosciuto nel PDF: il layout dell'estratto "
                "conto non corrisponde a quello atteso per WeBank."
            )
        return statement

    # ------------------------------------------------------------------
    # Metadati del documento
    # ------------------------------------------------------------------

    def _parse_document_metadata(self, pages: list[PdfPage], statement: ParsedStatement):
        """Data di riferimento e IBAN/conto dalla prima pagina."""
        head_lines = []
        for page in pages[:2]:
            head_lines.extend(collapse_spaces(line.text) for line in page.lines)

        for text in head_lines:
            if statement.period_end is None:
                match = self._PERIOD_END.search(text)
                if match:
                    statement.period_end = parse_statement_date(match.group(1))
            if statement.account_hint is None:
                iban = re.search(r"\bIT\s?\d{2}\s?[A-Z]\s?[\d\s]{10,}\b", text)
                if iban:
                    compact = re.sub(r"\s+", "", iban.group(0))
                    statement.account_hint = f"WeBank …{compact[-6:]}"
        if statement.account_hint is None:
            statement.account_hint = "WeBank"

    # ------------------------------------------------------------------
    # Geometria delle colonne (modalita' posizionale)
    # ------------------------------------------------------------------

    def _header_line_index(self, page: PdfPage) -> int | None:
        for index, line in enumerate(page.lines):
            key = normalize_key(line.text)
            if all(token in key for token in self.HEADER_TOKENS):
                return index
        return None

    def _page_geometry(self, page: PdfPage) -> dict | None:
        """
        Ricostruisce le colonne dalla riga di intestazione della pagina.

        Restituisce ``None`` se la pagina non ha intestazione movimenti o
        se il backend non fornisce coordinate: in quel caso il chiamante
        ricade sul parsing testuale.
        """
        if not page.has_positions:
            return None
        index = self._header_line_index(page)
        if index is None:
            return None

        header = page.lines[index]
        anchors = {}
        for word in header.words:
            key = normalize_key(word.text)
            if key in ("USCITE", "ENTRATE") and key not in anchors:
                anchors[key] = word

        if "USCITE" not in anchors or "ENTRATE" not in anchors:
            return None

        uscite = anchors["USCITE"]
        entrate = anchors["ENTRATE"]
        uscite_center = (uscite.x0 + uscite.x1) / 2
        entrate_center = (entrate.x0 + entrate.x1) / 2
        gap = abs(entrate_center - uscite_center)
        if gap <= 1:
            return None

        return {
            # Tutto cio' che finisce prima della colonna USCITE e' zona date.
            "date_zone_right": uscite.x0 - 2,
            "uscite_center": uscite_center,
            "entrate_center": entrate_center,
            # Tolleranza proporzionale: regge uno spostamento delle
            # colonne senza confondere le due tra loro.
            "tolerance": gap * 0.75,
        }

    def _classify_amount(self, x1: float, geometry: dict) -> StatementDirection | None:
        d_out = abs(x1 - geometry["uscite_center"])
        d_in = abs(x1 - geometry["entrate_center"])
        tolerance = geometry["tolerance"]
        if d_out > tolerance and d_in > tolerance:
            return None
        return StatementDirection.USCITA if d_out <= d_in else StatementDirection.ENTRATA

    def _parse_positional_line(self, line: PdfLine, geometry: dict):
        """
        Legge una riga sfruttando le coordinate.

        Restituisce ``(dates, amount, direction, description)`` se la riga
        apre un movimento, altrimenti ``None`` (riga di sola descrizione).
        """
        dates = []
        amount = None
        direction = None
        negative_sign = False
        description_words = []
        in_description = False

        for word in line.words:
            if in_description:
                description_words.append(word.text)
                continue

            # 1. Zona date.
            if word.x1 <= geometry["date_zone_right"]:
                parsed = parse_statement_date(word.text)
                if parsed is not None:
                    dates.append(parsed)
                    continue
                # Token non-data nella zona date (marcatori ATM/WEB/APP):
                # ignorato, non apre la descrizione.
                if len(word.text) <= 3:
                    continue
                in_description = True
                description_words.append(word.text)
                continue

            # 2. Segno isolato che precede l'importo.
            if word.text in ("-", "–", "—", "−"):
                negative_sign = True
                continue

            # 3. Importo nella banda di una delle due colonne.
            if amount is None and looks_like_amount(word.text):
                candidate_direction = self._classify_amount(word.x1, geometry)
                if candidate_direction is not None:
                    value = parse_amount(word.text)
                    if value is not None:
                        amount = abs(value)
                        direction = (
                            StatementDirection.USCITA
                            if (negative_sign or value < 0)
                            else candidate_direction
                        )
                        continue

            # 4. Tutto il resto apre (e diventa) la descrizione.
            in_description = True
            description_words.append(word.text)

        if not dates or amount is None:
            return None

        description = collapse_spaces(" ".join(description_words))
        if self._SALDO_LINE.match(description):
            return None
        return dates, amount, direction or StatementDirection.USCITA, description

    def _parse_text_line(self, text: str):
        """Variante regex, usata quando mancano le coordinate."""
        match = self._TEXT_ROW.match(text)
        if not match:
            return None

        amount = parse_amount(match.group("amount"))
        if amount is None:
            return None

        dates = []
        for group in ("d1", "d2", "d3"):
            parsed = parse_statement_date(match.group(group))
            if parsed is not None:
                dates.append(parsed)
        if not dates:
            return None

        description = collapse_spaces(match.group("desc") or "")
        if self._SALDO_LINE.match(description):
            return None

        direction = StatementDirection.USCITA if match.group("sign") else StatementDirection.ENTRATA
        return dates, abs(amount), direction, description

    # ------------------------------------------------------------------
    # Chiusura del movimento
    # ------------------------------------------------------------------

    def _close_transaction(self, open_transaction: _OpenTransaction | None, statement: ParsedStatement):
        if open_transaction is None:
            return

        parts = [collapse_spaces(part) for part in open_transaction.description_parts]
        parts = [part for part in parts if part]
        raw_description = collapse_spaces(" ".join(parts))

        merchant, operation_type, category_key, reference = self._interpret_description(parts)

        operation_date = open_transaction.dates[0]
        value_date = open_transaction.dates[1] if len(open_transaction.dates) > 1 else None

        statement.transactions.append(
            StatementTransaction(
                operation_date=operation_date,
                value_date=value_date,
                amount=open_transaction.amount,
                direction=open_transaction.direction,
                merchant=merchant,
                raw_description=raw_description,
                operation_type=operation_type,
                suggested_category_key=category_key,
                source_reference=reference,
                currency="EUR",
            )
        )

    # ------------------------------------------------------------------
    # Interpretazione della causale
    # ------------------------------------------------------------------

    # Estrae l'esercente dalla riga carta: "...-16:15-NOME ESERCENTE".
    _CARD_MERCHANT = re.compile(r"\d{1,2}:\d{2}\s*-\s*(?P<merchant>.+)$")
    _REFERENCE = re.compile(r"\b(?:RIF\.?|CRO|MANDATO|CORE:)\s*([A-Z0-9./\-]{6,})", re.IGNORECASE)

    def _interpret_description(self, parts: list[str]) -> tuple[str, str, str | None, str]:
        """
        Da causale multi-riga a (esercente, tipo operazione, categoria
        suggerita, riferimento banca).

        Le regole sono ordinate dalla piu' specifica alla piu' generica;
        se nessuna scatta, l'esercente e' la prima riga ripulita. La
        funzione e' DETERMINISTICA: e' questo che permette all'autofill
        delle spese note di agganciare sempre lo stesso esercente, anche
        quando il nome estratto non e' perfetto.
        """
        if not parts:
            return "", "", None, ""

        first = parts[0]
        first_key = normalize_key(first)
        joined = " ".join(parts)
        reference = ""
        reference_match = self._REFERENCE.search(joined)
        if reference_match:
            reference = reference_match.group(1)

        # --- Pagamenti con carta (POS / internet / ATM) ---------------
        if first_key.startswith("PAGAMENTO POS") or first_key.startswith("PAGAMENTO INTERNET") \
                or first_key.startswith("PAGAMENTO CONTACTLESS") or first_key.startswith("ACQUISTO POS"):
            operation_type = collapse_spaces(first)
            for part in parts[1:]:
                match = self._CARD_MERCHANT.search(part)
                if match:
                    return self._finalize_merchant(match.group("merchant")), operation_type, None, reference
            # Layout inatteso: ripiega sulla prima riga utile.
            fallback = parts[1] if len(parts) > 1 else first
            return self._finalize_merchant(fallback), operation_type, None, reference

        # --- Prelievi -------------------------------------------------
        if first_key.startswith("PRELIEVO"):
            return "Prelievo contanti", collapse_spaces(first), None, reference

        # --- Addebiti diretti SEPA ------------------------------------
        if first_key.startswith("SDD") or "ADDEBITO DIRETTO" in first_key:
            creditor = parts[1] if len(parts) > 1 else ""
            if not creditor:
                creditor = re.sub(r"^SDD\s*(CORE|B2B)?\s*:?\s*", "", first, flags=re.IGNORECASE)
            return self._finalize_merchant(creditor), "SDD", None, reference

        # --- Bonifici in uscita ---------------------------------------
        if first_key.startswith("VS DISP") or first_key.startswith("BONIFICO A") or "DISPOSIZIONE" in first_key:
            beneficiary = self._after_keyword(joined, "FAVORE")
            if not beneficiary and len(parts) > 1:
                beneficiary = parts[1]
            return self._finalize_merchant(beneficiary or first), "BONIFICO", None, reference

        # --- Bonifici in entrata --------------------------------------
        if first_key.startswith("BON DA") or first_key.startswith("BONIFICO DA"):
            payer = re.sub(r"^BON\.?\s*DA\s*|^BONIFICO\s+DA\s*", "", first, flags=re.IGNORECASE)
            return self._finalize_merchant(payer), "BONIFICO IN ENTRATA", None, reference

        # --- Deleghe fiscali ------------------------------------------
        if first_key.startswith("F24") or "DELEGA F24" in first_key:
            return "Agenzia delle Entrate", "F24", "TASSE", reference

        # --- Imposte e oneri di conto ---------------------------------
        if first_key.startswith("IMP BOLLO") or "IMPOSTA DI BOLLO" in first_key:
            return "Imposta di bollo conto corrente", "IMPOSTA", "TASSE", reference
        if first_key.startswith("COMPETENZE") or first_key.startswith("CANONE") \
                or first_key.startswith("SPESE") or first_key.startswith("COMMISSIONI"):
            return "WeBank — spese di conto", collapse_spaces(first), None, reference

        # --- Stipendi / accrediti ricorrenti --------------------------
        if "PAGAMENTO EFFETTI" in first_key or first_key.startswith("RIBA"):
            return self._finalize_merchant(parts[1] if len(parts) > 1 else first), "RIBA", None, reference

        return self._finalize_merchant(first), collapse_spaces(first.split(" ")[0]), None, reference

    @staticmethod
    def _after_keyword(text: str, keyword: str) -> str:
        match = re.search(rf"\b{keyword}\b\s+(?P<value>.+)$", text, flags=re.IGNORECASE)
        return match.group("value").strip() if match else ""

    @staticmethod
    def _finalize_merchant(raw: str) -> str:
        cleaned = clean_merchant(raw, drop_trailing_noise=True)
        # Le causali WeBank sono tutte maiuscole: le rendiamo leggibili.
        return title_case_merchant(cleaned) if cleaned.isupper() else cleaned

    # ------------------------------------------------------------------
    # Filtri di riga
    # ------------------------------------------------------------------

    def _is_noise_line(self, text: str) -> bool:
        return any(pattern.match(text) for pattern in self._NOISE_LINE_PATTERNS)

    def _is_section_end(self, text: str) -> bool:
        key = normalize_key(text)
        return any(marker in key for marker in self.SECTION_END_MARKERS)
