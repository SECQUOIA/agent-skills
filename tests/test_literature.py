# Run full PDF suite: uv run --with pymupdf4llm==1.28.2 --with pyyaml==6.0.2 python -B -m unittest discover -s tests -p test_literature.py -v
# Standard unittest discovery (without pymupdf) runs LitCoreTests cleanly.

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

try:
    import pymupdf
except ImportError:
    pymupdf = None  # type: ignore[assignment]

HAS_PYMUPDF4LLM = importlib.util.find_spec("pymupdf4llm") is not None


def _has_tessdata() -> bool:
    if pymupdf is None:
        return False
    try:
        return bool(pymupdf.get_tessdata())
    except RuntimeError:
        return False


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "literature" / "scripts" / "lit.py"
SPEC = importlib.util.spec_from_file_location("lit_tool", SCRIPT)
assert SPEC and SPEC.loader
lit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lit)


class SourceServer:
    def __init__(self, pdf: bytes = b""):
        self.pdf = pdf
        source = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/fake.pdf":
                    body = b"<html><body>landing page</body></html>" + b" " * 1200
                    content_type = "application/pdf"
                elif self.path == "/html":
                    body = b"<!doctype html><html><body>landing page</body></html>" + b" " * 1200
                    content_type = "text/html; charset=utf-8"
                elif self.path == "/xhtml":
                    body = b"\xef\xbb\xbf  <?xml version=\"1.0\"?><html><body>landing page</body></html>" + b" " * 1200
                    content_type = "application/xhtml+xml"
                elif self.path == "/fulltext-html":
                    body = (b"<!doctype html><html><head><style>hidden-style</style></head>"
                            b"<body><h1>Verified documentation</h1><script>hidden-script</script>"
                            + b"<p>Valid lower bounds &amp; feasible upper bounds require care.</p>" * 25
                            + b"<table><tr><td>Version</td><td>10.0</td></tr></table></body></html>")
                    content_type = "text/html; charset=utf-8"
                elif self.path == "/fulltext-jats":
                    body = (b'<?xml version="1.0"?><article><front><article-title>Verified article</article-title>'
                            b"<contrib><name><surname>Doe</surname><given-names>Jane</given-names></name></contrib></front>"
                            b"<body><sec><title>Results</title>"
                            + b"<p>A concrete result with explicit assumptions and a valid certificate.</p>" * 25
                            + b"</sec></body><back><ref>Primary reference</ref></back></article>")
                    content_type = "application/xml"
                elif self.path == "/metadata-jats":
                    body = b"<article><front><article-title>Metadata only</article-title></front></article>" + b" " * 1200
                    content_type = "application/xml"
                elif self.path == "/mislabelled":
                    body = source.pdf
                    content_type = "text/html"
                elif self.path == "/artifact":
                    body = b"artifact data\n" * 100
                    content_type = "application/octet-stream"
                elif self.path == "/text.txt":
                    body = b"References [1] Smith 2020.\n" * 50
                    content_type = "text/plain"
                elif self.path == "/change.patch":
                    body = b"diff --git a/Bounds.cpp b/Bounds.cpp\n+    return missing_bound;\n" * 25
                    content_type = "text/plain; charset=utf-8"
                elif self.path == "/zero.pdf":
                    body = b""
                    content_type = "application/pdf"
                else:
                    body = source.pdf
                    content_type = "application/pdf"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __exit__(self, *_args: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class LocalServer:
    def __init__(self, handler: type[BaseHTTPRequestHandler]):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __exit__(self, *_args: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class LitTests(unittest.TestCase):
    def test_xml_detection_preserves_office_archive_type(self) -> None:
        self.assertEqual(lit.source_extension(b"<article/>", "application/xml; charset=utf-8"), "xml")
        self.assertEqual(lit.source_extension(b"PK\x03\x04", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"), "xlsx")

    def setUp(self) -> None:
        self._loopback_patch = mock.patch.dict(
            os.environ,
            {
                "LIT_ALLOW_LOOPBACK_FETCH": "1",
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            },
        )
        self._loopback_patch.start()
        self.addCleanup(self._loopback_patch.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["init", str(self.project)]), 0)
        self.kb = self.project / "literature"

    @property
    def pdf(self) -> Path:
        if pymupdf is None or not HAS_PYMUPDF4LLM:
            self.skipTest("requires the PDF extraction dependencies")
        path = self.root / "source.pdf"
        if path.exists():
            return path
        document = pymupdf.open()
        for page_number in (1, 2):
            page = document.new_page()
            page.insert_text((72, 72), f"Page {page_number} has a concrete result: {page_number * 10}.")
        document.save(path)
        document.close()
        return path

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_jsonl(self, name: str, records: list[dict[str, object]]) -> Path:
        path = self.root / name
        path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        return path

    def ingest(self, candidates: list[dict[str, object]], decisions: list[dict[str, object]] | None = None) -> tuple[int, list[dict[str, object]]]:
        if decisions is None:
            decisions = [{"id": item["id"], "accept": True, "reason": "Needed by this project."} for item in candidates]
        candidate_path = self.write_jsonl("candidates.jsonl", candidates)
        decision_path = self.write_jsonl("decisions.jsonl", decisions)
        results = self.root / "results.jsonl"
        results.unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            status = lit.main([
                "ingest", "--kb", str(self.kb), "--candidates", str(candidate_path),
                "--decisions", str(decision_path), "--results", str(results),
            ])
        records = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()]
        return status, records

    def packages(self) -> list[Path]:
        return sorted(path for path in (self.kb / "papers").iterdir() if path.is_dir())

    def test_explicit_text_extracts_patch_url(self) -> None:
        with SourceServer() as server:
            status, results = self.ingest([{
                "id": "R-N001", "title": "Bound correction", "authors": "Doe, Jane",
                "year": 2026, "oa_url": server + "/change.patch", "fulltext_format": "text",
            }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        original = (package / "original.txt").read_text()
        self.assertIn("+    return missing_bound;", original)
        self.assertIn("+    return missing_bound;", (package / "fulltext.md").read_text())
        self.assertEqual(results[0]["fulltext"], "text")
        self.assertEqual(lit.frontmatter(package / "paper.md")["status"], "unread")

    @unittest.skipUnless(HAS_PYMUPDF4LLM and _has_tessdata(), "local Tesseract data unavailable")
    def test_scanned_pdf_ocr_promotion_preserves_original(self) -> None:
        text_doc = pymupdf.open()
        page = text_doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 550, 750),
                            "Bounds require feasibility and a certificate.\n" * 20, fontsize=14)
        raster = page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")
        scan = pymupdf.open()
        scan.new_page().insert_image(page.rect, stream=raster)
        scan_bytes = scan.tobytes()
        scan.close()
        text_doc.close()
        with SourceServer(scan_bytes) as server:
            candidate = {"id": "R-N001", "title": "Scanned foundation", "authors": "Doe, Jane",
                         "year": 1991, "oa_url": server + "/scan.pdf"}
            status, results = self.ingest([candidate])
            self.assertEqual(status, 0)
            self.assertEqual(results[0]["fulltext"], "none")
            candidate.update(id="R-N002", slug=results[0]["slug"], ocr=True)
            status, results = self.ingest([candidate])
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        package = self.packages()[0]
        self.assertEqual((package / "original.pdf").read_bytes(), scan_bytes)
        self.assertIn("certificate", (package / "fulltext.md").read_text().lower())
        metadata = lit.frontmatter(package / "paper.md")
        self.assertEqual(metadata["status"], "unread")
        self.assertIn("Tesseract OCR", metadata["extraction_note"])

    def assert_failed_retrieval(self, path: str, note_fragment: str) -> None:
        with SourceServer() as server:
            status, results = self.ingest([{
                "id": "R-N001", "title": "Claimed PDF", "authors": "Doe, Jane",
                "year": 2024, "oa_url": server + path,
            }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["access"], "none")
        self.assertIn(note_fragment, data["retrieval_note"])
        self.assertEqual([item.name for item in package.iterdir()], ["paper.md"])
        self.assertFalse((self.kb / ".staging").exists())
        self.assertEqual(results[0]["access"], "none")

    def test_pdf_claimed_html_creates_complete_unretrieved_package(self) -> None:
        self.assert_failed_retrieval("/fake.pdf", "HTML body")

    def test_zero_byte_download_creates_complete_unretrieved_package(self) -> None:
        self.assert_failed_retrieval("/zero.pdf", "smaller than 1 KiB")

    def test_html_without_pdf_suffix_is_rejected(self) -> None:
        self.assert_failed_retrieval("/html", "rejected HTML body")

    def test_xhtml_with_xml_prolog_is_rejected(self) -> None:
        self.assert_failed_retrieval("/xhtml", "rejected HTML body")

    def test_explicit_fulltext_html_promotes_and_preserves_original(self) -> None:
        with SourceServer() as server:
            candidate = {"id": "R-N001", "title": "Verified documentation", "type": "software",
                         "oa_url": server + "/fulltext-html"}
            status, _ = self.ingest([candidate])
            self.assertEqual(status, 0)
            package = self.packages()[0]
            self.assertEqual(lit.frontmatter(package / "paper.md")["access"], "none")
            status, _ = self.ingest([{**candidate, "id": "R-N002", "slug": package.name,
                                      "fulltext_format": "html"}])
        self.assertEqual(status, 0)
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual((data["access"], data["fulltext"], data["status"]), ("open", "text", "unread"))
        original = (package / "original.html").read_text()
        extracted = (package / "fulltext.md").read_text()
        self.assertIn("hidden-script", original)
        self.assertNotIn("hidden-script", extracted)
        self.assertNotIn("hidden-style", extracted)
        self.assertIn("# Verified documentation", extracted)
        self.assertIn("bounds & feasible", extracted)
        self.assertIn("Version | 10.0", extracted)
        self.assertNotIn("retrieval_note", data)
        self.assertIn("one logical page", data["extraction_note"])

    def test_explicit_html_does_not_accept_html_masquerading_as_pdf(self) -> None:
        with SourceServer() as server:
            status, _ = self.ingest([{"id": "R-N001", "title": "PDF required",
                                      "oa_url": server + "/fake.pdf", "fulltext_format": "html"}])
        self.assertEqual(status, 0)
        data = lit.frontmatter(self.packages()[0] / "paper.md")
        self.assertEqual(data["access"], "none")
        self.assertIn("non-PDF body where PDF was expected", data["retrieval_note"])

    def test_explicit_jats_extracts_article_body_and_preserves_xml(self) -> None:
        with SourceServer() as server:
            status, _ = self.ingest([{"id": "R-N001", "title": "Verified article",
                                      "oa_url": server + "/fulltext-jats", "fulltext_format": "jats"}])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual((data["access"], data["fulltext"], data["status"]), ("open", "text", "unread"))
        self.assertTrue((package / "original.xml").is_file())
        extracted = (package / "fulltext.md").read_text()
        self.assertIn("<!-- page 1 -->", extracted)
        self.assertIn("A concrete result", extracted)
        self.assertIn("Doe Jane", extracted)
        self.assertIn("Primary reference", extracted)
        self.assertNotIn("retrieval_note", data)

    def test_jats_metadata_without_body_stays_unread_without_fulltext(self) -> None:
        with SourceServer() as server:
            status, _ = self.ingest([{"id": "R-N001", "title": "Metadata only",
                                      "oa_url": server + "/metadata-jats", "fulltext_format": "jats"}])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual((data["fulltext"], data["status"]), ("none", "unread"))
        self.assertIn("nonempty body", data["retrieval_note"])
        self.assertTrue((package / "original.xml").is_file())
        self.assertFalse((package / "fulltext.md").exists())

    def test_pdf_magic_beats_html_content_type(self) -> None:
        with SourceServer(self.pdf.read_bytes()) as server:
            status, _ = self.ingest([
                {"id": "R-N001", "title": "Mislabelled PDF", "oa_url": server + "/mislabelled"}
            ])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["access"], "open")
        self.assertEqual(data["fulltext"], "pymupdf4llm")
        self.assertTrue((package / "original.pdf").is_file())

    def test_non_web_oa_url_is_rejected_without_copying(self) -> None:
        status, _ = self.ingest([{"id": "R-N001", "title": "Local URL", "oa_url": (self.root / "local.pdf").as_uri()}])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        self.assertEqual(lit.frontmatter(package / "paper.md")["retrieval_note"], "unsupported URL scheme")
        self.assertEqual([item.name for item in package.iterdir()], ["paper.md"])

    def test_invalid_url_is_a_retrieval_failure(self) -> None:
        status, _ = self.ingest([{"id": "R-N001", "title": "Invalid URL", "oa_url": "http://["}])
        self.assertEqual(status, 0)
        self.assertEqual(lit.frontmatter(self.packages()[0] / "paper.md")["retrieval_note"], "invalid URL")

    def test_non_pdf_download_is_kept_as_an_artifact(self) -> None:
        with SourceServer() as server:
            status, _ = self.ingest([{"id": "R-N001", "title": "Artifact", "oa_url": server + "/artifact"}])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["access"], "open")
        self.assertEqual(data["fulltext"], "none")
        self.assertEqual(data["retrieval_note"], "non-PDF body (application/octet-stream); no text extracted")
        self.assertEqual(len(list(package.glob("original.*"))), 1)

    def test_empty_bibliographic_fields_are_valid(self) -> None:
        status, _ = self.ingest([{"id": "R-N001", "title": "Minimal Standard", "type": "standard"}])
        self.assertEqual(status, 0)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        self.assertIn("KB_CHECK=ok", stdout.getvalue())
        self.assertIn(" — Minimal Standard.\n", (self.kb / "index.md").read_text(encoding="utf-8"))
        self.assertIn("Minimal Standard", (self.kb / "references.bib").read_text(encoding="utf-8"))

    def test_duplicate_bytes_and_existing_doi_do_not_create_packages(self) -> None:
        candidates = [
            {"id": "R-N001", "title": "First", "authors": "Jane Doe", "year": 2020, "doi": "10.1/same", "file": str(self.pdf)},
            {"id": "R-N002", "title": "Second", "authors": "John Roe", "year": 2021, "doi": "10.1/other", "file": str(self.pdf)},
            {"id": "R-N003", "title": "Third", "authors": "Max Poe", "year": 2022, "doi": "https://doi.org/10.1/SAME.", "file": str(self.pdf)},
        ]
        status, results = self.ingest(candidates)
        self.assertEqual(status, 0)
        self.assertEqual(len(self.packages()), 1)
        self.assertEqual(results[0]["result"], "created")
        self.assertTrue(results[1]["result"].startswith("duplicate_source_of "))
        self.assertEqual(results[2]["result"], "already_in_kb")

    def test_pymupdf_timeout_falls_back_with_one_marker_per_page(self) -> None:
        with mock.patch.dict(os.environ, {"LIT_PYMUPDF_TIMEOUT": "0.01", "LIT_TEST_PYMUPDF_DELAY": "0.2"}):
            status, _ = self.ingest([{
                "id": "R-N001", "title": "Fallback", "authors": "Doe, Jane",
                "year": 2020, "file": str(self.pdf),
            }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["fulltext"], "pdftotext")
        self.assertIn("timeout after 0.01s; used pdftotext", data["extraction_note"])
        self.assertEqual(len(lit.PAGE_RE.findall((package / "fulltext.md").read_text(encoding="utf-8"))), 2)

    @unittest.skipUnless(pymupdf and HAS_PYMUPDF4LLM, "requires PDF extraction")
    def test_extracted_marker_shaped_text_is_neutralized(self) -> None:
        source = self.root / "marker.pdf"
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "First page")
        document.new_page().insert_text((72, 72), "Literal <!-- page 7 --> text")
        document.save(source)
        document.close()
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Marker Text", "authors": "Doe, Jane",
            "year": 2024, "file": str(source),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        fulltext = (package / "fulltext.md").read_text(encoding="utf-8")
        self.assertEqual(lit.PAGE_RE.findall(fulltext), ["1", "2"])
        self.assertIn("<!- - page 7 -->", fulltext)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        note = package / "paper.md"
        note.write_text(note.read_text(encoding="utf-8") + f"\n[[{package.name}]] p.7\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("p.7 exceeds 2 pages", stdout.getvalue())

    def test_check_rejects_bad_locator_and_bad_pdf_and_generates_files(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Checked", "authors": "Jane Doe",
            "year": 2020, "type": "journal article", "venue": "A & B",
            "doi": "10.1/check", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        self.assertIn("KB_CHECK=ok", stdout.getvalue())
        clean_index = (self.kb / "index.md").read_text(encoding="utf-8")
        clean_bib = (self.kb / "references.bib").read_text(encoding="utf-8")
        self.assertIn(f"[[{package.name}]]", clean_index)
        self.assertIn("@article", clean_bib)
        self.assertIn("title = {{Checked}}", clean_bib)
        self.assertIn(r"journal = {A \& B}", clean_bib)
        self.assertIn('\nslug: "', (package / "paper.md").read_text(encoding="utf-8"))

        note = package / "paper.md"
        note.write_text(note.read_text(encoding="utf-8") + f"\n[[{package.name}]] p.3\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("exceeds 2 pages", stdout.getvalue())
        self.assertEqual((self.kb / "index.md").read_text(encoding="utf-8"), clean_index)
        self.assertEqual((self.kb / "references.bib").read_text(encoding="utf-8"), clean_bib)

        note.write_text(note.read_text(encoding="utf-8").replace(f"[[{package.name}]] p.3", ""), encoding="utf-8")
        fulltext = package / "fulltext.md"
        valid_fulltext = fulltext.read_text(encoding="utf-8")
        fulltext.write_text(valid_fulltext.replace("<!-- page 2 -->", "<!-- page 3 -->"), encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("page markers are not consecutive", stdout.getvalue())
        self.assertEqual((self.kb / "index.md").read_text(encoding="utf-8"), clean_index)
        self.assertEqual((self.kb / "references.bib").read_text(encoding="utf-8"), clean_bib)
        fulltext.write_text(valid_fulltext, encoding="utf-8")

        original = package / "original.pdf"
        original.write_bytes(b"")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("original is empty", stdout.getvalue())
        self.assertIn("PDF signature is missing", stdout.getvalue())
        self.assertEqual((self.kb / "index.md").read_text(encoding="utf-8"), clean_index)
        self.assertEqual((self.kb / "references.bib").read_text(encoding="utf-8"), clean_bib)

        original.write_bytes(b"not a pdf")
        data = lit.frontmatter(note)
        data["source_sha256"] = hashlib.sha256(b"not a pdf").hexdigest()
        body = note.read_text(encoding="utf-8").split("---", 2)[2]
        note.write_text(f"---\n{lit.yaml_document(data)}\n---{body}", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("PDF signature is missing", stdout.getvalue())
        self.assertEqual((self.kb / "index.md").read_text(encoding="utf-8"), clean_index)
        self.assertEqual((self.kb / "references.bib").read_text(encoding="utf-8"), clean_bib)

    def test_promotion_preserves_identity_and_passes_check(self) -> None:
        status, results = self.ingest([{
            "id": "R-N001", "title": "Promoted Standard", "authors": "Doe, Jane",
            "year": 2024, "type": "standard", "doi": "10.1/promote",
            "arxiv": "2301.12345v2.",
        }])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        note = self.kb / "papers" / slug / "paper.md"
        note.write_text(note.read_text(encoding="utf-8") + "\nPrior note.\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            status, results = self.ingest([{"id": "R-N002", "slug": slug, "file": str(self.pdf)}])
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        self.assertIn(f"WARNING: {slug}: replacing existing note body", stderr.getvalue())
        self.assertIn("Prior note.", (self.kb / results[0]["previous_note"]).read_text())
        package = self.kb / "papers" / slug
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["access"], "user-supplied")
        self.assertNotEqual(data["fulltext"], "none")
        self.assertEqual(data["doi"], "10.1/promote")
        self.assertEqual(data["arxiv"], "2301.12345")
        self.assertEqual(len(list(package.glob("original.*"))), 1)
        self.assertFalse((self.kb / ".staging").exists())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)

    def test_oa_url_promotion_downloads_open_copy_and_passes_check(self) -> None:
        status, results = self.ingest([{
            "id": "R-N001", "title": "Metadata Only", "authors": "Doe, Jane",
            "year": 2024, "doi": "10.1/open-copy",
        }])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        with SourceServer(self.pdf.read_bytes()) as server:
            source_url = server + "/open.pdf"
            status, results = self.ingest([{
                "id": "R-N002", "slug": slug, "oa_url": source_url,
                "title": "Open Copy",
            }])
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        self.assertEqual(results[0]["slug"], slug)
        self.assertEqual(results[0]["access"], "open")
        self.assertEqual(results[0]["source_url"], source_url)
        expected_hash = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        self.assertEqual(results[0]["sha256"], expected_hash)
        data = lit.frontmatter(self.kb / "papers" / slug / "paper.md")
        self.assertEqual(data["slug"], slug)
        self.assertEqual(data["candidate_id"], "R-N002")
        self.assertEqual(data["title"], "Open Copy")
        self.assertEqual(data["doi"], "10.1/open-copy")
        self.assertEqual(data["access"], "open")
        self.assertNotEqual(data["fulltext"], "none")
        self.assertEqual(data["source_url"], source_url)
        self.assertEqual(data["source_sha256"], expected_hash)
        self.assertTrue(data["retrieved"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)

    def test_promotion_replaces_open_artifact_without_replace_flag(self) -> None:
        with SourceServer() as server:
            status, results = self.ingest([{
                "id": "R-N001", "title": "HTML-only Source",
                "oa_url": server + "/artifact",
            }])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        before = lit.frontmatter(self.kb / "papers" / slug / "paper.md")
        self.assertEqual(before["access"], "open")
        self.assertEqual(before["fulltext"], "none")

        source = self.root / "promotion.txt"
        source.write_text("A concrete result is 42.\n", encoding="utf-8")
        status, results = self.ingest([{
            "id": "R-N002", "slug": slug, "file": str(source),
        }])
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        data = lit.frontmatter(self.kb / "papers" / slug / "paper.md")
        self.assertEqual(data["access"], "user-supplied")
        self.assertEqual(data["fulltext"], "text")

    def test_promotion_of_extracted_text_requires_replace_true(self) -> None:
        source = self.root / "promotion.txt"
        source.write_text("A concrete result is 42.\n", encoding="utf-8")
        status, results = self.ingest([{
            "id": "R-N001", "title": "Extracted Source", "file": str(source),
        }])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        package = self.kb / "papers" / slug
        before = {path.name: path.read_bytes() for path in package.iterdir()}

        status, results = self.ingest([{
            "id": "R-N002", "slug": slug, "file": str(source),
        }])
        self.assertEqual(status, 1)
        self.assertEqual(results[0]["result"], "error")
        self.assertEqual(
            results[0]["reason"],
            'promotion target has extracted text; set "replace": true to replace it',
        )
        self.assertEqual({path.name: path.read_bytes() for path in package.iterdir()}, before)

        status, results = self.ingest([{
            "id": "R-N003", "slug": slug, "file": str(source), "replace": "true",
        }])
        self.assertEqual(status, 1)
        self.assertEqual(results[0]["result"], "error")
        self.assertEqual(
            results[0]["reason"],
            'promotion target has extracted text; set "replace": true to replace it',
        )
        self.assertEqual({path.name: path.read_bytes() for path in package.iterdir()}, before)

        status, results = self.ingest([{
            "id": "R-N004", "slug": slug, "file": str(source), "replace": True,
        }])
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        self.assertEqual(lit.frontmatter(package / "paper.md")["candidate_id"], "R-N004")

    def test_promotion_file_takes_precedence_over_oa_url(self) -> None:
        status, results = self.ingest([{"id": "R-N001", "title": "Metadata Only"}])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        source = self.root / "promotion.txt"
        source.write_text("A concrete result is 42.\n", encoding="utf-8")

        with mock.patch.object(lit, "fetch", side_effect=AssertionError("fetch should not be called")) as fetch_mock:
            status, results = self.ingest([{
                "id": "R-N002", "slug": slug, "file": str(source),
                "oa_url": "http://127.0.0.1:1/unreachable",
            }])
        fetch_mock.assert_not_called()
        self.assertEqual(status, 0)
        self.assertEqual(results[0]["result"], "promoted")
        self.assertEqual(results[0]["access"], "user-supplied")
        self.assertEqual(results[0]["source_url"], "")
        data = lit.frontmatter(self.kb / "papers" / slug / "paper.md")
        self.assertEqual(data["access"], "user-supplied")
        self.assertNotIn("source_url", data)

    def test_promotion_requires_file_or_oa_url(self) -> None:
        status, results = self.ingest([{"id": "R-N001", "title": "Metadata Only"}])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])

        status, results = self.ingest([{"id": "R-N002", "slug": slug}])
        self.assertEqual(status, 1)
        self.assertEqual(results[0]["result"], "error")
        self.assertEqual(results[0]["reason"], "promotion requires a file or oa_url")

    def test_failed_oa_url_promotion_preserves_existing_package(self) -> None:
        status, results = self.ingest([{"id": "R-N001", "title": "Metadata Only"}])
        self.assertEqual(status, 0)
        slug = str(results[0]["slug"])
        package = self.kb / "papers" / slug
        note = package / "paper.md"
        note.write_text(note.read_text(encoding="utf-8") + "\nPrior note.\n", encoding="utf-8")
        before = {path.name: path.read_bytes() for path in package.iterdir()}

        with SourceServer() as server:
            status, results = self.ingest([{
                "id": "R-N002", "slug": slug, "oa_url": server + "/html",
            }])
        self.assertEqual(status, 1)
        self.assertEqual(results[0]["result"], "error")
        self.assertEqual(results[0]["slug"], slug)
        self.assertEqual(results[0]["reason"], "rejected HTML body")
        self.assertEqual({path.name: path.read_bytes() for path in package.iterdir()}, before)
        self.assertFalse((self.kb / ".staging").exists())

    def test_ambiguous_components_and_identifier_replacement(self) -> None:
        lane = self.write_jsonl("lane.jsonl", [
            {"doi": "10.2/one", "arxiv": "2401.12345v1"},
            {"doi": "10.2/two", "arxiv": "2401.12345"},
            {"doi": "10.2/two", "arxiv": "2402.54321"},
        ])
        out = self.root / "dedup.jsonl"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(lit.main(["dedup", "--kb", str(self.kb), "--prefix", "D",
                                       "--out", str(out), str(lane)]), 0)
        rows = lit.read_jsonl(out)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(set(row["identifier_conflict"]) == {"doi", "arxiv"} for row in rows))
        self.assertEqual(self.ingest(rows)[0], 1)
        self.assertEqual(self.packages(), [])
        _, results = self.ingest([{"id": "a", "doi": "10.2/one", "arxiv": "2401.12345", "title": "Old"}])
        slug = results[0]["slug"]
        note = self.kb / "papers" / slug / "paper.md"
        note.write_bytes(note.read_bytes() + b"Human note\r\n")
        original = note.read_bytes()
        source = self.root / "copy.txt"
        source.write_text("A result")
        update = {"id": "b", "file": str(source), "doi": "10.2/two", "arxiv": "2401.12345"}
        for extra in ({}, {"slug": slug}, {"slug": slug, "previous_identifiers": {"doi": "10.2/wrong"}}):
            self.assertEqual(self.ingest([{**update, **extra}])[0], 1)
            self.assertEqual(note.read_bytes(), original)
        update.update(slug=slug, previous_identifiers={"doi": "doi:10.2/ONE"})
        with mock.patch.object(lit.os, "fsync", side_effect=OSError("disk full")):
            self.assertEqual(self.ingest([update])[0], 1)
            self.assertEqual(note.read_bytes(), original)
        with contextlib.redirect_stderr(io.StringIO()):
            status, results = self.ingest([update])
        self.assertEqual(status, 0)
        self.assertEqual((self.kb / results[0]["previous_note"]).read_bytes(), original)
        self.assertNotIn(b"Human note", note.read_bytes())
        self.assertEqual(lit.frontmatter(note)["status"], "unread")
        self.assertEqual(lit.frontmatter(note)["doi"], "10.2/two")

    def test_git_ignore_checks_use_only_local_discovery_environment(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        foreign = {"GIT_DIR": "unrelated", "GIT_INDEX_FILE": "other-index",
                   "GIT_CONFIG_COUNT": "1", "UNRELATED_SETTING": "fixture"}
        with mock.patch.dict(os.environ, foreign), mock.patch.object(
            lit.subprocess, "run", wraps=subprocess.run
        ) as commands, contextlib.redirect_stdout(io.StringIO()):
            lit.ensure_git_ignored(self.kb, initialize=True)
            self.assertTrue(commands.called)
            for call in commands.call_args_list:
                env = call.kwargs["env"]
                self.assertFalse(set(env) & set(foreign))
                self.assertEqual(env["LC_ALL"], "C")
        with mock.patch.object(lit.subprocess, "run", side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(ValueError, "Git is required"):
                lit.ensure_git_ignored(self.kb)
            lit.ensure_git_ignored(self.root / "literature")

    def test_literal_ignore_paths_and_existing_kb_drift(self) -> None:
        repo = self.root / "repo"
        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        repo.mkdir()
        git("init", "-q")
        for name in ("trial[1]", "#batch", "!draft", "a*b?", "space here", "back\\slash"):
            with self.subTest(name=name), contextlib.redirect_stdout(io.StringIO()):
                project = repo / name
                project.mkdir()
                self.assertEqual(lit.main(["init", str(project)]), 0)
                kb = project / "literature"
                inbox = kb / "inbox" / "private.txt"
                inbox.write_text("fake")
                git("check-ignore", "--quiet", "--", str(inbox))
                self.assertEqual(git("ls-files", "--others", "--exclude-standard", "--", str(inbox)).stdout, b"")
        git("add", "-f", "--", str(inbox))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(kb)]), 1)
        kb = repo / "trial[1]" / "literature"
        (repo / ".gitignore").write_text("")
        args = ["ingest", "--kb", str(kb), "--candidates", str(self.write_jsonl("c", [{"id": "1"}])),
                "--decisions", str(self.write_jsonl("d", [{"id": "1", "accept": True, "reason": "test"}])),
                "--results", str(self.root / "res")]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(lit.main(args), 1)
            (repo / ".gitignore").unlink()
            (repo / ".gitignore").symlink_to(self.root / "other")
            self.assertEqual(lit.main(["init", str(repo)]), 1)
        self.assertFalse((repo / "literature").exists())
        self.assertFalse((self.root / "res").exists())

    def test_reject_partial_locators_and_markers_without_content(self) -> None:
        source = self.root / "example.txt"
        source.write_text("One page of evidence.")
        _, rows = self.ingest([{"id": "a", "title": "Example", "file": str(source)}])
        slug = rows[0]["slug"]
        ref = f"[[{slug}]]"
        package = self.kb / "papers" / slug
        note = package / "paper.md"
        run = self.kb / "runs" / "run.md"
        with contextlib.redirect_stdout(io.StringIO()):
            run.write_text(ref)
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
            run.write_text(ref + " p. 999")
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
            data = lit.frontmatter(note)
            data["status"] = "read"
            note.write_text(f"---\n{lit.yaml_document(data)}\n---\nResult {ref} p.1.")
            for token in ("p.1 - 999", "p.1-abc", "p.1.5", "p.1–", "p.X", "p.1- 4", "p.N"):
                run.write_text(f"{ref} {token}")
                self.assertEqual(lit.main(["check", str(self.kb)]), 1, token)
            run.write_text(ref + " p.1.")
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
            (package / "fulltext.md").write_text("<!-- page 1 -->\n")
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)

    def test_promotion_identifier_conflict_is_an_item_error(self) -> None:
        status, results = self.ingest([
            {"id": "R-N001", "title": "Target", "doi": "10.1/target"},
            {"id": "R-N002", "title": "Owner", "doi": "10.1/owner"},
        ])
        self.assertEqual(status, 0)
        target = self.kb / "papers" / str(results[0]["slug"])
        before = (target / "paper.md").read_text(encoding="utf-8")
        status, results = self.ingest([{
            "id": "R-N003", "slug": target.name, "file": str(self.pdf),
            "doi": "10.1/owner",
        }])
        self.assertEqual(status, 1)
        self.assertEqual(results[0]["result"], "error")
        self.assertIn("promotion doi is already owned by", str(results[0]["reason"]))
        self.assertEqual((target / "paper.md").read_text(encoding="utf-8"), before)
        self.assertEqual([item.name for item in target.iterdir()], ["paper.md"])
        self.assertFalse((self.kb / ".staging").exists())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)

    def test_check_errors_for_read_note_without_two_page_locators(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Sparse Note", "authors": "Doe, Jane",
            "year": 2024, "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        note = self.packages()[0] / "paper.md"
        data = lit.frontmatter(note)
        data["status"] = "read"
        note.write_text(
            f"---\n{lit.yaml_document(data)}\n---\n\nA sparse read note. [[{note.parent.name}]] p.1\n",
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn(
            f"ERROR: papers/{note.parent.name}/paper.md: status read requires locators on two distinct pages including one after p.1",
            stdout.getvalue(),
        )

    def test_one_page_text_package_with_p1_locator_passes_as_read(self) -> None:
        source = self.root / "source.txt"
        source.write_text("A concrete result is 42.\n", encoding="utf-8")
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Plain Text", "authors": "Doe, Jane",
            "year": 2024, "file": str(source),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        note = package / "paper.md"
        data = lit.frontmatter(note)
        self.assertEqual(data["fulltext"], "text")
        self.assertEqual(lit.PAGE_RE.findall((package / "fulltext.md").read_text(encoding="utf-8")), ["1"])
        data["status"] = "read"
        note.write_text(
            f"---\n{lit.yaml_document(data)}\n---\n\nThe result is 42 [[{package.name}]] p.1.\n",
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        self.assertIn("READ_UNCITED=1", stdout.getvalue())
        nested_run = self.kb / "runs" / "run-1" / "round-1.md"
        nested_run.parent.mkdir()
        nested_run.write_text(f"Uses [[{package.name}]].\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        self.assertIn("READ_UNCITED=0", stdout.getvalue())

    def test_markdown_leading_bracket_is_extracted_as_text(self) -> None:
        source = self.root / "source.md"
        source.write_text("[![badge](x)](y)\n\nA result.\n", encoding="utf-8")
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Markdown", "file": str(source),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        self.assertEqual(lit.frontmatter(package / "paper.md")["fulltext"], "text")
        self.assertTrue((package / "original.md").is_file())

    def test_retrieved_text_does_not_keep_no_extraction_note(self) -> None:
        with SourceServer() as server:
            status, results = self.ingest([{
                "id": "R-N001", "title": "Retrieved Text", "oa_url": server + "/text.txt",
            }])
        self.assertEqual(status, 0)
        data = lit.frontmatter(self.packages()[0] / "paper.md")
        self.assertEqual(data["fulltext"], "text")
        self.assertNotIn("retrieval_note", data)
        self.assertEqual(results[0]["reason"], "Needed by this project.")

    def test_check_errors_for_read_without_fulltext(self) -> None:
        status, _ = self.ingest([{"id": "R-N001", "title": "Unavailable"}])
        self.assertEqual(status, 0)
        note = self.packages()[0] / "paper.md"
        data = lit.frontmatter(note)
        data["status"] = "read"
        note.write_text(f"---\n{lit.yaml_document(data)}\n---\n\nRead note.\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("status read requires full text", stdout.getvalue())

    def test_check_errors_when_read_note_keeps_unread_placeholder(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Placeholder", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        note = self.packages()[0] / "paper.md"
        data = lit.frontmatter(note)
        data["status"] = "read"
        body = note.read_text(encoding="utf-8").split("---", 2)[2]
        note.write_text(f"---\n{lit.yaml_document(data)}\n---{body}", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("still contains the unread placeholder", stdout.getvalue())

    def test_synthesis_page_citations_require_read_package(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Unread Source", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        self.assertEqual(lit.frontmatter(package / "paper.md")["status"], "unread")
        for folder in ("topics", "runs/run-1"):
            document = self.kb / folder / "synthesis.md"
            document.parent.mkdir(parents=True, exist_ok=True)
            for locator in ("p.1", "p.1-2"):
                with self.subTest(folder=folder, locator=locator):
                    document.write_text(f"Claim [[{package.name}]] {locator}.\n", encoding="utf-8")
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        self.assertEqual(lit.main(["check", str(self.kb)]), 1)
                    self.assertIn(
                        f"ERROR: {folder}/synthesis.md: [[{package.name}]] page citation requires status read",
                        stdout.getvalue(),
                    )
            document.unlink()

    def test_unread_paper_note_allows_own_page_citations(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Notes In Progress", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        note = self.packages()[0] / "paper.md"
        self.assertEqual(lit.frontmatter(note)["status"], "unread")
        note.write_text(
            note.read_text(encoding="utf-8") + f"\nResult [[{note.parent.name}]] p.1; range [[{note.parent.name}]] p.1-2.\n",
            encoding="utf-8",
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)

    def test_synthesis_allows_bare_reference_to_unread_package(self) -> None:
        status, _ = self.ingest([{"id": "R-N001", "title": "Bibliographic Inclusion"}])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        self.assertEqual(lit.frontmatter(package / "paper.md")["status"], "unread")
        for folder in ("topics", "runs/run-1"):
            document = self.kb / folder / "synthesis.md"
            document.parent.mkdir(parents=True, exist_ok=True)
            document.write_text(f"Relevant work: [[{package.name}]].\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)

    def test_page_ranges_validate_both_endpoints_and_order(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Ranges", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        slug = self.packages()[0].name
        note = self.packages()[0] / "paper.md"
        data = lit.frontmatter(note)
        data["status"] = "read"
        note.write_text(
            f"---\n{lit.yaml_document(data)}\n---\n\nResults [[{slug}]] p.1 and [[{slug}]] p.2.\n",
            encoding="utf-8",
        )
        topic = self.kb / "topics" / "ranges.md"
        topic.write_text(f"Valid [[{slug}]] p.1-2.\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        topic.write_text(f"Also valid [[{slug}]] p.1—2**\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        topic.write_text(f"Prose [[{slug}]] p.1—the author argues this.\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        topic.write_text(f"Reversed [[{slug}]] p.2-1.\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("is not an increasing page range", stdout.getvalue())
        topic.write_text(f"Outside [[{slug}]] p.1-3.\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("p.1-3 exceeds 2 pages", stdout.getvalue())
        topic.write_text(f"Malformed [[{slug}]] p.1-2x.\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("has a malformed page range", stdout.getvalue())
        topic.write_text(f"Malformed [[{slug}]] p.x-2.\n", encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 1)
        self.assertIn("has a malformed page range", stdout.getvalue())

    def test_ingest_rerun_skips_completed_results(self) -> None:
        candidates = [{"id": "R-N001", "title": "Idempotent"}]
        candidate_path = self.write_jsonl("rerun-candidates.jsonl", candidates)
        decision_path = self.write_jsonl(
            "rerun-decisions.jsonl",
            [{"id": "R-N001", "accept": True, "reason": "Needed."}],
        )
        results = self.root / "rerun-results.jsonl"
        argv = [
            "ingest", "--kb", str(self.kb), "--candidates", str(candidate_path),
            "--decisions", str(decision_path), "--results", str(results),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(argv), 0)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(lit.main(argv), 0)
        self.assertIn("R-N001 skipped (already in results)", output.getvalue())
        self.assertEqual(len(self.packages()), 1)
        self.assertEqual(len(results.read_text(encoding="utf-8").splitlines()), 1)

    def test_get_uses_key_retries_and_paces_same_host(self) -> None:
        calls: list[tuple[float, str | None]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                calls.append((time.monotonic(), self.headers.get("x-api-key")))
                if len(calls) == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "0.05")
                    self.end_headers()
                    return
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        key = "temporary-test-key"
        key_file = self.root / "test-s2.key"
        key_file.write_text(key, encoding="utf-8")
        url = f"http://127.0.0.1:{server.server_address[1]}/api"
        stderr = io.StringIO()
        environment = {
            "HOME": str(self.root), "LIT_S2_KEY_FILE": str(key_file),
            "LIT_TEST_S2_HOST": "127.0.0.1", "LIT_TEST_GET_INTERVAL": "0.15",
        }
        try:
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(stderr):
                self.assertEqual(lit.main(["get", url, "--out", str(self.root / "one.json")]), 0)
                self.assertEqual(lit.main(["get", url, "--out", str(self.root / "two.json")]), 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self.assertEqual([value for _, value in calls], [key, key, key])
        self.assertTrue(all(right[0] - left[0] >= 0.12 for left, right in zip(calls, calls[1:])))
        self.assertNotIn(key, stderr.getvalue())
        self.assertEqual((self.root / "one.json").read_bytes(), b"ok")

    def test_get_confines_key_and_succeeds_keyless(self) -> None:
        seen_keys: list[str | None] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen_keys.append(self.headers.get("x-api-key"))
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        key_file = self.root / "fake.key"
        key_file.write_text("temporary-test-key", encoding="utf-8")
        with LocalServer(Handler) as server:
            environment = {
                "HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0",
                "LIT_TEST_ALLOWED_HOSTS": "127.0.0.1",
                "LIT_S2_KEY_FILE": str(key_file),
            }
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "non-s2")]), 0)
            environment = {
                "HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0",
                "LIT_TEST_S2_HOST": "127.0.0.1",
            }
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "keyless")]), 0)
            environment = {
                "HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0",
                "LIT_TEST_S2_HOST": "127.0.0.1",
                "LIT_S2_KEY_FILE": str(self.root / "missing.key"),
            }
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "missing-key")]), 0)
            invalid_key = self.root / "invalid.key"
            invalid_key.write_bytes(b"\xff")
            environment["LIT_S2_KEY_FILE"] = str(invalid_key)
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "invalid-key")]), 0)
            environment["LIT_S2_KEY_FILE"] = str(self.root / "nul") + "\0"
            with mock.patch.object(lit.os, "environ", environment), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "nul-key")]), 0)
        self.assertEqual(seen_keys, [None, None, None, None, None])

    def test_get_terminal_429_publishes_cooldown(self) -> None:
        calls: list[float] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                calls.append(time.monotonic())
                if len(calls) <= 4:
                    self.send_response(429)
                    self.send_header("Retry-After", "0.05")
                    self.end_headers()
                    return
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        environment = {
            "HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0.15",
            "LIT_TEST_ALLOWED_HOSTS": "127.0.0.1",
        }
        with LocalServer(Handler) as server, mock.patch.dict(
            os.environ, environment, clear=True,
        ), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(lit.main(["get", server, "--out", str(self.root / "exhausted")]), 1)
            self.assertEqual(lit.main(["get", server, "--out", str(self.root / "after-cooldown")]), 0)
        self.assertEqual(len(calls), 5)
        self.assertGreaterEqual(calls[4] - calls[3], 0.04)

    def test_get_does_not_retry_404(self) -> None:
        requests = 0

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal requests
                requests += 1
                self.send_response(404)
                self.end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        stderr = io.StringIO()
        with LocalServer(Handler) as server, mock.patch.dict(
            os.environ, {"HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0", "LIT_TEST_ALLOWED_HOSTS": "127.0.0.1"}, clear=True,
        ), contextlib.redirect_stderr(stderr):
            self.assertEqual(lit.main(["get", server, "--out", str(self.root / "missing")]), 1)
        self.assertEqual(requests, 1)
        self.assertIn("GET 404 0 127.0.0.1", stderr.getvalue())

    def test_get_rejects_truncated_body(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", "20")
                self.end_headers()
                self.wfile.write(b"short")
                self.close_connection = True

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        stderr = io.StringIO()
        with LocalServer(Handler) as server, mock.patch.dict(
            os.environ, {"HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0", "LIT_TEST_ALLOWED_HOSTS": "127.0.0.1"}, clear=True,
        ), contextlib.redirect_stderr(stderr):
            self.assertEqual(lit.main(["get", server, "--out", str(self.root / "truncated")]), 1)
        self.assertIn("GET ERROR 0 127.0.0.1", stderr.getvalue())
        self.assertNotIn("GET 200", stderr.getvalue())

    def test_get_refuses_redirect_without_forwarding_key(self) -> None:
        target_keys: list[str | None] = []

        class TargetHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                target_keys.append(self.headers.get("x-api-key"))
                self.send_response(200)
                self.end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        with LocalServer(TargetHandler) as target:
            class RedirectHandler(BaseHTTPRequestHandler):
                def do_GET(self) -> None:
                    self.send_response(302)
                    self.send_header("Location", target)
                    self.end_headers()

                def log_message(self, _format: str, *_args: object) -> None:
                    pass

            key_file = self.root / "redirect.key"
            key_file.write_text("temporary-test-key", encoding="utf-8")
            stderr = io.StringIO()
            with LocalServer(RedirectHandler) as redirect, mock.patch.dict(os.environ, {
                "HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0",
                "LIT_TEST_S2_HOST": "127.0.0.1", "LIT_S2_KEY_FILE": str(key_file),
            }, clear=True), contextlib.redirect_stderr(stderr):
                self.assertEqual(lit.main(["get", redirect, "--out", str(self.root / "redirect")]), 1)
        self.assertEqual(target_keys, [])
        self.assertIn("GET 302 0 127.0.0.1", stderr.getvalue())

    def test_preview_warning_requires_retrieved_fulltext(self) -> None:
        status, results = self.ingest([{
            "id": "R-N001", "title": "Unavailable Book", "type": "book",
        }])
        self.assertEqual(status, 0)
        unavailable_slug = str(results[0]["slug"])
        status, results = self.ingest([{
            "id": "R-N002", "title": "Short Book", "type": "book", "file": str(self.pdf),
        }])
        self.assertEqual(status, 0)
        short_slug = str(results[0]["slug"])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        self.assertNotIn(f"WARNING: {unavailable_slug}: possible preview or excerpt", stdout.getvalue())
        self.assertIn(f"WARNING: {short_slug}: possible preview or excerpt", stdout.getvalue())

    def test_both_pdf_extractors_failing_records_retrieval_note(self) -> None:
        with mock.patch.dict(os.environ, {
            "LIT_PYMUPDF_TIMEOUT": "0.01", "LIT_TEST_PYMUPDF_DELAY": "0.2",
        }), mock.patch.object(lit.shutil, "which", return_value=None):
            status, _ = self.ingest([{
                "id": "R-N001", "title": "No Extractor", "file": str(self.pdf),
            }])
        self.assertEqual(status, 0)
        data = lit.frontmatter(self.packages()[0] / "paper.md")
        self.assertEqual(data["fulltext"], "none")
        self.assertIn("pymupdf4llm failed", data["retrieval_note"])

    def test_pdf_with_txt_filename_keeps_pdf_handling(self) -> None:
        disguised = self.root / "source.txt"
        disguised.write_bytes(self.pdf.read_bytes())
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Disguised PDF", "file": str(disguised),
        }])
        self.assertEqual(status, 0)
        package = self.packages()[0]
        data = lit.frontmatter(package / "paper.md")
        self.assertEqual(data["fulltext"], "pymupdf4llm")
        self.assertTrue((package / "original.pdf").is_file())

    def test_init_updates_gitignore_and_outside_git_succeeds(self) -> None:
        repository = self.root / "repo"
        repository.mkdir()
        subprocess.run(["git", "init", "-q", str(repository)], check=True)
        (repository / ".gitignore").write_bytes(b"\xff\n")
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["init", str(repository)]), 0)
        self.assertEqual((repository / ".gitignore").read_bytes(), b"\xff\nliterature/\n")
        self.assertFalse((repository / "literature" / ".gitignore").exists())
        outside = self.root / "outside"
        outside.mkdir()
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["init", str(outside)]), 0)
        self.assertFalse((outside / ".gitignore").exists())

    def test_not_retrieved_index_includes_doi_and_url(self) -> None:
        status, _ = self.ingest([{
            "id": "R-N001", "title": "Missing", "doi": "10.1/missing",
            "url": "https://example.test/landing",
        }])
        self.assertEqual(status, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(self.kb)]), 0)
        index = (self.kb / "index.md").read_text(encoding="utf-8")
        self.assertIn("doi:10.1/missing", index)
        self.assertIn("https://example.test/landing", index)

    def test_slug_forms_fallbacks_and_collisions(self) -> None:
        occupied: set[str] = set()
        candidates = [
            {"authors": "Doe, Jane and Roe, John", "year": 2021, "title": "An (Odd) Title"},
            {"authors": "Jane Doe, John Roe", "year": 2022, "title": "A Second Title"},
            {"authors": "", "year": 2023, "title": "Fallback Author"},
            {"authors": "Jane Doe", "year": "", "title": "Missing Year"},
        ]
        slugs = [lit.make_slug(candidate, occupied) for candidate in candidates]
        collision = lit.make_slug(candidates[0], occupied)
        self.assertEqual(slugs[0], "doe2021-an-odd-title")
        self.assertEqual(slugs[1], "doe2022-a-second-title")
        self.assertEqual(slugs[2], "fallback2023-fallback-author")
        self.assertIn("0000", slugs[3])
        self.assertEqual(collision, slugs[0] + "-2")
        self.assertEqual(lit.mapped_type("conference article"), "proceedings")
        self.assertEqual(lit.normalize_arxiv("2301.12345v2."), "2301.12345")
        for slug in slugs + [collision]:
            self.assertRegex(slug, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

    def test_dedup_exact_identifiers_title_flags_and_kb_match(self) -> None:
        _, seed_results = self.ingest([{
            "id": "SEED-N001", "title": "Known Work", "authors": "Seed Author",
            "year": 2019, "doi": "10.1/known",
        }])
        seed_slug = seed_results[0]["slug"]
        lane = self.write_jsonl("lane.jsonl", [
            {"title": "Exact", "doi": "doi:10.1/X.", "lane": "one", "url": "https://one", "oa_url": "https://oa-one", "relevance": "short"},
            {"title": "Exact Variant", "doi": "https://doi.org/10.1/x", "lane": "two", "url": "https://two", "oa_url": "https://oa-two", "relevance": "a much longer relevance line"},
            {"title": "Title Only", "doi": "10.1/a", "lane": "three"},
            {"title": "Title Only", "doi": "10.1/b", "lane": "four"},
            {"title": "Known Work", "lane": "five"},
        ])
        output = self.root / "deduped.jsonl"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main([
                "dedup", "--kb", str(self.kb), "--prefix", "R1", "--out", str(output), str(lane),
            ]), 0)
        records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([item["id"] for item in records], ["R1-N001", "R1-N002", "R1-N003", "R1-N004"])
        self.assertEqual(records[0]["lanes"], ["one", "two"])
        self.assertEqual(records[0]["urls"], ["https://one", "https://two"])
        self.assertEqual(records[0]["oa_urls"], ["https://oa-one", "https://oa-two"])
        self.assertEqual(records[0]["relevance"], "a much longer relevance line")
        self.assertEqual(records[1]["possible_duplicate_of"], ["R1-N003"])
        self.assertEqual(records[2]["possible_duplicate_of"], ["R1-N002"])
        self.assertEqual(records[3]["in_kb"], seed_slug)


class LitCoreTests(unittest.TestCase):
    """Core lit.py contract and hardening tests that run without pymupdf4llm."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()

    def test_contact_email_resolution_and_user_agent(self) -> None:
        seen_agents: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen_agents.append(self.headers.get("User-Agent", ""))
                body = b"{}"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        email_file = self.root / ".config" / "lit" / "contact-email"
        email_file.parent.mkdir(parents=True)

        with LocalServer(Handler) as server:
            # 1. No email configured -> neutral User-Agent without any hardcoded address.
            env = {
                "HOME": str(self.root),
                "LIT_TEST_GET_INTERVAL": "0",
                "LIT_TEST_ALLOWED_HOSTS": "127.0.0.1",
            }
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "u1.json")]), 0)

            # 2. Installed ~/.config/lit/contact-email -> included in mailto.
            email_file.write_text("alice@example.edu\n", encoding="utf-8")
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "u2.json")]), 0)

            # 3. LIT_CONTACT_EMAIL env var overrides file.
            env_override = dict(env, LIT_CONTACT_EMAIL="bob@example.org")
            with mock.patch.dict(os.environ, env_override, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "u3.json")]), 0)

            # 4. Invalid file content falls back cleanly to neutral User-Agent.
            email_file.write_text("not-an-email\n", encoding="utf-8")
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lit.main(["get", server, "--out", str(self.root / "u4.json")]), 0)

        self.assertEqual(
            seen_agents,
            [
                "SECQUOIA literature tool",
                "SECQUOIA literature tool (mailto:alice@example.edu)",
                "SECQUOIA literature tool (mailto:bob@example.org)",
                "SECQUOIA literature tool",
            ],
        )

    def test_get_enforces_scholarly_host_allowlist_and_https(self) -> None:
        env = {"HOME": str(self.root), "LIT_TEST_GET_INTERVAL": "0"}
        blocked_urls = (
            "https://example.com/api",
            "http://api.openalex.org/works",
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8080/secret",
        )
        for url in blocked_urls:
            with self.subTest(url=url):
                stderr = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(stderr):
                    self.assertEqual(lit.main(["get", url, "--out", str(self.root / "out.json")]), 1)
                self.assertIn("disallowed-host", stderr.getvalue())

    def test_fetch_blocks_nonpublic_ssrf_hosts_by_default(self) -> None:
        destination = self.root / "download.bin"
        blocked_urls = (
            "http://127.0.0.1:9999/paper.pdf",
            "http://localhost/paper.pdf",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal.pdf",
            "http://service.internal/paper.pdf",
        )
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}, clear=True):
            for url in blocked_urls:
                with self.subTest(url=url):
                    ok, meta = lit.fetch(url, destination)
                    self.assertFalse(ok)
                    self.assertIn("rejected non-public host", meta["note"])

    def test_core_init_dedup_ingest_check_without_pymupdf(self) -> None:
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["init", str(self.project)]), 0)
        kb = self.project / "literature"

        source_txt = self.root / "paper.txt"
        source_txt.write_text("Concrete theorem and numerical benchmark result.\n" * 10, encoding="utf-8")
        lane = self.root / "lane-1.jsonl"
        lane.write_text(
            json.dumps({
                "title": "Deterministic KB Paper",
                "authors": "Doe, Jane",
                "year": 2026,
                "doi": "10.1000/test-kb",
                "file": str(source_txt),
                "relevance": "Core reference",
                "lane": "methods",
            }) + "\n" + json.dumps({
                "title": "Paywalled Companion",
                "authors": "Roe, John",
                "year": 2025,
                "doi": "10.1000/paywalled",
                "relevance": "Important baseline",
                "lane": "methods",
            }) + "\n",
            encoding="utf-8",
        )
        candidates = self.root / "candidates.jsonl"
        decisions = self.root / "decisions.jsonl"
        results = self.root / "results.jsonl"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                lit.main(["dedup", "--kb", str(kb), "--prefix", "R1", "--out", str(candidates), str(lane)]),
                0,
            )
        cand_rows = [json.loads(line) for line in candidates.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(cand_rows), 2)
        decisions.write_text(
            "".join(json.dumps({"id": row["id"], "accept": True, "reason": "Relevant"}) + "\n" for row in cand_rows),
            encoding="utf-8",
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                lit.main([
                    "ingest", "--kb", str(kb), "--candidates", str(candidates),
                    "--decisions", str(decisions), "--results", str(results),
                ]),
                0,
            )
        res_rows = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()]
        text_slug = res_rows[0]["slug"]
        paywalled_slug = res_rows[1]["slug"]

        # Mark text package as read with a valid p.1 locator.
        note_path = kb / "papers" / text_slug / "paper.md"
        note_text = note_path.read_text(encoding="utf-8")
        note_text = note_text.replace('status: "unread"', 'status: "read"').replace("status: unread", "status: read")
        note_text = note_text.split("<!-- unread -->")[0] + f"Verified claim [[{text_slug}]] p.1.\n"
        note_path.write_text(note_text, encoding="utf-8")

        # Synthesis citing the read paper passes check, while citing unread page fails.
        topic = kb / "topics" / "summary.md"
        topic.write_text(f"Supported by [[{text_slug}]] p.1 and related to [[{paywalled_slug}]].\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(lit.main(["check", str(kb)]), 0)
        self.assertIn("KB_CHECK=ok", out.getvalue())
        self.assertTrue((kb / "index.md").is_file())
        self.assertTrue((kb / "references.bib").is_file())

        topic.write_text(f"Unsupported page claim [[{paywalled_slug}]] p.1.\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["check", str(kb)]), 1)

    def _init_kb(self) -> Path:
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main(["init", str(self.project)]), 0)
        return self.project / "literature"

    def test_kb_lock_timeout_leaves_kb_and_results_untouched(self) -> None:
        kb = self._init_kb()
        index_before = (kb / "index.md").read_bytes()
        bib_before = (kb / "references.bib").read_bytes()
        candidates = self.root / "candidates.jsonl"
        decisions = self.root / "decisions.jsonl"
        results = self.root / "results.jsonl"
        candidates.write_text(json.dumps({
            "id": "R1-N001", "title": "Locked Paper", "authors": "Doe, Jane", "year": 2026,
            "doi": "10.1000/locked", "relevance": "Core",
        }) + "\n", encoding="utf-8")
        decisions.write_text(json.dumps({"id": "R1-N001", "accept": True, "reason": "Keep"}) + "\n", encoding="utf-8")

        lock_path = kb / ".lock"
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(lit.main(["check", str(kb), "--lock-timeout", "0"]), 75)
            self.assertIn(f"KB_BUSY={kb}", err.getvalue())
            self.assertEqual((kb / "index.md").read_bytes(), index_before)
            self.assertEqual((kb / "references.bib").read_bytes(), bib_before)

            err2 = io.StringIO()
            with contextlib.redirect_stderr(err2):
                self.assertEqual(lit.main([
                    "ingest", "--kb", str(kb), "--candidates", str(candidates),
                    "--decisions", str(decisions), "--results", str(results), "--lock-timeout", "0",
                ]), 75)
            self.assertIn(f"KB_BUSY={kb}", err2.getvalue())
            self.assertFalse(results.exists())
            self.assertEqual([p for p in (kb / "papers").iterdir() if p.is_dir()], [])
            self.assertFalse((kb / ".staging").exists())
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def test_kb_lock_rejects_symlink_and_unsupported_flock_and_releases_on_error(self) -> None:
        kb = self._init_kb()
        target = self.root / "outside-lock"
        target.write_text("keep", encoding="utf-8")
        (kb / ".lock").symlink_to(target)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(lit.main(["check", str(kb)]), 1)
        self.assertIn("lock file", err.getvalue().lower())
        (kb / ".lock").unlink()

        err_nolck = io.StringIO()
        with mock.patch.object(lit.fcntl, "flock", side_effect=OSError(errno.ENOLCK, "no locks")), contextlib.redirect_stderr(err_nolck):
            self.assertEqual(lit.main(["check", str(kb)]), 1)
        self.assertIn("filesystem locking failed", err_nolck.getvalue())

        candidates = self.root / "c.jsonl"
        decisions = self.root / "d.jsonl"
        results = self.root / "r.jsonl"
        candidates.write_text(json.dumps({
            "id": "R1-N001", "title": "Boom Paper", "authors": "Doe, Jane", "year": 2026,
            "doi": "10.1000/boom", "relevance": "Core",
        }) + "\n", encoding="utf-8")
        decisions.write_text(json.dumps({"id": "R1-N001", "accept": True, "reason": "Keep"}) + "\n", encoding="utf-8")
        with mock.patch.object(lit, "build_package", side_effect=RuntimeError("injected")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lit.main([
                "ingest", "--kb", str(kb), "--candidates", str(candidates),
                "--decisions", str(decisions), "--results", str(results),
            ]), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(lit.main(["check", str(kb), "--lock-timeout", "0"]), 0)
        self.assertIn("KB_CHECK=ok", out.getvalue())

    def test_atomic_generate_derived_and_init_collision(self) -> None:
        kb = self._init_kb()
        original_index = (kb / "index.md").read_bytes()
        with mock.patch.object(lit.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                lit.generate_derived(kb, {})
        self.assertEqual((kb / "index.md").read_bytes(), original_index)
        self.assertEqual(list(kb.glob(".index.md.*")), [])

        outside = self.root / "outside-index.md"
        outside.write_text("untouched", encoding="utf-8")
        (kb / "index.md").unlink()
        (kb / "index.md").symlink_to(outside)
        with self.assertRaises(OSError):
            lit.generate_derived(kb, {})
        self.assertEqual(outside.read_text(encoding="utf-8"), "untouched")

        project2 = self.root / "project-race"
        project2.mkdir()
        real_rename = os.rename

        def racing_rename(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
            dst_path = Path(dst)
            dst_path.mkdir(exist_ok=True)
            (dst_path / "README.md").write_text("existing", encoding="utf-8")
            real_rename(src, dst)

        err = io.StringIO()
        with mock.patch.object(lit.os, "rename", side_effect=racing_rename), contextlib.redirect_stderr(err):
            self.assertEqual(lit.main(["init", str(project2)]), 1)
        self.assertIn("already exists", err.getvalue())
        self.assertEqual(list(project2.glob(".literature-init-*")), [])

    def test_concurrent_subprocess_ingests_and_check_serialize_cleanly(self) -> None:
        kb = self._init_kb()
        text_a = self.root / "a.txt"
        text_b = self.root / "b.txt"
        text_a.write_text("Unique body alpha for concurrent ingest test.\n" * 8, encoding="utf-8")
        text_b.write_text("Unique body beta for concurrent ingest test.\n" * 8, encoding="utf-8")

        def write_batch(name: str, rows: list[dict[str, object]]) -> tuple[Path, Path, Path]:
            c_path = self.root / f"{name}-c.jsonl"
            d_path = self.root / f"{name}-d.jsonl"
            r_path = self.root / f"{name}-r.jsonl"
            c_path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            d_path.write_text("".join(json.dumps({"id": r["id"], "accept": True, "reason": "Relevant"}) + "\n" for r in rows), encoding="utf-8")
            return c_path, d_path, r_path

        # Same DOI + colliding slug across two concurrent subprocesses.
        c1, d1, r1 = write_batch("b1", [
            {"id": "B1-N001", "title": "Shared DOI Paper", "authors": "Doe, Jane", "year": 2026, "doi": "10.1000/shared", "file": str(text_a), "relevance": "Core"},
            {"id": "B1-N002", "title": "Colliding Slug Paper", "authors": "Doe, Jane", "year": 2026, "doi": "10.1000/slug-a", "relevance": "Core"},
        ])
        c2, d2, r2 = write_batch("b2", [
            {"id": "B2-N001", "title": "Different Title Same DOI", "authors": "Smith, Bob", "year": 2026, "doi": "10.1000/shared", "file": str(text_b), "relevance": "Core"},
            {"id": "B2-N002", "title": "Colliding Slug Paper", "authors": "Doe, Jane", "year": 2026, "doi": "10.1000/slug-b", "relevance": "Core"},
        ])

        # Hold the lock briefly so both ingest subprocesses and a check subprocess contend simultaneously.
        lock_fd = os.open(kb / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        staging_entry = kb / ".staging" / "active-999"
        staging_entry.mkdir(parents=True)
        try:
            env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(self.root))
            p1 = subprocess.Popen(
                [sys.executable, "-B", str(SCRIPT), "ingest", "--kb", str(kb), "--candidates", str(c1), "--decisions", str(d1), "--results", str(r1), "--lock-timeout", "15"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            p2 = subprocess.Popen(
                [sys.executable, "-B", str(SCRIPT), "ingest", "--kb", str(kb), "--candidates", str(c2), "--decisions", str(d2), "--results", str(r2), "--lock-timeout", "15"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            p_check = subprocess.Popen(
                [sys.executable, "-B", str(SCRIPT), "check", str(kb), "--lock-timeout", "15"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            # Clear active staging before releasing the lock, mimicking a live ingest finishing.
            staging_entry.rmdir()
            (kb / ".staging").rmdir()
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

        out1, err1 = p1.communicate(timeout=30)
        out2, err2 = p2.communicate(timeout=30)
        out_c, err_c = p_check.communicate(timeout=30)
        self.assertEqual(p1.returncode, 0, f"p1 failed: {out1}\n{err1}")
        self.assertEqual(p2.returncode, 0, f"p2 failed: {out2}\n{err2}")
        self.assertEqual(p_check.returncode, 0, f"check failed: {out_c}\n{err_c}")
        self.assertIn("KB_CHECK=ok", out_c)

        rows1 = [json.loads(line) for line in r1.read_text(encoding="utf-8").splitlines()]
        rows2 = [json.loads(line) for line in r2.read_text(encoding="utf-8").splitlines()]
        shared_results = sorted([rows1[0]["result"], rows2[0]["result"]])
        self.assertEqual(shared_results, ["already_in_kb", "created"])
        slug_results = sorted([rows1[1]["result"], rows2[1]["result"]])
        self.assertEqual(slug_results, ["created", "created"])
        self.assertNotEqual(rows1[1]["slug"], rows2[1]["slug"])
        final_check = io.StringIO()
        with contextlib.redirect_stdout(final_check):
            self.assertEqual(lit.main(["check", str(kb)]), 0)
        self.assertIn("KB_CHECK=ok", final_check.getvalue())


if __name__ == "__main__":
    unittest.main()
