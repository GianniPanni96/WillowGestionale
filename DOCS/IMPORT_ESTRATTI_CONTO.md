# Import spese da estratto conto

Inserimento semi-automatico delle spese a partire dai file esportati
dall'app della banca. Formati supportati:

| Banca            | Formato | Parser                          |
|------------------|---------|---------------------------------|
| Revolut          | `.csv`  | `RevolutStatementParser`        |
| WeBank / Banco BPM | `.pdf` | `WebankStatementParser`         |

Punti di ingresso per l'utente:

- tab **Spese** → bottone **"Importa da estratto conto"**, accanto a
  "Aggiungi una spesa";
- menu **Gestione Spese → Gestione inserimento da estratto conto**, per
  rivedere le spese note che alimentano l'autofill.

---

## 1. Architettura

```
QTViews/Creators/QT_bank_statement_import_view.py     UI: anteprima (spese + stipendi) e conferma
QTViews/MenuWindows/QT_known_expenses_dialog.py       UI: gestione delle spese note
        │
Controllerss/Bank_statement_import_controller.py      orchestrazione, anti-duplicati, salvataggio
        │
        ├── BankStatementServices/                    parsing e traduzione (nessuna dipendenza da DB/Qt)
        │     ├── Statement_models.py                 ParsedStatement / StatementTransaction
        │     ├── Statement_parsing_utils.py          importi, date, testo, lettura CSV/PDF
        │     ├── Base_statement_parser.py            contratto dei parser
        │     ├── Revolut_statement_parser.py
        │     ├── Webank_statement_parser.py
        │     ├── Statement_parser_registry.py        riconoscimento del formato
        │     ├── Known_expenses_service.py           motore di autofill
        │     └── Statement_draft_mapper.py           movimento -> ExpenseDraft | SalaryDraft
        │
        ├── Utils/Import_fingerprint.py               identita' canonica dei movimenti
        │
        ├── WarningServices/Supplier_warning_service.py   fornitori da verificare
        │
        └── ConfigManagers/
              ├── known_expenses_manager.py           known_expenses.json
              └── bank_import_history_manager.py      bank_import_history.json
```

Il flusso e' quello consueto del gestionale: la view non contiene logica
di dominio, il controller non conosce Qt, i servizi di parsing non
conoscono ne' il DB ne' le config.

---

## 2. Pipeline

```
file  →  registry.parse()  →  ParsedStatement
                                   │
                                   ▼
                    StatementDraftMapper.build_drafts()
                       ├── classifica: spesa o stipendio?
                       ├── autofill da spese note (esercente + importo)
                       ├── default di configurazione (IVA, categoria, conto)
                       └── match del fornitore / dell'utente in anagrafica
                                   │
                     ┌─────────────┴─────────────┐
                     ▼                           ▼
              ExpenseDraft[]               SalaryDraft[]
                     │                           │
                     └─────────────┬─────────────┘
                                   ▼
                    controller._flag_duplicates()
                       ├── fingerprint vs archivio (indici separati)
                       └── fingerprint vs storico import
                                   │
                                   ▼
              preview a due schede  →  correzioni e promozioni  →  save_drafts()
                                                          ├── crea i fornitori mancanti
                                                          ├── ExpenseController.save_expense()
                                                          ├── SalaryController.save_salary()
                                                          ├── aggiorna le spese note
                                                          └── registra l'import nello storico
```

Le **entrate sono escluse** dalle bozze: un accredito non e' ne' una
spesa ne' uno stipendio in uscita. Restano leggibili in
`ParsedStatement.incomes` per usi futuri.

---

## 2-bis. Spese e stipendi

Un bonifico a una partita IVA del gruppo **non e' una spesa**: e' uno
stipendio, e va nella tabella `salaries`. Le due tabelle hanno colonne
diverse — la spesa ha fornitore, categoria, IVA e deducibilita', lo
stipendio ha solo utente, importo, data e conto — quindi la preview le
tiene su **due schede distinte** invece di forzarle in un'unica griglia.

### Come si classifica

`StatementDraftMapper._classify_as_salary` confronta la controparte del
movimento con i nomi degli utenti del sistema (stessa metrica
`merchant_similarity` usata per gli esercenti) e calcola una confidenza:

```
confidenza = somiglianza_col_nome_utente  +0.10 se bonifico  −0.15 altrimenti
```

Il bonus/malus riflette il fatto che uno stipendio si paga con bonifico:
un pagamento POS intestato a una persona e' piu' probabilmente una spesa
anticipata. Le operazioni con carta sono escluse esplicitamente dal
riconoscimento "bonifico", altrimenti `PAGAMENTO CON CARTA` di Revolut
verrebbe contato come tale.

Sopra `SALARY_CONFIDENCE_THRESHOLD` (0.85) il movimento finisce
d'ufficio tra gli stipendi. Tra 0.60 e la soglia resta tra le spese, ma
la riga espone un avviso (bottone arancione + tooltip) che spiega perche'
potrebbe essere uno stipendio: la soglia e' alta di proposito, perche'
uno scambio spesa/stipendio manda il record in una tabella sbagliata ed
e' piu' fastidioso di una mancata proposta.

### Promozione e retrocessione

Ogni riga ha un bottone: **→ Stipendio** nelle spese, **→ Spesa** negli
stipendi. La conversione riparte sempre dal movimento originale, quindi:

- **promuovendo** si conservano data, importo e conto (i dati oggettivi
  che l'utente puo' aver corretto); categoria, IVA e deducibilita' non
  hanno equivalente e si perdono;
- **retrocedendo** la spesa viene ricostruita da zero — quindi torna a
  beneficiare di autofill e default — conservando data, importo e conto.

Se dopo la promozione nessun utente e' stato riconosciuto, la riga
resta con il campo Utente vuoto e il salvataggio la rifiuta finche' non
viene compilato.

### Anti-duplicati

Spese e stipendi hanno **indici di fingerprint separati**: un movimento
promosso a stipendio va confrontato con la tabella stipendi, non con le
spese. Il fingerprint dello stipendio usa l'utente al posto del
fornitore e porta un prefisso di dominio, cosi' una spesa e uno
stipendio con gli stessi valori non collidono tra loro.

---

## 3. Robustezza del parsing

### Revolut (CSV)

- colonne cercate per **alias normalizzati** (italiano + inglese), mai
  per indice: riordino, rinomina e colonne aggiunte non rompono nulla;
- delimitatore sniffato (`,` `;` tab `|`), encoding provato in cascata
  (UTF-8, UTF-8+BOM, cp1252, latin-1);
- verso del movimento dal **segno dell'importo**, non dal tipo
  operazione (che e' testo libero e cambia nel tempo);
- riga illeggibile ⇒ finisce in `issues` e viene saltata, non fa
  fallire l'import.

### WeBank (PDF)

Due modalita', stessa pipeline a valle:

1. **posizionale** (`pdfplumber`) — le colonne non sono cablate: ad ogni
   pagina si ricostruiscono dalla riga di intestazione
   (`USCITE` / `ENTRATE` / `DESCRIZIONE`), con tolleranza proporzionale
   alla distanza tra le due colonne importo. Ogni riga si legge da
   sinistra a destra: finche' i token sono date/segni/importi si resta
   nel prefisso, il primo token diverso apre la descrizione e da li' in
   poi tutto e' descrizione — cosi' un numero dentro la causale non puo'
   essere scambiato per un importo;
2. **testuale** (`pypdf`) — riconoscimento con regex tollerante; il
   verso viene dal segno meno che WeBank antepone agli addebiti.

Le causali multi-riga (che proseguono anche a cavallo di pagina) vengono
ricomposte, poi interpretate da un elenco ordinato di regole per
estrarre l'esercente: `PAGAMENTO POS`, `PAGAMENTO INTERNET`, `SDD CORE`,
`VS.DISP. … FAVORE`, `BON.DA`, `F24`, `IMP.BOLLO`, `COMPETENZE`.

> **Verifica sul file di esempio**: entrambe le modalita' riconoscono 68
> movimenti per 14.409,47 € di uscite e 14.921,19 € di entrate, valori
> identici ai totali dichiarati dalla banca in copertina; il saldo
> ricalcolato coincide con quello finale (6.159,60 €).

### Riconoscimento del formato

`StatementParserRegistry` non guarda il nome del file: ogni parser
dichiara una confidenza in `[0,1]` "annusando" il contenuto e vince il
piu' confidente. Sotto `0.35` il file e' rifiutato con un messaggio
leggibile; tra `0.35` e `0.6` l'import procede ma la preview mostra un
avviso di confidenza ridotta.

---

## 4. Spese note e autofill

Il creator della singola spesa e ogni riga della preview espongono la
spunta **"Ricorda questa spesa"**. Al salvataggio con la spunta attiva,
il profilo di compilazione finisce in `known_expenses.json`:

```json
"ESSELUNGA BUCCINASCO::SPESA ALIMENTARE": {
    "merchant": "Esselunga Buccinasco",
    "supplier": "Esselunga",
    "expense_name": "Spesa alimentare",
    "category": "Consumabili per lo studio",
    "iva_rate": 0.1,
    "deducibile": "No",
    "user_deduzione": "",
    "account": "WeBank",
    "amounts": [12.5, 10.0],
    "enabled": true,
    "hits": 4,
    "last_used": "2026-06-05"
}
```

La chiave `<esercente>::<nome spesa>` permette **piu' profili per lo
stesso esercente** (es. Autogrill come pranzo di produzione oppure come
consumabile), che il matching discrimina con l'importo.

### Gestione dei profili

**Gestione Spese → Gestione inserimento da estratto conto** apre
l'editor delle spese note ([QT_known_expenses_dialog.py](../QTViews/MenuWindows/QT_known_expenses_dialog.py)):
si correggono i campi di un profilo (utile soprattutto quando
l'esercente e' stato dedotto da una causale bancaria poco chiara), si
eliminano i profili obsoleti e si usa la spunta **"Attiva"** per
escluderne uno dall'autofill **senza cancellarlo** — `enabled: false`.

Un profilo disattivato viene saltato da `rank_matches`, e resta
disattivato anche se la stessa spesa viene salvata di nuovo con
"Ricorda questa spesa": la scelta esplicita dell'utente non viene
sovrascritta dall'automatismo.

I campi non mostrati in tabella (`amounts`, `hits`, `last_used`) vengono
preservati al salvataggio: la dialog riscrive i profili partendo dai
dizionari originali. Anche la **chiave** non viene ricalcolata quando si
modifica l'esercente — il matching lavora sul campo `merchant`, quindi
rigenerarla romperebbe la corrispondenza con l'archivio senza alcun
vantaggio.

### Criterio di match

```
punteggio = 0.75 · somiglianza_esercente + 0.25 · vicinanza_importo
```

L'esercente pesa piu' dell'importo, come da specifica. La somiglianza
(`merchant_similarity` in `Statement_parsing_utils.py`) segue un ordine
preciso:

1. chiavi normalizzate identiche → `1.0`;
2. **contenimento per token** ("Esselunga" dentro "Esselunga
   Buccinasco") → `0.8–1.0`. Il confronto e' su insiemi di token e non
   su sottostringhe: altrimenti "Eni" risulterebbe contenuto in
   "Geniale";
3. indice di Jaccard sui token;
4. `SequenceMatcher`, **solo se ≥ 0.85**: regge i refusi e i troncamenti
   del PDF ("Mediamaking Srl M"), ma non fa passare due nomi che
   condividono soltanto la citta' — senza questo vincolo "Emandi
   Buccinasco" verrebbe agganciato a "Esselunga Buccinasco".

Sotto `MIN_MERCHANT_SIMILARITY = 0.62` non si compila nulla: un campo
precompilato male e' piu' insidioso di un campo vuoto.

La preview segnala i match con lo stato **"Nuova · autofill"** e riporta
nel tooltip il profilo agganciato.

---

## 5. Anti-duplicati

### Livello 1 — fingerprint della singola spesa

`Utils/Expense_fingerprint.py` definisce l'identita' canonica di una
spesa:

```
fingerprint = sha1( fornitore_normalizzato | data_ISO | importo_lordo )[:16]
```

Proprieta' volute:

- **ricalcolabile** da qualunque riga gia' a DB ⇒ nessuna colonna
  aggiuntiva, nessuna migrazione, vale anche per le spese storiche;
- **indipendente dalla grafia**: `"ESSELUNGA S.R.L."` / `"Esselunga"` e
  `"02/04/2026"` / `"2026-04-02"` producono lo stesso valore;
- **conteggio, non insieme**: due spese identiche nello stesso giorno
  sono legittime (due pedaggi da 3,50 €). `ExpenseFingerprintIndex`
  "consuma" un'occorrenza per volta, cosi' la prima e' marcata duplicata
  e la seconda resta importabile.

Le righe duplicate arrivano **deselezionate ma visibili**: la decisione
finale resta all'utente. Se modifica fornitore, data o importo, lo stato
viene ricalcolato in tempo reale.

### Livello 2 — finestre temporali

`bank_import_history.json` registra periodo, banca, conto, file e
fingerprint di ogni import andato a buon fine. Al caricamento di un
nuovo file la preview avvisa se il periodo si sovrappone a un import
precedente **della stessa banca e dello stesso conto** (Revolut dopo
WeBank sullo stesso mese non e' una sovrapposizione).

I fingerprint storicizzati intercettano anche il re-import di un
movimento la cui spesa era stata nel frattempo cancellata a mano
(stato **"Gia' importata"**).

### Livello 3 — unicita' del nome

La colonna `expenses.NOME` ha vincolo `UNIQUE` e il controller la
compone come `"<fornitore> - <nome>"`. Il nome proposto include la data
(`Pagamento POS 02-04-2026`) e, in caso di collisione residua, il
controller aggiunge un progressivo (`#2`, `#3`), tenendo conto anche
delle righe salvate poco prima nello stesso import.

---

## 6. File di configurazione

Entrambi vivono nella `storage_root` accanto agli altri JSON e sono
**esclusi da `load_config`/`save_config`**: non sono configurazione di
dominio, si aggiornano da soli durante l'uso.

| File                       | Contenuto                                   | Manager                     |
|----------------------------|---------------------------------------------|-----------------------------|
| `known_expenses.json`      | profili di compilazione per l'autofill       | `KnownExpensesManager`      |
| `bank_import_history.json` | periodi e fingerprint degli import eseguiti  | `BankImportHistoryManager`  |

Lo storico e' circolare (`MAX_ENTRIES = 200`); ogni profilo conserva al
massimo 8 importi recenti (`MAX_AMOUNT_SAMPLES`).

---

## 7. Dipendenze

`pdfplumber` (in `requirements.txt` e negli `hiddenimports` dei tre
`.spec`). Se manca, il parser WeBank ripiega su `pypdf`/`PyPDF2`; se non
c'e' nessuno dei due, l'import PDF mostra un messaggio con le istruzioni
di installazione e **gli estratti conto CSV restano importabili**.

---

## 8. Aggiungere una nuova banca

1. creare `BankStatementServices/<Nome>_statement_parser.py` con una
   sottoclasse di `BaseStatementParser`;
2. implementare `sniff(file_path) -> float` (economica, non deve mai
   sollevare) e `parse(file_path) -> ParsedStatement`;
3. registrarla in `Statement_parser_registry.PARSER_CLASSES`;
4. se serve, aggiungere un indizio in
   `StatementExpenseMapper.ACCOUNT_HINTS` per pre-selezionare il conto.

Nient'altro va toccato: preview, autofill, anti-duplicati e storico
lavorano su `ParsedStatement`.
