"""Text from uploaded case files that are not PDFs or images: Word, email, CSV and Excel, plus the shared clean-up.

Standard library only, and it imports nothing from matters.py. Every extractor returns an ExtractResult: the text,
and warnings about what the text leaves out or what to check. A file that cannot be read raises ExtractError.
"""
from __future__ import annotations

import csv
import email
import email.policy
import io
import math
import posixpath
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from email.parser import BytesParser
from html.parser import HTMLParser
from xml.etree import ElementTree

DOCX_EXTRACT_VERSION = 2                     # bump when extract_docx finds more: offers "Read again"
MAX_EXTRACTED_CHARS = 12_000_000
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024        # all XML parts read from one .docx together
MAX_XLSX_XML_BYTES = 25 * 1024 * 1024        # all XML parts read from one .xlsx together
MAX_XLSX_ROWS = 50_000                       # for the whole workbook, like MAX_XLSX_CELLS
MAX_XLSX_CELLS = 500_000
MAX_XLSX_COLS = 100
MAX_CSV_ROWS = 50_000
MAX_EMAIL_PARTS = 200


class ExtractError(Exception):
    """A refusal, with the HTTP status to pass on."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class ExtractResult:
    text: str
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ shared helpers

class _TextFromHTML(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
             "table", "ul", "ol", "blockquote", "pre", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _TextFromHTML()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _normalise_text(text: str) -> str:
    """The clean-up every extracted text gets, whether it came from a text layer or from OCR."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def check_length(text: str) -> None:
    """Refused, not cut short: a cut would quietly lose the last clauses."""
    if len(text) > MAX_EXTRACTED_CHARS:
        raise ExtractError(422, f"Extracted text exceeds the {MAX_EXTRACTED_CHARS:,}-character limit; "
                                "split the file into smaller parts.")


class _Budget:
    """What is left of the XML bytes one archive may unpack to."""

    def __init__(self, limit: int, what: str):
        self.left, self.what = limit, what


_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError, NotImplementedError, RuntimeError)


def _read_zip_part(zf: zipfile.ZipFile, name: str, budget: _Budget) -> bytes:
    """One part of an archive. Both the size it declares and the bytes it really unpacks to count against the
    budget, so a forged header cannot hide a ZIP bomb. KeyError when there is no such part."""
    info = zf.getinfo(name)
    too_large = ExtractError(422, f"the {budget.what}'s contents are too large")
    if info.file_size > budget.left:
        raise too_large
    with zf.open(info) as fh:
        data = fh.read(budget.left + 1)
    if len(data) > budget.left:
        raise too_large
    budget.left -= len(data)
    return data


def _natural(name: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"([0-9]+)", name)]


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


# ------------------------------------------------------------------ Word

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_REMOVED = {_W + "del", _W + "moveFrom"}
_PROPERTIES = {_W + x for x in ("pPr", "rPr", "tblPr", "trPr", "tcPr", "tblGrid", "sdtPr", "sdtEndPr", "sectPr",
                                "instrText", "delText", "delInstrText", "customXmlPr", "smartTagPr")}
_NOTE_REFS = {_W + "footnoteReference": ("footnote", "fn."), _W + "endnoteReference": ("endnote", "en."),
              _W + "commentReference": ("comment", "comment")}
_PAGE_NUMBER = re.compile(r"\d+|page\s+\d+(\s+of\s+\d+)?", re.I)


def _branch(alternate):
    """The one branch of an mc:AlternateContent to read: both hold the same content."""
    choice = alternate.find(_MC + "Choice")
    return choice if choice is not None else alternate.find(_MC + "Fallback")


def _children(el):
    """An element's children, with one branch of each mc:AlternateContent in its place."""
    for child in el:
        if child.tag == _MC + "AlternateContent":
            chosen = _branch(child)
            if chosen is not None:
                yield from _children(chosen)
        else:
            yield child


def _walk(el):
    for child in _children(el):
        yield child
        yield from _walk(child)


def _val(el, *path: str) -> str | None:
    for tag in path:
        el = el.find(_W + tag) if el is not None else None
    return el.get(_W + "val") if el is not None else None


def _has_text(el) -> bool:
    for child in _children(el):
        if child.tag in _REMOVED or child.tag in _PROPERTIES:
            continue
        if (child.tag == _W + "t" and (child.text or "").strip()) or _has_text(child):
            return True
    return False


class _Numbering:
    """Which paragraphs Word numbers by itself, directly or through their style."""

    def __init__(self, styles, numbering):
        self.styles: dict[str, tuple[str | None, str | None]] = {}      # id -> (based on, its own numId)
        for s in styles.iter(_W + "style") if styles is not None else ():
            self.styles[s.get(_W + "styleId") or ""] = (_val(s, "basedOn"), _val(s, "pPr", "numPr", "numId"))
        self.bullets: set[str] = set()                                  # numIds of lists with bullets only
        if numbering is not None:
            plain = set()
            for a in numbering.iter(_W + "abstractNum"):
                kinds = {_val(level, "numFmt") for level in a.iter(_W + "lvl")}
                if kinds == {"bullet"}:
                    plain.add(a.get(_W + "abstractNumId"))
            self.bullets = {n.get(_W + "numId") for n in numbering.iter(_W + "num")
                            if _val(n, "abstractNumId") in plain}

    def _from_style(self, style: str | None) -> str | None:
        seen = set()
        while style in self.styles and style not in seen:
            seen.add(style)
            style, num = self.styles[style][0], self.styles[style][1]
            if num is not None:
                return num
        return None

    def numbered(self, p) -> bool:
        props = p.find(_W + "pPr")
        if props is None:
            return False
        num = _val(props, "numPr", "numId")
        if num is None:
            num = self._from_style(_val(props, "pStyle"))
        if num is None or num in self.bullets:
            return False
        try:
            return int(num) != 0                       # 0 turns a style's numbering off
        except ValueError:
            return False


class _Word:
    """Walks a Word document's parts, in reading order."""

    def __init__(self, numbering: _Numbering, notes: dict[str, dict]):
        self.numbering, self.notes = numbering, notes       # notes: kind -> {Word's id: element}
        self.shown: dict[str, dict[str, int]] = {k: {} for k in notes}   # kind -> {Word's id: number shown}
        self.numbered = 0

    def lines(self, el) -> list[str]:
        out: list[str] = []
        self._blocks(el, out)
        return out

    def _blocks(self, el, out: list[str]) -> None:
        for child in _children(el):
            if child.tag == _W + "p":
                self._paragraph(child, out)
            elif child.tag == _W + "tbl":
                self._table(child, out)
            elif child.tag not in _REMOVED and child.tag not in _PROPERTIES:
                self._blocks(child, out)                    # a wrapper: content control, smart tag, insertion

    def _paragraph(self, p, out: list[str]) -> None:
        bits: list[str] = []
        boxes: list = []
        self._inline(p, bits, boxes)
        text = "".join(bits)
        if text.strip() and self.numbering.numbered(p):
            self.numbered += 1
        out.append(text)
        for box in boxes:                                   # a text box reads after the paragraph it hangs on
            self._blocks(box, out)

    def _inline(self, el, bits: list[str], boxes: list) -> None:
        for child in _children(el):
            tag = child.tag
            if tag in _REMOVED or tag in _PROPERTIES:
                continue
            if tag == _W + "t":
                bits.append(child.text or "")
            elif tag in (_W + "tab", _W + "ptab"):
                bits.append("\t")
            elif tag in (_W + "br", _W + "cr"):
                bits.append("\n")
            elif tag == _W + "noBreakHyphen":
                bits.append("-")
            elif tag in _NOTE_REFS:
                kind, label = _NOTE_REFS[tag]
                wid = child.get(_W + "id")
                if wid is not None and wid in self.notes[kind]:
                    bits.append(f" [{label} {self.number(kind, wid)}]")
            elif tag == _W + "txbxContent":
                boxes.append(child)
            else:
                self._inline(child, bits, boxes)

    def number(self, kind: str, wid: str) -> int:
        """The number shown for a note: 1, 2, 3 in order of first reference, never Word's own id."""
        shown = self.shown[kind]
        return shown.setdefault(wid, len(shown) + 1)

    def _parts(self, el, tag: str):
        """The rows of a table or the cells of a row, inside any wrapper."""
        for child in _children(el):
            if child.tag == tag:
                yield child
            elif child.tag not in _REMOVED and child.tag not in _PROPERTIES:
                yield from self._parts(child, tag)

    def _table(self, tbl, out: list[str]) -> None:
        for tr in self._parts(tbl, _W + "tr"):
            props = tr.find(_W + "trPr")
            if props is not None and props.find(_W + "del") is not None:
                continue                                    # a deleted row
            cells = []
            for tc in self._parts(tr, _W + "tc"):
                inner = [_one_line(x) for s in self.lines(tc) for x in s.split("\n")]
                cells.append("; ".join(x for x in inner if x))
            if any(cells):
                out.append(" | ".join(cells))

    def note_lines(self, kind: str, label) -> list[str]:
        """Every note of a kind, in the order of the numbers shown; the ones never referred to come last."""
        for wid in self.notes[kind]:
            self.number(kind, wid)
        return [f"{label(self.notes[kind][wid], n)} " + "\n".join(self.lines(self.notes[kind][wid])).strip()
                for wid, n in sorted(self.shown[kind].items(), key=lambda x: x[1])]


def _comment_label(el, n: int) -> str:
    who = ", ".join(x for x in (_one_line(el.get(_W + "author") or ""), (el.get(_W + "date") or "")[:10]) if x)
    return f"[Comment {n} — {who}]" if who else f"[Comment {n}]"


def _tracked_warning(roots: list) -> str | None:
    counts = dict.fromkeys(("ins", "del", "moveFrom", "moveTo"), 0)
    for root in roots:
        for el in _walk(root):
            name = el.tag[len(_W):] if isinstance(el.tag, str) and el.tag.startswith(_W) else ""
            if name in counts:
                counts[name] += 1
    moves = max(counts["moveFrom"], counts["moveTo"])       # one move leaves a mark at each end
    total = counts["ins"] + counts["del"] + moves
    if not total:
        return None
    breakdown = ", ".join(_plural(n, one) for n, one in ((counts["ins"], "insertion"), (counts["del"], "deletion"),
                                                         (moves, "move")) if n)
    return (f"Contains {total} unaccepted tracked change(s) ({breakdown}). Deleted and moved-from text was omitted; "
            "review or accept changes in Word if prior language matters.")


def extract_docx(data: bytes) -> ExtractResult:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _extract_docx(zf)
    except ExtractError:
        raise
    except RecursionError:
        raise ExtractError(422, "the Word document could not be read (it is nested too deeply)") from None
    except (ElementTree.ParseError, *_ZIP_ERRORS) as exc:
        raise ExtractError(422, f"the Word document could not be read ({type(exc).__name__})") from None


def _extract_docx(zf: zipfile.ZipFile) -> ExtractResult:
    names = set(zf.namelist())
    budget = _Budget(MAX_DOCX_XML_BYTES, "Word document")
    warnings: list[str] = []
    if "word/document.xml" not in names:
        raise ExtractError(422, "not a Word document (word/document.xml is missing)")
    document = ElementTree.fromstring(_read_zip_part(zf, "word/document.xml", budget))

    def part(name: str, what: str | None = None):
        """An optional part, or None. `what`: say so when its text could not be read."""
        if name not in names:
            return None
        try:
            return ElementTree.fromstring(_read_zip_part(zf, name, budget))
        except (ElementTree.ParseError, *_ZIP_ERRORS):
            if what:
                warnings.append(f"The document's {what} could not be read and are missing from the text.")
            return None

    notes: dict[str, dict] = {}
    roots = [document]
    for kind in ("footnote", "endnote", "comment"):
        root = part(f"word/{kind}s.xml", f"{kind}s")
        notes[kind] = {} if root is None else {
            wid: el for el in root.iter(_W + kind)
            if (wid := el.get(_W + "id")) is not None
            and el.get(_W + "type") not in ("separator", "continuationSeparator", "continuationNotice")
            and _has_text(el)}
        if kind != "comment":
            roots += notes[kind].values()
    word = _Word(_Numbering(part("word/styles.xml"), part("word/numbering.xml")), notes)

    out = word.lines(document)
    for kind, title in (("footnote", "Footnotes"), ("endnote", "Endnotes")):
        found = word.note_lines(kind, lambda el, n, k=kind: f"[{k.capitalize()} {n}]")
        if found:
            out += ["", f"--- {title} ---", *found]
    numbered = word.numbered                                # headers and comments hold no clauses
    comments = word.note_lines("comment", _comment_label)
    if comments:
        out += ["", "--- Comments ---", *comments]

    edges: list[str] = []
    for name in sorted((n for n in names if re.fullmatch(r"word/(header|footer)\d*\.xml", n)),
                       key=lambda n: ("footer" in n, _natural(n))):
        root = part(name, "headers or footers")
        for line in "\n".join(word.lines(root)).split("\n") if root is not None else ():
            line = _one_line(line)
            if line and not _PAGE_NUMBER.fullmatch(line) and line not in edges:
                edges.append(line)
    if edges:
        out += ["", "--- Document Headers & Footers ---", *edges]

    tracked = _tracked_warning(roots)
    if tracked:
        warnings.append(tracked)
    if numbered:
        warnings.append(f"Contains {numbered} auto-numbered paragraph(s); Word's automatic clause numbers are not "
                        "stored in the text and are omitted here. Save as PDF in Word if automatic section numbering "
                        "is needed for citations.")
    if comments:
        warnings.append(f"Contains {len(comments)} Word comment(s) (included at the end of the text); check "
                        "redaction carefully for author names.")
    return ExtractResult("\n".join(out), list(dict.fromkeys(warnings)))


# ------------------------------------------------------------------ email

def _header(msg, name: str) -> str:
    try:
        return _one_line(str(msg.get(name) or ""))
    except Exception:  # noqa: BLE001 - the email package can raise almost anything on a malformed header
        return ""


def _quiet(fn, default=None):
    """A MIME property of a part, or the default when its header is malformed."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


class _Mail:
    def __init__(self):
        self.visited, self.stopped = 0, False
        self.attachments: list[str] = []

    def read(self, part, depth: int = 0) -> tuple[str, bool]:
        """(the part's text, whether it comes from HTML). Attachments are listed, never opened."""
        if self.visited >= MAX_EMAIL_PARTS:
            self.stopped = True
            return "", False
        self.visited += 1
        ctype = part.get_content_type()
        name = _one_line(_quiet(part.get_filename) or "")
        attached_mail = ctype == "message/rfc822" and depth > 0
        container = ctype.startswith("multipart/") or (ctype == "message/rfc822" and depth == 0)
        is_text = ctype in ("text/plain", "text/html")
        if (_quiet(part.get_content_disposition) == "attachment" or attached_mail
                or (name and not container and not is_text)):
            self.attachments.append(name or (self._mail_name(part) if attached_mail else f"unnamed {ctype}"))
            return "", False
        if container:
            payload = part.get_payload()
            found = [self.read(p, depth + 1) for p in payload] if isinstance(payload, list) else []
            found = [(text, html) for text, html in found if text.strip()]
            if ctype == "multipart/alternative":            # the same message, written more than once
                return next((x for x in found if not x[1]), found[0] if found else ("", False))
            return "\n\n".join(text for text, _ in found), any(html for _, html in found)
        if not is_text:
            return "", False
        body = self._body(part)
        return (html_text(body), True) if ctype == "text/html" else (body, False)

    @staticmethod
    def _body(part) -> str:
        try:
            return part.get_content()
        except Exception:  # noqa: BLE001 - an unknown or wrong charset
            return _decode(_quiet(lambda: part.get_payload(decode=True)) or b"")

    @staticmethod
    def _mail_name(part) -> str:
        payload = part.get_payload()
        subject = _header(payload[0], "Subject") if isinstance(payload, list) and payload else ""
        return f"Attached email: {subject}" if subject else "attached-email.eml"


def extract_eml(data: bytes) -> ExtractResult:
    try:
        msg = BytesParser(policy=email.policy.default).parsebytes(data)
        mail = _Mail()
        body = mail.read(msg)[0].strip()
    except RecursionError:
        raise ExtractError(422, "the email could not be read (it is nested too deeply)") from None
    except Exception as exc:  # noqa: BLE001 - the parser is lenient; anything it raises means unreadable
        raise ExtractError(422, f"the email could not be read ({type(exc).__name__})") from None
    headers = [f"{name}: {value}" for name in ("From", "To", "Cc", "Date", "Subject")
               if (value := _header(msg, name))]
    if not headers and not body:
        raise ExtractError(422, "no readable text was found in this email")
    warnings = []
    blocks = ["\n".join(headers), body]
    if mail.attachments:
        listed = ", ".join(mail.attachments)
        blocks.append(f"Attachments: {listed}")
        warnings.append(f"This email lists {len(mail.attachments)} attachment(s) ({listed}). Upload any relevant "
                        "attachments separately to include their contents.")
    if mail.stopped:
        warnings.append(f"This email has more than {MAX_EMAIL_PARTS} MIME parts; remaining parts were skipped.")

    def storable(s: str) -> str:                            # undecodable bytes come through as lone surrogates
        return s.encode("utf-8", "replace").decode("utf-8")
    return ExtractResult(storable("\n\n".join(b for b in blocks if b)), [storable(w) for w in warnings])


# ------------------------------------------------------------------ CSV

def _delimiter(text: str) -> str:
    sample = text[:8192]
    if len(text) > len(sample) and "\n" in sample:
        sample = sample[:sample.rindex("\n")]               # whole lines only
    try:
        found = csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
    except csv.Error:
        return ","
    return found if found in (",", "\t", ";") else ","


def extract_csv(data: bytes) -> ExtractResult:
    text = _decode(data)
    rows: list[str] = []
    warnings: list[str] = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text)):
            cells = [_one_line(c) for c in row]
            if not any(cells):
                continue
            if len(rows) >= MAX_CSV_ROWS:
                warnings.append(f"This CSV file has more than {MAX_CSV_ROWS:,} rows; only the first "
                                f"{MAX_CSV_ROWS:,} were read.")
                break
            rows.append(" | ".join(cells))
    except csv.Error as exc:
        raise ExtractError(422, f"the CSV file could not be read ({exc})") from None
    return ExtractResult("\n".join(rows), warnings)


# ------------------------------------------------------------------ Excel

# Built-in number formats that show a date or time.
_BUILTIN_FORMATS = {**dict.fromkeys([*range(14, 18), *range(27, 37), *range(50, 59)], "date"),
                    **dict.fromkeys([18, 19, 20, 21, 45, 47], "time"), 22: "datetime", 46: "duration"}
_DAY = 86400
_TRUE = ("1", "true")


def _local(el) -> str:
    """An element's name without its namespace: strict and transitional workbooks use different ones."""
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _named(el, name: str):
    return (child for child in el if _local(child) == name) if el is not None else iter(())


def _first(el, name: str):
    return next(_named(el, name), None)


def _format_kind(code: str) -> str:
    """"date", "time", "datetime", "duration" or "none" for a custom number format."""
    code = re.sub(r'"[^"]*"|\\.|_.|\*.', "", code)          # literals, escapes, padding
    if re.search(r"\[(h+|m+|s+)\]", code, re.I):
        return "duration"
    code = re.sub(r"\[[^\]]*\]", "", code).lower()          # colours, locales, conditions
    clock = bool(re.search(r"am/pm|a/p", code))
    tokens = [t[0] for t in re.findall(r"y+|m+|d+|h+|s+", re.sub(r"am/pm|a/p", "", code))]
    has_date, has_time = False, clock
    for i, t in enumerate(tokens):
        if t in "hs":
            has_time = True
        elif t in "yd":
            has_date = True
        elif (i and tokens[i - 1] == "h") or tokens[i + 1:i + 2] == ["s"]:
            has_time = True                                 # minutes: after hours or before seconds
        else:
            has_date = True                                 # a month
    return "datetime" if has_date and has_time else "date" if has_date else "time" if has_time else "none"


def _clock(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def _render_serial(raw: str, kind: str, date1904: bool) -> str | None:
    """An Excel serial number as its format shows it; the raw text when it is not a number; None when it is a date
    outside Excel's range."""
    try:
        serial = float(raw)
    except ValueError:
        return raw
    if kind == "none":
        return raw
    if not math.isfinite(serial):
        return None if kind in ("date", "datetime") else raw
    if kind == "duration":
        total = round(abs(serial) * _DAY)                   # rounded first, so 6 hours is never 05:59:59
        return ("-" if serial < 0 and total else "") + _clock(total)
    if kind == "time":
        return _clock(round(serial * _DAY) % _DAY)
    low, high = (0, 2957004) if date1904 else (1, 2958466)
    if not low <= serial < high:
        return None
    day = int(serial)
    seconds = round((serial - day) * _DAY)
    if seconds == _DAY:
        day, seconds = day + 1, 0
    if day >= high:
        return None
    # The 1900 system counts a 29 February 1900 that never was.
    base = date(1904, 1, 1) if date1904 else date(1899, 12, 30) if day >= 60 else date(1899, 12, 31)
    try:
        shown = (base + timedelta(days=day)).isoformat()
    except (ValueError, OverflowError):
        return None
    return f"{shown} {_clock(seconds)}" if kind == "datetime" else shown


def _column(ref: str) -> int | None:
    """"C7" -> 2. None when the cell does not say."""
    m = re.match(r"[A-Za-z]+", ref)
    if not m:
        return None
    n = 0
    for ch in m.group(0).upper()[:4]:                       # Excel stops at three letters
        n = n * 26 + ord(ch) - 64
    return n - 1


class _Workbook:
    def __init__(self, zf: zipfile.ZipFile):
        self.zf, self.names = zf, set(zf.namelist())
        self.budget = _Budget(MAX_XLSX_XML_BYTES, "spreadsheet")
        self.rows = self.cells = 0
        self.stopped: str | None = None
        self.no_value = self.bad_dates = self.hidden_rows = self.hidden_cols = 0
        self.wide = self.unresolved = False

    def part(self, name: str):
        """A part of the workbook, parsed, or None when it has none."""
        return ElementTree.fromstring(_read_zip_part(self.zf, name, self.budget)) if name in self.names else None

    def load_styles(self) -> None:
        self.kinds: list[str] = []
        try:
            root = self.part("xl/styles.xml")
            if root is None:
                return
            custom = {x.get("numFmtId"): _format_kind(x.get("formatCode") or "")
                      for x in _named(_first(root, "numFmts"), "numFmt")}
            for xf in _named(_first(root, "cellXfs"), "xf"):
                fid = xf.get("numFmtId") or "0"
                self.kinds.append(custom[fid] if fid in custom else _BUILTIN_FORMATS.get(int(fid), "none"))
        except (ElementTree.ParseError, *_ZIP_ERRORS):
            self.kinds, self.unresolved = [], True

    def load_strings(self) -> None:
        root = self.part("xl/sharedStrings.xml")
        self.strings = [self._string(si) for si in _named(root, "si")]

    @staticmethod
    def _string(el) -> str:
        """Plain or rich text; phonetic guides are left out."""
        return "".join((x.text or "") if _local(x) == "t" else "".join(t.text or "" for t in _named(x, "t"))
                       for x in el if _local(x) in ("t", "r")) if el is not None else ""

    def sheets(self) -> list[tuple[str, str, str]]:
        """(name, state, part) of each sheet, in the workbook's order."""
        root = self.part("xl/workbook.xml")
        self.date1904 = any((x.get("date1904") or "").lower() in _TRUE for x in _named(root, "workbookPr")) \
            if root is not None else False
        listed = list(_named(_first(root, "sheets") if root is not None else None, "sheet"))
        targets = {}
        rels = self.part("xl/_rels/workbook.xml.rels")
        for rel in _named(rels, "Relationship"):
            target = (rel.get("Target") or "").replace("\\", "/")
            if ".." in target.split("/") or (rel.get("TargetMode") or "").lower() == "external":
                continue
            path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else f"xl/{target}")
            if path.startswith("xl/") and path in self.names:
                targets[rel.get("Id")] = path

        def label(n: int) -> tuple[str, str]:
            el = listed[n] if n < len(listed) else None
            return (_one_line((el.get("name") if el is not None else "") or "") or f"Sheet {n + 1}",
                    (el.get("state") if el is not None else None) or "visible")
        if targets:
            ids = [next((v for k, v in el.attrib.items() if k.endswith("}id")), None) for el in listed]
            found = [(*label(n), targets[i]) for n, i in enumerate(ids) if i in targets]
            if found:
                return found
        parts = sorted((n for n in self.names if re.fullmatch(r"xl/worksheets/sheet\d*\.xml", n)), key=_natural)
        return [(*label(n), p) for n, p in enumerate(parts)]

    def _cell(self, c) -> str:
        kind = c.get("t") or "n"
        if kind == "inlineStr":
            return _one_line(self._string(_first(c, "is")))
        v = _first(c, "v")
        if v is None:
            self.no_value += _first(c, "f") is not None
            return ""
        raw = _one_line(v.text or "")
        if kind == "s":
            try:
                n = int(raw)
                return _one_line(self.strings[n]) if n >= 0 else ""
            except (ValueError, IndexError):
                return ""
        if kind == "b":
            return "TRUE" if raw in _TRUE else "FALSE"
        if kind != "n" or not raw:
            return raw
        try:
            shown = _render_serial(raw, self._style(c.get("s")), self.date1904)
        except (ValueError, OverflowError):                 # one absurd number must not refuse the file
            return raw
        if shown is None:
            self.bad_dates += 1
            return raw
        return shown

    def _style(self, index: str | None) -> str:
        try:
            n = int(index or 0)
            if n < 0:
                raise IndexError
            return self.kinds[n]
        except (ValueError, IndexError):
            self.unresolved = self.unresolved or index is not None
            return "none"

    def sheet_rows(self, root) -> list[str]:
        """The sheet's rows as text, empty ones left out, until a limit is reached."""
        hidden: list[tuple[int, int]] = []
        for col in _named(_first(root, "cols"), "col"):
            if (col.get("hidden") or "").lower() in _TRUE:
                try:
                    hidden.append((int(col.get("min") or 0) - 1, int(col.get("max") or 0) - 1))
                except ValueError:
                    pass
        out: list[str] = []
        widest = -1
        for row in _named(_first(root, "sheetData"), "row"):
            values: dict[int, str] = {}
            at = -1
            for c in _named(row, "c"):
                ref = _column(c.get("r") or "")
                at = at + 1 if ref is None else ref
                text = self._cell(c)
                if not text:
                    continue
                if at >= MAX_XLSX_COLS:
                    self.wide = True
                    continue
                values[at] = text
            if not values:
                continue
            if self.rows >= MAX_XLSX_ROWS:
                self.stopped = f"{MAX_XLSX_ROWS:,} rows"
                break
            if self.cells + len(values) > MAX_XLSX_CELLS:
                self.stopped = f"{MAX_XLSX_CELLS:,} cells"
                break
            self.rows += 1
            self.cells += len(values)
            widest = max(widest, *values)
            is_hidden = (row.get("hidden") or "").lower() in _TRUE
            self.hidden_rows += is_hidden
            out.append(("[hidden row] " if is_hidden else "")
                       + " | ".join(values.get(i, "") for i in range(max(values) + 1)))
        # Only columns the sheet uses: hiding everything to the right of a table is common and hides nothing.
        self.hidden_cols += sum(1 for i in range(widest + 1) if any(a <= i <= b for a, b in hidden))
        return out


def extract_xlsx(data: bytes) -> ExtractResult:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _extract_xlsx(_Workbook(zf))
    except ExtractError:
        raise
    except (ElementTree.ParseError, RecursionError, *_ZIP_ERRORS) as exc:
        raise ExtractError(422, f"the spreadsheet could not be read ({type(exc).__name__}); if it has a password, "
                                "save a copy without one") from None


def _extract_xlsx(book: _Workbook) -> ExtractResult:
    sheets = book.sheets()
    if not sheets:
        raise ExtractError(422, "not an Excel workbook (it has no worksheets)")
    book.load_styles()
    book.load_strings()
    out: list[str] = []
    hidden_sheets = 0
    for name, state, part in sheets:
        mark = {"hidden": " (hidden)", "veryHidden": " (very hidden)"}.get(state, "")
        hidden_sheets += bool(mark)
        if book.stopped:
            continue
        rows = book.sheet_rows(book.part(part))
        if rows:
            out += ["", f"=== Sheet: {name}{mark} ===", *rows]
    warnings = []
    hidden = [_plural(n, one) for n, one in ((hidden_sheets, "hidden sheet"), (book.hidden_rows, "hidden row"),
                                             (book.hidden_cols, "hidden column")) if n]
    if hidden:
        warnings.append(f"This workbook has {', '.join(hidden)}. Hidden content is included in the text; check "
                        "whether it should be.")
    if book.no_value:
        warnings.append(f"{book.no_value} formula cell(s) had no saved value; re-save the workbook in Excel or "
                        "LibreOffice if calculated values are needed.")
    if book.bad_dates:
        warnings.append(f"{book.bad_dates} date cell(s) held values that are not valid dates and are shown as raw "
                        "numbers.")
    if book.unresolved:
        warnings.append("Some spreadsheet cell styles could not be resolved; numeric date values may appear as Excel "
                        "serial numbers.")
    if book.wide:
        warnings.append(f"Some rows have more than {MAX_XLSX_COLS} columns; the columns after that were left out.")
    if book.stopped:
        warnings.append(f"This workbook has more than {book.stopped}; the rest was left out.")
    return ExtractResult("\n".join(out), warnings)


# ------------------------------------------------------------------ by file type

def extract(data: bytes, ext: str) -> ExtractResult:
    """The text of a file of any type read here (not PDFs or images), before the shared clean-up."""
    if ext in (".txt", ".md"):
        return ExtractResult(_decode(data))
    if ext in (".html", ".htm", ".xml"):
        return ExtractResult(html_text(_decode(data)))
    reader = {".docx": extract_docx, ".eml": extract_eml, ".csv": extract_csv, ".xlsx": extract_xlsx}.get(ext)
    if reader is None:
        raise ExtractError(415, f"unsupported file type {ext}")
    return reader(data)
