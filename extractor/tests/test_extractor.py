#!/usr/bin/env python3
"""Tests for the repaired AGIOS atomic extractor (RC-2 fix).

Run from ~/workspace/github-apex-core:
    python3 -m unittest discover -s extractor/tests -v

Covers the task's five proofs:
  (a) stable IDs: same input twice -> identical IDs
  (b) cross-run dedup: second run over the same files emits 0 new atoms,
      plus a reproduction of the old RSOS doubling (RC-2 class)
  (c) PDF text actually extracted from a real / hand-built PDF
  (d) empty/failed files reported, not stored as atoms
  (e) the CLI works end-to-end
"""

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from extractor.extractor import (  # noqa: E402
    assess_quality,
    canonical_text,
    collect_paths,
    content_id,
    detect_atom_type,
    extract_file,
    load_checkpoint,
    run_extraction,
    split_into_chunks,
)
from extractor.pdf_text import (  # noqa: E402
    PdfEncryptedError,
    PdfError,
    extract_pdf_text,
)

HERE = Path(__file__).resolve().parent

# Hand-built minimal PDF, embedded as base64: the GitHub push path
# accepts UTF-8 text only, so the binary fixture cannot live in the
# repo. Decoded once at import into a temp file; the tests use the
# path exactly as before.
_MINIMAL_PDF_B64 = "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA2MTIgNzkyXSAvQ29udGVudHMgWzQgMCBSIDUgMCBSXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA2IDAgUiA+PiA+PiA+PgplbmRvYmoKNCAwIG9iago8PCAvTGVuZ3RoIDEwOCAvRmlsdGVyIC9GbGF0ZURlY29kZSA+PgpzdHJlYW0KeJxzClHQdzNUMDRSCElTMDcCIgOFkBQFDY/UnJx8hbSi/FyFkoxUBbecxJJUheKSotTEXD1NhZAsBdcQLqcQsA4DsI5oDccSkOLyfIWyzEQFTQUTAwWNEC+FxKKixEo9zVgFIBuoBwDBPB7YCmVuZHN0cmVhbQplbmRvYmoKNSAwIG9iago8PCAvTGVuZ3RoIDQ2ID4+CnN0cmVhbQpCVCA3MiA2ODAgVGQgKFBsYWluIHN0cmVhbSBsaW5lIHRocmVlLikgVGogRVQKZW5kc3RyZWFtCmVuZG9iago2IDAgb2JqCjw8IC9UeXBlIC9Gb250IC9TdWJ0eXBlIC9UeXBlMSAvQmFzZUZvbnQgL0hlbHZldGljYSA+PgplbmRvYmoKeHJlZgowIDcKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDExNSAwMDAwMCBuIAowMDAwMDAwMjQ5IDAwMDAwIG4gCjAwMDAwMDA0MjkgMDAwMDAgbiAKMDAwMDAwMDUyNCAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDcgL1Jvb3QgMSAwIFIgPj4Kc3RhcnR4cmVmCjU5NAolJUVPRgo="
_MINIMAL_PDF_TMP = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
_MINIMAL_PDF_TMP.write(base64.b64decode(_MINIMAL_PDF_B64))
_MINIMAL_PDF_TMP.close()
MINIMAL_PDF = Path(_MINIMAL_PDF_TMP.name)


def tearDownModule():
    try:
        MINIMAL_PDF.unlink()
    except OSError:
        pass

# A real PDF from the processed corpus (DRV/DBX work tree), used only if
# present on this machine; the hand-built fixture is the portable proof.
REAL_PDF = Path.home() / (
    "workspace/agios-drive-inventory/work/dropbox_l1/laneb.pdf"
)

SAMPLE_MD = """# Apex Router Notes

The router scores each atom and picks a bucket. Routing is the
core of the system and it must be deterministic.

## Scoring

Scores combine capability, performance, and risk. A high score
routes the atom to the engine that can use it best.
"""

SAMPLE_TXT = """First paragraph about the intake pipeline. It describes how
files arrive and are registered before extraction begins.

Second paragraph about atoms. Each atom is one idea, one claim,
or one procedure, stored with its source.
"""


def _write(tmp: Path, name: str, content) -> Path:
    p = tmp / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        p.write_text(content, encoding="utf-8")
    return p


def _legacy_rsos_mint_id() -> str:
    """The RSOS original's ID minting, reproduced verbatim in shape:
    ``atom_<uuid4 hex[:16]>`` — fresh random ID per atom, per run."""
    return "atom_" + uuid.uuid4().hex[:16]


class TestStableIds(unittest.TestCase):
    """(a) Stable IDs: same input twice gives identical IDs."""

    def test_content_id_is_deterministic(self):
        text = "The router scores each atom and picks a bucket."
        self.assertEqual(content_id(canonical_text(text)),
                         content_id(canonical_text(text)))
        self.assertEqual(content_id(canonical_text(text)),
                         "atom_" + hashlib.sha256(
                             canonical_text(text).encode()).hexdigest()[:16])

    def test_whitespace_variants_share_id(self):
        a = "Hello   world\n\nthis is  text."
        b = "Hello world this is text."
        self.assertEqual(content_id(canonical_text(a)),
                         content_id(canonical_text(b)))

    def test_different_text_different_id(self):
        self.assertNotEqual(content_id(canonical_text("alpha beta gamma delta")),
                            content_id(canonical_text("alpha beta gamma epsilon")))

    def test_same_file_twice_same_ids(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "notes.md", SAMPLE_MD)
            seen1: set = set()
            atoms1, status1, _ = extract_file(src, "run-1", seen1)
            self.assertEqual(status1, "ok")
            self.assertGreater(len(atoms1), 0)
            # Fresh seen-set, same file: IDs must be identical.
            seen2: set = set()
            atoms2, status2, _ = extract_file(src, "run-2", seen2)
            self.assertEqual([a["id"] for a in atoms1],
                             [a["id"] for a in atoms2])
            self.assertEqual(
                [a["content_hash"] for a in atoms1],
                [a["content_hash"] for a in atoms2],
            )


class TestCrossRunDedup(unittest.TestCase):
    """(b) Cross-run dedup: second run over the same files emits 0 new atoms."""

    def test_second_run_emits_zero_new_atoms(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            corpus = tmp / "corpus"
            corpus.mkdir()
            _write(corpus, "a.md", SAMPLE_MD)
            _write(corpus, "b.txt", SAMPLE_TXT)
            # NOTE: out + checkpoint live OUTSIDE the corpus dir on
            # purpose — they are .jsonl/.json, i.e. readable sources,
            # and scanning them as input would re-extract them.
            out = tmp / "atoms.jsonl"
            ckpt = tmp / "checkpoint.json"
            report1 = run_extraction([corpus], out, ckpt, run_id="run-1")
            self.assertGreater(report1["new_atoms"], 0)
            first_count = report1["new_atoms"]
            lines1 = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines1), first_count)
            ids1 = [json.loads(ln)["id"] for ln in lines1]
            self.assertEqual(len(ids1), len(set(ids1)))  # no dupes in run 1

            report2 = run_extraction([corpus], out, ckpt, run_id="run-2")
            self.assertEqual(report2["new_atoms"], 0)
            self.assertEqual(report2["files_skipped_unchanged"], 2)
            lines2 = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines2), first_count)  # file unchanged

            # Third run, checkpoint deleted but output kept: without the
            # checkpoint the extractor cannot know; it must re-emit.
            # (Documented limit — the checkpoint IS the dedup memory.)
            ckpt.unlink()
            report3 = run_extraction([corpus], out, ckpt, run_id="run-3")
            self.assertGreater(report3["new_atoms"], 0)

    def test_changed_file_re_extracts_only_new_atoms(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "notes.md", SAMPLE_MD)
            out = tmp / "atoms.jsonl"
            ckpt = tmp / "checkpoint.json"
            r1 = run_extraction([src], out, ckpt, run_id="run-1")
            n1 = r1["new_atoms"]
            # Append one genuinely new paragraph.
            src.write_text(SAMPLE_MD + "\n\nA brand new paragraph about "
                           "checkpoint behaviour and stable identity.\n",
                           encoding="utf-8")
            r2 = run_extraction([src], out, ckpt, run_id="run-2")
            self.assertEqual(r2["new_atoms"], 1)
            ids = [json.loads(ln)["id"]
                   for ln in out.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(ids), n1 + 1)
            self.assertEqual(len(ids), len(set(ids)))

    def test_legacy_rsos_minting_doubles(self):
        """Reproduce the RC-2 defect class with the old minting rule:
        dedupe within a run only + fresh UUIDs -> run 2 doubles the set
        (42,704 = 2 x 21,350 + 4 in the shipped RSOS library)."""
        chunks = [c for c, _ in split_into_chunks(
            "\n\n".join(
                "Section %d.\n\n%s\n\n%s" % (i, SAMPLE_MD, SAMPLE_TXT)
                for i in range(4)
            )
        )]
        self.assertGreater(len(chunks), 1)

        def legacy_run():
            seen_hashes = set()
            emitted = []
            for chunk in chunks:
                h = hashlib.sha256(chunk.encode()).hexdigest()
                if h in seen_hashes:
                    continue  # within-run dedup only — the RSOS behaviour
                seen_hashes.add(h)
                emitted.append({"id": _legacy_rsos_mint_id(), "hash": h})
            return emitted

        run1 = legacy_run()
        run2 = legacy_run()
        all_ids = [a["id"] for a in run1 + run2]
        self.assertEqual(len(all_ids), 2 * len(run1))  # doubled
        self.assertEqual(len(set(all_ids)), 2 * len(run1))  # all "distinct"
        # Same content hashes, twice as many IDs: that IS the 42,704.
        all_hashes = [a["hash"] for a in run1 + run2]
        self.assertEqual(len(set(all_hashes)), len(run1))

        # The repaired extractor, same fixture, same two runs: no doubling.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "notes.md", SAMPLE_MD + "\n\n" + SAMPLE_TXT)
            out = tmp / "atoms.jsonl"
            ckpt = tmp / "checkpoint.json"
            ra = run_extraction([src], out, ckpt, run_id="run-1")
            rb = run_extraction([src], out, ckpt, run_id="run-2")
            self.assertEqual(rb["new_atoms"], 0)
            total = len(out.read_text(encoding="utf-8").splitlines())
            self.assertEqual(total, ra["new_atoms"])


class TestPdfExtraction(unittest.TestCase):
    """(c) PDF text actually extracted from a real or hand-built PDF."""

    def test_handbuilt_pdf(self):
        data = MINIMAL_PDF.read_bytes()
        text, info = extract_pdf_text(data)
        self.assertIn("Hello from the Flate stream.", text)
        self.assertIn("Atom two via TJ array.", text)
        self.assertIn("Plain stream line three.", text)
        self.assertEqual(info.streams_total, 2)
        self.assertEqual(info.streams_decoded, 2)
        self.assertEqual(info.streams_failed, 0)

    def test_handbuilt_pdf_via_extractor(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            seen: set = set()
            atoms, status, detail = extract_file(MINIMAL_PDF, "run-1", seen)
            self.assertEqual(status, "ok")
            self.assertGreater(len(atoms), 0)
            joined = " ".join(a["content"] for a in atoms)
            self.assertIn("Hello from the Flate stream.", joined)
            self.assertIn("Plain stream line three.", joined)
            for a in atoms:
                self.assertNotIn("[PDF_DETECTED]", a["content"])

    @unittest.skipUnless(REAL_PDF.exists(), "real corpus PDF not present")
    def test_real_corpus_pdf(self):
        # laneb.pdf: 48 KB, 10 FlateDecode streams. The RSOS stub recorded
        # files like this as extracted with zero real content.
        text, info = extract_pdf_text(REAL_PDF.read_bytes())
        self.assertGreater(len(text.strip()), 100)
        self.assertGreater(info.streams_decoded, 0)
        self.assertEqual(info.streams_failed, 0)
        self.assertIn("lane", text.lower())

    def test_encrypted_pdf_is_an_error_not_an_atom(self):
        fake = (b"%PDF-1.4\n1 0 obj\n<< /Encrypt 2 0 R >>\nendobj\n"
                b"trailer\n<< /Encrypt 3 0 R >>\n")
        with self.assertRaises(PdfEncryptedError):
            extract_pdf_text(fake)

    def test_not_a_pdf_is_an_error(self):
        with self.assertRaises(PdfError):
            extract_pdf_text(b"this is not a pdf at all")


class TestFailedFiles(unittest.TestCase):
    """(d) Empty/failed files reported, not stored as atoms."""

    def test_empty_text_file(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "empty.txt", "")
            atoms, status, detail = extract_file(src, "run-1", set())
            self.assertEqual(atoms, [])
            self.assertEqual(status, "failed")
            self.assertEqual(detail["reason"], "no_extractable_text")

    def test_too_short_file(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "short.txt", "hi\n")
            atoms, status, _ = extract_file(src, "run-1", set())
            self.assertEqual(atoms, [])
            self.assertEqual(status, "failed")

    def test_unsupported_extension(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "blob.bin", b"\x00\x01\x02" * 100)
            atoms, status, detail = extract_file(src, "run-1", set())
            self.assertEqual(atoms, [])
            self.assertEqual(status, "failed")
            self.assertIn("unsupported_extension", detail["reason"])

    def test_image_only_pdf_reports_failed(self):
        # A structurally valid PDF with no text streams at all.
        pdf = (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\n"
               b"endobj\n2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\n"
               b"endobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "blank.pdf", pdf)
            atoms, status, detail = extract_file(src, "run-1", set())
            self.assertEqual(atoms, [])
            self.assertEqual(status, "failed")

    def test_corrupt_docx_reports_failed_not_error_atom(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "bad.docx", b"PK not a real docx")
            atoms, status, detail = extract_file(src, "run-1", set())
            self.assertEqual(atoms, [])
            self.assertEqual(status, "failed")
            self.assertIn("docx_error", detail["reason"])

    def test_run_report_counts_failures(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            _write(tmp, "good.txt", SAMPLE_TXT)
            _write(tmp, "empty.txt", "")
            _write(tmp, "blob.bin", b"\x00" * 10)
            out = tmp / "atoms.jsonl"
            ckpt = tmp / "checkpoint.json"
            report = run_extraction([tmp], out, ckpt, run_id="run-1")
            self.assertEqual(report["files_ok"], 1)
            self.assertEqual(report["files_failed"], 2)
            self.assertGreater(report["new_atoms"], 0)
            self.assertEqual(report["files"]["%s" % (tmp / "empty.txt")]["status"],
                             "failed")


class TestAtomContract(unittest.TestCase):
    def test_record_has_all_contract_fields(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "notes.md", SAMPLE_MD)
            atoms, _, _ = extract_file(src, "run-xyz", set())
            self.assertGreater(len(atoms), 0)
            for a in atoms:
                for field in ("id", "content", "content_hash", "atom_type",
                              "source_path", "source_sha256", "source_offset",
                              "run_id", "extracted_at", "quality"):
                    self.assertIn(field, a)
                self.assertTrue(a["id"].startswith("atom_"))
                self.assertEqual(len(a["id"]), len("atom_") + 16)
                self.assertEqual(a["content_hash"],
                                 hashlib.sha256(
                                     canonical_text(a["content"]).encode()
                                 ).hexdigest())
                self.assertEqual(a["run_id"], "run-xyz")
                self.assertIsInstance(a["source_offset"], int)
                self.assertIn(a["atom_type"],
                              {"CLAIM", "REQUIREMENT", "DECISION", "OBSERVATION",
                               "DEFINITION", "FORMULA", "HYPOTHESIS",
                               "ASSUMPTION", "PROCEDURE", "CORRECTION",
                               "EVENT", "SPECIFICATION", "text"})
                self.assertIn("defensive", a["quality"])
                self.assertIn("reason", a["quality"])

    def test_source_sha256_matches_file(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = _write(tmp, "notes.md", SAMPLE_MD)
            atoms, _, _ = extract_file(src, "run-1", set())
            self.assertEqual(atoms[0]["source_sha256"],
                             hashlib.sha256(src.read_bytes()).hexdigest())

    def test_quality_rule_flags_garbage_not_prose(self):
        # Normal prose/code: not defensive.
        self.assertFalse(assess_quality(SAMPLE_MD)[0])
        self.assertFalse(assess_quality(
            "def route(atom):\n    return score(atom) * 2  # plain code")[0])
        # Encoding garbage: defensive.
        self.assertTrue(assess_quality("\ufffd" * 30 + " some text here")[0])
        # Boilerplate: defensive.
        self.assertTrue(assess_quality("\n".join(["HEADER LINE"] * 8))[0])
        # Symbol soup: defensive.
        self.assertTrue(assess_quality("=" * 40 + " --- " + "#" * 40)[0])
        # Overlong: defensive.
        self.assertTrue(assess_quality("word " * 1500)[0])

    def test_atom_type_mapping_spot_checks(self):
        self.assertEqual(detect_atom_type(
            "The router must validate every input before scoring it. "
            "All atoms shall carry a source hash."), "REQUIREMENT")
        self.assertEqual(detect_atom_type(
            "A triad is defined as a group of three linked atoms that "
            "behave as one unit."), "DEFINITION")
        self.assertEqual(detect_atom_type(
            "Step 1 collect the files. Step 2 hash each file. "
            "Step 3 write the atoms to the library."), "PROCEDURE")
        self.assertEqual(detect_atom_type(
            "We decided to keep the core and license the modules, "
            "and the decision was approved."), "DECISION")
        self.assertEqual(detect_atom_type(
            "The router scores each atom and picks a bucket for it."), "text")

    def test_split_prefers_word_boundary(self):
        long_section = "word " * 600  # 3000 chars, no blank lines
        chunks = split_into_chunks(long_section)
        self.assertGreater(len(chunks), 1)
        for chunk, _ in chunks:
            self.assertFalse(chunk.endswith("wor"))  # never sliced mid-word
            self.assertLessEqual(len(chunk), 1800)

    def test_docx_real_extraction(self):
        # Minimal valid .docx: word/document.xml with <w:t> runs.
        doc_xml = ('<?xml version="1.0"?><w:document '
                   'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   '<w:body><w:p><w:r><w:t>Hello from the docx file, '
                   'with real extractable text inside it.</w:t></w:r></w:p>'
                   '</w:body></w:document>')
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            docx = tmp / "doc.docx"
            with zipfile.ZipFile(docx, "w") as z:
                z.writestr("word/document.xml", doc_xml)
            atoms, status, _ = extract_file(docx, "run-1", set())
            self.assertEqual(status, "ok")
            self.assertIn("Hello from the docx file", atoms[0]["content"])


class TestCli(unittest.TestCase):
    """(e) The CLI works end-to-end."""

    def test_cli_extract_twice(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            srcdir = tmp / "corpus"
            srcdir.mkdir()
            _write(srcdir, "a.md", SAMPLE_MD)
            _write(srcdir, "b.txt", SAMPLE_TXT)
            _write(srcdir, "empty.txt", "")
            (srcdir / "sub").mkdir()
            import shutil
            shutil.copy(MINIMAL_PDF, srcdir / "sub" / "m.pdf")
            out = tmp / "atoms.jsonl"
            ckpt = tmp / "checkpoint.json"
            report_path = tmp / "report.json"
            env = {"PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                   "PATH": "/usr/bin:/bin"}
            base = [sys.executable, "-m", "extractor", "extract",
                    str(srcdir), "--out", str(out),
                    "--checkpoint", str(ckpt), "--report", str(report_path)]
            r1 = subprocess.run(base, capture_output=True, text=True,
                                cwd=str(Path(__file__).resolve().parents[2]),
                                env={**env, "PATH": "/usr/bin:/bin:/usr/local/bin"})
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("new atoms:", r1.stdout)
            report1 = json.loads(report_path.read_text())
            self.assertGreater(report1["new_atoms"], 0)
            self.assertEqual(report1["files_failed"], 1)  # empty.txt
            n1 = len(out.read_text(encoding="utf-8").splitlines())

            r2 = subprocess.run(base, capture_output=True, text=True,
                                cwd=str(Path(__file__).resolve().parents[2]),
                                env={**env, "PATH": "/usr/bin:/bin:/usr/local/bin"})
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("new atoms: 0", r2.stdout)
            self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), n1)
            # The PDF atoms are in the output.
            blob = out.read_text(encoding="utf-8")
            self.assertIn("Hello from the Flate stream.", blob)

    def test_cli_missing_path_exits_nonzero(self):
        r = subprocess.run(
            [sys.executable, "-m", "extractor", "extract", "/no/such/path",
             "--out", "/tmp/x.jsonl", "--checkpoint", "/tmp/x.json"],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parents[2]))
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
