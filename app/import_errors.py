"""Diagnosi pubbliche dell'import: codici stabili, nessun testo SQL o XML grezzo."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ErrorSpec:
    category: str
    stage: str
    severity: str
    retryable: bool
    message: str
    action: str


ERRORS = {}


def _codes(category, stage, severity, retryable, entries):
    for code, message, action in entries:
        ERRORS[code] = ErrorSpec(category, stage, severity, retryable, message, action)


_codes("input", "input", "blocking", False, [
    ("FILE_EMPTY", "Il file è vuoto.", "Acquisire nuovamente il documento originale."),
    ("FILE_TOO_LARGE", "Il file supera il limite consentito.", "Controllare la dimensione o contattare l'amministratore."),
    ("FILE_TRUNCATED", "Il file risulta incompleto o troncato.", "Scaricare una nuova copia dalla fonte ufficiale."),
    ("FILE_UNSUPPORTED_FORMAT", "Il contenuto non è XML né una busta P7M riconoscibile.", "Caricare l'originale XML o P7M."),
])
_codes("input", "input", "temporary", True, [
    ("FILE_UNREADABLE", "Il file non è leggibile.", "Verificare disponibilità e permessi della sorgente."),
])
_codes("input", "recognition", "warning", False, [
    ("FILE_EXTENSION_MISMATCH", "L'estensione non corrisponde al contenuto riconosciuto.", "Controllare il formato dell'originale; è stato usato il contenuto."),
])
_codes("input", "recognition", "info", False, [
    ("SDI_METADATA", "Metadato SDI riconosciuto; non contiene una fattura da registrare.", "Conservare insieme alla fattura corrispondente."),
])
_codes("p7m", "p7m_verify", "temporary", True, [
    ("P7M_VALIDATOR_UNAVAILABLE", "Verifica della firma temporaneamente non disponibile.", "Riprovare. Se il problema persiste, contattare l’amministratore."),
    ("P7M_OPENSSL_MISSING", "OpenSSL non è disponibile.", "Installare OpenSSL o verificare OPENSSL_BIN nel container."),
    ("P7M_OPENSSL_NOT_EXECUTABLE", "OpenSSL non può essere eseguito.", "Verificare eseguibile, dipendenze e permessi."),
    ("P7M_TIMEOUT", "OpenSSL ha superato il tempo massimo di elaborazione.", "Riprovare; se persiste, verificare il file e le risorse del server."),
])
_codes("p7m", "p7m_verify", "review", False, [
    ("P7M_SIGNATURE_VERIFICATION_FAILED", "La firma digitale non è stata confermata.", "Verificare l'originale e confrontarlo con una nuova copia proveniente dalla fonte ufficiale."),
    ("P7M_CERTIFICATE_UNVERIFIABLE", "La catena del certificato non è verificabile.", "Verificare catena e autorità fidate con gli strumenti ufficiali."),
    ("P7M_ALGORITHM_UNSUPPORTED", "OpenSSL segnala un algoritmo non supportato.", "Verificare compatibilità del documento e versione OpenSSL senza disabilitare i controlli."),
])
_codes("p7m", "p7m_extract", "blocking", False, [
    ("P7M_BASE64_INVALID", "La codifica Base64 della busta non è valida.", "Acquisire nuovamente l'originale senza conversioni."),
    ("P7M_CMS_UNRECOGNIZED", "OpenSSL non riconosce il formato CMS/PKCS#7.", "Verificare di avere ricevuto l'originale firmato."),
    ("P7M_MALFORMED", "La struttura della busta P7M non è valida.", "Richiedere una nuova copia del documento."),
    ("P7M_CONTENT_MISSING", "La busta non contiene un documento incorporato disponibile.", "Richiedere una busta con contenuto incorporato."),
    ("P7M_NESTING_LIMIT", "La busta supera il limite di annidamento consentito.", "Verificare il documento con la fonte ufficiale."),
    ("P7M_EXTRACTION_FAILED", "L'estrazione P7M è fallita senza una causa classificabile.", "Consultare il codice e la diagnosi del tentativo."),
])
_codes("xml", "xml_validation", "blocking", False, [
    ("XML_MALFORMED", "L'XML non è ben formato.", "Richiedere un XML integro; non correggere i dati firmati."),
    ("XML_ENCODING_UNSUPPORTED", "L'encoding XML non è supportato o non corrisponde ai byte.", "Richiedere il documento originale con encoding corretto."),
    ("XML_UNSAFE", "L'XML contiene un DOCTYPE o supera i limiti di complessità.", "Richiedere un XML FatturaPA senza entità o strutture eccessive."),
    ("XML_NAMESPACE_UNSUPPORTED", "Il namespace XML non è riconosciuto.", "Verificare il formato FatturaPA del documento."),
    ("FATTURAPA_VERSION_UNSUPPORTED", "La versione FatturaPA non è supportata.", "Verificare la versione e aggiornare il parser se necessario."),
    ("FATTURAPA_NOT_INVOICE", "L'XML non è identificabile come fattura elettronica.", "Selezionare un documento FatturaPA."),
    ("FATTURAPA_REQUIRED_FIELD", "Mancano campi obbligatori della fattura.", "Verificare intestazione, corpi, numero, data, righe e identificativi fiscali."),
    ("FATTURAPA_FISCAL_INCONSISTENCY", "I dati identificativi fiscali non sono coerenti.", "Confrontare destinatario e identificativi con l'originale."),
    ("FATTURAPA_AMOUNTS_INVALID", "Gli importi sono mancanti o non validi.", "Verificare importi e riepiloghi dell'originale."),
])
_codes("xml", "xml_validation", "warning", False, [
    ("XML_NAMESPACE_MISSING", "Il documento non dichiara un namespace FatturaPA.", "Controllare l'originale; il parser compatibile ha riconosciuto la fattura."),
    ("FATTURAPA_XSD_FAILED", "La validazione XSD ha rilevato difformità.", "Controllare il documento; la validazione XSD è configurata come avviso."),
    ("FATTURAPA_XSD_UNAVAILABLE", "La validazione XSD non è disponibile.", "Verificare gli schemi installati nel container."),
    ("FATTURAPA_AMOUNTS_MISMATCH", "Totale imponibile e IVA non coincidono con il totale documento.", "Verificare sconti, ritenute, arrotondamenti e riepiloghi; il totale dovuto segue le regole esistenti."),
])
_codes("duplicate", "duplicate", "info", False, [
    ("DUPLICATE_FILE", "File già importato con lo stesso contenuto.", "Consultare il documento già registrato."),
    ("DUPLICATE_DOCUMENT", "Documento già presente con la stessa identità fiscale.", "Consultare il documento già registrato."),
])
_codes("duplicate", "duplicate", "review", False, [
    ("DUPLICATE_CONFLICT", "Possibile duplicato o documento esistente non coerente.", "Confrontare originale e documento già registrato prima di riprovare."),
])
_codes("database", "db_write", "blocking", False, [
    ("DB_CONSTRAINT_VIOLATION", "Il database ha rifiutato un vincolo sui dati.", "Controllare il documento e la diagnosi con l'amministratore."),
])
_codes("database", "db_write", "temporary", True, [
    ("DB_CONNECTION_FAILED", "La connessione al database non è disponibile.", "Riprovare dopo il ripristino della connessione."),
    ("DB_TRANSACTION_FAILED", "La transazione non è stata completata.", "Consultare il registro e riprovare dopo la verifica del database."),
    ("IMPORT_BUSY", "Un'altra importazione sta usando il database.", "Attendere e riprovare."),
])
_codes("storage", "storage", "temporary", True, [
    ("FILESYSTEM_PERMISSION_DENIED", "Permessi insufficienti sul filesystem.", "Verificare permessi e montaggi del deposito o della sorgente."),
    ("FILE_SAVE_FAILED", "Il salvataggio del file non è stato completato.", "Verificare spazio, montaggi e disponibilità del deposito."),
])
_codes("storage", "post_commit", "warning", True, [
    ("ORIGINAL_ARCHIVE_FAILED", "Archiviazione dell'originale da completare; copia conservata nello staging.", "Ripristinare l'archivio ed eseguire il recovery."),
])
_codes("recovery", "recovery", "review", False, [
    ("COMMIT_UNCERTAIN", "L'esito del commit richiede riconciliazione.", "Eseguire il recovery prima di ripetere l'importazione."),
])
_codes("recovery", "recovery", "temporary", True, [
    ("INTERRUPTED", "Tentativo interrotto senza commit confermato.", "Riprovare dopo la riconciliazione del tentativo."),
])
_codes("import", "import", "temporary", True, [
    ("OPERATION_TIMEOUT", "L'operazione ha superato il tempo massimo.", "Verificare l'esito del tentativo e riprovare dopo il ripristino del servizio."),
])
_codes("import", "import", "blocking", False, [
    ("IMPORT_UNEXPECTED_ERROR", "Importazione non completata per un errore inatteso.", "Comunicare codice, batch e tentativo all'amministratore."),
    ("BATCH_RECONCILIATION_FAILED", "I conteggi del batch non quadrano.", "Consultare lo storico e verificare tutti i file ricevuti."),
])


class ImportProblem(Exception):
    def __init__(self, code, *, technical=None, message=None):
        self.code = code
        self.spec = ERRORS[code]
        self.technical = technical or {}
        self.message = message or self.spec.message
        super().__init__(self.message)

    def diagnosis(self):
        return {**asdict(self.spec), "code": self.code, "message": self.message,
                "technical": self.technical}


def classify_error(exc, stage="import"):
    from lxml import etree
    from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
    if isinstance(exc, ImportProblem):
        return exc
    technical = {"exception": type(exc).__name__}
    if isinstance(exc, etree.XMLSyntaxError):
        technical.update(line=exc.position[0], column=exc.position[1])
        message = str(exc).lower()
        code = ("XML_ENCODING_UNSUPPORTED" if "encoding" in message or "utf-8" in message
                else "XML_UNSAFE" if any(token in message for token in ("excessive depth", "amplification", "resource limit"))
                else "XML_MALFORMED")
    elif isinstance(exc, IntegrityError):
        code = "DB_CONSTRAINT_VIOLATION"
    elif isinstance(exc, DBAPIError):
        number = (getattr(getattr(exc, "orig", None), "args", ()) or (None,))[0]
        code = "DB_CONNECTION_FAILED" if exc.connection_invalidated or number in {2002, 2003, 2006, 2013} else "DB_TRANSACTION_FAILED"
        if isinstance(number, int):
            technical["database_number"] = number
    elif isinstance(exc, SQLAlchemyError):
        code = "DB_TRANSACTION_FAILED"
    elif isinstance(exc, PermissionError):
        code = "FILESYSTEM_PERMISSION_DENIED"
    elif isinstance(exc, FileNotFoundError):
        code = "FILE_UNREADABLE" if stage in {"started", "input", "staging"} else "FILE_SAVE_FAILED"
    elif isinstance(exc, TimeoutError):
        code = "OPERATION_TIMEOUT"
    elif isinstance(exc, OSError):
        code = "FILE_SAVE_FAILED"
    elif isinstance(exc, ValueError):
        code = "FATTURAPA_REQUIRED_FIELD"
    else:
        code = "IMPORT_UNEXPECTED_ERROR"
    return ImportProblem(code, technical=technical)
