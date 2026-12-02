"""Pure-stdlib PDF text extraction (best effort).

Handles:
  * Plain (uncompressed) content streams.
  * FlateDecode-compressed content streams (zlib).
  * Text-showing operators: Tj, TJ, ' and ".
  * Literal strings ``(...)`` (with PDF escapes, incl. octal) and
    hex strings ``<...>`` (Latin-1, or UTF-16BE when a FEFF BOM is present).

Does NOT handle:
  * Encrypted PDFs (raises :class:`PdfEncryptedError`).
  * Non-Flate filters (DCTDecode, JPXDecode, JBIG2Decode, LZWDecode,
    ASCII85Decode, RunLengthDecode, CCITTFaxDecode, ...). Streams using
    them are counted as failed, never silently treated as empty text.
  * ToUnicode CMaps are parsed (``bfchar`` and ``bfrange``, including
    array form) and applied per font where the file lets the font be
    identified (``/F-name size Tf`` + the page ``/Font`` resource map
    + the font's ``/ToUnicode`` reference). When a font cannot be
    identified, all CMaps found in the file are merged as a fallback;
    a PDF whose fonts map the same glyph code to different characters
    may then decode a few characters wrongly, and a font with no
    ToUnicode entry at all falls back to raw byte values (Latin-1).
  * Image-only (scanned) PDFs: there is no text layer to extract and
    no OCR is attempted. Such a file yields zero text and is reported
    as ``failed`` by the extractor, not stored as an empty atom.
  * Text inside annotations, form fields, or embedded files.

Only the standard library is used (``re``, ``zlib``).
"""

import bisect
import re
import zlib

__all__ = ["PdfError", "PdfEncryptedError", "extract_pdf_text", "PdfInfo"]


class PdfError(Exception):
    """Raised when a PDF cannot be read at all (not a PDF, truncated, ...)."""


class PdfEncryptedError(PdfError):
    """Raised when the PDF declares an /Encrypt dictionary."""


class PdfInfo:
    """Per-extraction accounting, so callers can tell partial from empty."""

    def __init__(self):
        self.streams_total = 0
        self.streams_decoded = 0
        self.streams_failed = 0
        self.failed_reasons = []

    def to_dict(self):
        return {
            "streams_total": self.streams_total,
            "streams_decoded": self.streams_decoded,
            "streams_failed": self.streams_failed,
            "failed_reasons": list(self.failed_reasons),
        }


# ---------------------------------------------------------------------------
# PDF string decoding
# ---------------------------------------------------------------------------

_OCTAL_ESCAPE = re.compile(r"\\([0-7]{1,3})")
_SIMPLE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "(": "(",
    ")": ")",
    "\\": "\\",
}


def _decode_literal_string(raw: bytes, decoder=None) -> str:
    """Decode the inside of a PDF literal string ``(...)`` to text.

    ``raw`` is the byte content between the parentheses, escapes intact.
    With a ``decoder`` (ToUnicode CMap), the unescaped bytes are glyph
    codes looked up in the CMap; without one they are Latin-1
    (or UTF-16BE when BOM'd).
    """
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == 0x5C:  # backslash
            if i + 1 >= n:
                break
            nxt = raw[i + 1]
            if nxt in (0x0A, 0x0D):  # line continuation: swallow EOL
                i += 2
                if nxt == 0x0D and i < n and raw[i] == 0x0A:
                    i += 1
                continue
            if 0x30 <= nxt <= 0x37:  # octal, up to 3 digits
                j = i + 1
                digits = bytearray()
                while j < n and len(digits) < 3 and 0x30 <= raw[j] <= 0x37:
                    digits.append(raw[j])
                    j += 1
                out.append(int(bytes(digits), 8) & 0xFF)
                i = j
                continue
            esc = _SIMPLE_ESCAPES.get(chr(nxt))
            if esc is not None:
                out.extend(esc.encode("latin-1"))
                i += 2
                continue
            # Unknown escape: PDF spec says ignore the backslash.
            out.append(nxt)
            i += 2
            continue
        out.append(c)
        i += 1
    if decoder is not None:
        return decoder.decode(bytes(out))
    return _bytes_to_text(bytes(out))


def _bytes_to_text(data: bytes) -> str:
    """Bytes from a PDF string -> str. UTF-16BE if BOM'd, else Latin-1."""
    if data[:2] == b"\xfe\xff":
        return data[2:].decode("utf-16-be", errors="replace")
    if data[:2] == b"\xff\xfe":
        return data[2:].decode("utf-16-le", errors="replace")
    return data.decode("latin-1")


def _decode_hex_string(raw: bytes, decoder=None) -> str:
    """Decode the inside of a PDF hex string ``<...>`` to text."""
    hexdigits = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
    if len(hexdigits) % 2 == 1:
        hexdigits += b"0"
    try:
        data = bytes.fromhex(hexdigits.decode("ascii"))
    except ValueError:
        return ""
    if decoder is not None:
        return decoder.decode(data)
    return _bytes_to_text(data)


# ---------------------------------------------------------------------------
# ToUnicode CMaps (best effort, merged across the file)
# ---------------------------------------------------------------------------

def _hex_to_bytes(token: bytes):
    try:
        return bytes.fromhex(token.decode("ascii"))
    except ValueError:
        return None


def _cmap_dst_to_text(dst: bytes) -> str:
    """A CMap destination hex value -> Unicode text.

    Destinations are UTF-16BE code units (usually one, sometimes a
    surrogate pair); a leading FEFF BOM is stripped.
    """
    if dst[:2] == b"\xfe\xff":
        dst = dst[2:]
    try:
        return dst.decode("utf-16-be")
    except UnicodeDecodeError:
        return dst.decode("utf-16-be", errors="replace")


class CMapDecoder:
    """Glyph-code -> Unicode mapping merged from every ToUnicode CMap
    found in the file. Best effort: NOT per-font (see module docstring).
    """

    def __init__(self, mapping=None):
        self.mapping = dict(mapping or {})
        # Code lengths present, longest first (codes are 1-2 bytes
        # in practice; greedy longest-match keeps 2-byte codes intact).
        self.code_lens = sorted({len(k) for k in self.mapping}, reverse=True)

    def __bool__(self):
        return bool(self.mapping)

    def decode(self, data: bytes) -> str:
        if not self.mapping:
            return _bytes_to_text(data)
        out = []
        i = 0
        n = len(data)
        while i < n:
            hit = None
            for ln in self.code_lens:
                key = data[i:i + ln]
                if len(key) == ln and key in self.mapping:
                    hit = (ln, self.mapping[key])
                    break
            if hit is not None:
                out.append(hit[1])
                i += hit[0]
            else:
                # Unmapped code: fall back to the raw byte as Latin-1
                # rather than inventing a character.
                out.append(chr(data[i]))
                i += 1
        return "".join(out)


_BFCHAR_RE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")
_BFRANGE_RE = re.compile(
    rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*"
    rb"(?:<([0-9A-Fa-f]+)>|\[((?:\s*<[0-9A-Fa-f]+>)+)\s*\])"
)


def parse_cmap(blob: bytes):
    """Parse a ToUnicode CMap stream. Returns a ``CMapDecoder`` or None
    when ``blob`` is not a CMap (no bfchar/bfrange sections)."""
    if b"beginbfchar" not in blob and b"beginbfrange" not in blob:
        return None
    mapping = {}
    for section in re.findall(
        rb"beginbfchar(.*?)endbfchar", blob, re.DOTALL
    ):
        for src, dst in _BFCHAR_RE.findall(section):
            s, d = _hex_to_bytes(src), _hex_to_bytes(dst)
            if s is not None and d is not None:
                mapping[s] = _cmap_dst_to_text(d)
    for section in re.findall(
        rb"beginbfrange(.*?)endbfrange", blob, re.DOTALL
    ):
        for lo, hi, dst, dst_array in _BFRANGE_RE.findall(section):
            lo_b, hi_b = _hex_to_bytes(lo), _hex_to_bytes(hi)
            if lo_b is None or hi_b is None or len(lo_b) != len(hi_b):
                continue
            if dst:
                base = _hex_to_bytes(dst)
                if base is None:
                    continue
                start, end = int.from_bytes(lo_b, "big"), int.from_bytes(hi_b, "big")
                width = len(lo_b)
                base_n = int.from_bytes(base, "big") if len(base) <= 4 else 0
                for code in range(start, min(end, start + 65535) + 1):
                    dst_b = (base_n + (code - start)).to_bytes(
                        max(2, len(base)), "big"
                    )
                    mapping[code.to_bytes(width, "big")] = _cmap_dst_to_text(dst_b)
            elif dst_array:
                dsts = re.findall(rb"<([0-9A-Fa-f]+)>", dst_array)
                start = int.from_bytes(lo_b, "big")
                width = len(lo_b)
                for offset, d in enumerate(dsts):
                    d_b = _hex_to_bytes(d)
                    if d_b is None:
                        continue
                    mapping[(start + offset).to_bytes(width, "big")] = (
                        _cmap_dst_to_text(d_b)
                    )
    return CMapDecoder(mapping) if mapping else None


# ---------------------------------------------------------------------------
# Content-stream text extraction
# ---------------------------------------------------------------------------

# A literal string, honouring nested parens and escapes, OR a hex string.
_STRING_RE = re.compile(
    rb"\((?:\\.|[^\\()])*\)"  # literal string (one nesting level is enough
    # for real-world content streams; nested parens are rare)
    rb"|<[0-9A-Fa-f\s]*>",
    re.DOTALL,
)


def _extract_strings(blob: bytes, decoder=None) -> list:
    """All string operands in a content-stream blob, in order."""
    found = []
    for m in _STRING_RE.finditer(blob):
        token = m.group(0)
        if token[:1] == b"(":
            found.append(_decode_literal_string(token[1:-1], decoder))
        else:
            found.append(_decode_hex_string(token[1:-1], decoder))
    return found


def _strings_in_order(blob: bytes, decoder=None) -> list:
    """Yield (string, operator) pairs for text-showing operators.

    ``decoder`` is a :class:`CMapDecoder`, ``None`` (raw Latin-1), or a
    callable taking a byte offset in ``blob`` and returning the decoder
    in effect at that point (per-font tracking via ``Tf``).

    Scans the stream for ``(...)Tj``, ``[...]TJ``, ``(...)'`` and
    ``(...)"`` occurrences in document order. Anything else (positioning
    operators, graphics state, ...) is ignored.
    """
    results = []
    # TJ array: [ (a) 120 (b) ] TJ  -- strings and numbers interleaved.
    tj_array_re = re.compile(rb"\[(?:[^\[\]]|\[[^\]]*\])*\]\s*TJ", re.DOTALL)
    tj_single_re = re.compile(
        rb"(\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)\s*(Tj|'|\")",
        re.DOTALL,
    )
    spans = []  # (start, end, kind, payload)
    for m in tj_array_re.finditer(blob):
        spans.append((m.start(), m.end(), "TJ", m.group(0)))
    for m in tj_single_re.finditer(blob):
        spans.append((m.start(), m.end(), m.group(2).decode("latin-1"), m.group(1)))
    spans.sort(key=lambda s: s[0])
    # Drop single-Tj matches that fall inside a TJ array span. The spans
    # are sorted by start, so a binary search over the TJ spans alone
    # decides containment in O(log n) — the naive all-pairs check was
    # quadratic and took ~25 s on a 300 KB PDF with ~3,000 Tj ops.
    tj_spans = sorted((s, e) for s, e, k, _p in spans if k == "TJ")
    tj_starts = [s for s, _e in tj_spans]

    def _inside_tj(start, end):
        i = bisect.bisect_right(tj_starts, start) - 1
        return i >= 0 and tj_spans[i][1] >= end

    kept = [
        (start, end, kind, payload)
        for start, end, kind, payload in spans
        if kind == "TJ" or not _inside_tj(start, end)
    ]
    for start, _end, kind, payload in kept:
        dec = decoder(start) if callable(decoder) else decoder
        if kind == "TJ":
            text = "".join(_extract_strings(payload, dec))
            results.append((text, "TJ"))
        else:
            token = payload
            if token[:1] == b"(":
                text = _decode_literal_string(token[1:-1], dec)
            else:
                text = _decode_hex_string(token[1:-1], dec)
            results.append((text, kind))
    return results


def _text_from_content_stream(blob: bytes, decoder=None) -> str:
    """Text of one decoded content stream."""
    parts = []
    for text, op in _strings_in_order(blob, decoder):
        parts.append(text)
        if op in ("'", '"'):
            parts.append("\n")
    # Newline at each text-block end keeps lines from running together.
    text = "".join(parts)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


# ---------------------------------------------------------------------------
# Top level
# ---------------------------------------------------------------------------

_STREAM_RE = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)
_OBJ_RE = re.compile(rb"(\d+)\s+\d+\s+obj\b(.*?)endobj", re.DOTALL)
_TF_RE = re.compile(rb"/([A-Za-z0-9]+)\s+[0-9.]+\s+Tf")


def _stream_filter(header: bytes) -> bytes:
    """First /Filter name in a stream dictionary, or b"" when absent."""
    filt = re.search(rb"/Filter\s*(?:\[)?\s*/([A-Za-z0-9]+)", header)
    return filt.group(1) if filt else b""


def _decode_stream_blob(raw_stream: bytes, filt_name: bytes) -> bytes:
    if filt_name == b"FlateDecode":
        return zlib.decompress(raw_stream)
    if filt_name in (b"",):
        return raw_stream
    raise PdfError("unsupported filter: %s" % filt_name.decode("latin-1"))


def _font_decoders(data: bytes, stream_blobs: dict):
    """Map PDF font resource name (e.g. b'F1') -> its CMapDecoder.

    Walks: page ``/Font`` resource dicts (name -> font object),
    font objects (``/ToUnicode N 0 R``), ToUnicode objects (CMap
    streams, decoded via ``stream_blobs``). Returns
    ``(per_font, merged)`` where ``merged`` is every CMap in the file
    combined, used as a fallback when no font is in effect.
    """
    objects = {}
    for m in _OBJ_RE.finditer(data):
        try:
            objects[int(m.group(1))] = m.group(2)
        except ValueError:
            continue

    def cmap_of(obj_num):
        blob = stream_blobs.get(obj_num)
        if blob is None:
            return None
        return parse_cmap(blob)

    merged = CMapDecoder()
    for obj_num in objects:
        cmap = cmap_of(obj_num)
        if cmap is not None:
            merged.mapping.update(cmap.mapping)
    merged.code_lens = sorted({len(k) for k in merged.mapping}, reverse=True)

    per_font = {}
    # Font resource dicts: /Font << /F1 6 0 R /F2 9 0 R ... >>
    for m in re.finditer(rb"/Font\s*<<", data):
        region = data[m.end():m.end() + 2000]
        for name, font_obj in re.findall(
            rb"/([A-Za-z0-9]+)\s+(\d+)\s+\d+\s+R", region
        ):
            try:
                font_num = int(font_obj)
            except ValueError:
                continue
            body = objects.get(font_num)
            if body is None:
                continue
            tu = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", body)
            if not tu:
                continue
            cmap = cmap_of(int(tu.group(1)))
            if cmap is not None:
                per_font[name] = cmap
    return per_font, merged


def _decoder_resolver(blob: bytes, per_font: dict, merged: "CMapDecoder"):
    """Build a position -> decoder function for one content stream.

    Tracks ``/F-name size Tf`` operators in order; text after a ``Tf``
    uses that font's CMap when it has one, raw bytes when the font has
    no ToUnicode entry, and the merged fallback before any ``Tf``.
    Returns None when there is nothing to resolve (no CMaps at all).
    """
    if not merged and not per_font:
        return None
    switches = [
        (m.start(), m.group(1)) for m in _TF_RE.finditer(blob)
    ]

    def resolve(pos):
        current = None
        for at, name in switches:
            if at <= pos:
                current = name
            else:
                break
        if current is not None:
            return per_font.get(current)  # None -> raw bytes, by design
        return merged if merged else None

    return resolve


def extract_pdf_text(data: bytes):
    """Extract text from PDF bytes.

    Returns ``(text, info)`` where ``text`` is the extracted text
    (possibly empty) and ``info`` is a :class:`PdfInfo`.

    Raises :class:`PdfEncryptedError` for encrypted PDFs and
    :class:`PdfError` when ``data`` is not a PDF at all.
    """
    if not data.startswith(b"%PDF-"):
        raise PdfError("not a PDF (missing %PDF- header)")
    if re.search(rb"/Encrypt\b", data[:4096]) or re.search(
        rb"/Encrypt\s+\d+\s+\d+\s+R", data
    ):
        raise PdfEncryptedError("encrypted PDF: text extraction not supported")

    info = PdfInfo()
    # Object starts, computed ONCE: rescanning the (possibly multi-MB)
    # prefix before every stream is quadratic and hung on a 4.7 MB PDF.
    obj_starts = [
        (m.start(), int(m.group(1)))
        for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b", data)
    ]
    obj_positions = [pos for pos, _num in obj_starts]
    stream_blobs = {}  # object number -> decoded stream body
    ordered_blobs = []  # decoded stream bodies, in file order
    for m in _STREAM_RE.finditer(data):
        info.streams_total += 1
        raw_stream = m.group(1)
        # The stream's dictionary is the dict of the object that owns
        # this stream: everything from the last "N G obj" before the
        # "stream" keyword. (A fixed look-back window is wrong here —
        # it can span objects and pick up a *previous* stream's /Filter.)
        i = bisect.bisect_right(obj_positions, m.start()) - 1
        if i >= 0:
            header = data[obj_starts[i][0]:m.start()]
            obj_num = obj_starts[i][1]
        else:
            header, obj_num = b"", None
        try:
            blob = _decode_stream_blob(raw_stream, _stream_filter(header))
        except Exception as exc:  # noqa: BLE001 - counted, never fatal
            info.streams_failed += 1
            info.failed_reasons.append(str(exc))
            continue
        info.streams_decoded += 1
        if obj_num is not None:
            stream_blobs[obj_num] = blob
        ordered_blobs.append(blob)

    # Per-font CMaps (+ merged fallback), then text from content streams.
    per_font, merged = _font_decoders(data, stream_blobs)
    chunks = []
    for blob in ordered_blobs:
        if parse_cmap(blob) is not None:
            continue  # a ToUnicode CMap stream, not content
        resolver = _decoder_resolver(blob, per_font, merged)
        chunks.append(_text_from_content_stream(blob, resolver))
    text = "\n".join(c for c in chunks if c.strip())
    return text, info
