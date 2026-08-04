"""
Contratto comune dei parser di estratto conto.

Aggiungere una banca significa:

1. creare ``<Nome>_statement_parser.py`` con una sottoclasse di
   ``BaseStatementParser``;
2. implementare ``sniff`` (quanto sono sicuro di saper leggere questo
   file?) e ``parse``;
3. registrarla in ``Statement_parser_registry.PARSER_CLASSES``.

Nient'altro nel gestionale deve cambiare: preview, autofill,
anti-duplicati e storico import lavorano su ``ParsedStatement``.
"""

import os
from abc import ABC, abstractmethod

from BankStatementServices.Statement_models import ParsedStatement


class BaseStatementParser(ABC):
    """Interfaccia di un parser di estratto conto."""

    source_key: str = ""
    """Identificatore stabile persistito nello storico import."""

    source_label: str = ""
    """Nome mostrato all'utente."""

    supported_extensions: tuple = ()
    """Estensioni (minuscole, con punto) gestite dal parser."""

    # Soglia oltre la quale il registry considera il formato riconosciuto.
    RECOGNITION_THRESHOLD = 0.35

    # ------------------------------------------------------------------
    # Riconoscimento
    # ------------------------------------------------------------------

    @classmethod
    def matches_extension(cls, file_path: str) -> bool:
        return os.path.splitext(file_path)[1].lower() in cls.supported_extensions

    @abstractmethod
    def sniff(self, file_path: str) -> float:
        """
        Confidenza in [0.0, 1.0] di saper leggere il file.

        Deve essere economica (leggere solo l'inizio del file) e non
        deve mai sollevare: un file corrotto vale semplicemente 0.0.
        """

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    @abstractmethod
    def parse(self, file_path: str) -> ParsedStatement:
        """
        Legge il file e restituisce i movimenti normalizzati.

        Solleva ``ValueError`` solo se il file e' inutilizzabile; le
        anomalie recuperabili vanno accumulate in ``ParsedStatement.issues``.
        """

    # ------------------------------------------------------------------
    # Helper condivisi
    # ------------------------------------------------------------------

    def _new_statement(self, file_path: str) -> ParsedStatement:
        return ParsedStatement(
            source_key=self.source_key,
            source_label=self.source_label,
            file_path=file_path,
            file_name=os.path.basename(file_path),
        )
