# Diagnosi import P7M

Aggiornamento: 31 dicembre 2026.

## Firma non verificata

`P7M_SIGNATURE_VERIFICATION_FAILED` segnala una firma non confermata o una
discordanza tra i motori. Il risultato è **Da verificare**. Nessun nuovo documento contabile
viene registrato. L'originale resta integro nello staging del tentativo.
La leggibilità con un visualizzatore non dimostra la validità della firma.
Confrontare l'originale con una nuova copia ottenuta dalla fonte ufficiale.
Non modificare la busta, non ritagliare XML e non saltare la verifica.

Il caso locale HVA2L del 31/12/2026 è una busta DER di 6.954 byte:
OpenSSL 3.6.0 restituisce `bad signature` (rc 4), coerente con la prova
3.5.10 riferita dall'utente. Non è stato osservato un errore Base64 o di
algoritmo non supportato. SignedCms ha confermato la firma su Windows e
l'ha rifiutata su Ubuntu 24.04 in WSL con PowerShell 7.6.3. La causa non è
stata determinata. Il file reale non fa parte dei test permanenti.

## Anteprima e secondo controllo

In **Importazione Fatture XML**, aprire **Anteprima di una fattura XML o P7M**,
selezionare un singolo file e premere **Apri anteprima**. La consultazione
non crea tentativi, documenti o allegati. Per ogni busta serve almeno una
verifica positiva. Se entrambi i motori confermano la firma ma restituiscono
contenuti diversi, anche la consultazione viene bloccata. La pagina mostra
i valori dichiarati nel file e non esegue riconciliazioni contabili.

Per l'importazione OpenSSL resta obbligatorio. Un rifiuto esplicito di
SignedCms blocca anche una busta accettata da OpenSSL. Se PowerShell manca
o supera 15 secondi, il secondo controllo risulta `unavailable` e rimane
valido il criterio OpenSSL precedente. Ogni livello avvia un processo
PowerShell separato, con un costo aggiuntivo sui lotti numerosi.

In locale serve PowerShell 7 (`pwsh` nel PATH del processo Flask).
Il Dockerfile include PowerShell 7.6.3 per Linux amd64 e arm64 e verifica
il checksum del pacchetto. Ricostruire l'immagine con `docker compose build web`.
Il risultato dipende dal sistema del server, anche se il browser gira su Windows.

## Le verifiche restano distinte

- Riconoscimento da byte: XML, BOM/encoding dichiarato, DER, PEM, Base64.
- Verifica della firma CMS/PKCS#7 con OpenSSL e .NET SignedCms, massimo tre buste annidate.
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
