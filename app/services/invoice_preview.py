"""Consultazione senza staging, registrazioni contabili o allegati."""
from app.import_errors import ImportProblem
from app.parsers import invoice_input as inputs


def preview_invoice(data: bytes, checks: list) -> list:
    if not data:
        raise ImportProblem("FILE_EMPTY")
    if len(data) > inputs.MAX_FILE_BYTES:
        raise ImportProblem("FILE_TOO_LARGE")
    fmt, data = inputs.recognize(data)
    while fmt != "XML":
        if len(checks) >= inputs.MAX_ENVELOPE_DEPTH:
            raise ImportProblem("P7M_NESTING_LIMIT")
        content, statuses, failure = inputs.compare_envelope(data, fmt, inputs.find_openssl())
        checks.append(statuses)
        if content is None:
            raise failure
        fmt, data = inputs.recognize(content)

    root = inputs.validate_xml(data)
    if any(d["code"] == "SDI_METADATA" for d in inputs.validate_invoice_root(root)):
        raise ImportProblem("FATTURAPA_NOT_INVOICE")
    return inputs.preview_fields(root)
