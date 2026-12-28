"""Eseguire con python tests/test_cms_cdata.py dalla radice del progetto."""
import base64
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "parsers"))
import fatturapa_parser as parser


class CmsTests(unittest.TestCase):
    def test_preserve_cdata(self):
        xml = b"<r><Descrizione><![CDATA[PER L'USO DELLA RETE & A < B]]></Descrizione></r>"
        self.assertEqual(parser._clean_xml_bytes(xml), xml)

    def test_metadata(self):
        self.assertTrue(parser.is_sdi_metadata(Path("a.xml_metaDato.xml")))
        self.assertTrue(parser.is_sdi_metadata(SimpleNamespace(filename="b.p7m_METADATO.XML")))
        self.assertFalse(parser.is_sdi_metadata(Path("a.xml.p7m")))
        self.assertFalse(parser.is_sdi_metadata(Path("a.xml")))

    def test_no_binary_slicing(self):
        with patch.object(parser, "_find_openssl_bin", return_value=None):
            with self.assertRaises(parser.P7MExtractionError):
                parser._extract_xml_from_p7m(Path("missing.p7m"))

    def test_streaming_cms(self):
        with TemporaryDirectory() as tmp:
            def run(*args, data=None):
                return subprocess.run(["openssl", *args], cwd=tmp, input=data,
                                      check=True, capture_output=True).stdout
            run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=Test", "-keyout", "k", "-out", "c")
            xml = b"<r><![CDATA[L'USO & COSTI " + b"x" * 19000 + b"]]></r>"
            signed = run("cms", "-sign", "-keyid", "-stream", "-binary", "-nodetach",
                         "-signer", "c", "-inkey", "k", "-outform", "DER", data=xml)
            path = Path(tmp) / "test.p7m"
            for data in (signed, base64.b64encode(signed)):
                path.write_bytes(data)
                self.assertEqual(parser._extract_xml_from_p7m(path), xml)
            path.write_bytes(b"junk<?xml version='1.0'?><r/>")
            with self.assertRaises(parser.P7MExtractionError):
                parser._extract_xml_from_p7m(path)

    @unittest.skipUnless(os.getenv("P7M_DIR"), "Impostare P7M_DIR per il lotto reale")
    def test_batch(self):
        files = sorted(Path(os.environ["P7M_DIR"]).glob("*.p7m"))
        self.assertEqual(len(files), 4)
        for path in files:
            meta, = parser.import_metadata(path)
            dto, = parser.parse_invoice_xml(path)
            self.assertEqual(meta["identity"][-2], dto.invoice_number)
            self.assertTrue(dto.lines)
            print(path.name, dto.invoice_number, len(dto.lines), dto.total_gross_amount)


if __name__ == "__main__":
    unittest.main()
