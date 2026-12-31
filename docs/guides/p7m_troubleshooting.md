# Diagnosi import P7M

Aggiornamento: 31 dicembre 2026.

## Firma non verificata

`P7M_SIGNATURE_VERIFICATION_FAILED` segnala una firma non confermata da Bouncy Castle
o contenuti diversi restituiti da due verifiche positive. Il risultato è **Da verificare**. Nessun nuovo documento contabile
viene registrato. L'originale resta integro nello staging del tentativo.
La leggibilità con un visualizzatore non dimostra la validità della firma.
Confrontare l'originale con una nuova copia ottenuta dalla fonte ufficiale.
Non modificare la busta, non ritagliare XML e non saltare la verifica.

Il caso locale HVA2L del 31/12/2026 è una busta DER di 6.954 byte:
OpenSSL 3.6.0 restituisce `bad signature` (rc 4), coerente con la prova
3.5.10 riferita dall'utente. Non è stato osservato un errore Base64 o di
algoritmo non supportato. SignedCms ha confermato la firma su Windows e
l'ha rifiutata su Ubuntu 24.04 in WSL con PowerShell 7.6.3. Sullo stesso
file Bouncy Castle 1.83 ha confermato la firma su Ubuntu. La pagina Flask
ha mostrato una fattura con una riga e l'avviso di discordanza. La causa
della differenza resta da accertare. Il file non è incluso nel repository.

## Anteprima e secondo controllo

In **Importazione Fatture XML**, aprire **Anteprima di una fattura XML o P7M**,
selezionare un singolo file e premere **Apri anteprima**. La consultazione
non crea tentativi, documenti o allegati. Per ogni busta serve almeno una
verifica positiva. Se entrambi i motori confermano la firma ma restituiscono
contenuti diversi, anche la consultazione viene bloccata. La pagina mostra
i valori dichiarati nel file e non esegue riconciliazioni contabili.

Per ogni livello Bouncy Castle deve confermare tutte le firme. Un rifiuto
o un timeout di OpenSSL resta nella diagnostica del tentativo e non impedisce
la registrazione. Se solo OpenSSL verifica, è possibile la sola anteprima.
Se Java manca o supera 15 secondi, il tentativo è ripetibile
(`P7M_VALIDATOR_UNAVAILABLE`). Ripristinare il verificatore prima di riprovare.

Il Dockerfile compila VerifyCms con Java 21 e controlla le impronte dei tre
JAR di Bouncy Castle prima della compilazione. Anche su Windows servono
Java 21 nel PATH e `INVOICE_CMS_DIR` impostata sulla cartella di VerifyCms.class
e dei tre JAR (in Docker `/opt/invoice-cms`). Usare le versioni e le impronte
del Dockerfile e compilare con `javac -cp "*" -d . percorso/VerifyCms.java`
dalla cartella dei JAR. SignedCms non partecipa più al flusso.

Per aggiornare il solo servizio web dalla cartella del progetto, eseguire
`docker compose up -d --build --no-deps web`. Aprendo una nuova anteprima P7M
su Linux deve comparire **Bouncy Castle**. I tentativi storici restano invariati.

## Prova ripetibile con HVA2L

Impostare `HVA2L_TEST_FILE` con il percorso leggibile della copia esterna.
Eseguire `python -B -m unittest discover -s tests -p test_import_diagnostics.py -v`.
Il test `test_real_hva2l_preview` controlla impronta, risposta HTTP, dati
visualizzati e assenza di scritture in anteprima. Poi verifica la registrazione
e il riconoscimento del duplicato in SQLite temporaneo. Senza la
variabile la prova reale risulta saltata.

## Le verifiche restano distinte

- Riconoscimento da byte: XML, BOM/encoding dichiarato, DER, PEM, Base64.
- Verifica della firma CMS/PKCS#7 con Bouncy Castle e diagnostica OpenSSL, massimo tre buste annidate.
- Attendibilità del certificato: **non controllata**. `-noverify` esclude
  la verifica della catena; la verifica della firma rimane attiva.
- XML strict: nessun DOCTYPE, entità esterne o correzione distruttiva.
- Validazione applicativa, confronto duplicati e commit atomico per file.

DER, PEM e Base64 validi e CDATA sono coperti da test sintetici. Le estensioni
errate vengono segnalate come avvisi se il contenuto è riconoscibile.

## OpenSSL nell'immagine

Il Dockerfile installa `openssl` da APT in `python:3.10-slim` e ne stampa
la versione durante la build. La versione non è fissata: dipende dalla base
risolta e dagli aggiornamenti Debian. Verificare quella effettiva senza
stampare la configurazione Compose e le sue credenziali:

```sh
docker compose run --rm --no-deps --entrypoint openssl web version -a
```

Sono distinti assenza dell'eseguibile, mancata esecuzione, timeout di 30 secondi,
errori di formato, firma non verificata e algoritmi non supportati.

## Registro, retry e collaudo

Cercare il tentativo nello storico e filtrare per codice. Batch ID e Attempt ID
collegano UI, CSV e registro. Una nuova importazione crea un nuovo tentativo;
il precedente errore rimane nello storico. Il retry usa la copia originale
solo dopo il controllo dell'hash. I commit incerti richiedono prima recovery.

Download originali e retry da interfaccia richiedono `IMPORT_AUTHORIZER` e,
per le operazioni POST, il token CSRF della sessione. L'admin fittizio non è
un'autorizzazione sufficiente. Il normale nuovo upload resta disponibile.

Vedere [catalogo completo, query SQL, test e procedure Debian](import_diagnostics.md).
