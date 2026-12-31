"""Import sintetici: firma, limiti, diagnosi, ricevute, storico e autorizzazione."""
import base64
import csv
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from werkzeug.datastructures import FileStorage

from app.import_errors import ERRORS, ImportProblem, classify_error
from app.parsers import invoice_input as inputs
from app.services import import_recovery_service as recovery, import_service
from app.services.import_history_service import history_page
from app.models import Document
from test_import_lifecycle import ImportTestCase, invoice


def setUpModule():
    global fixtures
    fixtures = tempfile.TemporaryDirectory(prefix="import-fixtures-")
    subprocess.run([inputs.find_openssl(), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=Synthetic invoice test", "-keyout", "key", "-out", "cert"],
                   cwd=fixtures.name, capture_output=True, check=True, timeout=20)


def tearDownModule():
    fixtures.cleanup()


def signed(data, fmt="DER", stream=False):
    command = [inputs.find_openssl(), "cms", "-sign", "-binary", "-nodetach",
               "-signer", "cert", "-inkey", "key", "-outform", fmt]
    if stream:
        command.append("-stream")
    return subprocess.run(command, cwd=fixtures.name, input=data, capture_output=True,
                          check=True, timeout=20).stdout


class InputDiagnosticsTests(unittest.TestCase):
    def test_bouncy_castle_valid_and_tampered(self):
        xml = invoice()
        for fmt in ("DER", "PEM"):
            self.assertEqual(inputs.verify_bouncy_castle(signed(xml, fmt), fmt), ("verified", xml))
        invalid = signed(xml).replace(b"Prova", b"Falsa", 1)
        self.assertEqual(inputs.verify_bouncy_castle(invalid, "DER"), ("not_verified", None))

    def test_all_signers_required_and_no_detached_content(self):
        xml = invoice()

        def run(*args):
            return subprocess.run([inputs.find_openssl(), *args], input=xml, cwd=fixtures.name,
                                  capture_output=True, check=True, timeout=20).stdout

        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=Second signer", "-keyout", "key2", "-out", "cert2")
        args = ("cms", "-sign", "-binary", "-outform", "DER", "-signer", "cert", "-inkey", "key",
                "-signer", "cert2", "-inkey", "key2")
        envelope = run(*args, "-nodetach")
        self.assertEqual(self.read(envelope)[0], xml)
        # In DER senza attributi non firmati l'ultimo byte appartiene alla seconda firma.
        damaged = envelope[:-1] + bytes([envelope[-1] ^ 1])
        for invalid in (damaged, run(*args)):
            self.problem("P7M_SIGNATURE_VERIFICATION_FAILED", self.read, invalid)

    def test_matching_content_required_and_openssl_optional(self):
        with patch.object(inputs, "verify_envelope", return_value=b"<a/>"), patch.object(
                inputs, "verify_bouncy_castle", return_value=("verified", b"<b/>")):
            data, _, problem = inputs.compare_envelope(b"data", "DER", "openssl")
            self.assertIsNone(data)
            self.assertEqual(problem.code, "P7M_SIGNATURE_VERIFICATION_FAILED")
        xml = invoice()
        content, facts = self.read_without_openssl(signed(xml))
        self.assertEqual(content, xml)
        self.assertEqual(facts["signature_checks"][0]["openssl_code"], "P7M_OPENSSL_MISSING")
        self.assertEqual(facts["method"], "bouncy-castle-cms")

    def test_java_failure_or_timeout_is_temporary(self):
        for exc in (FileNotFoundError(), subprocess.TimeoutExpired("java", 15)):
            with patch.object(inputs.subprocess, "run", side_effect=exc):
                self.assertEqual(inputs.verify_bouncy_castle(b"0", "DER"), ("unavailable", None))

    def read_without_openssl(self, data):
        path = Path(fixtures.name) / "missing.p7m"
        path.write_bytes(data)
        return inputs.read_document(path, openssl_bin=None)

    def problem(self, code, function, *args, **kwargs):
        with self.assertRaises(ImportProblem) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def read(self, data, name="file.p7m"):
        path = Path(fixtures.name) / name
        path.write_bytes(data)
        return inputs.read_document(path)

    def test_der_pem_base64_streaming_and_certificate_status(self):
        xml = b"<r><![CDATA[L'USO & COSTI <RETE>]]>" + b"x" * 19000 + b"</r>"
        for fmt, stream in (("DER", False), ("PEM", False), ("DER", True)):
            with self.subTest(fmt=fmt, stream=stream):
                envelope = signed(xml, fmt, stream)
                for content in (envelope, base64.b64encode(envelope) if fmt == "DER" else envelope):
                    actual, facts = self.read(content)
                    self.assertEqual(actual, xml)
                    self.assertEqual(facts["signature_status"], "verified")
                    self.assertEqual(facts["certificate_status"], "not_checked")

    def test_bad_signature_is_not_an_extraction_workaround(self):
        xml = invoice()
        envelope = signed(xml).replace(b"Prova", b"Falsa", 1)
        error = self.problem("P7M_SIGNATURE_VERIFICATION_FAILED", self.read, envelope)
        self.assertEqual(error.technical["signature_status"], "not_verified")
        self.assertNotIn("/", json.dumps(error.technical))

    def test_nested_envelopes_and_depth_limit(self):
        content = signed(signed(b"<r/>"))
        xml, facts = self.read(content)
        self.assertEqual(xml, b"<r/>")
        self.assertEqual(facts["envelope_depth"], 2)
        for _ in range(2):
            content = signed(content)
        self.problem("P7M_NESTING_LIMIT", self.read, content)

    def test_empty_truncated_invalid_base64_unsupported_and_limit(self):
        for data, code in ((b"", "FILE_EMPTY"), (signed(b"<r/>")[:-20], "FILE_TRUNCATED"),
                           (b"MII!!!!", "P7M_BASE64_INVALID"), (b"not an invoice", "FILE_UNSUPPORTED_FORMAT")):
            with self.subTest(code=code):
                self.problem(code, self.read, data)
        with patch.object(inputs, "MAX_FILE_BYTES", 4):
            self.problem("FILE_TOO_LARGE", self.read, b"<root/>", "large.xml")

    def test_xml_bom_encodings_and_wrong_extension(self):
        for content in (b"\xef\xbb\xbf<r/>", '<?xml version="1.0" encoding="UTF-16"?><r>è</r>'.encode("utf-16"),
                        '<?xml version="1.0" encoding="ISO-8859-1"?><r>è</r>'.encode("latin-1")):
            raw, facts = self.read(content, "wrong.dat")
            self.assertEqual(inputs.validate_xml(raw).tag, "r")
            self.assertEqual(facts["diagnostics"][0]["code"], "FILE_EXTENSION_MISMATCH")

    def test_xml_unsafe_malformed_namespace_and_version(self):
        self.problem("XML_UNSAFE", inputs.validate_xml, b'<!DOCTYPE r [<!ENTITY x SYSTEM "file:///private">]><r>&x;</r>')
        self.problem("XML_MALFORMED", inputs.validate_xml, b"<broken>")
        self.problem("XML_ENCODING_UNSUPPORTED", inputs.validate_xml, b'<?xml version="1.0" encoding="UNKNOWN-TEST"?><r/>')
        self.problem("XML_NAMESPACE_UNSUPPORTED", inputs.validate_invoice_root,
                     inputs.validate_xml(b'<FatturaElettronica xmlns="urn:unknown"/>'))
        self.problem("FATTURAPA_VERSION_UNSUPPORTED", inputs.validate_invoice_root,
                     inputs.validate_xml(b'<FatturaElettronica versione="FPR99"/>'))

    def test_openssl_missing_unexecutable_timeout_and_error_tokens(self):
        self.problem("P7M_OPENSSL_MISSING", inputs.verify_envelope, b"0", "DER", None)
        from app.parsers import fatturapa_parser
        path = Path(fixtures.name) / "missing-tool.p7m"
        path.write_bytes(signed(b"<r/>"))
        with patch.object(fatturapa_parser, "_find_openssl_bin", return_value=None):
            self.assertEqual(fatturapa_parser._extract_xml_from_p7m(path), b"<r/>")
        with patch.object(inputs.subprocess, "run", side_effect=PermissionError("/private/path")):
            self.problem("P7M_OPENSSL_NOT_EXECUTABLE", inputs.verify_envelope, b"0", "DER", "openssl")
        with patch.object(inputs.subprocess, "run", side_effect=subprocess.TimeoutExpired("openssl", 30)):
            self.problem("P7M_TIMEOUT", inputs.verify_envelope, b"0", "DER", "openssl")
        for stderr, code in (("bad signature /private/path", "P7M_SIGNATURE_VERIFICATION_FAILED"),
                             ("unsupported algorithm", "P7M_ALGORITHM_UNSUPPORTED"),
                             ("asn1 wrong tag", "P7M_MALFORMED"), ("no content", "P7M_CONTENT_MISSING"),
                             ("error reading", "P7M_CMS_UNRECOGNIZED"), ("unmapped", "P7M_EXTRACTION_FAILED")):
            error = inputs._openssl_problem(stderr)
            self.assertEqual(error.code, code)
            self.assertNotIn("/private", json.dumps(error.diagnosis()))

    def test_catalogue_and_exception_sanitization(self):
        for code, spec in ERRORS.items():
            self.assertTrue(spec.message and spec.action and spec.category and spec.stage, code)
        self.assertEqual(classify_error(TimeoutError()).code, "OPERATION_TIMEOUT")
        self.assertEqual(classify_error(ImportProblem("IMPORT_BUSY")).code, "IMPORT_BUSY")
        self.assertNotIn("secret", json.dumps(classify_error(AttributeError("secret")).diagnosis()))


class ImportDiagnosticsIntegrationTests(ImportTestCase):
    def test_operator_summary_and_open_files_follow_identical_reuploads(self):
        from app.services.import_history_service import open_imports
        client = self.app.test_client()
        xml = invoice()

        def upload_batch(name):
            return client.post("/import/run", data={"files": [
                (io.BytesIO(xml), name), (io.BytesIO(b"<broken>"), "invalido.xml")]},
                headers={"Accept": "application/json"}).get_json()

        first = upload_batch("prima.xml")
        second = upload_batch("copia.xml")
        self.assertEqual((first["imported"], second["skipped"], Document.query.count()), (1, 1, 1))
        self.assertIn("File non registrati: 1", second["operator_message"])
        self.assertEqual(len(open_imports()), 1)
        page = client.get("/import/history?outcome=open")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"File da gestire (1)", page.data)
        self.assertIn(second["batch_id"].encode(), page.data)
        self.assertNotIn(first["batch_id"].encode(), page.data)
        with patch.object(import_service, "parse_invoice_xml", side_effect=TimeoutError):
            import_service.run_import_files([self.upload(invoice(("B/2",)), "altra.xml")])
        self.assertEqual(len(open_imports()), 2)
        import_service.run_import_files([self.upload(invoice(("B/2",)), "rinominata.xml")])
        self.assertEqual(len(open_imports()), 1)
        self.assertEqual(Document.query.count(), 2)

    @unittest.skipUnless(os.environ.get("HVA2L_TEST_FILE"), "Collaudo locale con originale esterno")
    def test_real_hva2l_preview(self):
        import hashlib
        from markupsafe import escape
        from app.services.invoice_preview import preview_invoice

        data = inputs.read_limited(os.environ["HVA2L_TEST_FILE"])
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "4ddca15c7f59700a44322f8ed38b8e2fa1bb66ce209c898722a45895dacc4cc7")
        client = self.app.test_client()
        client.get("/import/run")
        with client.session_transaction() as browser:
            token = browser["import_csrf"]
        response = client.post("/import/preview", data={
            "csrf_token": token, "invoice": (io.BytesIO(data), "HVA2L.p7m")})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(b"Esiti discordanti" in response.data)
        self.assertTrue(b"Bouncy Castle" in response.data)
        checks = []
        docs = preview_invoice(data, checks)
        self.assertEqual(checks[0]["bouncy_castle_status"], "verified")
        self.assertEqual(checks[0]["openssl_status"], "not_verified")
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        for value in (doc["supplier"], doc["number"], doc["total"], doc["lines"][0][0]):
            self.assertTrue(value and value != "—" and escape(value).encode() in response.data)
        self.assertEqual(Document.query.count(), 0)

        self.assertEqual(self.run_file(data, "HVA2L.xml.p7m")["state"], "committed")
        self.assertEqual(self.run_file(data, "HVA2L.xml.p7m")["state"], "duplicate")
        self.assertEqual(Document.query.count(), 1)

    def test_bouncy_castle_accepts_despite_openssl_rejection(self):
        envelope = signed(invoice(("A/1", "A/2")))
        with patch.object(inputs, "verify_envelope", side_effect=ImportProblem("P7M_SIGNATURE_VERIFICATION_FAILED")):
            result = self.run_file(envelope, "test.p7m")
            self.assertEqual(result["state"], "committed")
            self.assertEqual(result["signature_checks"][0]["openssl_status"], "not_verified")
            self.assertEqual(self.run_file(envelope, "copy.p7m")["state"], "duplicate")
        self.assertEqual(Document.query.count(), 2)

    def test_openssl_alone_cannot_register(self):
        envelope = signed(invoice())
        with patch.object(inputs, "verify_bouncy_castle", return_value=("unavailable", None)):
            result = self.run_file(envelope, "test.p7m")
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["error_code"], "P7M_VALIDATOR_UNAVAILABLE")
            self.assertTrue(result["diagnosis"]["retryable"])
        with patch.object(inputs, "verify_bouncy_castle", return_value=("not_verified", None)):
            self.assertEqual(self.run_file(envelope, "test.p7m")["state"], "review")
        self.assertEqual(Document.query.count(), 0)

    def test_preview_is_read_only_and_escaped(self):
        client = self.app.test_client()
        self.assertIn(b"Apri anteprima", client.get("/import/run").data)
        with client.session_transaction() as browser:
            token = browser["import_csrf"]

        def preview(data, csrf=token):
            return client.post("/import/preview", data={
                "csrf_token": csrf, "invoice": (io.BytesIO(data), "test.p7m")})

        xml = invoice(("A/1", "A/2")).replace(b"Prova", b"&lt;script&gt;prova&lt;/script&gt;")
        self.assertEqual(preview(xml, "wrong").status_code, 403)
        page = preview(xml)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        for value in (b"A/1", b"A/2", b"122.00", b"&lt;script&gt;prova"):
            self.assertIn(value, page.data)
        self.assertEqual(preview(b"<!DOCTYPE r><r/>").status_code, 422)
        envelope = signed(xml)
        self.assertEqual(preview(envelope).status_code, 200)
        with patch.object(inputs, "verify_envelope", side_effect=ImportProblem("P7M_SIGNATURE_VERIFICATION_FAILED")):
            with patch.object(inputs, "verify_bouncy_castle", return_value=("verified", xml)):
                page = preview(envelope)
                self.assertIn(b"Esiti discordanti", page.data)
                self.assertIn(b"A/2", page.data)
            with patch.object(inputs, "verify_bouncy_castle", return_value=("not_verified", None)):
                page = preview(envelope)
                self.assertEqual(page.status_code, 422)
                self.assertNotIn(b"A/2", page.data)
        with patch.object(inputs, "verify_bouncy_castle", return_value=("not_verified", None)):
            self.assertIn(b"Solo anteprima", preview(envelope).data)
        self.assertEqual(Document.query.count(), 0)

    def upload(self, content, name):
        return FileStorage(io.BytesIO(content), filename=name)

    def test_mixed_batch_counts_files_separately_from_bodies(self):
        files = [self.upload(invoice(("A/1", "A/2")), "good.xml"), self.upload(b"<broken>", "bad.xml"),
                 self.upload(b"<MetadatiInvioFile/>", "metadata.xml"), self.upload(b"data", "other.txt"),
                 self.upload(signed(invoice()).replace(b"Prova", b"Falsa", 1), "signature.p7m")]
        summary = import_service.run_import_files(files)
        self.assertEqual((summary["total_files"], summary["processed"], summary["imported"]), (5, 5, 2))
        self.assertEqual((summary["metadata_files"], summary["review_files"], summary["failed_files"]), (1, 1, 2))
        self.assertEqual(len(summary["file_results"]), 5)
        self.assertTrue(summary["reconciliation_ok"])
        reopened = recovery.batch_summary(summary["batch_id"])
        for key in ("total_files", "processed", "imported", "metadata_files", "review_files", "failed_files"):
            self.assertEqual(reopened[key], summary[key], key)
        review = next(row for row in summary["details"] if row["status"] == "review")
        self.assertEqual(review["error_type"], "P7M_SIGNATURE_VERIFICATION_FAILED")
        self.assertEqual(Document.query.count(), 2)
        self.assertNotIn("error_trace", json.dumps(summary))
        self.assertNotIn(str(self.root), json.dumps(summary["details"]))

    def test_receipt_survives_stop_and_shows_unprocessed_files(self):
        batch = str(uuid4())
        original = recovery.import_file
        calls = []
        def stop(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise SystemExit("simulated stop")
            return original(*args, **kwargs)
        with patch.object(recovery, "import_file", stop), self.assertRaises(SystemExit):
            import_service.run_import_files([self.upload(invoice((str(n),)), f"{n}.xml") for n in range(3)], batch_id=batch)
        summary = recovery.batch_summary(batch)
        self.assertEqual((summary["total_files"], summary["processed"], summary["unprocessed_files"]), (3, 1, 2))
        self.assertTrue(summary["reconciliation_ok"])
        self.assertFalse(recovery.summarize([], batch, received=1)["reconciliation_ok"])

    def test_retry_preserves_previous_error_and_is_idempotent(self):
        with patch.object(import_service, "parse_invoice_xml", side_effect=TimeoutError):
            first = self.run_file()
        self.assertEqual(first["error_code"], "OPERATION_TIMEOUT")
        result = recovery.retry_attempt(first["attempt_id"])
        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(recovery.retry_attempt(first["attempt_id"])["skipped"], 1)
        old = recovery.registry.load_attempt(first["attempt_id"])
        self.assertEqual((old["state"], old["error_code"]), ("failed", "OPERATION_TIMEOUT"))
        self.assertEqual(Document.query.count(), 1)

    def test_history_code_filter_and_authorized_original_retry(self):
        first = self.run_file(b"<broken>")
        client = self.app.test_client()
        original_url = "/import/original/" + first["attempt_id"]
        retry_url = "/import/retry/" + first["attempt_id"]
        self.assertEqual(client.get(original_url).status_code, 403)
        self.app.config["IMPORT_AUTHORIZER"] = lambda user, action, payload: True
        response = client.get(original_url)
        self.assertEqual(response.data, b"<broken>")
        response.close()
        self.assertEqual(client.post(retry_url).status_code, 403)
        client.get("/import/run")
        with client.session_transaction() as browser_session:
            token = browser_session["import_csrf"]
        self.assertEqual(client.post(retry_url, data={"csrf_token": token}).status_code, 302)
        groups, _ = history_page(error_code="XML_MALFORMED")
        self.assertTrue(groups)
        self.assertEqual(history_page(error_code="P7M_TIMEOUT")[0], [])
        page = client.get("/import/history?code=XML_MALFORMED")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(client.get("/import/history?code=unknown").status_code, 400)

    def test_filename_metadata_wrong_extension_and_csv_safety(self):
        summary = import_service.run_import_files([
            self.upload(invoice(), "=invoice.dat"), self.upload(b"<MetadatiInvioFile/>", "a.xml_METADATO.XML"),
            self.upload(invoice(("A/2",)), "invoice_metadato.xml")])
        self.assertEqual((summary["imported"], summary["metadata_files"]), (2, 1))
        self.assertTrue(any(d.get("error_type") == "FILE_EXTENSION_MISMATCH" for d in summary["details"]))
        with Path(summary["report_path"]).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(rows[0]["file_name"].startswith("'="))
        self.assertIn("action", rows[0])
        self.assertIn("parser_version", rows[0])

    def test_original_hash_and_size_limits(self):
        first = self.run_file()
        _, path = recovery.original_for_attempt(first["attempt_id"])
        path.write_bytes(b"modified")
        with self.assertRaises(recovery.ImportConflict):
            recovery.retry_attempt(first["attempt_id"])
        with patch.object(recovery, "MAX_FILE_BYTES", 8):
            summary = import_service.run_import_files([self.upload(invoice(), "large.xml")])
        self.assertEqual(summary["details"][0]["error_type"], "FILE_TOO_LARGE")

    def test_concurrent_batches_import_same_document_once(self):
        from concurrent.futures import ThreadPoolExecutor
        folder = self.root / "incoming"
        folder.mkdir()
        (folder / "invoice.xml").write_bytes(invoice())
        def worker():
            with self.app.app_context():
                return import_service.run_import(folder=str(folder))
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: worker(), range(2)))
        self.assertEqual(sum(r["imported"] for r in results), 1)
        self.assertEqual(sum(r["skipped"] for r in results), 1)
        self.assertEqual(Document.query.count(), 1)

    def test_offline_database_preserves_original_and_receipt(self):
        from sqlalchemy.exc import OperationalError
        error = OperationalError("private sql", {}, OSError(2003, "private address"))
        with patch.object(recovery.registry, "import_session", side_effect=error):
            summary = import_service.run_import_files([self.upload(invoice(), "offline.xml")])
        self.assertEqual(summary["total_files"], 1)
        self.assertEqual(summary["temporary_files"], 1)
        self.assertEqual(summary["details"][0]["error_type"], "DB_CONNECTION_FAILED")
        recovery.recover_imports()
        reopened = recovery.batch_summary(summary["batch_id"])
        self.assertEqual(reopened["total_files"], 1)
        payload, original = recovery.original_for_attempt(summary["attempts"][0])
        self.assertEqual(original.read_bytes(), invoice())
        self.assertEqual(payload["error_code"], "DB_CONNECTION_FAILED")
        self.assertEqual(recovery.retry_attempt(payload["attempt_id"])["imported"], 1)

    def test_temporary_retry_uses_latest_attempt_and_authorized_route(self):
        with patch.object(import_service, "parse_invoice_xml", side_effect=TimeoutError):
            first = import_service.run_import_files([self.upload(invoice(), "retry.xml")])
            second = recovery.retry_attempt(first["attempts"][0])
        self.assertEqual(second["temporary_files"], 1)
        self.app.config["IMPORT_AUTHORIZER"] = lambda user, action, payload: True
        client = self.app.test_client()
        page = client.get("/import/run?batch_id=" + first["batch_id"])
        self.assertIn(b"Riprova gli errori temporanei", page.data)
        with client.session_transaction() as browser_session:
            token = browser_session["import_csrf"]
        response = client.post("/import/retry-temporary/" + first["batch_id"], data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Document.query.count(), 1)
        self.assertEqual(recovery.registry.load_attempt(first["attempts"][0])["state"], "failed")
        self.assertEqual(recovery.registry.load_attempt(second["attempts"][0])["state"], "failed")
