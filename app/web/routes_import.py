"""
Route per la gestione dell'import FatturaPA XML.

Comprende:
- schermata di riepilogo/import (GET /import/run)
- esecuzione import via upload cartella (POST /import/run)
"""

from __future__ import annotations

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    jsonify,
    send_file,
    abort,
)
from pathlib import Path
from uuid import UUID, uuid4
import hmac
import secrets
from flask import current_app, g, session
from app.import_errors import ERRORS, ImportProblem
from app.repositories import import_log_repo as registry
from app.services.import_recovery_service import batch_summary, diagnostic_root

from app.services import run_import, run_import_files
import_bp = Blueprint("import", __name__)


def _wants_json_response() -> bool:
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = request.headers.get("Accept", "") or ""
    return "application/json" in accept.lower()


@import_bp.route("/run", methods=["GET", "POST"])
def run_view():
    """
    Schermata di esecuzione import.

    GET:
        mostra info sulla cartella import e l'ultimo riepilogo (se presente in sessione)
    POST:
        esegue l'import dai file caricati e mostra il riepilogo nella stessa pagina
    """
    from flask import session  # import locale per evitare problemi in contesti non-WSGI

    if request.method == "GET":
        session.setdefault("import_csrf", secrets.token_urlsafe(32))
        last_batch = request.args.get("batch_id") or session.get("last_import_batch")
        if last_batch:
            try:
                last_batch = str(UUID(last_batch))
            except ValueError:
                abort(400)
        last_summary = _with_links(batch_summary(last_batch)) if last_batch else None
        last_folder = session.get("last_import_folder")
        return render_template(
            "import/import_run.html",
            server_folder=last_folder or "",
            summary=last_summary,
            import_csrf=session["import_csrf"],
        )

    try:
        batch_id = str(UUID(request.form.get("batch_id"))) if request.form.get("batch_id") else str(uuid4())
    except ValueError:
        abort(400)
    session["last_import_batch"] = batch_id
    session.pop("last_import_summary", None)
    # POST: esecuzione import
    action = (request.form.get("import_action") or request.form.get("action") or "").strip()
    if action == "server_folder":
        server_folder = (request.form.get("server_folder") or "").strip()
        if not server_folder:
            flash("Inserisci un percorso server valido.", "warning")
            return redirect(url_for("import.run_view"))
        summary = run_import(folder=server_folder, batch_id=batch_id)
        session["last_import_batch"] = batch_id
        session["last_import_folder"] = server_folder
        if _wants_json_response():
            return jsonify(_with_links(summary))
        flash(summary["narrative"], "warning" if summary["errors"] else "info")
        return redirect(url_for("import.run_view"))

    files = request.files.getlist("files")
    if not files or not any(f.filename for f in files):
        flash("Seleziona una cartella con file XML/P7M da importare.", "warning")
        return redirect(url_for("import.run_view"))

    summary = run_import_files(files=files, batch_id=batch_id)

    # salvo in sessione per riuscire a rivederlo al reload
    session["last_import_batch"] = batch_id
    if _wants_json_response():
        return jsonify(_with_links(summary))

    flash(summary["narrative"], "warning" if summary["errors"] else "info")

    return redirect(url_for("import.run_view"))


@import_bp.get("/report")
def report_view():
    report_name = request.args.get("name", "")
    if report_name:
        if Path(report_name).name != report_name or not report_name.startswith("import_report_") or not report_name.endswith(".csv"):
            abort(404)
        candidate = (diagnostic_root() / "reports" / report_name).resolve()
        if not candidate.is_file() or candidate.parent != (diagnostic_root() / "reports").resolve():
            abort(404)
        return send_file(candidate, mimetype="text/csv", as_attachment=True, download_name=candidate.name)
    path_value = (request.args.get("path") or "").strip()
    if not path_value:
        abort(404)

    base_dir = Path(__file__).resolve().parents[2]
    report_dir = (diagnostic_root() / "reports").resolve()
    candidate = (base_dir / path_value).resolve()

    if not candidate.is_file():
        abort(404)
    legacy_reports = (base_dir / "import_debug" / "import_reports").resolve()
    if not any(candidate.is_relative_to(root) for root in (report_dir, legacy_reports)):
        abort(404)

    return send_file(candidate, mimetype="text/csv", as_attachment=False, download_name=candidate.name)


@import_bp.get("/status/<uuid:batch_id>")
def status_view(batch_id):
    return jsonify(_with_links(batch_summary(str(batch_id))))


@import_bp.get("/history")
def history_view():
    from datetime import date
    from app.services.import_history_service import history_page, open_imports
    if request.args.get("outcome") == "open":
        return render_template("import/history.html", open_files=open_imports())
    before = request.args.get("before", type=int)
    file_name = request.args.get("file", "").strip()
    outcome = request.args.get("outcome", "")
    error_code = request.args.get("code", "").strip()
    if error_code and error_code not in ERRORS:
        abort(400)
    if outcome not in {"", "problems", "warnings", "pending"}:
        abort(400)
    try:
        since = date.fromisoformat(request.args["since"]) if request.args.get("since") else None
        until = date.fromisoformat(request.args["until"]) if request.args.get("until") else None
    except ValueError:
        abort(400)
    if since and until and since > until:
        abort(400)
    entries, next_id = history_page(before, file_name, outcome, since, until, error_code=error_code)
    return render_template("import/history.html", entries=entries, file_name=file_name,
                           outcome=outcome, since=since, until=until, next_id=next_id,
                           error_code=error_code, error_codes=sorted(ERRORS))


def _authorized(action, payload):
    # Lo stub admin non costituisce un'autenticazione. L'app ospite deve autorizzare.
    authorizer = current_app.config.get("IMPORT_AUTHORIZER")
    return bool(callable(authorizer) and authorizer(getattr(g, "current_user", None), action, payload))


def _csrf_check():
    expected = session.get("import_csrf", "")
    if not expected or not hmac.compare_digest(expected.encode(), request.form.get("csrf_token", "").encode()):
        abort(403)


@import_bp.post("/preview")
def preview_view():
    from app.parsers.invoice_input import MAX_FILE_BYTES
    from app.services.invoice_preview import preview_invoice
    _csrf_check()
    upload = request.files.get("invoice")
    if not upload:
        abort(400)
    checks = []
    try:
        bodies = preview_invoice(upload.stream.read(MAX_FILE_BYTES + 1), checks)
        error = None
    except ImportProblem as exc:
        bodies, error = [], exc.message
    html = render_template("import/preview.html", bodies=bodies, checks=checks,
                           filename=upload.filename, error=error)
    return html, 422 if error else 200, {"Cache-Control": "no-store"}


@import_bp.get("/original/<uuid:attempt_id>")
def original_view(attempt_id):
    from app.services.import_recovery_service import original_for_attempt
    payload = registry.load_attempt(str(attempt_id))
    if not payload or not _authorized("original", payload):
        abort(403)
    try:
        payload, path = original_for_attempt(str(attempt_id))
    except (OSError, ValueError):
        abort(404)
    response = send_file(path, as_attachment=request.args.get("download") != "0",
                         mimetype="application/octet-stream", download_name=payload["file_name"])
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@import_bp.post("/retry/<uuid:attempt_id>")
def retry_view(attempt_id):
    from app.services.import_recovery_service import retry_attempt
    _csrf_check()
    payload = registry.load_attempt(str(attempt_id))
    if not payload or not _authorized("retry", payload):
        abort(403)
    try:
        summary = retry_attempt(str(attempt_id))
    except (OSError, ValueError, ImportProblem):
        flash("Il tentativo non è ripetibile: verificare originale, hash ed esito del commit.", "warning")
        return redirect(url_for("import.run_view", batch_id=payload["batch_id"]))
    session["last_import_batch"] = summary["batch_id"]
    return redirect(url_for("import.run_view", batch_id=summary["batch_id"]))


@import_bp.post("/retry-temporary/<uuid:batch_id>")
def retry_temporary_view(batch_id):
    from app.services.import_recovery_service import retry_temporary_errors
    _csrf_check()
    from app.extensions import db
    from sqlalchemy.orm import Session
    with Session(db.engine) as db_session:
        attempts = registry.batch_attempts(db_session, str(batch_id))
    if not attempts or not all(_authorized("retry", p) for p in attempts):
        abort(403)
    try:
        summary = retry_temporary_errors(str(batch_id))
    except (OSError, ValueError, ImportProblem):
        flash("Ripetizione interrotta: consultare gli esiti prima di riprovare.", "warning")
        return redirect(url_for("import.run_view", batch_id=batch_id))
    return redirect(url_for("import.run_view", batch_id=summary["batch_id"]))

def _with_links(summary):
    from app.services.import_history_service import present_summary
    payloads = {}
    summary.pop("folder", None)
    paths = summary.get("report_paths") or ([summary["report_path"]] if summary.get("report_path") else [])
    summary["report_paths"] = [Path(p).name for p in paths]
    summary.pop("report_path", None)
    for detail in summary.get("details", []):
        if detail.get("invoice_id"):
            detail["document_url"] = url_for("documents.detail_view", document_id=detail["invoice_id"])
        attempt = detail.get("attempt_id")
        if attempt:
            if attempt not in payloads:
                from sqlalchemy.exc import SQLAlchemyError
                try:
                    payloads[attempt] = registry.load_attempt(attempt)
                except SQLAlchemyError:
                    payloads[attempt] = {}
            payload = payloads[attempt]
            if payload.get("staged_path") and _authorized("original", payload):
                detail["original_url"] = url_for("import.original_view", attempt_id=attempt)
            if payload.get("staged_path") and payload.get("state") not in {"started", "not_processed", "reconcile"} and _authorized("retry", payload):
                detail["retry_url"] = url_for("import.retry_view", attempt_id=attempt)
                detail["csrf_token"] = session.get("import_csrf", "")
    if summary.get("temporary_files") and payloads and all(_authorized("retry", p) for p in payloads.values()):
        summary["retry_temporary_url"] = url_for("import.retry_temporary_view", batch_id=summary["batch_id"])
        summary["csrf_token"] = session.get("import_csrf", "")
    return present_summary(summary)
