"""
Config manager delle "spese note".

Una spesa nota e' il profilo di compilazione che l'utente ha confermato
per un dato esercente: fornitore, nome spesa, categoria, aliquota IVA,
deducibilita', conto. Viene memorizzata quando si salva una spesa con la
spunta "Ricorda questa spesa" ed e' la sorgente dell'autofill della
preview di import.

Struttura di ``known_expenses.json``:

.. code-block:: json

    {
        "known_expenses": {
            "ESSELUNGA BUCCINASCO::SPESA ALIMENTARE": {
                "merchant": "Esselunga Buccinasco",
                "supplier": "Esselunga",
                "expense_name": "Spesa alimentare",
                "category": "Consumabili per lo studio",
                "iva_rate": 0.22,
                "deducibile": "Si",
                "user_deduzione": "",
                "account": "WeBank",
                "amounts": [12.5, 10.0],
                "enabled": true,
                "hits": 4,
                "last_used": "2026-06-05"
            }
        }
    }

Note di design:

- la chiave e' ``<esercente normalizzato>::<nome spesa normalizzato>``:
  lo stesso esercente puo' quindi avere piu' profili (es. "Autogrill"
  come pranzo di produzione o come consumabile), che il matching
  discrimina con l'importo;
- ``enabled`` permette di tenere un profilo in archivio escludendolo
  dall'autofill, senza doverlo cancellare: si governa dalla finestra
  "Gestione Spese → Gestione inserimento da estratto conto";
- ``amounts`` conserva le ultime N occorrenze per stimare l'importo
  tipico senza far crescere il file;
- ``hits`` e ``last_used`` servono a rompere la parita' tra profili
  ugualmente plausibili, privilegiando quello usato piu' spesso e piu'
  di recente.
"""

from datetime import date

from ConfigManagers.base_json_manager import BaseJsonConfigManager
from ConfigManagers.defaults import KNOWN_EXPENSES_DEFAULT


class KnownExpensesManager(BaseJsonConfigManager):
    file_name = "known_expenses.json"
    default_data = KNOWN_EXPENSES_DEFAULT

    SECTION = "known_expenses"

    MAX_AMOUNT_SAMPLES = 8
    """Quanti importi recenti conservare per profilo."""

    # ------------------------------------------------------------------
    # Lettura
    # ------------------------------------------------------------------

    def load_known_expenses(self) -> dict:
        data = self.load()
        section = data.get(self.SECTION)
        return section if isinstance(section, dict) else {}

    # ------------------------------------------------------------------
    # Scrittura
    # ------------------------------------------------------------------

    @staticmethod
    def build_key(merchant: str, expense_name: str) -> str:
        from BankStatementServices.Statement_parsing_utils import merchant_match_key, normalize_key

        merchant_part = merchant_match_key(merchant) or "SENZA ESERCENTE"
        name_part = normalize_key(expense_name) or "SENZA NOME"
        return f"{merchant_part}::{name_part}"

    def remember(
        self,
        merchant: str,
        supplier: str,
        expense_name: str,
        category: str,
        iva_rate,
        deducibile: str,
        account: str,
        amount,
        user_deduzione: str = "",
    ) -> str:
        """
        Registra (o aggiorna) il profilo di una spesa nota.

        Restituisce la chiave usata. Chiamata sia dal creator manuale sia
        dall'import: e' l'unico punto in cui il file viene arricchito.
        """
        merchant = (merchant or supplier or "").strip()
        expense_name = (expense_name or "").strip()
        if not merchant and not expense_name:
            return ""

        key = self.build_key(merchant, expense_name)
        data = self.load()
        section = data.setdefault(self.SECTION, {})
        entry = section.get(key) or {}

        amounts = [a for a in (entry.get("amounts") or []) if isinstance(a, (int, float))]
        try:
            amount_value = round(float(amount), 2)
        except (TypeError, ValueError):
            amount_value = None
        if amount_value is not None and amount_value > 0:
            amounts.append(amount_value)
            amounts = amounts[-self.MAX_AMOUNT_SAMPLES:]

        try:
            iva_value = float(iva_rate)
        except (TypeError, ValueError):
            iva_value = entry.get("iva_rate")

        section[key] = {
            "merchant": merchant,
            "supplier": (supplier or "").strip(),
            "expense_name": expense_name,
            "category": (category or "").strip(),
            "iva_rate": iva_value,
            "deducibile": (deducibile or "").strip(),
            "user_deduzione": (user_deduzione or "").strip(),
            "account": (account or "").strip(),
            "amounts": amounts,
            # Un profilo gia' disattivato dall'utente resta disattivato
            # anche se la stessa spesa viene salvata di nuovo: la scelta
            # esplicita di escluderlo dall'autofill non va sovrascritta.
            "enabled": bool(entry.get("enabled", True)),
            "hits": int(entry.get("hits") or 0) + 1,
            "last_used": date.today().isoformat(),
        }

        data[self.SECTION] = section
        self.save(data)
        return key

    def forget(self, key: str) -> bool:
        data = self.load()
        section = data.get(self.SECTION) or {}
        if key not in section:
            return False
        del section[key]
        data[self.SECTION] = section
        self.save(data)
        return True

    def set_enabled(self, key: str, enabled: bool) -> bool:
        """Attiva/disattiva un profilo senza cancellarlo."""
        data = self.load()
        section = data.get(self.SECTION) or {}
        entry = section.get(key)
        if not isinstance(entry, dict):
            return False
        entry["enabled"] = bool(enabled)
        data[self.SECTION] = section
        self.save(data)
        return True

    def replace_all(self, known_expenses: dict):
        data = self.load()
        data[self.SECTION] = known_expenses or {}
        self.save(data)
