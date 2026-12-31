"""Lettura limitata e verifica standard CMS: i byte firmati non vengono riparati."""
import base64
import binascii
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from lxml import etree

from app.import_errors import ImportProblem, classify_error

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ENVELOPE_DEPTH = 3
MAX_XML_NODES = 100000
PARSER_VERSION = "invoice-input-2"
_AUTO_OPENSSL = object()


def find_openssl():
    configured = os.environ.get("OPENSSL_BIN")
    if configured:
        return configured
    return shutil.which("openssl") or next((p for p in (
        r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
        r"C:\Program Files\OpenSSL-Win32\bin\openssl.exe",
        r"C:\Program Files (x86)\OpenSSL-Win64\bin\openssl.exe",
        r"C:\OpenSSL-Win64\bin\openssl.exe",
    ) if Path(p).is_file()), None)


@lru_cache(maxsize=4)
def openssl_version(binary):
    try:
        result = subprocess.run([binary, "version"], capture_output=True, timeout=5)
        return result.stdout.decode("ascii", errors="replace").strip()[:160]
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def read_limited(path):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise classify_error(exc, "input") from exc
    if not data:
        raise ImportProblem("FILE_EMPTY")
    if len(data) > MAX_FILE_BYTES:
        raise ImportProblem("FILE_TOO_LARGE", technical={"limit_bytes": MAX_FILE_BYTES})
    return data


def recognize(data):
    if data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<") or data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        return "XML", data
    stripped = data.lstrip()
    if stripped.startswith((b"-----BEGIN CMS-----", b"-----BEGIN PKCS7-----")):
        return "PEM", stripped
    if data.startswith(b"0"):
        if len(data) > 2 and 0x80 < data[1] <= 0x84:
            count = data[1] & 0x7f
            if len(data) < 2 + count or int.from_bytes(data[2:2 + count], "big") + 2 + count > len(data):
                raise ImportProblem("FILE_TRUNCATED")
        return "DER", data
    compact = b"".join(data.split())
    try:
        decoded = base64.b64decode(compact + b"=" * (-len(compact) % 4), validate=True)
    except (ValueError, binascii.Error) as exc:
        if compact.startswith((b"MI", b"MII")):
            raise ImportProblem("P7M_BASE64_INVALID") from exc
    else:
        if decoded.startswith(b"0"):
            recognize(decoded)
            return "BASE64", decoded
    raise ImportProblem("FILE_UNSUPPORTED_FORMAT")


def _openssl_problem(stderr):
    text = stderr.lower()
    checks = [
        ("P7M_ALGORITHM_UNSUPPORTED", ("unsupported", "unknown digest", "unknown cipher", "fetch failed")),
        ("P7M_SIGNATURE_VERIFICATION_FAILED", ("bad signature", "verification failure", "content verify error", "signer certificate not found")),
        ("P7M_CONTENT_MISSING", ("no content", "no signers")),
        ("P7M_MALFORMED", ("asn1", "not enough data", "bad object header", "wrong tag", "nested asn1")),
        ("P7M_CMS_UNRECOGNIZED", ("error reading", "unable to load", "no start line", "content type not signed data")),
    ]
    for code, reasons in checks:
        found = [reason for reason in reasons if reason in text]
        if found:
            return ImportProblem(code, technical={"openssl_reasons": found})
    return ImportProblem("P7M_EXTRACTION_FAILED")


def verify_envelope(data, fmt, binary):
    if not binary:
        raise ImportProblem("P7M_OPENSSL_MISSING")
    with tempfile.TemporaryDirectory(prefix="invoice-cms-") as folder:
        output = Path(folder) / "content"
        errors = Path(folder) / "errors"
        try:
            with errors.open("wb") as stderr:
                result = subprocess.run(
                    [binary, "cms", "-verify", "-binary", "-inform", "PEM" if fmt == "PEM" else "DER",
                     "-noverify", "-out", str(output)],
                    input=data, stdout=subprocess.DEVNULL, stderr=stderr, timeout=30,
                )
        except subprocess.TimeoutExpired as exc:
            raise ImportProblem("P7M_TIMEOUT", technical={"timeout_seconds": 30}) from exc
        except OSError as exc:
            raise ImportProblem("P7M_OPENSSL_NOT_EXECUTABLE", technical={"exception": type(exc).__name__}) from exc
        if result.returncode:
            with errors.open("rb") as stream:
                problem = _openssl_problem(stream.read(8192).decode(errors="replace"))
            problem.technical["returncode"] = result.returncode
            raise problem
        if not output.is_file() or output.stat().st_size == 0:
            raise ImportProblem("P7M_CONTENT_MISSING")
        return read_limited(output)


def read_document(path, *, openssl_bin=_AUTO_OPENSSL):
    data = read_limited(path)
    fmt, data = recognize(data)
    facts = {"detected_format": fmt, "parser_version": PARSER_VERSION,
             "signature_status": "not_applicable", "certificate_status": "not_checked",
             "method": "xml", "envelope_depth": 0, "diagnostics": []}
    binary = find_openssl() if openssl_bin is _AUTO_OPENSSL else openssl_bin
    if fmt != "XML":
        facts.update(method="openssl-cms", openssl_version=openssl_version(binary) if binary else "missing")
    outer = fmt
    while fmt != "XML":
        if facts["envelope_depth"] >= MAX_ENVELOPE_DEPTH:
            raise ImportProblem("P7M_NESTING_LIMIT")
        try:
            data = verify_envelope(data, fmt, binary)
        except ImportProblem as exc:
            exc.technical.update({k: facts[k] for k in ("detected_format", "method", "openssl_version", "envelope_depth") if k in facts})
            exc.technical.update(signature_status="not_verified", certificate_status="not_checked")
            raise
        facts["envelope_depth"] += 1
        facts["signature_status"] = "verified"
        fmt, data = recognize(data)
    suffix = Path(path).suffix.lower()
    if (outer == "XML" and suffix != ".xml") or (outer != "XML" and suffix != ".p7m"):
        facts["diagnostics"].append(ImportProblem("FILE_EXTENSION_MISMATCH").diagnosis())
    return data, facts


def validate_xml(data):
    try:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, recover=False, huge_tree=False))
    except etree.XMLSyntaxError as exc:
        raise classify_error(exc, "xml_validation") from exc
    if root.getroottree().docinfo.doctype or sum(1 for _ in root.iter()) > MAX_XML_NODES:
        raise ImportProblem("XML_UNSAFE")
    return root


def validate_invoice_root(root):
    tag = etree.QName(root)
    if tag.localname.lower() in {"metadatiinviofile", "filemetadati", "metadati"}:
        return [ImportProblem("SDI_METADATA").diagnosis()]
    if tag.localname not in {"FatturaElettronica", "FatturaElettronicaSemplificata"}:
        raise ImportProblem("FATTURAPA_NOT_INVOICE")
    if tag.namespace and tag.namespace not in {
        "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2",
        "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.0",
        "http://www.fatturapa.gov.it/sdi/fatturapa/v1.2",
    }:
        raise ImportProblem("XML_NAMESPACE_UNSUPPORTED")
    version = root.get("versione")
    formats = root.xpath(".//*[local-name()='FormatoTrasmissione']/text()")
    if any(v not in {"FPR12", "FPA12", "FSM10", "VFSM10"} for v in [version, *formats] if v):
        raise ImportProblem("FATTURAPA_VERSION_UNSUPPORTED")
    return [] if tag.namespace else [ImportProblem("XML_NAMESPACE_MISSING").diagnosis()]


def validate_xsd(root):
    versions = {"FPR12": "Schema_VFPR12_v1.2.3.xsd", "FPA12": "Schema_VFPA12_V1.2.3.xsd", "FSM10": "Schema_VFSM10v_1.0.2.xsd"}
    schema_file = Path(__file__).resolve().parents[2] / "resources" / "xsd" / versions.get(root.get("versione"), "Schema_VFPR12_v1.2.3.xsd")
    try:
        schema = etree.XMLSchema(etree.parse(str(schema_file), etree.XMLParser(no_network=True, resolve_entities=False)))
        if not schema.validate(root):
            error = schema.error_log.last_error
            return ImportProblem("FATTURAPA_XSD_FAILED", technical={"line": error.line, "xsd_type": error.type_name}).diagnosis()
    except (OSError, etree.XMLSchemaError, etree.XMLSyntaxError):
        return ImportProblem("FATTURAPA_XSD_UNAVAILABLE").diagnosis()
    return None
