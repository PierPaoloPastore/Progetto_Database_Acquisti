Last updated: 2026-12-31

# Architecture

## Stack

- Python 3.10 nel container Docker (`python:3.10-slim`); il codice import deve
  restare compatibile con questa versione
- Flask (app monolitica)
- SQLAlchemy (ORM)
- MySQL (mysql+pymysql)
- Jinja2 templates
- xsdata + lxml per parsing XML/P7M FatturaPA (xsdata primary, fallback legacy)
- Logging JSON con RotatingFileHandler

> **Pattern Repository + Unit of Work**
> La combinazione di repository e unit of work (formalizzata con il commit eadb076) è il metodo ufficiale per l’accesso ai dati e la gestione transazionale: i repository incapsulano le query e la UoW coordina commit/rollback tra più servizi per mantenere la coerenza applicativa.

---

## Layer principali

### 1. Config & App Factory

- `config.py`  
  - classi `Config` / `DevConfig` / `ProdConfig` (URI MySQL, cartelle import/storage, logging).
- `manage.py`, `run_app.py`  
  - entrypoint per sviluppo e produzione.
- `app/__init__.py`  
  - `create_app`, init estensioni, middleware `auth_stub`, registrazione blueprint e healthcheck.

### 2. Estensioni & Middleware

- `app/extensions.py`  
  - istanza `db` (SQLAlchemy),
  - configurazione logging JSON su file + console (RotatingFileHandler + JsonFormatter).
- `app/middleware/auth_stub.py`  
  - utente fittizio in `g.current_user` per semplificare i template e le note.

### 3. Domain Model

`app/models/*` contiene i modelli SQLAlchemy che rappresentano il dominio del ciclo passivo:

- **Anagrafiche**
  - `Supplier`
    Fornitore esterno (ragione sociale, P.IVA/CF, contatti).
    Codice fiscale salvato nel campo `fiscal_code`.
    Campi scadenza tipica: `typical_due_rule` (whitelist: end_of_month, next_month_day_1, net_30, net_60, immediate) e `typical_due_days` (0–365) usati come fallback per calcolare `due_date` delle fatture se assente o uguale a `document_date`; default operativo: `end_of_month`.
  - `LegalEntity`
    Intestatario interno (società/partita IVA dell'azienda).
    Il codice fiscale è gestito tramite la colonna `fiscal_code`.
  - `BankAccount`
    Conto bancario associato a una intestazione (IBAN come PK).
    Usato per registrare il conto di uscita nei pagamenti batch e istantanei.

- **Documenti di acquisto (SUPERTIPO)**
  - `Document`
    **Supertipo unificato** per tutti i documenti economici:
    - `document_type`: discriminatore (`'invoice'`, `'credit_note'`, `'f24'`, `'insurance'`, `'mav'`, `'cbill'`, `'receipt'`, `'rent'`, `'tax'`, `'other'`)
    - Colonne comuni: supplier, legal_entity, date, importi, stato
    - Fatture XML: `total_gross_amount` usa la somma degli `ImportoPagamento`
      presenti, incluso zero; altrimenti `ImportoTotaleDocumento`. La scelta
      avviene in `InvoiceDTO.__post_init__`, condiviso dai due parser, per tutti
      i fornitori. Nessuna colonna aggiuntiva o migrazione; TD04 conserva il
      totale documento e la gestione preesistente delle note di credito.
    - Residuo e saldo usano lo snapshot condiviso in `payment_service` sul
      totale salvato, pagamenti effettivi e compensazioni. Dashboard ed export
      usano lo stesso residuo, senza ricavare il totale dalle scadenze modificabili.
      Vedere [importo fattura XML](guides/invoice_due_amount.md).
    - Colonne specifiche per tipo (nullable): `invoice_type`, `f24_payment_code`, `insurance_policy_number`, ecc.
    - **Gestione copie fisiche**: campo `physical_copy_file_path` per il percorso relativo delle scansioni o dei documenti PDF caricati
    - Pattern: **Single Table Inheritance**
  
  - `InvoiceLine`  
    Righe fattura, collegate a `Document` (solo per `document_type='invoice'`).  
    FK: `document_id` → `documents.id`
  
  - `VatSummary`  
    Riepilogo aliquote IVA per fattura.  
    FK: `document_id` → `documents.id`
  
  - `RentContract`  
    Contratti di affitto (generano documenti mensili in `documents` con `document_type='rent'`).

- **Categorie e note**
  - `Category`  
    Categorie di spesa per righe fattura.
  - `Note`  
    Note operative collegate a `Document` (qualsiasi tipo) e `User`.  
    FK: `document_id` → `documents.id`

- **Scadenze e pagamenti**
  - `Payment`  
    Rappresenta una **scadenza** di un documento (qualsiasi tipo):
    - FK: `document_id` → `documents.id`
    - `due_date`, `expected_amount`, `paid_amount`, `paid_date`, `status`
    - `payment_method` usa i codici FatturaPA `MP01`–`MP22`
  
  - `PaymentDocument`  
    PDF dei movimenti bancari (bonifici, MAV, assegni, ecc.).  
    **Novità:** ora ha `supplier_id` per facilitare riconciliazione.
    **Novità:** può memorizzare `bank_account_iban` (conto di uscita).
  - `CreditNoteAllocation`
    Compensazione applicata tra una `Document` di tipo `credit_note` e una fattura/documento da saldare.
    Tiene separato il movimento bancario reale (`Payment`) dall'utilizzo del credito commerciale.
  - `PaymentDocumentLink`
    Tabella ponte M:N presente nello schema DB per allocazioni tra movimento bancario e più scadenze.
    Nota: il flusso web corrente usa soprattutto `payments.payment_document_id` e il documento condiviso di batch; la tabella resta comunque parte dello schema supportato.

- **DDT / Bolle**
  - `DeliveryNote`  
    DDT attesi (da XML fatture differite) e reali (PDF importati).  
    FK: `document_id` → `documents.id` (solo per fatture differite)

- **Logging e impostazioni**
  - `ImportLog`  
    Log dei file XML/PDF importati.  
    FK: `document_id` → `documents.id`
  
  - `AppSetting`  
    Key/value configurabili a runtime.
  
  - `User`  
    Utenti dell'applicazione.
### 4. Persistence Layer (Repositories)

`app/repositories/*` contiene funzioni atomiche per accedere al DB in modo strutturato:

- `invoice_repo` (principale)
  - ricerca fatture con filtri complessi (fornitore, intestatario, anno, stato doc, stato pagamento, importi, ecc.),
  - creazione fatture complete da DTO (inclusi `InvoiceLine`, `VatSummary`, `Payment` iniziali),
  - recupero fatture per revisione, gestione copie fisiche, estratto conto fornitori.
- `supplier_repo`, `legal_entity_repo`  
  - gestione anagrafiche, lookup P.IVA/CF, creazione se mancante.
- `payment_repo`  
  - gestione `Payment` (scadenze), lettura/aggiornamento stato, cronologia pagamenti e supporto ai `PaymentDocument`.
- `credit_note_allocation_repo`
  - gestione `CreditNoteAllocation`, somma compensazioni per fattura e per nota di credito.
- `delivery_note_repo`  
  - gestione `DeliveryNote` (DDT attesi da XML e reali da PDF, matching).
- `category_repo`, `invoice_line_repo`, `vat_summary_repo`, `notes_repo`, `import_log_repo`  
  - CRUD e query specifiche per i rispettivi modelli.

I repository incapsulano le query SQLAlchemy e centralizzano la logica di accesso ai dati; il commit è gestito dai servizi o dal `unit_of_work`.

### 5. Business Logic (Services)

`app/services/*` contiene la logica applicativa:

- `import_service`
  - import batch dei file XML FatturaPA da cartella configurata,
  - parsing XML → DTO,
  - creazione/aggiornamento `Supplier` e `LegalEntity`,
  - creazione `Invoice` + `InvoiceLine` + `VatSummary` + scadenze iniziali in `Payment`,
  - creazione dei `DeliveryNote` attesi per fatture differite,
  - scrittura `ImportLog` e logging strutturato,
  - commit/rollback per file, inclusi tutti i body; registro e staging persistenti,
  - lock MySQL sulla connessione di scrittura e recupero dei commit incerti
    ([procedura](guides/import_recovery.md)).

- `document_service`
  - ricerca fatture per la UI (filtri complessi),
  - caricamento dettaglio fattura con relazioni (righe, IVA, pagamenti, DDT, note),
  - aggiornamento `doc_status`, `due_date`, `physical_copy_status`,
  - flusso di revisione delle fatture importate,
  - creazione manuale documenti non-fattura con validazione dei campi obbligatori applicativi,
  - gestione delle copie fisiche (integrazione con `scan_service`),
  - gestione e supporto al collegamento DDT ↔ fattura (usando `DeliveryNote`).

- `payment_service`
  - gestione scadenziario basato su `Payment`:
    - creazione scadenze,
    - creazione scadenza placeholder per documenti manuali senza dettagli pagamento strutturati,
    - aggiornamento importi pagati,
    - aggiornamento `status` (`planned`, `pending`, `partial`, `paid`, ecc.),
  - import e gestione `PaymentDocument` (PDF di pagamenti reali),
  - matching tra `Payment` e `PaymentDocument` tramite relazione diretta sul pagamento, documento condiviso di batch o `PaymentDocumentLink` dove necessario.
  - **pagamenti istantanei**: registrazione “già pagato” senza PDF quando il metodo MP non richiede copia fisica,
  - **normalizzazione metodi**: mapping legacy (`bonifico`, `assegno`, `contanti`) → MP01–MP22.
  - **revisione**: metodo pagamento mostrato e modificabile solo se presente nel file XML (sezione stile DDT).

#### Metodi di pagamento MP01–MP22 (regole operative)

- `payments.payment_method` adotta i codici **FatturaPA** `MP01`–`MP22`.
- **Copia fisica obbligatoria** per: `MP02`, `MP03`, `MP05`, `MP06`, `MP07`, `MP13`, `MP14`, `MP18`.
- **Senza copia fisica** per tutti gli altri codici (stato `physical_copy_status = not_required`).
- Il flusso “**pagamento istantaneo**” è consentito solo quando **tutti** i metodi del documento rientrano tra quelli senza copia fisica.

- `supplier_service`
  - liste fornitori con statistiche,
  - dettaglio fornitore con fatture collegate,
  - estratto conto per fornitore/legal entity basato su fatture + scadenze/pagamenti.

- `category_service`
  - CRUD categorie,
  - assegnazione singola/multipla di `Category` alle `InvoiceLine`.

- `scan_service`
  - gestione file sul filesystem per:
    - copie fisiche fatture,
    - DDT reali (PDF),
    - documenti di pagamento bancari,
  - naming strutturato e percorsi basati su `AppSetting`.
- `ocr_service`
  - estrazione testo da PDF/immagini (pytesseract/pdf2image/pypdf),
  - output pensato per supportare compilazione manuale (scannerizzazione acquisti, registrazione pagamenti, DDT),
  - richiede Tesseract + tessdata ita e Poppler (config via `TESSERACT_CMD`/`POPPLER_PATH`).

- `settings_service`
  - lettura/scrittura delle impostazioni applicative (`AppSetting`).

- `unit_of_work`
  - context manager per garantire commit/rollback transazionali tra più repository/servizi.

### 6. Parsing Layer

- `app/parsers/invoice_input.py`: lettura limitata XML/DER/PEM/Base64, verifica
  CMS/PKCS#7 standard, buste annidate limitate, XML strict senza entità esterne.
  L'import contabile verifica una sola volta e riusa gli stessi byte per i DTO,
  l'identità fiscale e l'intestazione. Nessuna riparazione dei dati firmati.
- `app/import_errors.py`: catalogo stabile di diagnosi pubbliche tipizzate.
- `import_logs.message`: protocollo JSON v1 esteso con diagnosi e ricevuta batch
  (`kind=batch`); nessuna modifica alle colonne. Originali e recovery restano
  nello staging persistente. Vedere [diagnosi import](guides/import_diagnostics.md).


- `app/parsers/fatturapa_parser_v2.py`
  - Parser principale basato su **xsdata** con classi generate in `app/parsers/xsd_generated`.
  - Converte XML/P7M in DTO compatibili con i servizi.
  - Se xsdata fallisce o non trova body, tenta fallback al parser legacy.
- `app/parsers/fatturapa_parser.py`
  - Parser legacy (lxml + XPath namespace-agnostic) usato come fallback.
  - Definisce i DTO condivisi (`InvoiceDTO`, `SupplierDTO`, `InvoiceLineDTO`, `PaymentDTO`, `VatSummaryDTO`, ecc.).
  - Gestione P7M:
    - detection base64/DER,
    - pulizia control char e byte non ASCII nei nomi tag,
    - fallback encoding (cp1252/latin-1),
    - `recover=True` solo come ultima spiaggia.
  - Dump diagnostici in `import_debug/` quando necessario.

Le pulizie e il recovery XML dei parser storici restano percorsi di compatibilità;
non sostituiscono la validazione strict prima della registrazione contabile.

Il layer di parsing è isolato dal resto del dominio: legge XML FatturaPA e non si occupa di come i dati vengono poi salvati.

> **Nota sullo stato**: la migrazione a xsdata è attiva con fallback legacy per P7M/XML corrotti e casi limite.
> **Note future**: consolidare xsdata come percorso principale, ridurre il fallback e aggiungere test automatici su P7M sporchi/encoding borderline.

### 7. Web & API Layer

- `app/web/*`
  - blueprint per:
    - `routes_main.py` (dashboard),
    - `routes_documents.py` (liste, dettaglio, revisione, copie fisiche),
    - `routes_suppliers.py` (fornitori + estratti conto),
    - `routes_categories.py` (categorie e assegnazioni),
    - `routes_import.py` (import XML),
    - `routes_export.py` (export CSV),
    - `routes_settings.py` (impostazioni),
    - `routes_payments.py` (scadenziario, inbox pagamenti),
    - eventuali schermate per `delivery_notes` (inbox DDT PDF, matching con fatture).
  - pattern: route → parsing input/querystring → chiamata service/repository → render template.

- `app/api/*`
  - API JSON per:
    - aggiornare stato/due_date fattura,
    - assegnare/rimuovere categorie,
    - eventuali endpoint per aggiornare pagamenti, DDT, note.

### 8. Templates & Static

- `app/templates/*`
  - Jinja templates per:
    - liste e dettaglio fatture,
    - flusso di revisione,
    - gestione copie fisiche,
    - scadenziario e pagamenti,
    - gestione DDT,
    - fornitori, categorie, impostazioni.

- `app/static/*`
  - CSS, JS e asset condivisi (filtri, tabelle, form, ecc.).

---

## Nota sul dominio e sulle estensioni future

Ad oggi il dominio è ancora centrato su `Invoice` come oggetto economico principale, ma:

- i **pagamenti** sono modellati con un livello dedicato (`Payment` + `PaymentDocument`),
- i **DDT/bolle** sono modellati con `DeliveryNote` che unifica DDT attesi da XML e DDT reali da PDF,
- il sistema è pensato per accogliere altri documenti economici (assicurazioni, F24, scontrini, CBILL, MAV, affitti, tributi) sfruttando gli stessi meccanismi di:
  - scadenze,
  - documenti di pagamento,
  - anagrafiche fornitori/intestatari,
  - DDT/logistica quando presente.

Quando si progettano nuove feature, è importante:

- non legare troppo strettamente concetti generali (pagamento, DDT, documento PDF) a `Invoice`,
- mantenere chiara la separazione tra:
  - **import/parsing** (XML, PDF),
  - **dominio** (fatture, DDT, scadenze),
  - **servizi applicativi**,
  - **presentazione** (UI/API).

### Evoluzione del Parser FatturaPA

La migrazione a **xsdata** è attiva come percorso principale, con fallback legacy per i casi corrotti.

**Motivazioni strategiche**:
- **Type Safety**: generazione automatica di dataclass Python tipizzate partendo dagli schemi XSD ufficiali dell'Agenzia delle Entrate.
- **Copertura completa**: supporto completo dei campi previsti dalla specifica FatturaPA.
- **Manutenibilità**: riduzione del codice di parsing custom e semplificazione degli aggiornamenti futuri dello schema.
- **Resilienza**: adattamento ai cambiamenti degli schemi XSD tramite rigenerazione dei DTO.

**Note future**:
- consolidare xsdata riducendo il fallback legacy,
- aggiungere test automatizzati su P7M con tag corrotti/encoding sporco,
- documentare ogni nuova regola di normalizzazione nel parsing reference.
