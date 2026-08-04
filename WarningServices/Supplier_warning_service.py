"""
Warning di dominio per la lista fornitori.

Trigger attuale:

- SEV 3 ``auto_created_from_import``: il fornitore e' stato creato in
  automatico dall'import di un estratto conto. In quel flusso conosciamo
  solo il nome dell'esercente cosi' come appare nella causale bancaria:
  partita IVA, sede e contatto restano vuoti e la categoria e' quella di
  default. Il warning invita a completare l'anagrafica.

Il riconoscimento passa dal marcatore lasciato nel campo NOTE
(``AUTO_CREATED_SUPPLIER_NOTE``): nessuna colonna aggiuntiva, quindi
nessuna migrazione per i database gia' in produzione. Di conseguenza il
warning si "risolve" rimuovendo quella nota dal dettaglio fornitore —
un gesto esplicito con cui l'utente dichiara di aver verificato i dati.
"""

from Gestionale_Enums import AUTO_CREATED_SUPPLIER_NOTE, DBSuppliersColumns
from WarningServices.Warning_types import WarningInfo, WarningSeverity


class SupplierWarningService:
    """Costruttore warning per le liste fornitori."""

    AUTO_CREATED_TYPE_KEY = "auto_created_from_import"

    def collect_warnings_for_list(self, items_list) -> dict[str, WarningInfo]:
        warnings: dict[str, WarningInfo] = {}

        for supplier in items_list or []:
            if not supplier:
                continue
            name = supplier.get(DBSuppliersColumns.NAME.value)
            if not name:
                continue
            info = self._check_auto_created(supplier)
            if info is not None:
                warnings[name] = info

        return warnings

    def _check_auto_created(self, supplier) -> WarningInfo | None:
        note = supplier.get(DBSuppliersColumns.NOTE.value) or ""
        if AUTO_CREATED_SUPPLIER_NOTE not in note:
            return None

        missing = [
            label
            for label, column in (
                ("partita IVA", DBSuppliersColumns.PARTITA_IVA.value),
                ("sede", DBSuppliersColumns.SEDE.value),
                ("contatto", DBSuppliersColumns.CONTATTO.value),
            )
            if not (supplier.get(column) or "").strip()
        ]

        text = (
            "Fornitore creato automaticamente dall'import di un estratto conto.\n"
            "Il nome deriva dalla causale bancaria e i dati anagrafici non sono stati verificati."
        )
        if missing:
            text += f"\nCampi ancora da compilare: {', '.join(missing)}."
        text += (
            "\n\nDopo aver controllato i dati, rimuovi la nota di creazione automatica "
            "dal dettaglio del fornitore per far sparire questo avviso."
        )

        return WarningInfo(
            type_key=self.AUTO_CREATED_TYPE_KEY,
            severity=WarningSeverity.INFO,
            text=text,
            broken_field_key=DBSuppliersColumns.NOTE.value,
        )
