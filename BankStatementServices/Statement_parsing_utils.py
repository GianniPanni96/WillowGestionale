"""
Utility di basso livello condivise dai parser di estratto conto.

Tutto cio' che serve per essere tolleranti a piccole variazioni di
formato vive qui:

- ``parse_amount``  -> importi con separatori italiani/anglosassoni,
  simboli di valuta, segno posposto ("0,90 -" di WeBank), parentesi;
- ``parse_statement_date`` -> date in una decina di formati diversi,
  incluse quelle a due cifre d'anno;
- ``normalize_key`` / ``clean_merchant`` -> normalizzazione dei nomi
  esercente, base sia dell'autofill sia del fingerprint anti-duplicati;
- ``extract_pdf_pages`` -> lettura del PDF con degradazione controllata
  (pdfplumber con coordinate -> pypdf solo testo -> errore parlante).
"""

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher


# ----------------------------------------------------------------------
# Importi
# ----------------------------------------------------------------------

_AMOUNT_ALLOWED = re.compile(r"[0-9.,\-+]")
_AMOUNT_SHAPE = re.compile(r"^[+-]?\d{1,3}(?:[.\s]\d{3})*(?:[.,]\d{1,2})?$|^[+-]?\d+(?:[.,]\d{1,2})?$")


def looks_like_amount(text: str) -> bool:
    """True se il token ha la forma di un importo monetario."""
    if not text:
        return False
    candidate = text.strip().replace(" ", " ").replace(" ", "")
    candidate = candidate.rstrip("-")
    if not candidate:
        return False
    return bool(_AMOUNT_SHAPE.match(candidate))


def parse_amount(text) -> float | None:
    """
    Converte una stringa in float, restituendo ``None`` se non e' un
    importo riconoscibile.

    Regole di disambiguazione del separatore decimale (in ordine):

    1. se compaiono sia ``.`` sia ``,`` vince come decimale quello piu'
       a destra ("1.354,08" -> 1354.08, "1,354.08" -> 1354.08);
    2. se ce n'e' uno solo, e' decimale quando separa 1 o 2 cifre finali
       ("1,9" -> 1.9, "31,80" -> 31.80) ed e' migliaia quando ne separa
       esattamente 3 ("1.031" -> 1031);
    3. il segno puo' essere anteposto, posposto ("0,90 -", stile WeBank)
       o espresso con parentesi contabili ("(12,00)").
    """
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)

    raw = str(text).strip()
    if not raw:
        return None

    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1]

    # Segno posposto: WeBank stampa gli addebiti come "0,90 -".
    if raw.endswith("-"):
        negative = True
        raw = raw[:-1]

    raw = raw.replace(" ", " ")
    # Via valuta e spazi: teniamo solo cifre e separatori.
    cleaned = "".join(ch for ch in raw if _AMOUNT_ALLOWED.match(ch))
    cleaned = cleaned.strip()
    if not cleaned:
        return None

    if cleaned.startswith("-"):
        negative = True
        cleaned = cleaned[1:]
    elif cleaned.startswith("+"):
        cleaned = cleaned[1:]
    cleaned = cleaned.replace("+", "").replace("-", "")
    if not cleaned or not any(ch.isdigit() for ch in cleaned):
        return None

    last_dot = cleaned.rfind(".")
    last_comma = cleaned.rfind(",")

    if last_dot >= 0 and last_comma >= 0:
        decimal_pos = max(last_dot, last_comma)
    elif last_dot >= 0 or last_comma >= 0:
        decimal_pos = max(last_dot, last_comma)
        trailing = len(cleaned) - decimal_pos - 1
        # 3 cifre dopo l'unico separatore -> separatore delle migliaia.
        if trailing == 3:
            decimal_pos = -1
    else:
        decimal_pos = -1

    if decimal_pos >= 0:
        integer_part = cleaned[:decimal_pos]
        decimal_part = cleaned[decimal_pos + 1:]
    else:
        integer_part = cleaned
        decimal_part = ""

    integer_part = integer_part.replace(".", "").replace(",", "")
    decimal_part = decimal_part.replace(".", "").replace(",", "")
    if not integer_part:
        integer_part = "0"
    if not integer_part.isdigit() or (decimal_part and not decimal_part.isdigit()):
        return None

    try:
        value = float(f"{integer_part}.{decimal_part or '0'}")
    except ValueError:
        return None
    return -value if negative else value


# ----------------------------------------------------------------------
# Date
# ----------------------------------------------------------------------

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d.%m.%y",
    "%Y/%m/%d",
)

_DATE_IN_TEXT = re.compile(r"\b(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")


def parse_statement_date(text) -> date | None:
    """Converte una stringa in ``date`` provando i formati noti."""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text

    raw = str(text).strip()
    if not raw:
        return None
    raw = raw.replace(" ", " ")
    # Alcuni export usano la T ISO, altri lo spazio: normalizziamo.
    candidates = [raw, raw.replace("T", " ")]
    # Frazioni di secondo / timezone in coda: le tagliamo.
    candidates.append(re.sub(r"[.+Z].*$", "", raw.replace("T", " ")).strip())

    for candidate in candidates:
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue

    match = _DATE_IN_TEXT.search(raw)
    if match and match.group(1) != raw:
        return parse_statement_date(match.group(1))
    return None


def find_date_in_text(text: str) -> date | None:
    """Prima data riconoscibile dentro un testo libero."""
    if not text:
        return None
    match = _DATE_IN_TEXT.search(text)
    return parse_statement_date(match.group(1)) if match else None


# ----------------------------------------------------------------------
# Testo / esercenti
# ----------------------------------------------------------------------

def strip_accents(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def collapse_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def normalize_key(text: str) -> str:
    """
    Chiave di confronto insensibile a maiuscole, accenti e punteggiatura.

    E' la base sia del matching con le spese note sia del fingerprint
    anti-duplicati: due scritture diverse dello stesso esercente
    ("Il Forno Caffe' Delle Fan" / "IL FORNO CAFFE DELLE FAN") devono
    produrre la stessa chiave.
    """
    if not text:
        return ""
    value = strip_accents(str(text)).upper()
    value = re.sub(r"[^A-Z0-9]+", " ", value)
    return collapse_spaces(value)


# Rumore ricorrente nelle descrizioni POS: sigle circuito, codici carta,
# suffissi geografici. Rimosso solo in coda/testa, mai in mezzo al nome.
_MERCHANT_NOISE_TOKENS = {
    "IT", "ITA", "ITALIA", "US", "USA", "GB", "UK", "DE", "FR", "ES", "NL", "IE",
    "SPA", "S", "P", "A", "SRL", "SRLS", "SAS", "SNC", "SS", "SCARL", "SCA",
    "VISA", "MASTERCARD", "MAESTRO", "DIGIT", "CARTA", "POS", "CONTACTLESS",
    # Segnaposto che WeBank aggiunge in coda ai bonifici verso persone
    # fisiche quando la causale non e' stata valorizzata.
    "NOTPROVIDE", "NOTPROVIDED",
}

_MERCHANT_LEGAL_SUFFIXES = re.compile(
    r"\b(S\.?\s?R\.?\s?L\.?S?|S\.?\s?P\.?\s?A\.?|S\.?A\.?S\.?|S\.?N\.?C\.?|"
    r"S\.?C\.?A\.?|LTD|LLC|INC|GMBH|B\.?V\.?)\b\.?",
    re.IGNORECASE,
)


def clean_merchant(text: str, drop_trailing_noise: bool = True) -> str:
    """
    Ripulisce il nome esercente estratto dalla descrizione.

    - normalizza spazi e apostrofi tipografici;
    - toglie codici carta (``CARTA*1311``) e orari (``-16:15-``);
    - opzionalmente scarta i token finali di puro rumore (sigla nazione,
      frammenti di 1-2 caratteri prodotti dal wrap del PDF).

    Non e' un'operazione "perfetta" per costruzione: l'utente vede e
    corregge il valore nella preview. L'importante e' che sia
    DETERMINISTICA, cosi' lo stesso esercente produce sempre lo stesso
    nome e l'autofill delle spese note continua a funzionare.
    """
    if not text:
        return ""

    value = str(text).replace("’", "'").replace(" ", " ")
    value = re.sub(r"CARTA\s*\*?\s*\d{3,}", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\*\d{3,}", " ", value)
    value = re.sub(r"\b\d{1,2}:\d{2}(:\d{2})?\b", " ", value)
    value = value.replace("-", " ")
    value = collapse_spaces(value)
    if not value:
        return ""

    if drop_trailing_noise:
        tokens = value.split(" ")
        while len(tokens) > 1:
            tail = strip_accents(tokens[-1]).upper().strip(".")
            if tail in _MERCHANT_NOISE_TOKENS or (len(tail) <= 2 and tail.isalpha()):
                tokens.pop()
                continue
            break
        value = " ".join(tokens)

    return collapse_spaces(value)


def merchant_match_key(text: str) -> str:
    """
    Chiave di matching dell'esercente per l'autofill.

    Rispetto a ``normalize_key`` toglie anche le forme societarie, cosi'
    "MEDIAMAKING" e "MEDIAMAKING SRL" collassano sulla stessa chiave.
    """
    if not text:
        return ""
    value = _MERCHANT_LEGAL_SUFFIXES.sub(" ", str(text))
    return normalize_key(value)


def merchant_tokens(text: str) -> set:
    """Insieme dei token significativi (>=3 caratteri) di un esercente."""
    key = merchant_match_key(text)
    return {tok for tok in key.split(" ") if len(tok) >= 3}


# Sopra questa soglia due stringhe sono considerate "la stessa scritta
# con un refuso / troncata": e' l'unico caso in cui accettiamo la
# similarita' carattere-per-carattere come prova di identita'.
_TYPO_RATIO_THRESHOLD = 0.85


def merchant_similarity(text_a: str, text_b: str) -> float:
    """
    Quanto due nomi di esercente indicano la stessa controparte, in [0, 1].

    L'ordine dei criteri e' voluto:

    1. **chiavi identiche** -> 1.0;
    2. **contenimento per TOKEN** ("Esselunga" dentro "Esselunga
       Buccinasco", "Mediamaking" dentro "Mediamaking Srl M") -> 0.8-1.0.
       Il confronto e' su insiemi di token e non su sottostringhe:
       altrimenti "Eni" risulterebbe contenuto in "Geniale";
    3. **indice di Jaccard sui token** -> quota di parole in comune;
    4. **``SequenceMatcher``**, ma solo se molto alto: serve a reggere
       refusi e troncamenti del PDF, non a dichiarare simili due nomi che
       condividono soltanto la citta' ("Emandi Buccinasco" ed "Esselunga
       Buccinasco" hanno un ratio ingannevolmente alto).
    """
    key_a = merchant_match_key(text_a)
    key_b = merchant_match_key(text_b)
    if not key_a or not key_b:
        return 0.0
    if key_a == key_b:
        return 1.0

    tokens_a = {tok for tok in key_a.split(" ") if len(tok) >= 3}
    tokens_b = {tok for tok in key_b.split(" ") if len(tok) >= 3}

    score = 0.0
    if tokens_a and tokens_b:
        if tokens_a <= tokens_b or tokens_b <= tokens_a:
            shorter, longer = sorted((len(key_a), len(key_b)))
            score = 0.8 + 0.2 * (shorter / longer)
        else:
            union = len(tokens_a | tokens_b)
            if union:
                score = len(tokens_a & tokens_b) / union

    ratio = SequenceMatcher(None, key_a, key_b).ratio()
    if ratio >= _TYPO_RATIO_THRESHOLD:
        score = max(score, ratio)
    return score


def title_case_merchant(text: str) -> str:
    """
    Rende leggibile un esercente scritto tutto in maiuscolo.

    Le sigle (tutte consonanti o <= 3 caratteri) restano maiuscole, cosi'
    "EDISON S P A" -> "Edison S P A" e "SDD TISCALI ITALIA" ->
    "Sdd Tiscali Italia" senza distruggere acronimi tipo "ATM".
    """
    if not text:
        return ""
    words = []
    for word in collapse_spaces(text).split(" "):
        core = strip_accents(word)
        if len(core) <= 3 and core.isupper():
            words.append(word)
        elif core.isupper() and not any(v in core for v in "AEIOU"):
            words.append(word)
        else:
            words.append(word.capitalize())
    return " ".join(words)


# ----------------------------------------------------------------------
# Lettura CSV
# ----------------------------------------------------------------------

def read_text_file(path: str) -> str:
    """
    Legge un file di testo provando gli encoding realistici per gli
    export bancari italiani (UTF-8 con/senza BOM, cp1252, latin-1).
    """
    last_error = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=encoding, newline="") as handle:
                return handle.read()
        except (UnicodeDecodeError, LookupError) as exc:
            last_error = exc
            continue
    raise ValueError(f"Impossibile decodificare il file di testo: {last_error}")


def sniff_delimiter(sample: str) -> str:
    """Delimitatore del CSV, con fallback sul conteggio delle occorrenze."""
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] else ","


def read_csv_rows(path: str) -> tuple[list[str], list[dict]]:
    """
    Legge un CSV restituendo (header_originale, righe come dict).

    Le chiavi dei dict sono normalizzate con ``normalize_key`` cosi' i
    parser possono cercare le colonne per alias senza preoccuparsi di
    maiuscole, accenti o spazi doppi.
    """
    content = read_text_file(path)
    if not content.strip():
        return [], []

    sample = content[:8192]
    delimiter = sniff_delimiter(sample)

    reader = csv.reader(io.StringIO(content), delimiter=delimiter)
    rows = [row for row in reader if any((cell or "").strip() for cell in row)]
    if not rows:
        return [], []

    header = [(cell or "").strip() for cell in rows[0]]
    normalized_header = [normalize_key(cell) for cell in header]

    records = []
    for row in rows[1:]:
        record = {}
        for index, key in enumerate(normalized_header):
            if not key:
                continue
            value = row[index].strip() if index < len(row) else ""
            # Header duplicati: tiene il primo valorizzato.
            if key in record and record[key]:
                continue
            record[key] = value
        records.append(record)
    return header, records


def pick_column(record: dict, *aliases: str) -> str:
    """
    Primo valore non vuoto tra gli alias indicati.

    Gli alias vanno passati in linguaggio naturale ("Data di
    completamento", "Completed Date"): la normalizzazione e' interna.
    Il match e' esatto sulla chiave normalizzata e, in seconda battuta,
    per prefisso — cosi' una colonna rinominata in "Importo (EUR)"
    continua a essere riconosciuta da "Importo".
    """
    normalized = {normalize_key(alias): alias for alias in aliases}
    for key in normalized:
        value = record.get(key)
        if value:
            return value
    for key in normalized:
        for record_key, record_value in record.items():
            if record_value and (record_key.startswith(key) or key.startswith(record_key)):
                return record_value
    return ""


# ----------------------------------------------------------------------
# Lettura PDF
# ----------------------------------------------------------------------

@dataclass
class PdfWord:
    """Parola con la sua bounding box orizzontale, in punti PDF."""

    text: str
    x0: float
    x1: float
    top: float


@dataclass
class PdfLine:
    """Riga logica: parole con lo stesso ``top`` (entro tolleranza)."""

    top: float
    words: list[PdfWord] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


@dataclass
class PdfPage:
    """
    Pagina estratta.

    ``has_positions`` distingue le due modalita' di lettura: con
    pdfplumber le parole portano le coordinate (parsing posizionale, il
    piu' robusto); con il fallback testuale le righe esistono comunque
    ma senza coordinate utili, e i parser devono ripiegare sulle regex.
    """

    number: int
    lines: list[PdfLine]
    has_positions: bool

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


PDF_BACKEND_ERROR = (
    "Per leggere gli estratti conto in PDF serve la libreria 'pdfplumber' "
    "(oppure 'pypdf'). Installala con:\n\n    pip install pdfplumber\n\n"
    "Gli estratti conto in CSV restano importabili senza alcuna libreria "
    "aggiuntiva."
)


def _extract_with_pdfplumber(path: str, y_tolerance: float) -> list[PdfPage] | None:
    try:
        import pdfplumber
    except ImportError:
        return None

    pages: list[PdfPage] = []
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages):
            words = page.extract_words(use_text_flow=False, keep_blank_chars=False) or []
            buckets: list[PdfLine] = []
            for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
                pdf_word = PdfWord(
                    text=word["text"],
                    x0=float(word["x0"]),
                    x1=float(word["x1"]),
                    top=float(word["top"]),
                )
                for line in reversed(buckets):
                    if abs(line.top - pdf_word.top) <= y_tolerance:
                        line.words.append(pdf_word)
                        break
                else:
                    buckets.append(PdfLine(top=pdf_word.top, words=[pdf_word]))
            for line in buckets:
                line.words.sort(key=lambda w: w.x0)
            buckets.sort(key=lambda line: line.top)
            pages.append(PdfPage(number=index, lines=buckets, has_positions=True))
    return pages


def _extract_with_pypdf(path: str) -> list[PdfPage] | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except ImportError:
            return None

    reader = PdfReader(path)
    pages: list[PdfPage] = []
    for index, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        lines = []
        for offset, raw_line in enumerate(text.splitlines()):
            stripped = raw_line.strip()
            if not stripped:
                continue
            words = [
                PdfWord(text=token, x0=0.0, x1=0.0, top=float(offset))
                for token in stripped.split()
            ]
            lines.append(PdfLine(top=float(offset), words=words))
        pages.append(PdfPage(number=index, lines=lines, has_positions=False))
    return pages


def pdf_backend_available() -> bool:
    """True se almeno una libreria di lettura PDF e' importabile."""
    for module_name in ("pdfplumber", "pypdf", "PyPDF2"):
        try:
            __import__(module_name)
            return True
        except ImportError:
            continue
    return False


def extract_pdf_pages(path: str, y_tolerance: float = 2.0) -> list[PdfPage]:
    """
    Estrae le pagine di un PDF con degradazione controllata.

    1. ``pdfplumber``: parole + coordinate -> parsing posizionale;
    2. ``pypdf`` / ``PyPDF2``: solo testo -> i parser usano le regex;
    3. nessuna libreria disponibile -> ``RuntimeError`` con istruzioni.
    """
    pages = _extract_with_pdfplumber(path, y_tolerance)
    if pages is not None:
        # Un PDF scansionato produce pagine senza testo: meglio provare
        # comunque l'altro backend prima di arrendersi.
        if any(page.lines for page in pages):
            return pages

    fallback = _extract_with_pypdf(path)
    if fallback is not None:
        return fallback

    if pages is not None:
        return pages

    raise RuntimeError(PDF_BACKEND_ERROR)
