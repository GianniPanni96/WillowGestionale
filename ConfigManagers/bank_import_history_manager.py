"""
Config manager dello storico degli estratti conto importati.

Serve al secondo livello di protezione contro i doppioni: dall'app della
banca il periodo di esportazione si sceglie a mano, quindi e' facilissimo
esportare due file che si sovrappongono (es. 01/04–30/06 e poi
01/06–31/08). Tenendo traccia delle finestre temporali gia' importate,
per conto e per banca, possiamo avvisare l'utente PRIMA che veda la
preview.

Struttura di ``bank_import_history.json``:

.. code-block:: json

    {
        "imports": [
            {
                "id": "20260803-120501-webank",
                "source_key": "webank",
                "source_label": "WeBank / Banco BPM (PDF)",
                "file_name": "WeBank_Estratto_Conto_Aprile.pdf",
                "account": "WeBank",
                "period_start": "2026-04-01",
                "period_end": "2026-06-30",
                "imported_at": "2026-08-03T12:05:01",
                "saved_expenses": 42,
                "skipped_duplicates": 3,
                "fingerprints": ["a1b2c3...", "..."]
            }
        ]
    }

I fingerprint salvati permettono di riconoscere un re-import identico
anche quando le spese sono state nel frattempo cancellate dal DB.
"""

from datetime import date, datetime

from ConfigManagers.base_json_manager import BaseJsonConfigManager
from ConfigManagers.defaults import BANK_IMPORT_HISTORY_DEFAULT


def _to_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (ValueError, TypeError):
        return None


class BankImportHistoryManager(BaseJsonConfigManager):
    file_name = "bank_import_history.json"
    default_data = BANK_IMPORT_HISTORY_DEFAULT

    SECTION = "imports"

    MAX_ENTRIES = 200
    """Storico circolare: oltre questa soglia le voci piu' vecchie
    vengono scartate, per non far crescere il file all'infinito."""

    # ------------------------------------------------------------------
    # Lettura
    # ------------------------------------------------------------------

    def load_imports(self) -> list:
        data = self.load()
        entries = data.get(self.SECTION)
        return entries if isinstance(entries, list) else []

    def find_overlaps(
        self,
        source_key: str,
        period_start,
        period_end,
        account: str = "",
    ) -> list:
        """
        Import precedenti la cui finestra temporale interseca quella data.

        Il confronto e' ristretto alla stessa banca e, quando entrambi lo
        dichiarano, allo stesso conto: importare Revolut dopo WeBank sullo
        stesso mese non e' una sovrapposizione.
        """
        start = _to_date(period_start)
        end = _to_date(period_end)
        if start is None or end is None:
            return []
        if start > end:
            start, end = end, start

        account_key = (account or "").strip().casefold()
        overlaps = []

        for entry in self.load_imports():
            if entry.get("source_key") != source_key:
                continue
            entry_account = (entry.get("account") or "").strip().casefold()
            if account_key and entry_account and entry_account != account_key:
                continue

            entry_start = _to_date(entry.get("period_start"))
            entry_end = _to_date(entry.get("period_end"))
            if entry_start is None or entry_end is None:
                continue
            if entry_start <= end and start <= entry_end:
                overlaps.append(entry)

        overlaps.sort(key=lambda item: str(item.get("imported_at") or ""), reverse=True)
        return overlaps

    def known_fingerprints(self, source_key: str = None) -> set:
        """Fingerprint gia' importati (opzionalmente per una sola banca)."""
        fingerprints = set()
        for entry in self.load_imports():
            if source_key and entry.get("source_key") != source_key:
                continue
            for fingerprint in entry.get("fingerprints") or []:
                fingerprints.add(fingerprint)
        return fingerprints

    # ------------------------------------------------------------------
    # Scrittura
    # ------------------------------------------------------------------

    def record_import(
        self,
        source_key: str,
        source_label: str,
        file_name: str,
        period_start,
        period_end,
        account: str = "",
        saved_expenses: int = 0,
        skipped_duplicates: int = 0,
        fingerprints=None,
    ) -> dict:
        """Registra un import appena concluso e restituisce la voce creata."""
        now = datetime.now()
        start = _to_date(period_start)
        end = _to_date(period_end)

        entry = {
            "id": f"{now.strftime('%Y%m%d-%H%M%S')}-{source_key}",
            "source_key": source_key,
            "source_label": source_label,
            "file_name": file_name,
            "account": (account or "").strip(),
            "period_start": start.isoformat() if start else "",
            "period_end": end.isoformat() if end else "",
            "imported_at": now.isoformat(timespec="seconds"),
            "saved_expenses": int(saved_expenses),
            "skipped_duplicates": int(skipped_duplicates),
            "fingerprints": sorted(set(fingerprints or [])),
        }

        data = self.load()
        entries = data.get(self.SECTION)
        if not isinstance(entries, list):
            entries = []
        entries.append(entry)
        data[self.SECTION] = entries[-self.MAX_ENTRIES:]
        self.save(data)
        return entry

    def clear(self):
        data = self.load()
        data[self.SECTION] = []
        self.save(data)
