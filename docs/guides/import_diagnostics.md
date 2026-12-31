# Import fatture: diagnosi, verifiche e gestione operativa

Aggiornamento: 31 dicembre 2026. Nessuna migrazione database.

## Diagnosi del caso HVA2L

Il file locale indicato dall'utente è una busta DER di 6.954 byte, SHA-256
`4ddca15c7f59700a44322f8ed38b8e2fa1bb66ce209c898722a45895dacc4cc7`.
La verifica standard con OpenSSL 3.6.0 restituisce rc 4 e `bad signature`,
coerente con l'esito 3.5.10 riferito dall'utente. Con `invoice-input-5` il rifiuto di OpenSSL
resta diagnostico. Se Bouncy Castle verifica tutte le firme, si procede
con i controlli XML e contabili. La prova non identifica l'origine dell'anomalia e non
verifica l'attendibilità della catena del certificato. La leggibilità con
AssoInvoice non costituisce una verifica crittografica.

Non sono introdotti comandi che saltino la verifica della firma, ritagli XML,
manipolazioni dei dati firmati o aggiornamenti delle fatture già acquisite.
Il file reale viene usato esclusivamente nel collaudo locale, mai nei fixture.

## Percorso del documento e gestione delle eccezioni

| Passaggio | Responsabilità ed esito degli errori |
|---|---|
| `routes_import.run_view` | Riceve upload o cartella server; valida l'UUID del batch. Nessun dato SQL nella risposta. |
| `import_service` | Scansione cartella, lock di processo, ricevuta durevole con UUID per ogni file prima dell'elaborazione. Gli upload a gruppi aggiungono tentativi allo stesso batch. |
| `import_log_repo.import_session` | Lock MySQL globale per database e sessione sulla stessa connessione; verifica tabelle InnoDB. Il lock viene rilasciato anche in eccezione. SQLite consentito soltanto nei test. |
| `import_recovery_service.import_file` | Registra avvio, conserva l'originale in staging, calcola hash e coordina il singolo file. Gli errori non interrompono i file successivi. |
| `invoice_input.read_document` | Lettura limitata; riconoscimento del contenuto; decodifica Base64 stretta; verifica CMS/PKCS#7 DER/PEM; massimo tre livelli. Bouncy Castle obbligatorio (15 s), OpenSSL diagnostico (30 s). |
| `invoice_input.validate_xml` | Parsing strict, entità esterne e rete disabilitate; DOCTYPE rifiutato; limite di complessità e dimensione. Non ripara XML. |
| `import_metadata` | Identità fiscale e impronta di ogni corpo sui byte già verificati. Campi obbligatori assenti producono una diagnosi applicativa. |
| `fatturapa_parser_v2` | Mapping xsdata; fallback legacy solo dopo il controllo strict per l'import contabile. Riusa i byte estratti: non ripete OpenSSL. |
| `_extract_header_data` | Riusa lo stesso root validato. Il percorso contabile non nasconde più errori restituendo un'intestazione vuota. |
| `_validate`, `_duplicate` | Validazione dei DTO, hash e identità fiscale; conflitti espliciti, confronto dei documenti storici, controllo di tutti i corpi. |
| `UnitOfWork` e repository | Flush e commit atomici di anagrafiche, documenti, righe, IVA, scadenze e log di successo. Un errore annulla tutti i nuovi corpi del file. |
| `_finish_committed` | Verifica file definitivo e archivia l'originale. Errori di archivio diventano avvisi dopo commit; l'originale resta nello staging. |
| `reconcile_attempt` | Nuova connessione e lock verificano il commit. Nessun reinserimento alla cieca; un esito incerto resta da riconciliare. |
| `recover_imports` | Legge manifest e tentativi pendenti. Un errore di un recovery non interrompe gli altri; restituisce esito da riconciliare. |
| `emit`, `_checkpoint`, report CSV | Errori diagnostici non annullano un commit. Il servizio produce avvisi e mantiene DB/manifest come fonti consultabili. |
| `summarize`, `present_summary` | Proiezione pubblica esplicita: niente stack trace, SQL o percorsi interni. I log legacy con testo tecnico arbitrario non sono esposti integralmente nell'interfaccia. |

I parser storici conservano fallback e gestione tollerante per anteprime e altri
chiamanti: non sostituiscono il controllo strict dell'importazione contabile.
La validazione XSD opzionale (`FATTURAPA_VALIDATE_XSD_WARN`) rimane un avviso;
non è una certificazione fiscale. Le difformità numeriche non dimostrano da sole
un errore contabile: ritenute, arrotondamenti e sconti possono spiegare il totale.
Le regole del dovuto in `InvoiceDTO.__post_init__` restano quelle esistenti.

## Registro e quadratura

Si riusano le colonne di `import_logs`, senza DDL. Il JSON resta `version=1`:

- `kind=batch`, `import_source=batch:<UUID>`: elenco `received_attempts`.
- `kind=attempt`, `import_source=attempt:<UUID>`: un file fisico e il suo esito.
- `kind=body`: snapshot del singolo documento registrato, come in precedenza.

La ricevuta viene duplicata in `.import-staging/.batches/`; gli originali e i
manifest dei tentativi sono in `.import-staging/<UUID>/`. I nomi tecnici dello
staging non dipendono dai nomi caricati, per proteggere il manifest. Il nome
originale resta nel registro e nel download. Non ci sono cancellazioni automatiche.

I nuovi esiti includono batch, tentativo, data UTC, hash, formato riconosciuto,
fase, codice, gravità, azione, possibilità di retry, durata in millisecondi,
metodo, versione parser e versione OpenSSL quando pertinente. `signature_status`
e `certificate_status` sono distinti: la catena è `not_checked`.

I conteggi dei **file** sono separati da quelli dei **documenti fiscali**:

- `total_files`: ricevuti nell'elenco durevole del batch.
- `recognized_invoice_files`: root riconosciuto dopo l'eventuale verifica CMS.
- `processed` / `completed_files`: con esito finale disponibile, compresi errori e metadati.
- `metadata_files`, `imported_files`, `duplicate_files`, `review_files`, `failed_files`.
- `temporary_files`: sottoinsieme dei file falliti con errore temporaneo.
- `unprocessed_files`: ricevuti nell'elenco ma mai iniziati.
- `in_progress_files` e `reconcile`: esiti ancora da confermare.
- `imported` e `skipped`: documenti fiscali, anche più di uno per file.

`reconciliation_ok` confronta la ricevuta con gli UUID dei tentativi; in caso di
incoerenza compare `BATCH_RECONCILIATION_FAILED`. I metadati non vengono più
esclusi prima del registro. Anche formati non supportati nella cartella scelta
ricevono un esito. Lo storico precedente non viene riscritto e può non contenere
una ricevuta: i suoi conteggi usano le sole evidenze disponibili.

La barra usa i file con esito disponibile e il totale del server quando il client
non lo conosce. Il contatore finale conserva il totale invece di mostrare zero.
La selezione browser viene inviata in gruppi: un file selezionato ma mai trasmesso
non è un file ricevuto dal server. In caso di connessione interrotta consultare
il batch tramite il collegamento persistente prima di un nuovo invio.

## Autorizzazione, originali e ripetizione

L'applicazione corrente usa `CurrentUserStub`, senza autenticazione effettiva.
I nuovi endpoint di download originali e retry sono quindi negati per default.
L'applicazione ospite deve collegare un autorizzatore verificabile dopo la factory:

```python
app.config["IMPORT_AUTHORIZER"] = authorize_import
# authorize_import(user, action, payload) -> bool
# action è "original" o "retry". Verificare identità reale e accesso al batch.
```

Non autorizzare sulla base di `is_admin` dello stub. L'introduzione di un sistema
di autenticazione completo non fa parte di questo intervento. Senza autorizzatore
si possono comunque ricaricare normalmente gli originali: i controlli di idempotenza
restano attivi.

- `GET /import/original/<attempt UUID>`: autorizzazione, percorso confinato nello
  staging del tentativo e controllo SHA-256 prima del download.
- `POST /import/retry/<attempt UUID>`: nuova elaborazione dell'originale integro,
  nuovo batch/tentativo e collegamento `parent_attempt_id`; lo storico precedente
  resta immutato. Consente anche la rielaborazione dopo un aggiornamento parser.
- `POST /import/retry-temporary/<batch UUID>`: ripetizione degli errori temporanei.
- Le POST richiedono il token CSRF della sessione e l'autorizzazione.
- `started`, `reconcile` e file mai iniziati non si ripetono automaticamente:
  verificare prima il recovery; per i mai trasmessi è necessario un nuovo upload.
- Lo storico e la ricerca nel batch consentono il filtro per codice diagnostico.

Il CSV contiene le stesse diagnosi della UI e neutralizza i prefissi che potrebbero
diventare formule in un foglio di calcolo. Le URL pubbliche dei report usano il
nome del report e non mostrano percorsi del server.

## Catalogo codici

`category`, `stage`, `severity`, `retryable`, messaggio e azione sono definiti
centralmente in `app/import_errors.py`. I dettagli tecnici sono campi ammessi
(es. tipo eccezione, riga/colonna XML, motivi OpenSSL riconosciuti, return code),
mai stderr grezzo, SQL o stack trace. Il catalogo è esaustivo; alcuni codici sono
riservati a controlli opzionali: `P7M_CERTIFICATE_UNVERIFIABLE` non viene emesso
finché non si implementa una verifica effettiva della catena del certificato.

| Codice | Categoria / fase | Gravità | Retry | Messaggio | Azione |
|---|---|---|---|---|---|
| `FILE_EMPTY` | input / input | blocking | no | Il file è vuoto. | Acquisire nuovamente il documento originale. |
| `FILE_TOO_LARGE` | input / input | blocking | no | Il file supera il limite consentito. | Controllare la dimensione o contattare l'amministratore. |
| `FILE_TRUNCATED` | input / input | blocking | no | Il file risulta incompleto o troncato. | Scaricare una nuova copia dalla fonte ufficiale. |
| `FILE_UNSUPPORTED_FORMAT` | input / input | blocking | no | Il contenuto non è XML né una busta P7M riconoscibile. | Caricare l'originale XML o P7M. |
| `FILE_UNREADABLE` | input / input | temporary | sì | Il file non è leggibile. | Verificare disponibilità e permessi della sorgente. |
| `FILE_EXTENSION_MISMATCH` | input / recognition | warning | no | L'estensione non corrisponde al contenuto riconosciuto. | Controllare il formato dell'originale; è stato usato il contenuto. |
| `SDI_METADATA` | input / recognition | info | no | Metadato SDI riconosciuto; non contiene una fattura da registrare. | Conservare insieme alla fattura corrispondente. |
| `P7M_VALIDATOR_UNAVAILABLE` | p7m / p7m_verify | temporary | sì | Verifica della firma temporaneamente non disponibile. | Verificare Java e i JAR, poi riprovare. |
| `P7M_OPENSSL_MISSING` | p7m / p7m_verify | temporary | sì | OpenSSL non è disponibile. | Installare OpenSSL o verificare OPENSSL_BIN nel container. |
| `P7M_OPENSSL_NOT_EXECUTABLE` | p7m / p7m_verify | temporary | sì | OpenSSL non può essere eseguito. | Verificare eseguibile, dipendenze e permessi. |
| `P7M_TIMEOUT` | p7m / p7m_verify | temporary | sì | OpenSSL ha superato il tempo massimo di elaborazione. | Riprovare; se persiste, verificare il file e le risorse del server. |
| `P7M_SIGNATURE_VERIFICATION_FAILED` | p7m / p7m_verify | review | no | La firma digitale non è stata confermata. | Verificare l'originale e confrontarlo con una nuova copia proveniente dalla fonte ufficiale. |
| `P7M_CERTIFICATE_UNVERIFIABLE` | p7m / p7m_verify | review | no | La catena del certificato non è verificabile. | Verificare catena e autorità fidate con gli strumenti ufficiali. |
| `P7M_ALGORITHM_UNSUPPORTED` | p7m / p7m_verify | review | no | OpenSSL segnala un algoritmo non supportato. | Verificare compatibilità del documento e versione OpenSSL senza disabilitare i controlli. |
| `P7M_BASE64_INVALID` | p7m / p7m_extract | blocking | no | La codifica Base64 della busta non è valida. | Acquisire nuovamente l'originale senza conversioni. |
| `P7M_CMS_UNRECOGNIZED` | p7m / p7m_extract | blocking | no | OpenSSL non riconosce il formato CMS/PKCS#7. | Verificare di avere ricevuto l'originale firmato. |
| `P7M_MALFORMED` | p7m / p7m_extract | blocking | no | La struttura della busta P7M non è valida. | Richiedere una nuova copia del documento. |
| `P7M_CONTENT_MISSING` | p7m / p7m_extract | blocking | no | La busta non contiene un documento incorporato disponibile. | Richiedere una busta con contenuto incorporato. |
| `P7M_NESTING_LIMIT` | p7m / p7m_extract | blocking | no | La busta supera il limite di annidamento consentito. | Verificare il documento con la fonte ufficiale. |
| `P7M_EXTRACTION_FAILED` | p7m / p7m_extract | blocking | no | L'estrazione P7M è fallita senza una causa classificabile. | Consultare il codice e la diagnosi del tentativo. |
| `XML_MALFORMED` | xml / xml_validation | blocking | no | L'XML non è ben formato. | Richiedere un XML integro; non correggere i dati firmati. |
| `XML_ENCODING_UNSUPPORTED` | xml / xml_validation | blocking | no | L'encoding XML non è supportato o non corrisponde ai byte. | Richiedere il documento originale con encoding corretto. |
| `XML_UNSAFE` | xml / xml_validation | blocking | no | L'XML contiene un DOCTYPE o supera i limiti di complessità. | Richiedere un XML FatturaPA senza entità o strutture eccessive. |
| `XML_NAMESPACE_UNSUPPORTED` | xml / xml_validation | blocking | no | Il namespace XML non è riconosciuto. | Verificare il formato FatturaPA del documento. |
| `FATTURAPA_VERSION_UNSUPPORTED` | xml / xml_validation | blocking | no | La versione FatturaPA non è supportata. | Verificare la versione e aggiornare il parser se necessario. |
| `FATTURAPA_NOT_INVOICE` | xml / xml_validation | blocking | no | L'XML non è identificabile come fattura elettronica. | Selezionare un documento FatturaPA. |
| `FATTURAPA_REQUIRED_FIELD` | xml / xml_validation | blocking | no | Mancano campi obbligatori della fattura. | Verificare intestazione, corpi, numero, data, righe e identificativi fiscali. |
| `FATTURAPA_FISCAL_INCONSISTENCY` | xml / xml_validation | blocking | no | I dati identificativi fiscali non sono coerenti. | Confrontare destinatario e identificativi con l'originale. |
| `FATTURAPA_AMOUNTS_INVALID` | xml / xml_validation | blocking | no | Gli importi sono mancanti o non validi. | Verificare importi e riepiloghi dell'originale. |
| `XML_NAMESPACE_MISSING` | xml / xml_validation | warning | no | Il documento non dichiara un namespace FatturaPA. | Controllare l'originale; il parser compatibile ha riconosciuto la fattura. |
| `FATTURAPA_XSD_FAILED` | xml / xml_validation | warning | no | La validazione XSD ha rilevato difformità. | Controllare il documento; la validazione XSD è configurata come avviso. |
| `FATTURAPA_XSD_UNAVAILABLE` | xml / xml_validation | warning | no | La validazione XSD non è disponibile. | Verificare gli schemi installati nel container. |
| `FATTURAPA_AMOUNTS_MISMATCH` | xml / xml_validation | warning | no | Totale imponibile e IVA non coincidono con il totale documento. | Verificare sconti, ritenute, arrotondamenti e riepiloghi; il totale dovuto segue le regole esistenti. |
| `DUPLICATE_FILE` | duplicate / duplicate | info | no | File già importato con lo stesso contenuto. | Consultare il documento già registrato. |
| `DUPLICATE_DOCUMENT` | duplicate / duplicate | info | no | Documento già presente con la stessa identità fiscale. | Consultare il documento già registrato. |
| `DUPLICATE_CONFLICT` | duplicate / duplicate | review | no | Possibile duplicato o documento esistente non coerente. | Confrontare originale e documento già registrato prima di riprovare. |
| `DB_CONSTRAINT_VIOLATION` | database / db_write | blocking | no | Il database ha rifiutato un vincolo sui dati. | Controllare il documento e la diagnosi con l'amministratore. |
| `DB_CONNECTION_FAILED` | database / db_write | temporary | sì | La connessione al database non è disponibile. | Riprovare dopo il ripristino della connessione. |
| `DB_TRANSACTION_FAILED` | database / db_write | temporary | sì | La transazione non è stata completata. | Consultare il registro e riprovare dopo la verifica del database. |
| `IMPORT_BUSY` | database / db_write | temporary | sì | Un'altra importazione sta usando il database. | Attendere e riprovare. |
| `FILESYSTEM_PERMISSION_DENIED` | storage / storage | temporary | sì | Permessi insufficienti sul filesystem. | Verificare permessi e montaggi del deposito o della sorgente. |
| `FILE_SAVE_FAILED` | storage / storage | temporary | sì | Il salvataggio del file non è stato completato. | Verificare spazio, montaggi e disponibilità del deposito. |
| `ORIGINAL_ARCHIVE_FAILED` | storage / post_commit | warning | sì | Archiviazione dell'originale da completare; copia conservata nello staging. | Ripristinare l'archivio ed eseguire il recovery. |
| `COMMIT_UNCERTAIN` | recovery / recovery | review | no | L'esito del commit richiede riconciliazione. | Eseguire il recovery prima di ripetere l'importazione. |
| `INTERRUPTED` | recovery / recovery | temporary | sì | Tentativo interrotto senza commit confermato. | Riprovare dopo la riconciliazione del tentativo. |
| `OPERATION_TIMEOUT` | import / import | temporary | sì | L'operazione ha superato il tempo massimo. | Verificare l'esito del tentativo e riprovare dopo il ripristino del servizio. |
| `IMPORT_UNEXPECTED_ERROR` | import / import | blocking | no | Importazione non completata per un errore inatteso. | Comunicare codice, batch e tentativo all'amministratore. |
| `BATCH_RECONCILIATION_FAILED` | import / import | blocking | no | I conteggi del batch non quadrano. | Consultare lo storico e verificare tutti i file ricevuti. |

## Query diagnostiche MySQL (sola lettura)

Le espressioni proteggono `JSON_EXTRACT` dai messaggi legacy non JSON. Sostituire
soltanto l'UUID del batch. Non sono necessarie tabelle o viste aggiuntive.

### File falliti o da verificare in un batch

```sql
SELECT id, created_at, file_name, file_hash,
       JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.state')) AS outcome,
       JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.error_code')) AS code,
       JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.attempt_id')) AS attempt_id
FROM import_logs
WHERE JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.kind')) = 'attempt'
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.batch_id')) = '<BATCH_UUID>'
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.state'))
      IN ('failed', 'conflict', 'review', 'reconcile', 'not_processed');
```

### Errori per codice

```sql
SELECT JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.error_code')) AS code,
       COUNT(*) AS attempts
FROM import_logs
WHERE JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.kind')) = 'attempt'
  AND JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.error_code') IS NOT NULL
GROUP BY code ORDER BY attempts DESC;
```

### File mai acquisiti con successo (stesso hash originale)

```sql
SELECT a.file_hash, MAX(a.file_name) AS file_name, COUNT(*) AS failed_attempts
FROM import_logs a
WHERE a.file_hash IS NOT NULL
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(a.message), a.message, '{}'), '$.kind')) = 'attempt'
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(a.message), a.message, '{}'), '$.state')) IN ('failed', 'review', 'conflict')
  AND NOT EXISTS (
      SELECT 1 FROM import_logs ok
      WHERE ok.file_hash = a.file_hash AND ok.status = 'success' AND ok.document_id IS NOT NULL
  )
GROUP BY a.file_hash;
```

Questa query confronta file identici. Un nuovo originale con hash diverso può
rappresentare la stessa fattura: usare anche identità fiscale e collegamenti del retry.

### Tentativi recuperati dopo un errore

```sql
SELECT old.file_name, old.created_at AS failed_at, new.created_at AS recovered_at,
       JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(old.message), old.message, '{}'), '$.error_code')) AS old_code,
       JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(new.message), new.message, '{}'), '$.attempt_id')) AS new_attempt
FROM import_logs old
JOIN import_logs new ON
     JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(new.message), new.message, '{}'), '$.parent_attempt_id')) =
     JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(old.message), old.message, '{}'), '$.attempt_id'))
WHERE JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(old.message), old.message, '{}'), '$.kind')) = 'attempt'
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(new.message), new.message, '{}'), '$.kind')) = 'attempt'
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(old.message), old.message, '{}'), '$.state')) IN ('failed', 'review', 'conflict')
  AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(new.message), new.message, '{}'), '$.state')) IN ('committed', 'duplicate');
```

### Anomalie di quadratura delle ricevute nuove

```sql
SELECT receipts.batch_id, receipts.received, COUNT(attempts.id) AS traced
FROM (
    SELECT JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.batch_id')) AS batch_id,
           JSON_LENGTH(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.received_attempts')) AS received
    FROM import_logs
    WHERE JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(message), message, '{}'), '$.kind')) = 'batch'
) receipts
LEFT JOIN import_logs attempts ON
    JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(attempts.message), attempts.message, '{}'), '$.kind')) = 'attempt'
    AND JSON_UNQUOTE(JSON_EXTRACT(IF(JSON_VALID(attempts.message), attempts.message, '{}'), '$.batch_id')) = receipts.batch_id
GROUP BY receipts.batch_id, receipts.received
HAVING receipts.received <> COUNT(attempts.id);
```

Le query sono fornite per il collaudo operativo; non sono state eseguite sul DB
aziendale. Per le ricevute solo su filesystem ripristinare prima MySQL e il recovery.

## Test ripetibili

Dalla radice del progetto, con le dipendenze installate e un ambiente virtuale:

```sh
PYTHONPATH=.:tests python -m unittest test_import_diagnostics test_cms_cdata test_import_lifecycle test_import_report test_import_history test_invoice_preview test_import_storage_naming test_original_due_amount
node tests/test_import_progress.cjs
node tests/test_import_history.cjs
git diff --check
```

Su PowerShell usare `$env:PYTHONPATH = (Get-Location).Path + ';' + (Join-Path (Get-Location) 'tests')`
e `.\.venv\Scripts\python.exe`. Nei test MySQL, impostare `IMPORT_TEST_MYSQL_URL`
soltanto verso uno schema **vuoto e dedicato**, con nome `test_import_*`:

```sh
PYTHONPATH=.:tests python -m unittest test_import_mysql
```

Il test MySQL è opt-in; non configura né raggiunge il database operativo. Include
due processi indipendenti. La prova concorrente SQLite copre invece il lock nel
singolo processo e non dimostra il comportamento dei lock MySQL tra container.
Il lotto reale opzionale di `test_cms_cdata` rimane saltato senza `P7M_DIR`.

Il collaudo storico HVA2L con OpenSSL obbligatorio ha confermato `review`, codice
`P7M_SIGNATURE_VERIFICATION_FAILED`, zero documenti nel database SQLite isolato,
originale conservato integralmente e hash della sorgente invariato. La cartella
temporanea usata per il file reale era esterna alla repository ed è stata rimossa.

## Aggiornamento su Debian (comandi da eseguire manualmente)

Il Compose effettivo è `docker-compose.yml`, servizio `web`, porta host `8081`,
rete esterna `gestionale-network`, bind `/mnt/pastore` e volume nominato
`import-diagnostics`. Il database è esterno al servizio web. Non stampare
`docker compose config` completo: contiene variabili sensibili.

Prima dell'aggiornamento annotare commit e immagine correnti e verificare un backup
operativo di database e deposito. Nessun comando seguente elimina volumi o dati.
Dalla directory del progetto su Debian:

```sh
git rev-parse HEAD
previous_image=$(docker inspect "$(docker compose ps -q web)" --format '{{.Image}}')
docker image tag "$previous_image" gestionale-acquisti:pre-import-v2
# Dopo il push eseguito dall'operatore:
git pull --ff-only
docker compose config --quiet
docker compose build --pull web
docker compose run --rm --no-deps --entrypoint openssl web version -a
APP_VERSION=$(git rev-parse --short HEAD) docker compose up -d --no-deps web
docker compose ps web
curl --fail http://127.0.0.1:8081/health
docker compose logs --tail=100 web
```

Non serve `create-db`, alcun DDL o migrazione. Non usare `down -v`. Il Dockerfile
mantiene Python 3.10 e installa OpenSSL da APT senza fissarne la versione; quella
concreta va controllata nell'immagine costruita. La build Docker e il test MySQL
non sono sostituibili dalle verifiche locali di sintassi.

## Rollback

Arrestare prima nuovi invii e controllare i tentativi in corso; conservare staging,
manifest e volume diagnostico. Per riusare l'immagine annotata prima della build:

```sh
cat > compose.import-rollback.yml <<'YAML'
services:
  web:
    image: gestionale-acquisti:pre-import-v2
YAML
docker compose -f docker-compose.yml -f compose.import-rollback.yml up -d --no-deps --no-build --pull never web
curl --fail http://127.0.0.1:8081/health
```

Non ripristinare il database a una copia precedente se nel frattempo sono state
registrate altre fatture. I JSON restano v1: le versioni precedenti non conoscono
`kind=batch`, `metadata` e `review` e possono presentarli in modo incompleto.
Conservare il nuovo registro e riconciliare gli esiti prima di altre importazioni.
Il rollback del codice non annulla documenti già registrati. L'override e il tag
sono artefatti operativi locali: non aggiungerli al repository.

## Checklist post-deploy

- Verificare salute web e versione OpenSSL dall'immagine effettiva.
- Verificare accesso in lettura/scrittura al deposito e ai volumi persistenti.
- Usare un lotto sintetico: XML valido, P7M valido/Base64, firma non valida,
  XML errato e metadato. Confrontare tutti gli esiti e il CSV.
- Controllare totale ricevuti, elaborati, metadati, da verificare, falliti e non
  elaborati; controllare separatamente il numero dei corpi registrati.
- Reimportare il lotto: nessuna nuova registrazione dei documenti già acquisiti.
- Verificare il lotto con più corpi e il rollback di un file con un corpo errato.
- In ambiente di collaudo MySQL, verificare due importazioni concorrenti e un riavvio
  durante l'elaborazione; consultare recovery e originali prima del retry.
- Verificare che stub o utenti non autorizzati non possano scaricare originali o
  avviare retry, e che le POST senza token CSRF siano rifiutate.
- Controllare storico e filtro per codice; gli errori precedenti devono restare
  visibili dopo un successivo tentativo riuscito.
- Per HVA2L verificare in ambiente isolato la prima registrazione e il duplicato al secondo invio.

## Limiti espliciti

- Nessuna verifica della catena di fiducia, revoca o validità temporale del certificato.
- 16 MiB per file accettato, 15 s per Bouncy Castle e 30 s per OpenSSL per busta, tre livelli, 100.000 nodi XML;
  i file rifiutati per dimensione non vengono integralmente acquisiti dal server.
  Conservare l'originale presso la sorgente. Il browser rifiuta questi invii con un avviso.
- Il limite HTTP complessivo del server/reverse proxy può essere inferiore e deve
  essere collaudato. Un invio HTTP rifiutato prima della route non è una ricevuta server.
- L'esaurimento simultaneo di database e filesystem impedisce una ricevuta durevole:
  l'operazione non può essere dichiarata acquisita e richiede un nuovo invio.
- La scansione dei JSON e la ricerca degli hash restano lineari come nell'architettura
  precedente; introdurre indici dedicati soltanto su misure di carico effettive.
- Le ricevute non provano il commit dei documenti; solo il registro DB lo conferma.
- I test SQLite non attestano InnoDB, rete e permessi del container di produzione.

## File modificati

Percorsi relativi alla radice `D:\Progetto_Database_Acquisti`:

- `Dockerfile`
- `app/import_errors.py`
- `app/parsers/fatturapa_parser.py`
- `app/parsers/fatturapa_parser_v2.py`
- `app/parsers/invoice_input.py`
- `app/repositories/import_log_repo.py`
- `app/services/import_history_service.py`
- `app/services/import_recovery_service.py`
- `app/services/import_service.py`
- `app/static/js/import_batch.js`
- `app/static/js/import_history.js`
- `app/templates/import/_detail_filter.html`
- `app/templates/import/_detail_rows.html`
- `app/templates/import/history.html`
- `app/templates/import/import_run.html`
- `app/web/routes_import.py`
- `docs/00_INDEX.md`
- `docs/architecture.md`
- `docs/guides/import_diagnostics.md`
- `docs/guides/import_recovery.md`
- `docs/guides/p7m_troubleshooting.md`
- `tests/test_cms_cdata.py`
- `tests/test_import_diagnostics.py`
- `tests/test_import_lifecycle.py`
- `tests/test_import_progress.cjs`
- `tests/test_import_report.py`

## Risultati delle verifiche locali del 31/12/2026

| Verifica | Esito effettivo |
|---|---|
| Suite principale import/preview/importi (8 moduli) | 66 test eseguiti: 65 superati, 1 lotto opzionale saltato. |
| Verifica mirata successiva, inclusa suite MySQL opt-in | 62 test eseguiti: 35 superati, 27 saltati (26 MySQL senza schema dedicato e 1 lotto opzionale). |
| Ultimo controllo diagnosi OpenSSL/timeout e retry | 10 test superati. |
| JavaScript avanzamento e risultati | Entrambi gli script superati; incluso invio completo e contatore finale dei file. |
| Sintassi dei Python modificati | Parsing della sintassi Python 3.10 superato; runtime locale dei test Python 3.13.9. |
| Whitespace diff | `git diff --check` superato. |
| P7M reale HVA2L (storico con OpenSSL obbligatorio) | `review`, `P7M_SIGNATURE_VERIFICATION_FAILED`, zero documenti, originale integro. |
| Docker/Debian e concorrenza MySQL tra processi | Non eseguiti: Docker assente e schema MySQL di test non configurato. |
| Query diagnostiche SQL | Fornite e controllate rispetto ai modelli; non eseguite su MySQL. |

Le suite si sovrappongono: non sommare i conteggi. Complessivamente sono stati
superati 66 casi Python distinti. I messaggi di deprecazione `datetime.utcnow()`
provengono dal codice esistente; non sono stati modificati i default di logging
o la gestione delle date nell'intero monolite. Non è stato svolto un collaudo
manuale del layout in un browser; sono stati verificati rendering Flask/Jinja e DOM
simulato. Nessun commit, push, deploy o operazione sul database operativo.
