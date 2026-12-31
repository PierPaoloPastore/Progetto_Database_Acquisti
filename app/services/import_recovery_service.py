"""Import per file, registro MySQL e staging persistente (protocollo v1)."""
from __future__ import annotations

import hashlib
import copy
import json
import logging
import os
import socket
import traceback
import time
from datetime import datetime, timezone
from decimal import Decimal
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

from lxml import etree
from flask import current_app, g

from app.models import Document
from app.parsers.fatturapa_parser import import_metadata, P7MExtractionError
from app.repositories import import_log_repo as registry
from app.services import settings_service
from app.services.unit_of_work import UnitOfWork
from app.import_errors import ImportProblem, classify_error
from app.parsers.invoice_input import (
    read_document, validate_xml, validate_invoice_root, validate_xsd,
    MAX_FILE_BYTES, PARSER_VERSION,
)


class ImportConflict(ValueError):
    def __init__(self, message, document_id=None):
        super().__init__(message)
        self.document_id = document_id


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def operator():
    user = getattr(g, "current_user", None)
    return {"id": getattr(user, "id", None), "name": getattr(user, "username", None),
            "source": type(user).__name__ if user else "unavailable"}


def storage_root():
    return Path(settings_service.get_xml_storage_path()).resolve()


def diagnostic_root():
    return Path(os.environ.get("IMPORT_DIAGNOSTIC_DIR", str(storage_root() / ".import-diagnostics"))).resolve()


def sha256(path, max_bytes=None):
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            if max_bytes is not None and size > max_bytes:
                raise ImportProblem("FILE_TOO_LARGE", technical={"limit_bytes": max_bytes})
            digest.update(block)
    return digest.hexdigest()


def sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    sync_directory(path.parent)


def emit(payload):
    """Un file per processo evita la rotazione concorrente dello stesso JSONL."""
    try:
        folder = diagnostic_root()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"import-{socket.gethostname()}-{os.getpid()}.jsonl"
        handler = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
        try:
            record = logging.LogRecord("import-audit", logging.INFO, __file__, 0,
                                       json.dumps(payload, ensure_ascii=True), (), None)
            # handleError del logging standard nasconde gli errori: qui devono diventare avvisi.
            def fail(record):
                raise OSError("Diagnostica import non disponibile")
            handler.handleError = fail
            handler.emit(record)
            handler.flush()
        finally:
            handler.close()
        return True
    except Exception:
        return False


def _write_record(session, payload, status):
    row = registry.attempt_log(session, payload["attempt_id"])
    if row is None:
        row = registry.create_import_log(session=session, file_name=payload["file_name"][:255],
                                        import_source="attempt:" + payload["attempt_id"])
    row.file_hash = payload.get("file_hash")
    row.status = status
    row.message = json.dumps(payload, ensure_ascii=True)
    return row


def _manifest(payload):
    return storage_root() / ".import-staging" / payload["attempt_id"] / "manifest.json"


def _batch_manifest(batch_id):
    return storage_root() / ".import-staging" / ".batches" / (hashlib.sha256(batch_id.encode()).hexdigest() + ".json")


def save_batch_receipt(batch_id, entries):
    path = _batch_manifest(batch_id)
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        receipt = {"version": 1, "kind": "batch", "batch_id": batch_id, "entries": []}
    known = {entry["attempt_id"] for entry in receipt["entries"]}
    receipt["entries"].extend(entry for entry in entries if entry["attempt_id"] not in known)
    save_json(path, receipt)


def _checkpoint(payload, phase):
    payload.update(phase=phase, updated_at=utcnow())
    save_json(_manifest(payload), payload)
    if not emit(payload):
        payload.setdefault("warnings", [])
        if "Diagnostica JSONL non disponibile" not in payload["warnings"]:
            payload["warnings"].append("Diagnostica JSONL non disponibile")


def _safe_path(relative):
    root = storage_root()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ImportConflict("Percorso import esterno al deposito")
    return path


def _copy_verified(source, target, digest, max_bytes=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if sha256(target) != digest:
            raise ImportConflict("File già presente con contenuto diverso")
        return
    part = target.with_name(target.name + ".part")
    try:
        with source.open("rb") as incoming, part.open("wb") as outgoing:
            size = 0
            while block := incoming.read(1024 * 1024):
                size += len(block)
                if max_bytes is not None and size > max_bytes:
                    raise ImportProblem("FILE_TOO_LARGE", technical={"limit_bytes": max_bytes})
                outgoing.write(block)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        if sha256(part) != digest:
            raise ImportConflict("Il file è cambiato durante la copia")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    sync_directory(target.parent)


def _deposit_target(staged, year, filename, digest):
    folder = storage_root() / str(year)
    folder.mkdir(parents=True, exist_ok=True)
    size = staged.stat().st_size
    # ponytail: scansione per anno; indice degli hash se il deposito cresce troppo.
    for candidate in sorted(folder.rglob("*")):
        if candidate.suffix.lower() != staged.suffix.lower() or not candidate.is_file():
            continue
        candidate = _safe_path(candidate.relative_to(storage_root()))
        if candidate.stat().st_size == size and sha256(candidate) == digest:
            return candidate, True
    target = folder / filename
    if target.exists():
        target = target.with_name(f"{target.stem}_{digest}{target.suffix}")
    return target, False


def _validate(dtos, metadata):
    if len(dtos) != len(metadata):
        raise ImportConflict("Conteggio corpi XML diverso dal risultato del parser")
    seen = set()
    for dto, meta in zip(dtos, metadata):
        identity = meta["identity"]
        key = json.dumps(identity)
        if key in seen:
            raise ImportConflict("Identità contabile ripetuta nello stesso XML")
        seen.add(key)
        if (dto.invoice_number != identity[3] or not dto.invoice_date or
                dto.invoice_date.isoformat() != identity[4] or dto.tipo_documento != identity[2]):
            raise ImportConflict("Dati identificativi incompleti o alterati dal parser")
        if not dto.lines or not dto.supplier.name:
            raise ImportProblem("FATTURAPA_REQUIRED_FIELD")
        if dto.total_gross_amount is None:
            if dto.total_taxable_amount is None or dto.total_vat_amount is None:
                raise ImportProblem("FATTURAPA_AMOUNTS_INVALID")
            dto.total_gross_amount = dto.total_taxable_amount + dto.total_vat_amount
        amounts = [dto.total_gross_amount, dto.total_taxable_amount, dto.total_vat_amount]
        amounts += [line.total_line_amount for line in dto.lines]
        amounts += [payment.expected_amount for payment in dto.payments if payment.expected_amount is not None]
        if any(value is None or not Decimal(str(value)).is_finite() for value in amounts):
            raise ImportProblem("FATTURAPA_AMOUNTS_INVALID")


def _snapshot(session, doc):
    snapshot = registry.document_snapshot(session, doc.id)
    if snapshot:
        return snapshot
    if not doc.file_path:
        raise ImportConflict(f"Documento storico #{doc.id}: XML mancante, necessaria revisione")
    try:
        metadata = import_metadata(_safe_path(doc.file_path))
        matching = [m for m in metadata if m["identity"][3] == doc.document_number
                    and m["identity"][4] == doc.document_date.isoformat()]
        if len(matching) == 1:
            return matching[0]
    except Exception:
        pass
    raise ImportConflict(f"Documento storico #{doc.id}: identità non verificabile")


def _verify_totals(doc, dto):
    sign = -1 if dto.tipo_documento == "TD04" else 1
    for field in ("total_gross_amount", "total_taxable_amount", "total_vat_amount"):
        expected = getattr(dto, field)
        actual = getattr(doc, field)
        if expected is not None and sign == -1:
            expected = -abs(expected)
        if actual is None or expected is None or Decimal(str(actual)) != Decimal(str(expected)):
            raise ImportConflict(f"Documento #{doc.id}: {field} discordante, verificare", doc.id)


def _duplicate(session, dto, meta, entity_id, file_hash):
    candidates = registry.accounting_candidates(session, dto.invoice_number, dto.invoice_date, meta["identity"])
    matches = []
    for doc in candidates:
        imported = registry.document_snapshot(session, doc.id)
        if imported and imported["identity"] == meta["identity"] and (
                doc.legal_entity_id != entity_id or doc.document_number != dto.invoice_number or doc.document_date != dto.invoice_date):
            raise ImportConflict(f"Documento #{doc.id} modificato dopo l'importazione: verificare l'identità", doc.id)
        if doc.legal_entity_id != entity_id:
            continue
        snapshot = _snapshot(session, doc)
        if snapshot["identity"] != meta["identity"]:
            old, new = snapshot["identity"], meta["identity"]
            if old[2:] == new[2:] and old[0][:2] == new[0][:2] and old[1][:2] == new[1][:2]:
                raise ImportConflict(f"Documento #{doc.id}: identificativi fiscali discordanti, verificare", doc.id)
            continue
        if snapshot["body_hash"] != meta["body_hash"]:
            raise ImportConflict(f"Stessa identità contabile del documento #{doc.id}, contenuto diverso", doc.id)
        _verify_totals(doc, dto)
        if not doc.file_path or not _safe_path(doc.file_path).is_file():
            raise ImportConflict(f"XML del documento #{doc.id} non disponibile: recupero necessario", doc.id)
        if imported and imported.get("stored_hash") and sha256(_safe_path(doc.file_path)) != imported["stored_hash"]:
            raise ImportConflict(f"XML del documento #{doc.id} alterato dopo l'importazione", doc.id)
        if doc.invoice_lines.count() != len(dto.lines) or doc.vat_summaries.count() != len(dto.vat_summaries) or (dto.tipo_documento != "TD04" and doc.payments.count() != len(dto.payments)):
            raise ImportConflict(f"Documento #{doc.id} incompleto: revisione necessaria", doc.id)
        matches.append(doc)
    if len(matches) > 1:
        raise ImportConflict("Più documenti esistenti con la stessa identità contabile")
    if matches:
        doc = matches[0]
        reason = "file_hash" if sha256(_safe_path(doc.file_path)) == file_hash else "document_identity"
        return doc, reason
    return None, None


def _detail(dto, meta, payload, doc=None, reason=None):
    return {"file_name": payload["file_name"], "attempt_id": payload["attempt_id"],
            "batch_id": payload["batch_id"], "document_number": dto.invoice_number,
            "document_date": dto.invoice_date.isoformat() if dto.invoice_date else meta["identity"][4], "supplier_name": dto.supplier.name,
            "legal_entity_name": payload.get("legal_entity_name"),
            "document_data_source": "file importato", "invoice_id": doc.id if doc else None,
            "duplicate_reason": reason, "existing_file_name": doc.file_name if doc else None,
            "existing_document_number": doc.document_number if doc else None,
            "existing_document_date": doc.document_date.isoformat() if doc else None,
            "same_file_name": "si" if doc and (doc.file_name or "").split("#body")[0] == payload["file_name"] else "no",
            **meta}


def _archive(payload):
    source = _safe_path(payload["staged_path"])
    target = Path(payload["archive_path"])
    _copy_verified(source, target, payload["file_hash"])
    # Conserviamo la sorgente: potrebbe essere condivisa con altri documenti/importatori.


def _finish_committed(session, payload):
    """Non crea documenti e non cancella file. Idempotente dopo riavvio."""
    root = storage_root()
    for detail in payload["details"]:
        doc = session.get(Document, detail["invoice_id"])
        if doc is None:
            detail.update(status="conflict", message="Documento eliminato dopo l'importazione")
            payload["state"] = "conflict"
            payload["message"] = "Uno o più documenti sono stati eliminati dopo l'importazione"
            continue
        relative = doc.file_path
        if relative == payload.get("final_path"):
            _copy_verified(_safe_path(payload["staged_path"]), root / relative, payload["file_hash"])
        if not relative or not _safe_path(relative).is_file():
            raise ImportConflict("File definitivo non disponibile")
        expected = detail.get("stored_hash")
        if expected and sha256(_safe_path(relative)) != expected:
            raise ImportConflict("Contenuto del file definitivo non corrispondente")
    try:
        _archive(payload)
    except Exception as exc:
        payload.setdefault("warnings", []).append("Documento registrato; archiviazione originale da completare")
        payload.setdefault("diagnostics", []).append(ImportProblem(
            "ORIGINAL_ARCHIVE_FAILED", technical={"exception": type(exc).__name__}).diagnosis())
    return payload


def reconcile_attempt(attempt_id):
    """La nuova connessione + il lock attendono la fine del vecchio commit."""
    manifest = storage_root() / ".import-staging" / attempt_id / "manifest.json"
    with registry.import_session() as session:
        row = registry.attempt_log(session, attempt_id)
        registered = registry.read_payload(row) if row else {}
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if not registered:
                raise
            payload = registered
        if registered.get("state") in {"committed", "duplicate"}:
            payload = _finish_committed(session, registered)
            _checkpoint(payload, "reconciled")
        elif registered.get("state") in {"failed", "conflict", "review", "metadata", "not_processed"}:
            payload = registered
            _checkpoint(payload, "reconciled")
        elif not registered and payload.get("state") in {"failed", "conflict", "review", "metadata"}:
            _write_record(session, payload, "metadata" if payload["state"] == "metadata" else "error")
            session.commit()
            _checkpoint(payload, "reconciled")
        else:
            # Il lock prova che il vecchio writer non può più committare.
            payload.update(state="failed", error_code="INTERRUPTED",
                           message="Tentativo interrotto senza commit. È possibile riprovare.")
            payload["diagnosis"] = ImportProblem("INTERRUPTED").diagnosis()
            for detail in payload.get("details", []):
                if not detail.get("duplicate_reason"):
                    detail["invoice_id"] = None
            _write_record(session, payload, "error")
            session.commit()
            _checkpoint(payload, "interrupted")
    return payload


def recover_imports():
    results = []
    attempts = {path.parent.name for path in (storage_root() / ".import-staging").glob("*/manifest.json")}
    try:
        with registry.import_session() as session:
            attempts.update(registry.pending_attempt_ids(session))
    except Exception:
        # I manifest restano consultabili anche quando MySQL è offline.
        pass
    for attempt_id in sorted(attempts):
        path = storage_root() / ".import-staging" / attempt_id / "manifest.json"
        try:
            current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if current.get("phase") in {"finished", "reconciled", "interrupted"} and not current.get("warnings"):
                continue
            results.append(reconcile_attempt(attempt_id))
        except Exception:
            results.append({"attempt_id": attempt_id, "state": "reconcile",
                            "message": "Recupero non concluso: database o deposito non disponibili"})
    return results


def _stage_input(source, upload, payload):
    # Il nome ricevuto non deve poter sovrascrivere manifest o file temporanei.
    staged = _manifest(payload).parent / ("original" + (source.suffix.lower() if source.suffix.lower() in {".xml", ".p7m"} else ".bin"))
    payload["staged_path"] = str(staged.relative_to(storage_root()))
    payload["phase"] = "staging"
    staged.parent.mkdir(parents=True, exist_ok=True)
    if upload:
        part = staged.with_suffix(staged.suffix + ".part")
        try:
            with part.open("wb") as stream:
                size = 0
                while block := upload.stream.read(1024 * 1024):
                    size += len(block)
                    if size > MAX_FILE_BYTES:
                        raise ImportProblem("FILE_TOO_LARGE", technical={"limit_bytes": MAX_FILE_BYTES})
                    stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(part, staged)
        finally:
            part.unlink(missing_ok=True)
        sync_directory(staged.parent)
        payload["file_hash"] = sha256(staged)
    else:
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ImportProblem("FILE_TOO_LARGE", technical={"limit_bytes": MAX_FILE_BYTES})
        payload["file_hash"] = sha256(source, max_bytes=MAX_FILE_BYTES)
        _copy_verified(source, staged, payload["file_hash"], max_bytes=MAX_FILE_BYTES)
    return staged


def import_file(source, batch_id, import_source, archive_base, forced_entity=None, *, attempt_id=None):
    from app.services import import_service as service
    upload = source if hasattr(source, "save") else None
    source = Path((upload.filename or "").replace("\\", "/")).name if upload else Path(source)
    source = Path(source)
    attempt_id = attempt_id or str(uuid4())
    started = time.monotonic()
    payload = {"version": 1, "kind": "attempt", "attempt_id": attempt_id,
               "batch_id": batch_id, "created_at": utcnow(), "instance": socket.gethostname(),
               "app_version": os.environ.get("APP_VERSION", "unknown"), "operator": operator(),
               "file_name": source.name, "source": import_source, "state": "started",
               "details": [], "warnings": [], "diagnostics": [], "parser_version": PARSER_VERSION,
               "forced_entity": forced_entity}
    if import_source.startswith("retry:"):
        payload["parent_attempt_id"] = import_source[6:]
    committing = False
    active_detail = None
    try:
        with registry.import_session() as session:
            # Prima prova durevole anche quando il deposito non è raggiungibile.
            _write_record(session, payload, "warning")
            session.commit()
            _checkpoint(payload, "started")
            staged = _stage_input(source, upload, payload)
            _checkpoint(payload, "staged")
            payload["phase"] = "recognition"
            # Le firme sono verificate una sola volta; tutti i parser leggono gli stessi byte.
            xml_bytes, facts = read_document(staged)
            payload.update(facts)
            # Lo staging ha un nome tecnico; l'avviso riguarda soltanto quello ricevuto.
            payload["diagnostics"] = [d for d in payload["diagnostics"] if d["code"] != "FILE_EXTENSION_MISMATCH"]
            expected_suffix = ".xml" if facts["detected_format"] == "XML" else ".p7m"
            if source.suffix.lower() != expected_suffix:
                payload["diagnostics"].append(ImportProblem("FILE_EXTENSION_MISMATCH").diagnosis())
            root = validate_xml(xml_bytes)
            payload["phase"] = "xml_validation"
            root_diagnostics = validate_invoice_root(root)
            if any(d["code"] == "SDI_METADATA" for d in root_diagnostics):
                payload.update(state="metadata", diagnosis=ImportProblem("SDI_METADATA").diagnosis(),
                               message=ImportProblem("SDI_METADATA").message,
                               duration_ms=round((time.monotonic() - started) * 1000))
                _write_record(session, payload, "metadata")
                session.commit()
                _checkpoint(payload, "finished")
                return payload
            payload["recognized_invoice"] = True
            payload["diagnostics"].extend(root_diagnostics)
            if current_app.config.get("FATTURAPA_VALIDATE_XSD_WARN", False):
                diagnostic = validate_xsd(root)
                if diagnostic:
                    payload["diagnostics"].append(diagnostic)
            metadata = import_metadata(staged, xml_bytes=xml_bytes)
            payload["phase"] = "parsing"
            dtos = service.parse_invoice_xml(staged, validate_xsd=False, logger=current_app.logger, xml_bytes=xml_bytes)
            payload["details"] = [_detail(dto, meta, payload) for dto, meta in zip(dtos, metadata)]
            _validate(dtos, metadata)
            payload["body_count"] = len(dtos)
            for body in root.xpath("./*[local-name()='FatturaElettronicaBody']"):
                declared = body.xpath("./*[local-name()='DatiGenerali']/*[local-name()='DatiGeneraliDocumento']/*[local-name()='ImportoTotaleDocumento']/text()")
                totals = body.xpath("./*[local-name()='DatiBeniServizi']/*[local-name()='DatiRiepilogo']/*[local-name()='ImponibileImporto' or local-name()='Imposta']/text()")
                if declared and totals:
                    try:
                        if abs(Decimal(declared[0]) - sum(Decimal(value) for value in totals)) > Decimal("0.02"):
                            payload["diagnostics"].append(ImportProblem("FATTURAPA_AMOUNTS_MISMATCH").diagnosis())
                    except ArithmeticError:
                        raise ImportProblem("FATTURAPA_AMOUNTS_INVALID")
            header = service._extract_header_data(staged, root=root)
            uow = UnitOfWork(session)
            entity = service._get_or_create_legal_entity(header, session)
            if forced_entity is not None and forced_entity != entity.id:
                raise ImportProblem("FATTURAPA_FISCAL_INCONSISTENCY")
            payload["legal_entity_name"] = entity.name
            payload["legal_entity_id"] = entity.id
            pending = []
            for dto, meta, detail in zip(dtos, metadata, payload["details"]):
                active_detail = detail
                detail["legal_entity_name"] = entity.name
                doc, reason = _duplicate(session, dto, meta, entity.id, payload["file_hash"])
                detail.update(_detail(dto, meta, payload, doc, reason))
                pending.append((dto, meta, doc, detail))
            year = service._resolve_archive_year(dtos)
            archive_dir = Path(archive_base).resolve() / "Archivio" / "XML" / str(year) / attempt_id
            payload["archive_path"] = str(archive_dir / source.name)
            if any(doc is None for _, _, doc, _ in pending):
                filename = service._import_filename(source, dtos)
                final, reused = _deposit_target(staged, year, filename, payload["file_hash"])
                if reused:
                    payload["warnings"].append("Riutilizzato XML già presente nel deposito; nessuna nuova copia definitiva")
                payload["final_path"] = str(final.relative_to(storage_root()))
            _checkpoint(payload, "prepared")
            for index, (dto, meta, doc, detail) in enumerate(pending, 1):
                payload["phase"] = "db_write"
                if doc is None:
                    supplier = uow.suppliers.get_or_create_from_dto(dto.supplier)
                    dto.file_name = source.name + (f"#body{index}" if len(dtos) > 1 else "")
                    if str(settings_service.get_setting("IMPORT_DDT_FROM_XML", "1")).lower() not in {"1", "true", "yes", "on"}:
                        dto.delivery_notes = []
                    doc, _ = uow.documents.create_from_fatturapa(
                        invoice_dto=dto, supplier_id=supplier.id, legal_entity_id=entity.id,
                        import_source=import_source)
                    doc.file_path = payload["final_path"]
                    detail.update(invoice_id=doc.id, status="pending", stage="db_write",
                                  message="Documento preparato, commit non ancora confermato", stored_hash=payload["file_hash"])
                    registry.create_import_log(
                        session=session, file_name=dto.file_name, file_hash=payload["file_hash"],
                        import_source=f"attempt:{attempt_id}", status="success", document_id=doc.id,
                        message=json.dumps({"version": 1, "kind": "body", "attempt_id": attempt_id,
                                            "body_index": index, "stored_hash": payload["file_hash"], **meta}))
                else:
                    detail.update(status="skipped", stage="duplicate", stored_hash=sha256(_safe_path(doc.file_path)),
                                  message="Già presente: " + ("stesso contenuto" if detail["duplicate_reason"] == "file_hash" else "stessa identità contabile"))
            session.flush()
            # I vincoli di tutte le righe sono verificati prima della pubblicazione.
            _checkpoint(payload, "publishing")
            if payload.get("final_path"):
                _copy_verified(staged, _safe_path(payload["final_path"]), payload["file_hash"])
            _checkpoint(payload, "published")
            confirmation = copy.deepcopy(payload)
            confirmation["duration_ms"] = round((time.monotonic() - started) * 1000)
            confirmation["state"] = "committed" if any(d["status"] == "pending" for d in payload["details"]) else "duplicate"
            for detail in confirmation["details"]:
                if detail["status"] == "pending":
                    detail.update(status="success", stage="committed", message="Documento registrato")
            _write_record(session, confirmation, "success" if confirmation["state"] == "committed" else "duplicate")
            _checkpoint(payload, "committing")
            committing = True
            session.commit()
            payload = confirmation
            _finish_committed(session, payload)
            _checkpoint(payload, "finished")
            return payload
    except Exception as exc:
        payload["error_trace"] = [
            {"file": frame.filename, "line": frame.lineno, "function": frame.name}
            for frame in traceback.extract_tb(exc.__traceback__)
        ]
        if committing:
            try:
                return reconcile_attempt(attempt_id)
            except Exception:
                payload.update(state="reconcile", error_code="COMMIT_UNCERTAIN",
                               message="Esito da riconciliare: non reinserire prima della verifica")
        else:
            problem = (ImportProblem("DUPLICATE_CONFLICT", message=str(exc)) if isinstance(exc, ImportConflict)
                       else classify_error(exc, payload.get("phase", "import")))
            if problem.code in {"DB_CONNECTION_FAILED", "IMPORT_BUSY"} and not payload.get("file_hash"):
                try:
                    _stage_input(source, upload, payload)
                except Exception as staging_error:
                    problem.technical["staging_failure"] = type(staging_error).__name__
            payload.update(state="conflict" if isinstance(exc, ImportConflict) else "review" if problem.spec.severity == "review" else "failed",
                           error_code=problem.code, diagnosis=problem.diagnosis(), message=problem.message,
                           duration_ms=round((time.monotonic() - started) * 1000))
            for key in ("detected_format", "method", "openssl_version", "signature_status", "certificate_status"):
                if key in problem.technical:
                    payload[key] = problem.technical[key]
            current_app.logger.warning("Importazione non completata", extra={
                "batch_id": batch_id, "attempt_id": attempt_id, "error_code": problem.code,
                "stage": payload.get("phase"), "technical": problem.technical})
            # Nessun testo SQL/parametro nel registro pubblico.
            payload["cause"] = type(exc).__name__
            original = getattr(exc, "orig", exc)
            payload["error_number"] = getattr(original, "errno", None)
            if payload["error_number"] is None and getattr(original, "args", ()) and isinstance(original.args[0], int):
                payload["error_number"] = original.args[0]
            for detail in payload["details"]:
                if not detail.get("duplicate_reason"):
                    detail["invoice_id"] = None
            if getattr(exc, "document_id", None) and active_detail is not None:
                active_detail["invoice_id"] = exc.document_id
            try:
                with registry.import_session() as session:
                    _write_record(session, payload, "error")
                    session.commit()
            except Exception:
                payload.setdefault("warnings", []).append("Registro database non aggiornabile; esito conservato nel manifest se disponibile")
        try:
            _checkpoint(payload, payload["state"])
        except Exception:
            emit(payload)
        return payload


# La risposta pubblica usa una lista esplicita: manifest, trace e percorsi restano interni.
PUBLIC_DETAIL_FIELDS = {
    "file_name", "attempt_id", "batch_id", "document_number", "document_date", "supplier_name",
    "legal_entity_name", "document_data_source", "invoice_id", "duplicate_reason",
    "existing_file_name", "existing_document_number", "existing_document_date", "same_file_name",
    "status", "stage", "message", "created_at", "category", "severity", "retryable", "action",
    "consequence", "technical", "error_type", "file_hash", "detected_format", "signature_status",
    "certificate_status", "duration_ms", "method", "parser_version", "openssl_version", "parent_attempt_id",
}


def summarize(payloads, batch_id, received=None, expected_attempts=None):
    summary = {"batch_id": batch_id, "total_files": len(payloads) if received is None else received,
               "processed": 0, "imported": 0, "skipped": 0, "errors": 0, "warnings": 0,
               "reconcile": 0, "metadata_files": 0, "recognized_invoice_files": 0,
               "review_files": 0, "failed_files": 0, "temporary_files": 0,
               "unprocessed_files": 0, "in_progress_files": 0,
               "imported_files": 0, "duplicate_files": 0, "recognized_documents": 0,
               "details": [], "file_results": [], "attempts": [p["attempt_id"] for p in payloads]}
    for payload in payloads:
        state = payload["state"]
        diagnosis = payload.get("diagnosis", {})
        diagnostics = payload.get("diagnostics", [])
        if state in {"failed", "review"} and not diagnosis:
            from app.import_errors import ERRORS
            code = payload.get("error_code")
            legacy = {"P7MExtractionError": "P7M_EXTRACTION_FAILED", "XMLSyntaxError": "XML_MALFORMED"}
            diagnosis = ImportProblem(code if code in ERRORS else legacy.get(code, "IMPORT_UNEXPECTED_ERROR")).diagnosis()
        if state == "reconcile":
            diagnosis = ImportProblem("COMMIT_UNCERTAIN").diagnosis()
        base = {key: payload[key] for key in PUBLIC_DETAIL_FIELDS if key in payload}
        base.update(created_at=payload.get("created_at"), batch_id=batch_id,
                    status=state, stage=payload.get("phase"), message=payload.get("message", ""))
        base.update({key: value for key, value in diagnosis.items() if key != "code"})
        base["error_type"] = diagnosis.get("code", payload.get("error_code"))
        base["error_code"] = base["error_type"]
        summary["recognized_invoice_files"] += bool(payload.get("recognized_invoice"))
        summary["recognized_documents"] += payload.get("body_count", 0)
        warning_messages = list(dict.fromkeys(payload.get("warnings", []) + [d["message"] for d in diagnostics]))
        summary["warnings"] += len(warning_messages)
        if state in {"committed", "duplicate"}:
            summary["imported"] += sum(d.get("status") == "success" for d in payload["details"])
            summary["skipped"] += sum(d.get("status") == "skipped" for d in payload["details"])
            summary["imported_files" if state == "committed" else "duplicate_files"] += 1
            base["consequence"] = "Documento registrato." if state == "committed" else "Nessuna nuova registrazione; documento già presente."
            if warning_messages:
                base["status"] = "success_warning" if state == "committed" else "duplicate"
        elif state == "metadata":
            summary["metadata_files"] += 1
            base["consequence"] = "Nessuna registrazione contabile necessaria."
        elif state == "not_processed":
            summary["unprocessed_files"] += 1
            base.update(message="File ricevuto nell'elenco; elaborazione non iniziata.", consequence="Nessuna registrazione eseguita da questo tentativo.")
        elif state == "started":
            summary["in_progress_files"] += 1
            base.update(message="Elaborazione in corso o interrotta; esito da riconciliare.", consequence="Attendere la conferma o il recovery.")
        else:
            summary["errors"] += 1
            if state in {"review", "conflict", "reconcile"}:
                summary["review_files"] += 1
            else:
                summary["failed_files"] += 1
                summary["temporary_files"] += diagnosis.get("severity") == "temporary"
            summary["reconcile"] += state == "reconcile"
            base["consequence"] = ("Esito contabile da riconciliare prima di riprovare." if state == "reconcile"
                                   else "Fattura non registrata; nessun nuovo documento confermato dal tentativo.")
            if diagnosis.get("severity") == "temporary":
                base["status"] = "temporary"
        if state not in {"not_processed", "started", "reconcile"}:
            summary["processed"] += 1
        base["warnings"] = warning_messages
        summary["file_results"].append(dict(base))
        details = payload.get("details") or [{}]
        for detail in details:
            row = {**base, **{k: v for k, v in detail.items() if k in PUBLIC_DETAIL_FIELDS}}
            if state not in {"committed", "duplicate"}:
                row.update(status=base["status"], message=base["message"], error_type=base.get("error_type"))
            elif detail.get("duplicate_reason"):
                code = "DUPLICATE_FILE" if detail["duplicate_reason"] == "file_hash" else "DUPLICATE_DOCUMENT"
                row.update(error_type=code, action=ImportProblem(code).spec.action)
            if warning_messages and state == "committed" and row.get("status") == "success":
                row["status"] = "success_warning"
            row["error_code"] = row.get("error_type")
            summary["details"].append(row)
        for diagnostic in diagnostics:
            if diagnostic.get("severity") == "warning":
                summary["details"].append({**base, **{k: v for k, v in diagnostic.items() if k != "code"},
                    "status": "warning", "message": diagnostic["message"], "error_type": diagnostic["code"], "error_code": diagnostic["code"]})
        for warning in payload.get("warnings", []):
            summary["details"].append({**base, "status": "warning", "stage": "post_commit", "message": warning})
    accounted = len({p["attempt_id"] for p in payloads})
    summary["reconciliation_ok"] = accounted == summary["total_files"]
    if expected_attempts is not None:
        summary["reconciliation_ok"] &= (set(expected_attempts) == {p["attempt_id"] for p in payloads}
                                         and len(expected_attempts) == len(set(expected_attempts)))
    summary["ignored_metadata"] = summary["metadata_files"]  # compatibilità con i vecchi client
    summary["completed_files"] = summary["processed"]
    summary["narrative"] = (f"{summary['total_files']} file ricevuti, {summary['processed']} elaborati: "
                            f"{summary['imported']} documenti registrati, {summary['skipped']} già presenti, "
                            f"{summary['metadata_files']} metadati, {summary['review_files']} da verificare, "
                            f"{summary['failed_files']} falliti, {summary['unprocessed_files']} non elaborati. "
                            f"{summary['warnings']} avvisi. Batch {batch_id}.")
    if not summary["reconciliation_ok"]:
        summary["reconciliation_code"] = "BATCH_RECONCILIATION_FAILED"
        summary["narrative"] += " ANOMALIA: i conteggi del batch non quadrano."
    return summary


def batch_summary(batch_id):
    from app.extensions import db
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import SQLAlchemyError
    received = None
    expected_attempts = None
    offline = False
    try:
        with Session(db.engine) as session:
            payloads = registry.batch_attempts(session, batch_id)
            receipt = registry.batch_record(session, batch_id)
            expected_attempts = registry.read_payload(receipt).get("received_attempts", []) if receipt else None
            received = len(expected_attempts) if expected_attempts is not None else None
            for payload in payloads:
                if payload["state"] not in {"committed", "duplicate"}:
                    continue
                for detail in payload["details"]:
                    doc = session.get(Document, detail["invoice_id"])
                    try:
                        available = doc and doc.file_path and sha256(_safe_path(doc.file_path)) == detail["stored_hash"]
                    except (OSError, ValueError):
                        available = False
                    if not available:
                        payload.update(state="reconcile", message="Commit registrato; documento o XML da verificare")
    except SQLAlchemyError:
        payloads = []
        offline = True
    try:
        receipt_file = json.loads(_batch_manifest(batch_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        receipt_file = {}
    entries = receipt_file.get("entries", [])
    if received is None and entries:
        received = len(entries)
        expected_attempts = [entry["attempt_id"] for entry in entries]
    known = {payload["attempt_id"] for payload in payloads}
    for entry in entries:
        if entry["attempt_id"] in known:
            continue
        try:
            payload = json.loads(_manifest(entry).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = entry
        if payload["state"] in {"committed", "duplicate", "started"}:
            payload.update(state="reconcile", message="Registro database non disponibile: conferma del commit da verificare")
        payloads.append(payload)
    if offline and not payloads:
        raise ImportProblem("DB_CONNECTION_FAILED")
    for payload in payloads:
        # Il DB prova il commit; un manifest successivo può indicare un guasto storage.
        try:
            current = json.loads(_manifest(payload).read_text(encoding="utf-8"))
            if current.get("state") == "reconcile":
                payload.update(state="reconcile", message=current.get("message"))
            payload["warnings"] = current.get("warnings", payload.get("warnings", []))
            payload["diagnostics"] = current.get("diagnostics", payload.get("diagnostics", []))
        except (OSError, ValueError):
            if payload["state"] in {"committed", "duplicate"}:
                payload.update(state="reconcile", message="Commit registrato; deposito da verificare")
        if payload["state"] not in {"committed", "duplicate", "failed", "conflict", "review", "metadata", "not_processed"}:
            payload.update(state="reconcile", message="Operazione in corso o da riconciliare")
    result = summarize(payloads, batch_id, received=received, expected_attempts=expected_attempts)
    from werkzeug.utils import secure_filename
    result["report_paths"] = [str(path) for path in sorted(
        (diagnostic_root() / "reports").glob(f"import_report_*_{secure_filename(batch_id)}_*.csv"))]
    return result


def original_for_attempt(attempt_id):
    """Solo staging del tentativo e hash verificato, mai un percorso dal browser."""
    from uuid import UUID
    attempt_id = str(UUID(attempt_id))
    payload = registry.load_attempt(attempt_id)
    if not payload or not payload.get("staged_path"):
        raise FileNotFoundError("Originale non disponibile")
    path = _safe_path(payload["staged_path"])
    expected_folder = storage_root() / ".import-staging" / attempt_id
    if path.parent != expected_folder or not payload.get("file_hash") or sha256(path) != payload["file_hash"]:
        raise ImportConflict("Originale non integro o non disponibile")
    return payload, path


def retry_attempt(attempt_id, *, batch_id=None):
    from werkzeug.datastructures import FileStorage
    from app.services import import_service as service
    payload, path = original_for_attempt(attempt_id)
    if payload["state"] in {"started", "reconcile", "not_processed"}:
        raise ImportProblem("COMMIT_UNCERTAIN")
    with path.open("rb") as stream:
        return service._run_import_paths(
            [FileStorage(stream, filename=payload["file_name"])], "retry:" + attempt_id,
            storage_root(), payload.get("forced_entity"), current_app.logger, False,
            batch_id=batch_id or str(uuid4()))


def retry_temporary_errors(batch_id):
    from app.extensions import db
    from sqlalchemy.orm import Session
    with Session(db.engine) as session:
        attempts = registry.batch_attempts(session, batch_id)
    children = {}
    for row in registry.history_records():
        payload = registry.read_payload(row)
        if payload.get("parent_attempt_id"):
            children.setdefault(payload["parent_attempt_id"], payload)
    candidates = {}
    for payload in attempts:
        visited = set()
        while payload["attempt_id"] in children and payload["attempt_id"] not in visited:
            visited.add(payload["attempt_id"])
            payload = children[payload["attempt_id"]]
        if payload["state"] == "failed" and payload.get("diagnosis", {}).get("retryable"):
            candidates[payload["attempt_id"]] = payload
    new_batch = str(uuid4())
    for payload in candidates.values():
        retry_attempt(payload["attempt_id"], batch_id=new_batch)
    return batch_summary(new_batch)
