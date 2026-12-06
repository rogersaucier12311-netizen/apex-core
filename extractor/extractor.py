#!/usr/bin/env python3
"""AGIOS atomic extractor — repaired (RC-2 fix). Stdlib only.

Replaces the RSOS ``extract_atomic.py`` (package_20260521_103818).
See README.md for the full defect record and the atom contract.

What changed vs the RSOS original
---------------------------------
* IDs are content-addressed: ``atom_<sha256(canonical_text)[:16]>``.
  The RSOS original minted ``atom_<uuid4 hex[:16]>`` per atom, so a
  second run appended a full duplicate set (42,704 = 2 x 21,350 + 4).
* Dedup is within-run AND across runs: a JSON checkpoint persists the
  set of seen atom IDs (and per-file source hashes). A second run over
  the same input emits 0 new atoms. (Pattern taken from
  ``moto_extractor`` v6 — stable SHA-256 IDs + checkpoint — but moto
  checkpointed *file paths*; this checkpoints *atom IDs*, so a renamed
  or moved file still dedups, and a changed file re-extracts.)
* PDF handling is a real extractor (see :mod:`pdf_text`) instead of the
  RSOS ``"[PDF_DETECTED] ..."`` stub, which recorded 302 PDFs as
  extracted with zero real content.
* Extraction failures are reported, never stored: a file that yields
  zero atoms is status ``failed`` (or ``partial`` when some content was
  recovered), and no atom is ever minted from an error string. The
  RSOS ``read_docx``/``read_odt`` returned ``"[DOCX_EXTRACTION_ERROR]
  ..."`` *as content*, which then became atoms.
* The keyword defensive-flagging that flagged ~95% of RSOS atoms is
  replaced by a content-based quality rule (see :func:`assess_quality`).

What was kept from the RSOS original (it was sound)
---------------------------------------------------
* Text splitting at headings / paragraph boundaries, accumulating to a
  1800-char budget; overlong sections hard-split. (Change: hard splits
  now fall on a word boundary where one exists within the last 100
  chars, instead of slicing mid-word.)
* Plain-text reading with a UTF-8 -> UTF-8-SIG -> Latin-1 fallback.
* DOCX (``word/document.xml`` ``<w:t>`` nodes) and ODT
  (``content.xml`` ``<text:p>``) readers.
* ``clean_text`` normalisation (NULs out, CRLF -> LF, runs of spaces
  collapsed, 3+ newlines -> 2).

Atom contract (fixed — other V1 pieces build against this)
----------------------------------------------------------
* ``id``: ``"atom_" + sha256_hex(canonical_text)[:16]`` where
  ``canonical_text`` is the extracted text stripped with internal
  whitespace collapsed to single spaces. Identical text = identical id.
* Record fields: ``id, content, content_hash, atom_type, source_path,
  source_sha256, source_offset, run_id, extracted_at, quality,
  extractor_version, confidence``.
  ``content`` is the atom text as split (paragraph breaks preserved);
  ``content_hash`` is the full SHA-256 hex of ``canonical_text``.
* ``atom_type`` is one of handoff-core's 12 types
  (CLAIM, REQUIREMENT, DECISION, OBSERVATION, DEFINITION, FORMULA,
  HYPOTHESIS, ASSUMPTION, PROCEDURE, CORRECTION, EVENT, SPECIFICATION)
  where the content maps to one, else ``"text"``. See
  :func:`detect_atom_type` for the mapping. Divergence from
  handoff-core: handoff-core's ``intake.create_atom`` mints fresh
  random IDs (``atm_<uuid4>``) — the same RC-2 class of defect this
  module fixes. Its atom *types* are reused verbatim; its ID minting
  is deliberately NOT reused.
* ``source_offset`` is the character offset of the chunk within the
  cleaned full text of its source file, or ``null`` when not computable.
* ``quality`` is ``{"defensive": bool, "reason": str | null}``.
* ``extractor_version`` is the extractor version that minted this atom
  (``quality_gate.EXTRACTOR_VERSION``). The store indexes it, so one
  query lists every atom a bad version produced, for re-extraction
  (F5 follow-on).
* ``confidence`` is extraction-fidelity confidence in [0, 1] (see
  ``quality_gate.compute_confidence``: 1.0 on a clean read, lower when
  PDF streams failed to decode). Every atom passes the
  producer-boundary quality gate (``quality_gate.gate_atom``) before
  it is emitted; a record that fails the gate is quarantined
  (``quarantine.py``), never stored as an atom and never silently
  dropped.
"""

import argparse
import hashlib
import json
import re
import sys
import uuid
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

try:
    from extractor.pdf_text import (
        PdfEncryptedError,
        PdfError,
        extract_pdf_text,
    )
except ImportError:  # running as a plain script from inside extractor/
    from pdf_text import PdfEncryptedError, PdfError, extract_pdf_text

try:
    from extractor.quality_gate import (
        EXTRACTOR_VERSION,
        compute_confidence,
        gate_atom,
    )
    from extractor.quarantine import (
        QUARANTINE_FILENAME,
        quarantine_many,
    )
except ImportError:  # running as a plain script from inside extractor/
    from quality_gate import EXTRACTOR_VERSION, compute_confidence, gate_atom
    from quarantine import QUARANTINE_FILENAME, quarantine_many

__all__ = [
    "canonical_text",
    "content_id",
    "hash_text",
    "sha256_file",
    "clean_text",
    "split_into_chunks",
    "detect_atom_type",
    "assess_quality",
    "extract_file",
    "load_checkpoint",
    "save_checkpoint",
    "run_extraction",
    "EXTRACTOR_VERSION",
    "HANDOFF_ATOM_TYPES",
    "TEXT_EXTENSIONS",
    "BINARY_EXTENSIONS",
    "EXTRACTABLE_EXTENSIONS",
    "DEFERRED_EXTENSIONS",
    "MAX_CHUNK_CHARS",
    "MIN_ATOM_CHARS",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HANDOFF_ATOM_TYPES = frozenset(
    {
        "CLAIM",
        "REQUIREMENT",
        "DECISION",
        "OBSERVATION",
        "DEFINITION",
        "FORMULA",
        "HYPOTHESIS",
        "ASSUMPTION",
        "PROCEDURE",
        "CORRECTION",
        "EVENT",
        "SPECIFICATION",
    }
)

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
    ".csv",
    ".tsv",
    ".py",
    ".js",
    ".sh",
    ".yaml",
    ".yml",
    ".xml",
    ".html",
    ".htm",
}

# Formats extract_text() dispatches to a binary reader. Kept separate so
# the report can distinguish "text file" from "needed a parser".
BINARY_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".odt",
}

# Everything extract_text() can actually read. An earlier revision left
# pdf/docx/odt out of TEXT_EXTENSIONS while extract_text() branched to
# them anyway, so the documented set and the real set disagreed — and
# safe-run's intake allow-list (which does include them) was the only
# place the truth was written down. This is now the single set.
EXTRACTABLE_EXTENSIONS = TEXT_EXTENSIONS | BINARY_EXTENSIONS

# Recognised but not decoded here. `.zst` matters: four of the seventeen
# files in the corpus dump are zstd-compressed PDF bibles, and before
# this they were counted as `failed` with "unsupported_extension",
# which reads as corruption rather than "we did not implement this".
# They are reported as `skipped` with a reason instead, so the report
# never hides a whole source behind a failure count.
DEFERRED_EXTENSIONS = {
    ".zst": "zstd_compressed: decompress before extraction",
}

MAX_CHUNK_CHARS = 1800
MIN_ATOM_CHARS = 20  # kept from RSOS: chunks shorter than this are not atoms
MAX_ATOM_CHARS = 4000  # overlong atoms are quality-flagged, not dropped

CHECKPOINT_VERSION = 1


# ---------------------------------------------------------------------------
# Canonicalisation / IDs
# ---------------------------------------------------------------------------

def canonical_text(text: str) -> str:
    """Canonical form used for IDs and hashes: stripped, internal
    whitespace (including newlines) collapsed to single spaces."""
    return re.sub(r"\s+", " ", text).strip()


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def content_id(canonical: str) -> str:
    """Content-addressed atom ID. Identical text -> identical ID, always."""
    return "atom_" + hash_text(canonical)[:16]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def clean_text(text: str) -> str:
    """RSOS clean_text, unchanged: NULs out, CRLF -> LF, space runs
    collapsed, 3+ newlines -> 2, stripped."""
    text = text.replace("\x00", " ")
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Text splitting (RSOS rule, word-boundary hard split added)
# ---------------------------------------------------------------------------

def split_into_chunks(text: str, max_chars: int = MAX_CHUNK_CHARS):
    """Split cleaned text into atoms at paragraph/section boundaries.

    Rule: split on markdown headings and blank lines; accumulate sections
    into chunks up to ``max_chars``; a single section longer than
    ``max_chars`` is hard-split, preferring a word boundary within the
    last 100 characters of the cut point over a mid-word slice (RSOS
    sliced mid-word). Returns a list of ``(chunk, offset)`` pairs where
    ``offset`` is the chunk's character offset in ``text``.
    """
    sections = re.split(r"\n(?=#{1,6}\s+)|\n\n+", text)
    parts = []  # (chunk, offset)
    current = ""
    current_off = 0
    # Track offsets by searching forward from the last consumed position.
    search_from = 0

    def _offset_of(section: str) -> int:
        nonlocal search_from
        idx = text.find(section, search_from)
        if idx < 0:
            return search_from
        search_from = idx + len(section)
        return idx

    def _hard_split(section: str, base_off: int):
        out = []
        start = 0
        while len(section) - start > max_chars:
            cut = start + max_chars
            # Prefer a word boundary within the last 100 chars.
            window = section[max(start, cut - 100):cut]
            space = window.rfind(" ")
            if space > 0:
                cut = max(start, cut - 100) + space
            out.append((section[start:cut].strip(), base_off + start))
            start = cut
        tail = section[start:].strip()
        if tail:
            out.append((tail, base_off + start))
        return out

    for section in sections:
        section = section.strip()
        if not section:
            continue
        off = _offset_of(section)
        if len(current) + len(section) + 2 <= max_chars:
            if not current:
                current_off = off
            current = (current + "\n\n" + section).strip()
        else:
            if current:
                parts.append((current, current_off))
            if len(section) <= max_chars:
                current, current_off = section, off
            else:
                parts.extend(_hard_split(section, off))
                current = ""
    if current:
        parts.append((current, current_off))
    return parts


# ---------------------------------------------------------------------------
# Atom typing — map to handoff-core's 12 types where possible
# ---------------------------------------------------------------------------

_FORMULA_RE = re.compile(
    r"(=|\+|-|\*|/|∑|√|λ|→|≈|≤|≥|\b(equation|formula)\b)", re.IGNORECASE
)
_DEFINITION_RE = re.compile(
    r"\b(is defined as|means|refers to|is a|is an|is the|stands for)\b",
    re.IGNORECASE,
)
_PROCEDURE_RE = re.compile(
    r"(^\s*(step\s+\d+|\d+[.)]\s+\S)|^#{1,6}\s+step\b)", re.IGNORECASE | re.MULTILINE
)


def detect_atom_type(text: str) -> str:
    """Map chunk content onto handoff-core's 12 atom types.

    Conservative on purpose: only clear signals map to a typed atom;
    everything else is ``"text"``. This replaces the RSOS keyword
    classifier (``engine_atom`` / ``schema_atom`` / ...), whose labels
    exist nowhere in handoff-core and cannot be consumed by the store.
    """
    low = text.lower()
    if re.search(r"\b(corrected|correction|fix(ed|es)?|errata)\b", low) and re.search(
        r"\b(was|previously|incorrect|wrong)\b", low
    ):
        return "CORRECTION"
    if _PROCEDURE_RE.search(text) or low.startswith(("step 1", "1. ", "first, ")):
        return "PROCEDURE"
    if _FORMULA_RE.search(text) and re.search(r"[A-Za-z]\s*=", text):
        return "FORMULA"
    if _DEFINITION_RE.search(text[:200]) and len(text) < 600:
        return "DEFINITION"
    if re.search(r"\b(must|shall|required|requirement:?)\b", low):
        return "REQUIREMENT"
    if re.search(r"\b(decided|decision:?|we (will|choose|chose)|approved)\b", low):
        return "DECISION"
    if re.search(r"\b(observed|observation:?|measured|found that|results? show)\b", low):
        return "OBSERVATION"
    if re.search(r"\b(hypothesis|assume[sd]?|assumption:?|suppose|if .* then)\b", low):
        return "HYPOTHESIS" if "hypothes" in low else "ASSUMPTION"
    if re.search(r"\b(specification:?|spec:?|schema:?|field(s)?:)\b", low):
        return "SPECIFICATION"
    if re.search(r"\b(event|occurred|on \d{4}-\d{2}-\d{2}|happened)\b", low):
        return "EVENT"
    if re.search(r"\b(claim:?|assert:?|we believe|in our view)\b", low):
        return "CLAIM"
    return "text"


# ---------------------------------------------------------------------------
# Quality — content-based rule replacing RSOS keyword defensive-flagging
# ---------------------------------------------------------------------------

def assess_quality(content: str):
    """Return ``(defensive, reason)``.

    Rule (stated, deterministic, content-based — no keyword lists):
    an atom is defensive when it is
      * ``encoding_garbage`` — more than 2% U+FFFD replacement chars, or
        more than 5% control/non-printable characters; or
      * ``boilerplate`` — over half its lines are identical, or it is a
        single token repeated; or
      * ``overlong`` — longer than ``MAX_ATOM_CHARS`` characters after
        splitting (a split failure, not content); or
      * ``symbol_soup`` — fewer than 15% alphabetic characters (mostly
        digits/punctuation, e.g. a dumped table border or binary bleed).
    Ordinary prose, code, and lists pass: on normal text this flags
    ~0%, where the RSOS keyword rule flagged ~95%.
    """
    if not content:
        return True, "empty"
    n = len(content)
    if content.count("\ufffd") / n > 0.02:
        return True, "encoding_garbage: >2% replacement characters"
    non_printable = sum(1 for ch in content if ord(ch) < 32 and ch not in "\n\t")
    if non_printable / n > 0.05:
        return True, "encoding_garbage: >5% control characters"
    if n > MAX_ATOM_CHARS:
        return True, "overlong: %d chars exceeds %d" % (n, MAX_ATOM_CHARS)
    lines = [ln for ln in content.splitlines() if ln.strip()]
    if len(lines) >= 4:
        most = max(lines.count(ln) for ln in set(lines))
        if most / len(lines) > 0.5:
            return True, "boilerplate: >50% of lines identical"
    tokens = content.split()
    if len(tokens) >= 10 and len(set(tokens)) == 1:
        return True, "boilerplate: single token repeated"
    alpha = sum(1 for ch in content if ch.isalpha())
    if alpha / n < 0.15:
        return True, "symbol_soup: <15% alphabetic characters"
    return False, None


# ---------------------------------------------------------------------------
# Source readers
# ---------------------------------------------------------------------------

def read_text_file(path: Path) -> str:
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=enc, errors="strict")
        except (UnicodeDecodeError, ValueError):
            continue
    return path.read_text(encoding="latin-1", errors="replace")


def read_docx(path: Path) -> str:
    """Returns text, or raises on failure (never an error string as content)."""
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    texts = [
        node.text
        for node in root.iter()
        if node.tag.endswith("}t") and node.text
    ]
    return "\n".join(texts)


def read_odt(path: Path) -> str:
    """Returns text, or raises on failure (never an error string as content)."""
    with zipfile.ZipFile(path) as z:
        xml = z.read("content.xml")
    raw = xml.decode("utf-8", errors="replace")
    raw = re.sub(r"<text:p[^>]*>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", raw)


class ExtractionFailure(Exception):
    """A file produced zero extractable text. ``reason`` is machine-readable."""


def extract_text(path: Path):
    """Extract cleaned text from a source file.

    Returns ``(text, detail)`` where ``detail`` describes the extraction
    (e.g. PDF stream accounting). Raises :class:`ExtractionFailure`
    when the file yields no text, is unsupported, or cannot be read —
    the caller reports it as ``failed`` and mints no atoms.
    """
    ext = path.suffix.lower()
    if ext in DEFERRED_EXTENSIONS:
        raise ExtractionFailure("deferred_extension: %s"
                                % DEFERRED_EXTENSIONS[ext])
    if ext in TEXT_EXTENSIONS:
        return clean_text(read_text_file(path)), {"format": "text"}
    if ext == ".docx":
        try:
            return clean_text(read_docx(path)), {"format": "docx"}
        except Exception as exc:
            raise ExtractionFailure("docx_error: %s" % exc)
    if ext == ".odt":
        try:
            return clean_text(read_odt(path)), {"format": "odt"}
        except Exception as exc:
            raise ExtractionFailure("odt_error: %s" % exc)
    if ext == ".pdf":
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ExtractionFailure("unreadable: %s" % exc)
        try:
            text, info = extract_pdf_text(raw)
        except PdfEncryptedError:
            raise ExtractionFailure("pdf_encrypted")
        except PdfError as exc:
            raise ExtractionFailure("pdf_error: %s" % exc)
        detail = {"format": "pdf", "pdf": info.to_dict()}
        return clean_text(text), detail
    raise ExtractionFailure("unsupported_extension: %s" % ext)


# ---------------------------------------------------------------------------
# Checkpoint (cross-run dedup state)
# ---------------------------------------------------------------------------

def load_checkpoint(path: Path):
    """Load checkpoint JSON. Missing/corrupt/old-version -> empty state."""
    empty = {"version": CHECKPOINT_VERSION, "seen_ids": set(), "files": {}}
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, ValueError):
        return empty
    if not isinstance(data, dict) or data.get("version") != CHECKPOINT_VERSION:
        return empty
    seen = data.get("seen_ids") or []
    files = data.get("files") or {}
    if not isinstance(seen, list) or not isinstance(files, dict):
        return empty
    empty["seen_ids"] = set(seen)
    empty["files"] = files
    return empty


def save_checkpoint(path: Path, state) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": CHECKPOINT_VERSION,
        "seen_ids": sorted(state["seen_ids"]),
        "files": state["files"],
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Per-file extraction -> atoms
# ---------------------------------------------------------------------------

def extract_file(path: Path, run_id: str, seen_ids: set, quarantined=None):
    """Extract one file. Returns ``(atoms, status, detail)``.

    ``status`` is ``ok`` (>= 1 atom), ``partial`` (some content was
    recovered but part of the file failed, e.g. some PDF streams
    undecodable, or some chunks dropped as too short), or ``failed``
    (zero atoms). ``atoms`` contains only atoms whose IDs are not
    already in ``seen_ids`` — cross-run dedup happens here, before
    anything is written.

    Every atom passes the producer-boundary quality gate
    (``quality_gate.gate_atom``) before it is emitted. A record that
    fails the gate is NOT appended to ``atoms`` and its id is NOT added
    to ``seen_ids`` (so a later, fixed run can still emit it); instead
    ``(atom, reasons)`` is appended to ``quarantined`` when that list
    is supplied, and the caller persists it to the quarantine store.
    """
    source_sha = sha256_file(path)
    try:
        text, detail = extract_text(path)
    except ExtractionFailure as exc:
        reason = str(exc)
        # A format this build does not decode is not a failure; it is a
        # known gap. Reporting it as `failed` hid four corpus files
        # behind what looked like corruption.
        status = "skipped" if reason.startswith("deferred_extension:") \
            else "failed"
        return [], status, {"reason": reason, "source_sha256": source_sha,
                            "unsupported": status == "skipped"}
    except OSError as exc:
        return [], "failed", {"reason": "unreadable: %s" % exc, "source_sha256": source_sha}

    if not text or len(text.strip()) < MIN_ATOM_CHARS:
        return [], "failed", {
            "reason": "no_extractable_text",
            "source_sha256": source_sha,
            "detail": detail,
        }

    chunks = split_into_chunks(text)
    atoms = []
    dropped_short = 0
    dups = 0
    quarantined_here = 0
    for chunk, offset in chunks:
        if len(chunk.strip()) < MIN_ATOM_CHARS:
            dropped_short += 1
            continue
        canon = canonical_text(chunk)
        if len(canon) < MIN_ATOM_CHARS:
            dropped_short += 1
            continue
        atom_id = content_id(canon)
        if atom_id in seen_ids:
            dups += 1
            continue  # cross-run (or within-run) duplicate: emit nothing
        defensive, reason = assess_quality(chunk)
        atom = {
            "id": atom_id,
            "content": chunk,
            "content_hash": hash_text(canon),
            "atom_type": detect_atom_type(chunk),
            "source_path": str(path),
            "source_sha256": source_sha,
            "source_offset": offset,
            "run_id": run_id,
            "extracted_at": now_iso(),
            "quality": {"defensive": defensive, "reason": reason},
            "extractor_version": EXTRACTOR_VERSION,
            "confidence": compute_confidence(detail, defensive),
        }
        ok, errors = gate_atom(atom)
        if not ok:
            # Producer-boundary gate failure: quarantine, never store.
            # The id stays out of seen_ids, so a fixed rerun can emit it.
            quarantined_here += 1
            if quarantined is not None:
                quarantined.append((atom, errors))
            continue
        atoms.append(atom)
        seen_ids.add(atom_id)

    if not atoms:
        if dups and not dropped_short and not quarantined_here:
            # Text existed and chunked fine; every atom was already in
            # the checkpoint (e.g. checkpoint kept, output file lost, or
            # the file changed only in ways that canonicalise away).
            # That is a successful dedup, not a failure.
            return [], "ok", {
                "reason": "all_atoms_already_seen",
                "source_sha256": source_sha,
                "detail": detail,
            }
        if quarantined_here and not dups and not dropped_short:
            # Text existed and chunked fine, but every atom failed the
            # producer-boundary gate. They are in quarantine, not lost.
            return [], "failed", {
                "reason": "all_atoms_quarantined",
                "source_sha256": source_sha,
                "detail": detail,
                "quarantined": quarantined_here,
            }
        return [], "failed", {
            "reason": "no_extractable_text",
            "source_sha256": source_sha,
            "detail": detail,
            "quarantined": quarantined_here,
        }

    status = "ok"
    reasons = []
    if dropped_short:
        status, reasons = "partial", reasons + ["%d chunk(s) too short" % dropped_short]
    if quarantined_here:
        status = "partial"
        reasons.append("%d atom(s) quarantined by the quality gate"
                       % quarantined_here)
    pdf_failed = detail.get("pdf", {}).get("streams_failed", 0)
    if pdf_failed:
        status = "partial"
        reasons.append("%d PDF stream(s) undecodable" % pdf_failed)
    return atoms, status, {
        "reason": "; ".join(reasons) if reasons else None,
        "source_sha256": source_sha,
        "detail": detail,
        "quarantined": quarantined_here,
    }


# ---------------------------------------------------------------------------
# Run driver + CLI
# ---------------------------------------------------------------------------

def collect_paths(inputs):
    """Expand CLI inputs (files and/or directories) to a sorted file list."""
    found = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            found.extend(sorted(f for f in p.rglob("*") if f.is_file()))
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError("no such file or directory: %s" % raw)
    return found


def run_extraction(inputs, out_path: Path, checkpoint_path: Path, run_id=None,
                   quarantine_path: Path | None = None):
    """Run one extraction. Appends NEW atoms to ``out_path`` (JSONL),
    updates the checkpoint, and returns the run report dict.

    A second run over unchanged input appends 0 atoms: that is the
    RC-2 fix, and the report's ``new_atoms`` is the proof.

    Atoms that fail the producer-boundary quality gate are written to
    the quarantine store (``quarantine_path``, default
    ``<checkpoint dir>/quarantine.db``) and counted in the report's
    ``quarantined`` field. They are never written to ``out_path``.
    """
    run_id = run_id or uuid.uuid4().hex
    state = load_checkpoint(checkpoint_path)
    seen_ids = state["seen_ids"]
    if quarantine_path is None:
        quarantine_path = Path(checkpoint_path).parent / QUARANTINE_FILENAME

    paths = collect_paths(inputs)
    report = {
        "run_id": run_id,
        "extracted_at": now_iso(),
        "files_total": len(paths),
        "files_ok": 0,
        "files_partial": 0,
        "files_failed": 0,
        "files_skipped": 0,
        "files_skipped_unchanged": 0,
        "new_atoms": 0,
        "quarantined": 0,
        "quarantine_path": str(quarantine_path),
        "files": {},
    }

    new_atoms = []
    quarantined_records = []
    for path in paths:
        key = str(path)
        try:
            source_sha = sha256_file(path)
        except OSError as exc:
            report["files_failed"] += 1
            report["files"][key] = {"status": "failed", "reason": "unreadable: %s" % exc}
            continue
        prev = state["files"].get(key)
        if prev and prev.get("source_sha256") == source_sha and prev.get("status") in ("ok", "partial"):
            # Unchanged since a successful run: its atoms are already in
            # the checkpoint's seen set, so re-extracting would emit
            # nothing new. Skip the work and say so.
            report["files_skipped_unchanged"] += 1
            report["files"][key] = {
                "status": prev["status"],
                "skipped_unchanged": True,
                "atom_ids": prev.get("atom_ids", []),
            }
            continue
        before = len(seen_ids)
        atoms, status, detail = extract_file(path, run_id, seen_ids,
                                             quarantined=quarantined_records)
        report["files"][key] = {
            "status": status,
            "reason": detail.get("reason"),
            "atom_ids": [a["id"] for a in atoms],
            "source_sha256": source_sha,
            "quarantined": detail.get("quarantined", 0),
        }
        if status == "ok":
            report["files_ok"] += 1
        elif status == "partial":
            report["files_partial"] += 1
        elif status == "skipped":
            report["files_skipped"] += 1
        else:
            report["files_failed"] += 1
        state["files"][key] = {
            "source_sha256": source_sha,
            "status": status,
            "atom_ids": [a["id"] for a in atoms]
            or (prev.get("atom_ids", []) if prev else []),
        }
        new_atoms.extend(atoms)

    if new_atoms:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8") as f:
            for atom in new_atoms:
                f.write(json.dumps(atom, ensure_ascii=False) + "\n")
    report["new_atoms"] = len(new_atoms)
    if quarantined_records:
        report["quarantined"] = quarantine_many(
            quarantine_path, quarantined_records, run_id=run_id,
            extractor_version=EXTRACTOR_VERSION)
    save_checkpoint(checkpoint_path, state)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="extractor",
        description="AGIOS atomic extractor (RC-2 repaired). "
        "Extracts atoms from files into a JSONL atom library, "
        "deduping within and across runs via a checkpoint file.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_extract = sub.add_parser("extract", help="extract atoms from files/dirs")
    p_extract.add_argument("paths", nargs="+", help="files and/or directories")
    p_extract.add_argument("--out", required=True, help="atoms JSONL (appended to)")
    p_extract.add_argument(
        "--checkpoint", required=True, help="JSON checkpoint file (seen atom IDs)"
    )
    p_extract.add_argument("--report", help="write run report JSON here")
    p_extract.add_argument("--run-id", help="run id (default: random hex)")
    p_extract.add_argument(
        "--quarantine",
        help="quarantine DB for gate-failed atoms "
             "(default: <checkpoint dir>/quarantine.db)")
    args = parser.parse_args(argv)

    if args.command == "extract":
        try:
            report = run_extraction(
                args.paths,
                Path(args.out),
                Path(args.checkpoint),
                run_id=args.run_id,
                quarantine_path=Path(args.quarantine) if args.quarantine else None,
            )
        except FileNotFoundError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        print("EXTRACTION COMPLETE  run_id=%s" % report["run_id"])
        print("files: %d total, %d ok, %d partial, %d failed, "
              "%d skipped (unsupported), %d skipped-unchanged"
              % (report["files_total"], report["files_ok"],
                 report["files_partial"], report["files_failed"],
                 report["files_skipped"], report["files_skipped_unchanged"]))
        print("new atoms: %d  quarantined: %d (see %s)"
              % (report["new_atoms"], report["quarantined"],
                 report["quarantine_path"]))
        for path, info in report["files"].items():
            if info["status"] == "failed":
                print("  FAILED %s (%s)" % (path, info.get("reason")))
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
