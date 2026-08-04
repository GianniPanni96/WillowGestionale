from copy import deepcopy


APP_SETTINGS_DEFAULT = {
    "general": {
        "collective_name": {
            "value": "Willow",
            "description": (
                "Nome del collettivo di partite IVA, usato nell'interfaccia "
                "per identificare il gruppo (es. 'Fatture <nome>', 'Tasse <nome>'). "
                "Non modifica il nome del software, che resta 'Willow Gestionale'."
            ),
        },
    },
    "backup_settings": {
        "backup_base_path": {
            "value": "Backups",
            "description": "Percorso dove verranno salvati i backup del database gestionale.",
        },
        "interval_minutes": {
            "value": 25,
            "description": "Intervallo in minuti tra l'esecuzione dei backup.",
        },
        "max_backups": {
            "value": 15,
            "description": "Numero massimo di backup da conservare per ogni intervallo.",
        },
        "delta_days": {
            "value": 10,
            "description": "Intervallo di tempo in giorni tra le cartelle di backup.",
        },
        "backup_books_path": {
            "value": "",
            "description": "",
        },
    }
}


FISCAL_RULES_DEFAULT = {
    "fiscal_settings": {
        # Giorni di scadenza per la fattura a RATA SINGOLA (limite di legge: 30).
        # Modificabile dalla preferenza "Scadenza fatture".
        "invoice_expiry_days": 30,
        # Piani di rateizzazione per le fatture multi-rata. Per ogni numero di
        # rate sono definiti gli offset in giorni (dalla data di emissione) e
        # la ripartizione percentuale del netto su ciascuna rata. Indipendenti
        # dalla preferenza della rata singola. Modificabili dalla preferenza
        # "Piani di rateizzazione".
        "installment_plans": {
            "2": {
                "day_offsets": [60, 90],
                "amount_split": [50, 50],
            },
            "3": {
                "day_offsets": [30, 60, 90],
                "amount_split": [34, 33, 33],
            },
        },
        "iva": {
            "no_iva": {"value": "0.00", "description": "Assenza di IVA"},
            "aliquota_iva_ordinaria": {"value": "0.22", "description": "Aliquota IVA standard"},
            "aliquota_iva_ridotta_1": {
                "value": "0.10",
                "description": "Aliquota IVA ridotta per turismo, edilizia e servizi alimentari",
            },
            "aliquota_iva_ridotta_2": {
                "value": "0.05",
                "description": "Aliquota IVA ridotta per servizi sociali, sanitari ed educativi",
            },
            "aliquota_iva_minima": {
                "value": "0.04",
                "description": "Aliquota IVA ridotta per beni di prima necessita",
            },
        },
        "partita_iva_forfettaria": {
            "aliquota_irpef_min": {
                "value": "0.05",
                "description": "Aliquota IRPEF minima per partite IVA forfettarie, applicata nei primi anni.",
            },
            "aliquota_irpef_max": {
                "value": "0.15",
                "description": "Aliquota IRPEF massima per partite IVA forfettarie, applicata dopo il periodo agevolato.",
            },
            "anni_agevolazione": {
                "value": "5",
                "description": "Numero di anni durante i quali si applica la tariffa agevolata per il regime forfettario.",
            },
            "aliquota_inps": {
                "value": "0.2607",
                "description": "Contributo INPS per partite IVA forfettarie.",
            },
            "massimale_inps": {
                "value": "120607",
                "description": "Massimale annuo contributivo INPS Gestione Separata: oltre questa soglia di reddito imponibile non si versano contributi.",
            },
            "aliquota_rivalsa_inps": {
                "value": "0.04",
                "description": "Aliquota per rivalsa INPS in regime forfettario.",
            },
            "imponibile": {
                "value": "0.78",
                "description": "Percentuale dell'imponibile considerata per il calcolo fiscale nel regime forfettario.",
            },
            "percentuale_acconto_imposta_primo": {
                "value": "0.40",
                "description": "Quota (%) del primo acconto dell'imposta sostitutiva da versare al 30 giugno (saldo+acconto)",
            },
            "percentuale_acconto_imposta_secondo": {
                "value": "0.60",
                "description": "Quota (%) del secondo acconto dell'imposta sostitutiva da versare al 30 novembre",
            },
            "percentuale_acconto_inps_forfettario": {
                "value": "1.00",
                "description": "Percentuale dei contributi INPS forfettari su cui calcolare gli acconti (sempre 100% del contributo dovuto)",
            },
            "percentuale_rata_acconto_inps_forfettario": {
                "value": "0.50",
                "description": "Quota (%) di ciascuna delle due rate di acconto INPS (30 giugno e 30 novembre) in regime forfettario",
            },
        },
        "partita_iva_ordinaria": {
            "aliquota_irpef_1": {
                "value": "0.23",
                "reddito_min": "0.0",
                "reddito_max": "28000",
                "description": "Aliquota IRPEF per il primo scaglione di reddito.",
            },
            "aliquota_irpef_2": {
                "value": "0.35",
                "reddito_min": "28000",
                "reddito_max": "50000",
                "description": "Aliquota IRPEF per il secondo scaglione di reddito",
            },
            "aliquota_irpef_3": {
                "value": "0.43",
                "reddito_min": "50000",
                "reddito_max": "+Infinity",
                "description": "Aliquota IRPEF per il terzo scaglione di reddito",
            },
            "aliquota_inps": {
                "value": "0.2607",
                "description": "Contributo INPS per partite IVA ordinarie",
            },
            "massimale_inps": {
                "value": "120607",
                "description": "Massimale annuo contributivo INPS Gestione Separata: oltre questa soglia di reddito imponibile non si versano contributi.",
            },
            "aliquota_cassa_inps": {"value": "0.04", "description": "Aliquota per la cassa INPS"},
            "aliquota_ritenuta": {"value": "0.2", "description": "Aliquota per la ritenuta d'acconto"},
            "imponibile_iva": {"value": "1", "description": "Coefficiente per il calcolo dell'imponibile IVA"},
            "imponibile_ritenuta_acconto": {
                "value": "1",
                "description": "Coefficiente per il calcolo dell'imponibile per la ritenuta d'acconto",
            },
            "imponibile_cassa_inps": {
                "value": "1",
                "description": "Coefficiente per il calcolo dell'imponibile per la cassa INPS",
            },
            "imponibile_inps": {"value": "1", "description": "Coefficiente per il calcolo dell'imponibile per l'INPS"},
            "imponibile_irpef": {
                "value": "1",
                "description": "Coefficiente per il calcolo dell'imponibile per l'IRPEF",
            },
            "percentuale_acconto_irpef_primo": {
                "value": "0.40",
                "description": "Quota (%) del primo acconto IRPEF da versare a saldo+acconto al 30 giugno",
            },
            "percentuale_acconto_irpef_secondo": {
                "value": "0.60",
                "description": "Quota (%) del secondo acconto IRPEF da versare al 30 novembre",
            },
            "percentuale_acconto_inps": {
                "value": "0.80",
                "description": "Percentuale degli ultimi contributi INPS su cui calcolare gli acconti per l'anno in corso",
            },
            "percentuale_rata_acconto_inps": {
                "value": "0.50",
                "description": "Quota (%) di ciascuna delle due rate di acconto INPS (30 giugno e 30 novembre)",
            },
        },
    }
}


CATALOGS_DEFAULT = {
    "clients_business_sectors": {
        "AEROSPACE": "Aerospaziale e Difesa",
        "AGRICULTURE": "Agricoltura e Allevamento",
        "CREATIVE_AGENCY": "Agenzia Creativa",
        "FOOD_AND_BEVERAGE": "Alimentare e Bevande",
        "AUTOMOTIVE": "Automobilistico",
        "CHEMICAL": "Chimico",
        "RETAIL": "Commercio al Dettaglio",
        "WHOLESALE": "Commercio all'Ingrosso",
        "CONSULTING": "Consulenza e Servizi Professionali",
        "CONSTRUCTION": "Costruzioni e Edilizia",
        "ENERGY": "Energia e Risorse Naturali",
        "PHARMACEUTICAL": "Farmaceutico",
        "FINANCE": "Finanza e Assicurazioni",
        "GOVERNMENT": "Governo e Settore Pubblico",
        "REAL_ESTATE": "Immobiliare",
        "EDUCATION": "Istruzione e Formazione",
        "ENTERTAINMENT": "Intrattenimento e Media",
        "MANUFACTURING": "Manifatturiero e Produzione",
        "NON_PROFIT": "Organizzazioni Non Profit",
        "RESEARCH_AND_DEVELOPMENT": "Ricerca e Sviluppo",
        "HEALTHCARE": "Sanita e Servizi Medici",
        "ENVIRONMENTAL_SERVICES": "Servizi Ambientali",
        "SECURITY": "Sicurezza e Vigilanza",
        "SPORTS": "Sport e Benessere",
        "INFORMATION_TECHNOLOGY": "Tecnologia dell'Informazione (IT)",
        "TELECOMMUNICATIONS": "Telecomunicazioni",
        "TEXTILE": "Tessile e Abbigliamento",
        "TOURISM": "Turismo e Ospitalita",
        "TRANSPORTATION": "Trasporti e Logistica",
        "ADD_SECTOR": "AGGIUNGI UN SETTORE ALLA LISTA",
    },
    "production_types": {
        "PRODUZIONE": "Produzione",
        "POST_PRODUZIONE": "Postproduzione",
        "MISTA": "Mista",
        "CONSULENZA": "Consulenza",
        "ADD_PROD_TYPE": "AGGIUNGI UNA TIPOLOGIA ALLA LISTA",
    },
    "production_output_types": {
        "VIDEO_MUSICALE": "Video musicale",
        "ADV_SOCIAL": "ADV social",
        "COMMERCIAL": "Commercial",
        "INTEGRAZIONE_VFX": "Integrazione VFX",
        "ADD_PROD_OUT_TYPE": "AGGIUNGI UNA TIPOLOGIA DI OUTPUT ALLA LISTA",
    },
    "expenses_category": {
        "MANUTENZIONE": "manutenzione",
        "SPONSORIZZAZIONE": "sponsorizzazione",
        "TASSE": "tasse",
        "STUDIO_RENTAL": "Affitto Ufficio",
        "TECHNICAL_INSTRUMENTATION_PROD": "Strumentazione tecnica produzione",
        "TECHNICAL_INSTRUMENTATION_POSTPROD": "Strumentazione tecnica postproduzione",
        "SUBSCRIPTION": "Abbonamento",
        "ELECTRICITY_BILL": "Bolletta Luce",
        "GAS_BILL": "Bolletta Gas",
        "INTERNET_BILL": "Abbonamento Internet",
        "WASTE_BILL": "TARI",
        "CONSUMABLE_FOR_STUDIO": "Consumabili per lo studio",
        "INSURANCE": "Assicurazionee",
        "PRODUCTION_EXPENSE": "Spesa di produzione",
        "USER_SALARY": "Salario",
        "TRIMESTRAL_IVA": "Iva trimestrale",
        "ADD_CATEGORY": "AGGIUNGI UNA CATEGORIA ALLA LISTA"
    },
}


RECURRING_EXPENSES_DEFAULT = {"recurring_expenses": {}}


# Profili di compilazione confermati dall'utente ("spese note"), usati
# per l'autofill della preview di import da estratto conto. Il file
# nasce vuoto e si popola man mano che l'utente spunta "Ricorda questa
# spesa" al salvataggio. Vedi ConfigManagers/known_expenses_manager.py.
KNOWN_EXPENSES_DEFAULT = {"known_expenses": {}}


# Storico delle finestre temporali degli estratti conto gia' importati,
# usato per avvisare l'utente quando un nuovo file si sovrappone a uno
# precedente. Vedi ConfigManagers/bank_import_history_manager.py.
BANK_IMPORT_HISTORY_DEFAULT = {"imports": []}


HISTORICAL_FINANCIAL_DATA_DEFAULT = {
    "revenues": {},
    "deducted_expenses": {},
}


def build_warnings_visibility_default():
    """Costruisce la struttura di default per la sezione ``warnings``
    di ``gui_preferences.json``.

    Itera sul catalogo dei warning (``WARNING_CATALOG``) e produce per
    ogni dominio una mappa ``type_key -> True`` solo per i warning di
    severity 2/3. I sev 1 NON compaiono nel file (sono sempre attivi e
    non disabilitabili)."""
    from WarningServices.Warning_types import WARNING_CATALOG, WarningSeverity

    data: dict = {}
    for domain_key, items in WARNING_CATALOG.items():
        domain_data: dict = {}
        for type_key, severity, _label, _desc in items:
            if severity == WarningSeverity.CONSISTENCY:
                continue
            domain_data[type_key] = True
        data[domain_key] = domain_data
    return data


# Default per la sezione ``list_views`` di ``gui_preferences.json``.
# Ogni chiave corrisponde all'attributo ``LIST_VIEW_KEY`` della relativa
# list view; il valore ``window_index`` e' l'indice dentro
# ``TIME_WINDOWS`` da preselezionare all'apertura della view.
LIST_VIEWS_PREFERENCES_DEFAULT = {
    "clients": {"window_index": 1},
    "suppliers": {"window_index": 1},
    "productions": {"window_index": 1},
    "invoices": {"window_index": 0},
    "payments": {"window_index": 1},
    "refunds": {"window_index": 1},
    "expenses": {"window_index": 1},
    "salaries": {"window_index": 1},
}


# Tab di avvio di default. Deve corrispondere a una delle costanti
# ``QTMainWindowH.TAB_*`` (il nome usato dal QTabWidget).
DEFAULT_STARTUP_TAB = "Utenti"


def build_gui_preferences_default():
    """Costruisce la struttura di default per ``gui_preferences.json``."""
    return {
        "warnings": build_warnings_visibility_default(),
        "list_views": clone_default_config(LIST_VIEWS_PREFERENCES_DEFAULT),
        "general": {
            "startup_tab": DEFAULT_STARTUP_TAB,
        },
    }


def clone_default_config(default_config):
    return deepcopy(default_config)
