"""A saved research memo as a file to hand over: Markdown or Word (.docx).

Works on the dict server.item_detail() returns. Standard library only; reads no files, calls no network.

- The app's own links (#src=..., #provision=...) become their readable text.
- What a person typed (title, question, follow-up messages) and document names are plain text: never parsed
  as Markdown.
- build_footer() is the one place the source and privacy notes are worded; the browser's print view shows the
  same strings. app/web/src/lib/memoLibrary.ts mirrors the small text helpers here: keep the two in step.
"""
from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape

DEFAULT_TITLE = "Legal Research Memo"
VERIFICATION_NOTE = ("Block-quoted passages are the source's own words. Effect notes, topic headings, and section "
                     "summaries are not quotations; check them against the cited source.")
MAX_SLUG = 56
MAX_FOLLOWUP_HEADING = 120       # chat.followup cuts a message to this in its heading
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


# ---------------------------------------------------------------- text helpers

_APP_LINK = re.compile(r"\[((?:\\.|[^\]\\])*)\]\(#([^)\s]*)\)")
_SRC_ESCAPE = re.compile(r"\\([\\`*_\[\]<>|#])")
_CELL_ESCAPE = re.compile(r"\\([\\`*_\[\]<>])")        # a provision's name is in a table: "\|" stays escaped


def plain_links(md: str, keep_escapes: bool = False) -> str:
    """Links that only work inside the app, as their text. keep_escapes: the result is parsed as Markdown again,
    so a name such as Draft_<v2>_*final*.pdf must stay escaped. Port of plainLinks in copyText.ts."""
    def text(m: re.Match) -> str:
        if keep_escapes:
            return m.group(1)
        return (_SRC_ESCAPE if m.group(2).startswith("src=") else _CELL_ESCAPE).sub(r"\1", m.group(1))
    return _APP_LINK.sub(text, md)


def strip_leading_h1(md: str) -> str:
    """The memo without its own "# Research memo ..." title."""
    return re.sub(r"\A\s*# [^\n]*(?:\n[ \t]*)*(?:\n|\Z)", "", md)


def split_followup_section(section_md: str) -> tuple[str, str]:
    """("Follow-up 1: ...", the answer). The heading holds the user's words, so it is plain text."""
    if not section_md.startswith("## "):
        return "", section_md
    head, _, body = section_md.partition("\n")
    return head[3:].strip(), body.lstrip("\n")


def followup_extra_question(entry: dict) -> str | None:
    """The whole message, when the follow-up's heading shows only a part of it."""
    message = str(entry.get("message") or "").strip()
    if not message or message == message.splitlines()[0][:MAX_FOLLOWUP_HEADING]:
        return None
    return message


def export_filename(title_or_question: str, run: str, ext: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", title_or_question or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:MAX_SLUG].rstrip("-") or "research-memo"
    m = re.match(r"(\d{4})(\d{2})(\d{2})T", run or "")
    return f"localmemo-{slug}{'-' + '-'.join(m.groups()) if m else ''}.{ext}"


def format_model(model: str) -> str:
    return (model or "").replace("_", ":", 1)


def format_date(item: dict) -> str:
    """The memo's UTC date, "26 December 2026"; "" when none is recorded."""
    try:
        d = datetime.fromisoformat(str(item.get("created") or ""))
        d = d.astimezone(timezone.utc) if d.tzinfo else d
        year, month, day = d.year, d.month, d.day
    except ValueError:
        m = re.match(r"(\d{4})(\d{2})(\d{2})T", str(item.get("run") or ""))
        if not m or not 1 <= int(m.group(2)) <= 12:
            return ""
        year, month, day = (int(x) for x in m.groups())
    return f"{day} {_MONTHS[month - 1]} {year}"


def _metadata(item: dict) -> list[tuple[str, str]]:
    rows = [("Authority / Matter", _one_line(item.get("doc_title") or item.get("doc") or "")),
            ("Date", format_date(item)), ("Local model", format_model(item.get("model") or ""))]
    return [(k, v) for k, v in rows if v]


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def _title(item: dict) -> str:
    return _one_line(item.get("title")) or DEFAULT_TITLE


# ---------------------------------------------------------------- footer

def _count(n, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _duration(seconds) -> str:
    s = round(seconds)
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60}s"


def build_footer(item: dict) -> dict:
    """The notes at the end of every export. Every sentence must be true for any chat: files can be sent as
    they are (skipRedaction), and a matter's record holds only its latest mapping."""
    units, build = item.get("units") or {}, item.get("build") or {}
    read = " across ".join(_count(units[k], word) for k, word in (("units", "passage"), ("sections", "section"))
                           if units.get(k) is not None)
    took = _duration(build["seconds"]) if build.get("seconds") is not None else ""
    detail = ", ".join(x for x in (read, took) if x)
    model = format_model(item.get("model") or "")
    summary = ""
    if model or detail:
        summary = "Compiled locally" + (f" with {model}" if model else "") + (f" ({detail})" if detail else "") + "."
    return {"verification_note": VERIFICATION_NOTE, "source_summary": summary, "privacy_record": _privacy(item)}


def _privacy(item: dict) -> str:
    if item.get("kind") == "evaluation":
        return f"Recorded evaluation run ({item.get('sent_total') or 0:,} characters sent to evaluation readers)."
    egress = item.get("egress") or {}
    if egress.get("kind") != "matter":
        return "0 characters sent — nothing left this computer."
    text = ("0 characters sent by this research chat. The matter's documents were sent to Savant for mapping after "
            "approval in LocalMemo")
    chars, day = egress.get("outbound_chars"), re.match(r"\d{4}-\d{2}-\d{2}", str(egress.get("mapped_at") or ""))
    known = [x for x in (f"{chars:,} characters" if chars is not None else "", day.group() if day else "") if x]
    return text + (f"; most recent recorded mapping: {', '.join(known)}." if known else ".")


def _footer_lines(item: dict, include_privacy: bool) -> list[str]:
    footer = build_footer(item)
    keys = ("verification_note", "source_summary") + (("privacy_record",) if include_privacy else ())
    return [footer[k] for k in keys if footer[k]]


# ---------------------------------------------------------------- Markdown

def _md_escape(s: str) -> str:
    """Plain text for one line of Markdown: memo_pipeline.md_inline's rules, plus a line that is only "---" or
    "===", which would turn the line above it into a heading."""
    s = re.sub(r"[\\`*\[\]<>|]|(?<!\w)_|_(?!\w)", lambda m: "\\" + m.group(), s)
    return re.sub(r"^(?=#|[-=]+\s*$)", r"\\", s)


def _md_plain(text: str) -> str:
    """Typed text with its own line breaks."""
    paragraphs = re.split(r"\n\s*\n", str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip())
    return "\n\n".join("  \n".join(_md_escape(ln.strip()) for ln in p.split("\n")) for p in paragraphs)


def render_markdown(item: dict, include_privacy: bool = False) -> str:
    parts = [f"# {_md_escape(_title(item))}",
             "\n".join(f"- **{k}:** {_md_escape(v)}" for k, v in _metadata(item)),
             "## Question", _md_plain(item.get("question")), "---",
             plain_links(strip_leading_h1(item.get("memo") or ""), keep_escapes=True).strip()]
    for entry in item.get("followups") or []:
        heading, body = split_followup_section(entry.get("section_md") or "")
        if heading:
            parts.append(f"## {_md_escape(heading)}")
        parts.append(_md_plain(followup_extra_question(entry) or ""))
        parts.append(plain_links(body, keep_escapes=True).strip())
    parts.append("---")
    parts += [_md_escape(x) for x in _footer_lines(item, include_privacy)]
    return "\n\n".join(p for p in parts if p) + "\n"


# ---------------------------------------------------------------- Word: runs

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
# Control characters, lone surrogates and the two non-characters: not allowed in XML.
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_PUNCT = "\\`*_[]<>|#"


def _run(text: str, bold: bool = False, italic: bool = False, code: bool = False) -> str:
    text = _XML_ILLEGAL.sub("", text)
    if not text:
        return ""
    props = (('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>' if code else "")
             + ("<w:b/>" if bold else "") + ("<w:i/>" if italic else ""))
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{escape(ln)}</w:t>' if ln else "" for ln in text.split("\n"))
    return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{body}</w:r>"


def _code_end(s: str, i: int) -> tuple[int, int]:
    """For the backticks at i: how many, and where the matching ones start (-1: none, so they are text)."""
    n = len(s) - i - len(s[i:].lstrip("`"))
    m = re.compile(rf"(?<!`)`{{{n}}}(?!`)").search(s, i + n)
    return n, m.start() if m else -1


def _closing(s: str, i: int, size: int) -> int:
    """Where the "*" (size 1) or "**" (size 2) opened just before i closes, or -1. Skips escaped characters,
    code spans and the other kind of emphasis inside."""
    inner_open = False
    while i < len(s):
        c = s[i]
        if c == "\\" and s[i + 1:i + 2] and s[i + 1] in _PUNCT:
            i += 2
        elif c == "`":
            n, end = _code_end(s, i)
            i = end + n if end >= 0 else i + n
        elif c == "*":
            n = len(s) - i - len(s[i:].lstrip("*"))
            closes = not s[i - 1].isspace()
            if n == size and closes:
                return i
            if n >= 3 and closes:
                return i + (3 - size) if inner_open else i
            if n == 3 - size:
                inner_open = not inner_open
            i += n
        else:
            i += 1
    return -1


def _inline(s: str, bold: bool = False, italic: bool = False) -> str:
    """One line of Markdown as runs, read once from left to right: an escaped character is text and never
    opens or closes anything."""
    out: list[str] = []
    buf: list[str] = []

    def flush():
        if buf:
            out.append(_run("".join(buf), bold, italic))
            buf.clear()

    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and s[i + 1:i + 2] and s[i + 1] in _PUNCT:
            buf.append(s[i + 1])
            i += 2
        elif c == "`":
            n, end = _code_end(s, i)
            if end < 0:
                buf.append("`" * n)
                i += n
                continue
            code = s[i + n:end]
            if code.strip() and code[0] == code[-1] == " ":
                code = code[1:-1]
            flush()
            out.append(_run(code, bold, italic, code=True))
            i = end + n
        elif c == "*":
            for size in (3, 2, 1):
                start = i + size
                if not s.startswith("*" * size, i) or not s[start:start + 1] or s[start].isspace():
                    continue
                end = s.find("***", start) if size == 3 else _closing(s, start, size)
                if end > start:
                    flush()
                    out.append(_inline(s[start:end], bold or size > 1, italic or size != 2))
                    i = end + size
                    break
            else:
                n = len(s) - i - len(s[i:].lstrip("*"))
                buf.append("*" * n)
                i += n
        else:
            buf.append(c)
            i += 1
    flush()
    return "".join(out)


# ---------------------------------------------------------------- Word: blocks

INDENT = 432                    # twips a list item's text moves in; its number hangs in that space
QUOTE_INDENT = 240
TEXT_WIDTH = 9360               # Letter with 1" margins
_GOLD, _TINT, _GREY = "B88F2F", "F7F5EE", "D4D1C7"

_HEADING = re.compile(r"\s*(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
_RULE = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_QUOTE = re.compile(r"\s*> ?")
_ITEM = re.compile(r"(\s*)([-*+]|\d{1,9}[.)])(?:(\s+)(.*)|$)")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")


def _p(runs: str, style: str = "", left: int = 0, hanging: int = 0, extra: str = "") -> str:
    hang = f' w:hanging="{hanging}"' if hanging else ""
    props = ((f'<w:pStyle w:val="{style}"/>' if style else "") + extra
             + (f'<w:ind w:left="{left}"{hang}/>' if left else ""))
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{runs}</w:p>"


def _cells(line: str) -> list[str]:
    """A table row's cells: only an unescaped "|" divides them, and "\\|" is a "|" in the cell."""
    cells, cell, i, line = [], "", 0, line.strip()
    if line.startswith("|"):
        i = 1
    closed = False
    while i < len(line):
        closed = False
        if line[i] == "\\" and i + 1 < len(line):
            cell += "|" if line[i + 1] == "|" else line[i:i + 2]
            i += 2
            continue
        if line[i] == "|":
            cells.append(cell.strip())
            cell, closed = "", True
        else:
            cell += line[i]
        i += 1
    if not closed:
        cells.append(cell.strip())
    return cells


def _is_table(lines: list[str], i: int) -> bool:
    return ("|" in lines[i] and i + 1 < len(lines) and "-" in lines[i + 1] and "|" in lines[i + 1]
            and bool(_TABLE_RULE.match(lines[i + 1])) and len(_cells(lines[i])) == len(_cells(lines[i + 1])))


def _table(rows: list[list[str]], left: int) -> str:
    width = max(TEXT_WIDTH - left, 2400)
    weights = [min(max(8, *(len(r[c]) for r in rows)), 60) for c in range(len(rows[0]))]
    sizes = [width * w // sum(weights) for w in weights]
    border = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="{_GREY}"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(sizes)}" w:type="dxa"/><w:tblInd w:w="{left}" w:type="dxa"/>'
           f'<w:tblBorders>{border}</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar>'
           '<w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/>'
           '<w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>'
           + "".join(f'<w:gridCol w:w="{s}"/>' for s in sizes) + "</w:tblGrid>"]
    for n, row in enumerate(rows):
        out.append(f'<w:tr><w:trPr><w:cantSplit/>{"" if n else "<w:tblHeader/>"}</w:trPr>')
        for size, cell in zip(sizes, row):
            shade = "" if n else f'<w:shd w:val="clear" w:color="auto" w:fill="{_TINT}"/>'
            out.append(f'<w:tc><w:tcPr><w:tcW w:w="{size}" w:type="dxa"/>{shade}</w:tcPr>'
                       + _p(_inline(cell, bold=n == 0), "TableText") + "</w:tc>")
        out.append("</w:tr>")
    return "".join(out) + "</w:tbl>" + _p("", "TableText")       # Word joins two tables with nothing between


def _starts_block(lines: list[str], i: int) -> bool:
    """Whether a line ends the paragraph above it. A number other than 1 is a sentence's own ("... in\\n2019. ")."""
    ln = lines[i]
    m = _ITEM.match(ln)
    return bool(_HEADING.match(ln) or _RULE.match(ln) or _QUOTE.match(ln) or _FENCE.match(ln)
                or (m and m.group(4) and (m.group(2) in "-*+" or m.group(2)[:-1] == "1")) or _is_table(lines, i))


def _soft(line: str) -> str:
    """A paragraph's line, joined to the next by a space, or by a line break when it ends in two spaces."""
    return line.strip() + ("\n" if line.endswith("  ") else " ")


def _blocks(lines: list[str], left: int = 0, quote: bool = False, marker: str = "") -> str:
    """Markdown lines as paragraphs and tables, each moved in by `left`. A quotation or a list item is read
    again with its own marks taken off. `marker` is the number or bullet of the item these lines are in."""
    style = "Quote" if quote else "ListParagraph" if left else ""
    out: list[str] = []

    def put(xml: str):
        nonlocal marker
        if marker:                      # the item opens with something other than a paragraph
            out.append(_p(_run(marker), style, left, INDENT))
            marker = ""
        out.append(xml)

    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
        elif m := _FENCE.match(ln):
            fence, i = m.group(1), i + 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith(fence):
                code.append(lines[i])
                i += 1
            i += 1
            put(_p(_run("\n".join(code), code=True), style, left))
        elif m := _HEADING.match(ln):
            put(_p(_inline(m.group(2)), f"Heading{min(len(m.group(1)), 4)}", left))
            i += 1
        elif _RULE.match(ln):
            put(_rule(left))
            i += 1
        elif _QUOTE.match(ln):
            inner = []
            while i < len(lines) and (q := _QUOTE.match(lines[i])):
                inner.append(lines[i][q.end():])
                i += 1
            put(_blocks(inner, left + QUOTE_INDENT, quote=True))
        elif _is_table(lines, i):
            rows, i = [_cells(ln)], i + 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                row = _cells(lines[i])
                rows.append((row + [""] * len(rows[0]))[:len(rows[0])])
                i += 1
            put(_table(rows, left))
        elif m := _ITEM.match(ln):
            space = len(m.group(3) or " ")
            offset = len(m.group(1)) + len(m.group(2)) + (space if space <= 4 else 1)
            inner, i = [m.group(4) or ""], i + 1
            while i < len(lines):
                nxt = lines[i]
                depth = len(nxt) - len(nxt.lstrip())
                if not nxt.strip() or depth >= offset:
                    inner.append(nxt[offset:])
                elif lines[i - 1].strip() and not _starts_block(lines, i) and not _ITEM.match(nxt):
                    inner.append(nxt.strip())               # a paragraph's next line may start further left
                else:
                    break
                i += 1
            put(_blocks(inner, left + INDENT, quote, "•" if m.group(2) in "-*+" else m.group(2)))
        else:
            text, i = [_soft(ln)], i + 1
            while i < len(lines) and lines[i].strip() and not _starts_block(lines, i):
                text.append(_soft(lines[i]))
                i += 1
            runs = _inline("".join(text).strip())
            if marker:
                runs, marker = _run(marker) + "<w:r><w:tab/></w:r>" + runs, ""
                out.append(_p(runs, style, left, INDENT))
            else:
                out.append(_p(runs, style, left))
    if marker:                          # an empty item
        out.append(_p(_run(marker), style, left, INDENT))
    return "".join(out)


def _rule(left: int = 0) -> str:
    return _p("", "", left, extra=f'<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="{_GREY}"/></w:pBdr>')


def _md_blocks(md: str) -> str:
    text = plain_links(md, keep_escapes=True).replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    return _blocks(text.split("\n"))


# ---------------------------------------------------------------- Word: package

_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_CONTENT_TYPES = _XML + (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')


def _rels(kind: str, target: str) -> str:
    return _XML + ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                   f'{kind}" Target="{target}"/></Relationships>')


def _style(sid: str, name: str, ppr: str, rpr: str = "") -> str:
    return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="Normal"/>'
            f'<w:qFormat/><w:pPr>{ppr}</w:pPr>{f"<w:rPr>{rpr}</w:rPr>" if rpr else ""}</w:style>')


def _styles() -> str:
    headings = "".join(
        _style(f"Heading{n}", f"heading {n}",
               f'<w:keepNext/><w:keepLines/><w:spacing w:before="{before}" w:after="100"/>'
               f'<w:outlineLvl w:val="{n - 1}"/>', f'<w:b/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
        for n, before, size in ((1, 0, 34), (2, 320, 27), (3, 260, 24), (4, 220, 22)))
    muted = '<w:color w:val="555555"/><w:sz w:val="18"/><w:szCs w:val="18"/>'
    return _XML + (
        f'<w:styles xmlns:w="{_W}"><w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/>'
        '<w:szCs w:val="22"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
        '<w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        + headings
        + _style("Quote", "Quote",
                 f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="{_GOLD}"/></w:pBdr>'
                 f'<w:shd w:val="clear" w:color="auto" w:fill="{_TINT}"/><w:ind w:left="{QUOTE_INDENT}"/>',
                 '<w:rFonts w:ascii="Georgia" w:hAnsi="Georgia" w:cs="Georgia"/><w:sz w:val="21"/><w:szCs w:val="21"/>')
        + _style("ListParagraph", "List Paragraph", f'<w:ind w:left="{INDENT}"/>')
        + _style("TableText", "Table Text", '<w:spacing w:after="0"/>', '<w:sz w:val="20"/><w:szCs w:val="20"/>')
        + _style("Metadata", "Memo Metadata", '<w:spacing w:after="40"/>', muted)
        + _style("MemoFooter", "Memo Footer", '<w:spacing w:after="80"/>', muted)
        + "</w:styles>")


def _plain(text: str) -> str:
    return _run(str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip())


def _document(item: dict, include_privacy: bool) -> str:
    out = [_p(_run(_title(item)), "Heading1")]
    out += [_p(_run(f"{k}: ", bold=True) + _run(v), "Metadata") for k, v in _metadata(item)]
    out += [_p(_run("Question"), "Heading2"), _p(_plain(item.get("question"))), _rule(),
            _md_blocks(strip_leading_h1(item.get("memo") or ""))]
    for entry in item.get("followups") or []:
        heading, body = split_followup_section(entry.get("section_md") or "")
        if heading:
            out.append(_p(_run(heading), "Heading2"))
        extra = followup_extra_question(entry)
        if extra:
            out.append(_p(_plain(extra)))
        out.append(_md_blocks(body))
    out.append(_rule())
    out += [_p(_run(x), "MemoFooter") for x in _footer_lines(item, include_privacy)]
    return _XML + (f'<w:document xmlns:w="{_W}"><w:body>{"".join(out)}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
                   '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" '
                   'w:gutter="0"/></w:sectPr></w:body></w:document>')


def render_docx(item: dict, include_privacy: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _rels("officeDocument", "word/document.xml"))
        z.writestr("word/_rels/document.xml.rels", _rels("styles", "styles.xml"))
        z.writestr("word/styles.xml", _styles())
        z.writestr("word/document.xml", _document(item, include_privacy))
    return buf.getvalue()
