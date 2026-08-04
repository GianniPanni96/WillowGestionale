"""
Motore di autofill basato sulle "spese note".

Quando l'utente salva una spesa con la spunta "Ricorda questa spesa", il
profilo di compilazione finisce in ``known_expenses.json``. Da li' questo
servizio pesca il candidato migliore per ogni movimento appena letto da
un estratto conto, cosi' l'inserimento successivo dello stesso esercente
e' gia' compilato.

Criterio di match (come richiesto: esercente prima di tutto, importo
come discriminante secondario):

    punteggio = 0.75 * somiglianza_esercente + 0.25 * vicinanza_importo

La somiglianza dell'esercente e' il massimo tra:

- confronto delle chiavi normalizzate (1.0 se identiche);
- indice di Jaccard sui token significativi — regge le abbreviazioni e
  le parole in piu' ("Esselunga" vs "Esselunga Buccinasco");
- ``difflib.SequenceMatcher`` sulle chiavi — regge i refusi e i troncamenti
  del PDF ("MEDIAMAKING SRL M").

Sotto ``MIN_MERCHANT_SIMILARITY`` il candidato viene scartato a
prescindere dall'importo: meglio nessun autofill che un autofill
sbagliato, perche' un campo pre-compilato male e' piu' insidioso di un
campo vuoto.
"""

from dataclasses import dataclass

from BankStatementServices.Statement_parsing_utils import (
    merchant_match_key,
    merchant_similarity,
)


@dataclass
class KnownExpenseProfile:
    """Profilo di compilazione memorizzato per un esercente."""

    key: str
    merchant: str
    supplier: str
    expense_name: str
    category: str
    iva_rate: float | None
    deducibile: str
    user_deduzione: str
    account: str
    typical_amount: float | None
    hits: int
    last_used: str
    enabled: bool = True
    """Se False il profilo resta in archivio ma non partecipa
    all'autofill. Si governa dalla finestra di gestione delle spese
    note."""

    @classmethod
    def from_entry(cls, key: str, entry: dict) -> "KnownExpenseProfile":
        amounts = [a for a in (entry.get("amounts") or []) if isinstance(a, (int, float))]
        typical = None
        if amounts:
            # Mediana: piu' stabile della media quando c'e' un acquisto
            # anomalo tra quelli memorizzati.
            ordered = sorted(amounts)
            middle = len(ordered) // 2
            typical = (
                ordered[middle]
                if len(ordered) % 2
                else round((ordered[middle - 1] + ordered[middle]) / 2, 2)
            )

        iva_rate = entry.get("iva_rate")
        try:
            iva_rate = float(iva_rate) if iva_rate is not None else None
        except (TypeError, ValueError):
            iva_rate = None

        return cls(
            key=key,
            merchant=str(entry.get("merchant") or ""),
            supplier=str(entry.get("supplier") or ""),
            expense_name=str(entry.get("expense_name") or ""),
            category=str(entry.get("category") or ""),
            iva_rate=iva_rate,
            deducibile=str(entry.get("deducibile") or ""),
            user_deduzione=str(entry.get("user_deduzione") or ""),
            account=str(entry.get("account") or ""),
            typical_amount=typical,
            hits=int(entry.get("hits") or 0),
            last_used=str(entry.get("last_used") or ""),
            enabled=bool(entry.get("enabled", True)),
        )


@dataclass
class KnownExpenseMatch:
    profile: KnownExpenseProfile
    score: float
    merchant_similarity: float

    @property
    def is_strong(self) -> bool:
        return self.merchant_similarity >= KnownExpensesService.STRONG_MERCHANT_SIMILARITY


class KnownExpensesService:
    """Indice in memoria delle spese note + ricerca del profilo migliore."""

    MIN_MERCHANT_SIMILARITY = 0.62
    """Sotto questa soglia non si compila nulla. Tarata per accettare il
    contenimento per token ("Esselunga" / "Esselunga Buccinasco", che
    vale >= 0.8) e rifiutare i nomi che condividono solo la citta'."""

    STRONG_MERCHANT_SIMILARITY = 0.85
    """Sopra questa soglia il match e' considerato affidabile e viene
    segnalato come tale nella preview."""

    MERCHANT_WEIGHT = 0.75
    AMOUNT_WEIGHT = 0.25

    def __init__(self, known_expenses_manager):
        self.known_expenses_manager = known_expenses_manager
        self._profiles: list[KnownExpenseProfile] = []
        self.reload()

    # ------------------------------------------------------------------
    # Indice
    # ------------------------------------------------------------------

    def reload(self):
        self._profiles = []
        try:
            entries = self.known_expenses_manager.load_known_expenses()
        except Exception as exc:
            print(f"[known_expenses] lettura fallita: {exc}")
            entries = {}

        for key, entry in (entries or {}).items():
            if not isinstance(entry, dict):
                continue
            self._profiles.append(KnownExpenseProfile.from_entry(key, entry))

    @property
    def profiles(self) -> list[KnownExpenseProfile]:
        return list(self._profiles)

    def is_empty(self) -> bool:
        return not self._profiles

    # ------------------------------------------------------------------
    # Ricerca
    # ------------------------------------------------------------------

    def find_best_match(self, merchant: str, amount=None) -> KnownExpenseMatch | None:
        """Profilo piu' plausibile per un esercente/importo, o ``None``."""
        candidates = self.rank_matches(merchant, amount, limit=1)
        return candidates[0] if candidates else None

    def rank_matches(self, merchant: str, amount=None, limit: int = 5) -> list[KnownExpenseMatch]:
        """Profili compatibili, dal piu' al meno plausibile."""
        if not self._profiles:
            return []

        if not merchant_match_key(merchant):
            return []

        matches = []
        for profile in self._profiles:
            # I profili disattivati restano in archivio ma non
            # partecipano all'autofill.
            if not profile.enabled:
                continue
            similarity = merchant_similarity(merchant, profile.merchant)
            if similarity < self.MIN_MERCHANT_SIMILARITY:
                continue
            score = (
                self.MERCHANT_WEIGHT * similarity
                + self.AMOUNT_WEIGHT * self._amount_similarity(amount, profile.typical_amount)
            )
            # Bonus marginale per i profili piu' usati: rompe la parita'
            # senza mai ribaltare un match con esercente piu' pertinente.
            score += min(profile.hits, 10) * 0.002
            matches.append(KnownExpenseMatch(profile=profile, score=score, merchant_similarity=similarity))

        matches.sort(key=lambda m: (m.score, m.profile.last_used), reverse=True)
        return matches[:limit]

    # ------------------------------------------------------------------
    # Metriche
    # ------------------------------------------------------------------

    @staticmethod
    def _amount_similarity(amount, typical_amount) -> float:
        """1.0 se gli importi coincidono, 0.0 se differiscono di piu' del
        100% del maggiore. Neutro (0.5) se manca uno dei due."""
        try:
            value = abs(float(amount))
            reference = abs(float(typical_amount))
        except (TypeError, ValueError):
            return 0.5
        if value <= 0 or reference <= 0:
            return 0.5
        delta = abs(value - reference)
        return max(0.0, 1.0 - delta / max(value, reference))

    # ------------------------------------------------------------------
    # Scrittura (delega al manager, poi reindicizza)
    # ------------------------------------------------------------------

    def remember(self, **kwargs) -> str:
        key = self.known_expenses_manager.remember(**kwargs)
        self.reload()
        return key

    def forget(self, key: str) -> bool:
        removed = self.known_expenses_manager.forget(key)
        if removed:
            self.reload()
        return removed

    def set_enabled(self, key: str, enabled: bool) -> bool:
        changed = self.known_expenses_manager.set_enabled(key, enabled)
        if changed:
            self.reload()
        return changed

    def raw_entries(self) -> dict:
        """Contenuto grezzo del file, per la finestra di gestione.

        La dialog lavora sui dizionari originali (non sui
        ``KnownExpenseProfile``, che sono una vista derivata e perdono
        campi come ``amounts``) e li riscrive con ``replace_all``.
        """
        try:
            return self.known_expenses_manager.load_known_expenses()
        except Exception as exc:
            print(f"[known_expenses] lettura fallita: {exc}")
            return {}

    def replace_all(self, known_expenses: dict):
        self.known_expenses_manager.replace_all(known_expenses)
        self.reload()
