"""
Servizi di parsing degli estratti conto bancari.

Il package isola tutta la logica di lettura/normalizzazione dei file
esportati dalle banche (CSV Revolut, PDF WeBank) dal resto del
gestionale. Il contratto verso l'esterno e' volutamente minimo:

    from BankStatementServices import parse_statement

    parsed = parse_statement(path)   # -> ParsedStatement

``ParsedStatement`` e' una struttura neutra rispetto al DB: contiene
movimenti gia' normalizzati (data, importo positivo, direzione,
esercente, descrizione grezza) piu' i metadati del file (periodo di
riferimento, formato riconosciuto, anomalie incontrate).

La traduzione da movimento a bozza pronta per la preview — spesa o
stipendio, a seconda della controparte — vive in
``Statement_draft_mapper``; l'aggancio al DB e alle config vive in
``Controllerss/Bank_statement_import_controller.py``.
"""

from BankStatementServices.Statement_models import (
    ParsedStatement,
    StatementDirection,
    StatementTransaction,
)
from BankStatementServices.Statement_parser_registry import (
    StatementParserRegistry,
    detect_parser,
    parse_statement,
    supported_formats,
)

__all__ = [
    "ParsedStatement",
    "StatementDirection",
    "StatementParserRegistry",
    "StatementTransaction",
    "detect_parser",
    "parse_statement",
    "supported_formats",
]
