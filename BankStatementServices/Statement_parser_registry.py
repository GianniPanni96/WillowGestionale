"""
Registry dei parser di estratto conto.

Il riconoscimento del formato non si basa sull'estensione o sul nome
del file, ma su un "annusamento" del contenuto: ogni parser dichiara
quanto e' sicuro di saper leggere il file e vince il piu' confidente.
Cosi' un CSV rinominato o un PDF salvato con un nome qualsiasi vengono
comunque instradati sul parser giusto, e l'aggiunta di una banca non
richiede scelte manuali nell'interfaccia.
"""

import os

from BankStatementServices.Base_statement_parser import BaseStatementParser
from BankStatementServices.Revolut_statement_parser import RevolutStatementParser
from BankStatementServices.Statement_models import ParsedStatement
from BankStatementServices.Statement_parsing_utils import (
    PDF_BACKEND_ERROR,
    pdf_backend_available,
)
from BankStatementServices.Webank_statement_parser import WebankStatementParser


PARSER_CLASSES = (
    RevolutStatementParser,
    WebankStatementParser,
)


class StatementParserRegistry:
    """Istanzia i parser noti e sceglie quello adatto a un file."""

    def __init__(self, parser_classes=PARSER_CLASSES):
        self._parsers = [parser_class() for parser_class in parser_classes]

    @property
    def parsers(self) -> list[BaseStatementParser]:
        return list(self._parsers)

    def supported_formats(self) -> list[tuple[str, str, tuple]]:
        """(chiave, etichetta, estensioni) di ogni formato supportato."""
        return [
            (parser.source_key, parser.source_label, parser.supported_extensions)
            for parser in self._parsers
        ]

    def file_dialog_filter(self) -> str:
        """Filtro pronto per ``QFileDialog``."""
        extensions = sorted({ext for parser in self._parsers for ext in parser.supported_extensions})
        all_patterns = " ".join(f"*{ext}" for ext in extensions)
        parts = [f"Estratti conto ({all_patterns})"]
        for parser in self._parsers:
            patterns = " ".join(f"*{ext}" for ext in parser.supported_extensions)
            parts.append(f"{parser.source_label} ({patterns})")
        parts.append("Tutti i file (*)")
        return ";;".join(parts)

    def detect(self, file_path: str) -> tuple[BaseStatementParser | None, float]:
        """Parser piu' confidente per il file, con il relativo punteggio."""
        best_parser = None
        best_score = 0.0
        for parser in self._parsers:
            try:
                score = float(parser.sniff(file_path))
            except Exception:
                score = 0.0
            if score > best_score:
                best_parser, best_score = parser, score
        if best_parser is None or best_score < best_parser.RECOGNITION_THRESHOLD:
            return None, best_score
        return best_parser, best_score

    def parse(self, file_path: str) -> ParsedStatement:
        """
        Riconosce il formato e restituisce i movimenti normalizzati.

        Solleva ``ValueError`` con un messaggio leggibile se nessun
        parser riconosce il file.
        """
        if not os.path.isfile(file_path):
            raise ValueError(f"File non trovato: {file_path}")

        # Senza backend PDF il sniff di ogni parser fallirebbe in
        # silenzio e l'utente leggerebbe "formato non riconosciuto":
        # meglio dirgli qual e' davvero il problema.
        if os.path.splitext(file_path)[1].lower() == ".pdf" and not pdf_backend_available():
            raise ValueError(PDF_BACKEND_ERROR)

        parser, score = self.detect(file_path)
        if parser is None:
            labels = ", ".join(p.source_label for p in self._parsers)
            raise ValueError(
                "Formato dell'estratto conto non riconosciuto.\n\n"
                f"Formati supportati: {labels}.\n"
                "Verifica di aver esportato il file dall'app della banca senza modificarlo."
            )

        statement = parser.parse(file_path)
        if score < 0.6:
            statement.issues.insert(
                0,
                f"Formato riconosciuto come «{parser.source_label}» con confidenza "
                f"ridotta ({score:.0%}): controlla con attenzione i dati in anteprima.",
            )
        return statement


# Istanza di comodo condivisa: i parser sono stateless.
_default_registry = StatementParserRegistry()


def detect_parser(file_path: str):
    return _default_registry.detect(file_path)


def parse_statement(file_path: str) -> ParsedStatement:
    return _default_registry.parse(file_path)


def supported_formats():
    return _default_registry.supported_formats()
