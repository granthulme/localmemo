# Plan: deliverable memo export and searchable memo library

## Context

LocalMemo's deliverable is a legal research memo grounded in source quotations and citations. Once a lawyer uses LocalMemo regularly across matters and statutes, three workflow gaps appear immediately:

1. **No client-ready memo export.**
   - In `app/web/src/components/ChatThread.tsx:381-403`, the only way to get a memo out of the app is copying raw Markdown to the clipboard (even though client matter intake answers already support file download via `GET /api/matters/<id>/answers` in `app/web/src/components/MatterDetailView.tsx:375-380`).
   - Lawyers need to drop research memos into a matter file, Word brief, or partner email as a clean **Word (`.docx`)**, **print-ready PDF**, or standalone **Markdown (`.md`)** document—with internal app links (`#src=...`, `#provision=...`) stripped to readable text, an accurate source/verification note always included, and an optional privacy & mapping record included only when requested at export.

2. **No way to organize, rename, or delete saved research chats.**
   - `app/web/src/components/MatterRow.tsx:65-160` and `app/web/src/components/MatterActionDialogs.tsx:18-126` already support right-click context menus, hover `…` buttons, Rename, Pin, Archive, and Delete for client matters (`PATCH`/`DELETE /api/matters/<id>`).
   - Saved research chats (`runs/*-chat`) have **no rename or delete routes** in `app/server.py` (`do_PATCH`, `do_DELETE`). Mistaken queries, drafts, and outdated runs accumulate permanently in `Recents`, and auto-truncated question text cannot be given a concise legal memo title (e.g., *"Sustainability reporting phase-in — Group 2"*).

3. **Sidebar search only matches the initial question string.**
   - `app/web/src/components/ChatSidebar.tsx:98-109` filters client-side solely on `it.question.toLowerCase().includes(q)`.
   - A lawyer cannot search past research by a **cited provision** (`s 1707B`, `52.232-12`, `D3:§206.5`, `D3:206.5`), a **quoted statutory phrase**, a **follow-up question**, or a **matter name**.

## Goal

Turn LocalMemo's `Recents` list into a practical, searchable legal research library with client-ready memo exports:

- **Export workspace memos** as `.docx`, `.md`, or (for user chats) print-ready PDF (`window.print()` with a dedicated light-mode legal memo `@media print` stylesheet and link-stripped print markup). Always include a short, accurate source/verification note; make the privacy & mapping record opt-in at export (default off).
- **Rename and delete user chats** (`runs/*-chat`) cleanly from both the sidebar (matching `MatterRow`'s context menu + `…` pattern) and the thread view, while keeping recorded evaluation runs (`runs/*-memo-dialogue`) and demo items strictly read-only.
- **Search across all workspace memos** by title, question, matter/authority name, normalized memo/follow-up text, and decoded/normalized cited provisions, returning safe `{before, match, after}` plain-text snippets locally with zero network calls.
- **Zero new dependencies.** `.docx` generation uses Python's standard library (`zipfile` + `xml.sax.saxutils`) only; PDF uses browser native print CSS; zero new npm packages.

## Facts about the code this plan relies on (verify first)

1. **Dependencies & server constraints:**
   - `requirements.txt:1-2` contains only `openai==3.68.0` and `pypdf==7.3.1`. `app/server.py` uses Python standard library only.
   - `app/web/package.json`, `app/web/pnpm-lock.yaml`, and `app/web/vite.config.ts` have local uncommitted `screensquire` dev edits and MUST NOT be modified.
2. **Chat, matter & run storage (`harness/chat.py`, `harness/matters.py`, `app/server.py`):**
   - User chats live in `runs/<stamp>-chat/<model>/<qid>/` with `question.json`, `memo.md`, `state.json`, `followups.jsonl` (optional), `trace.jsonl`.
   - `app/server.py:76` defines `_SAFE = re.compile(r"^[A-Za-z0-9._:\-]+$")` (which matches `.` and `..` unless excluded separately).
   - `app/server.py:482-494` (`chat_folder`) enforces `_SAFE` and `x not in (".", "..")`, `_is_chat(run)` (403 for evaluation runs), containment inside `RUNS.resolve()`, and existence of `state.json` (404 otherwise). By contrast, `GET /api/item/<run>/<model>/<qid>` (`app/server.py:872-873`) and `GET /api/demo/item/...` (`_get_demo`) currently check only `_SAFE`, and `Handler.do_GET` has no outer `except ChatError` clause.
   - `app/server.py:472-473` (`_chat_active`, `_chat_lock`) track whether a follow-up job is running. `start_followup` (`app/server.py:497-536`) currently validates `chat_folder()` before acquiring `_chat_lock`.
   - `app/server.py:224-268` (`list_runs`) reads `question.json` via `_live_question()` and returns `[{"run", "items": [{run, model, id, doc, question, set, readers, ...}]}]`. Evaluation runs are listed only when they have recorded readers (`app/server.py:237`).
   - `app/server.py:304-347` (`item_detail`) returns `kind`, `memo`, `memo_full`, `followups`, `doc_title`, `doc_chars`, `build`, `units`, `sent_total`, `egress`, and `_matter_detail` (`app/server.py:350-366`) falls back to `question.json`'s `matter_title` snapshot when a matter is deleted.
   - `harness/matters.py:2439-2440` (`run_send`) overwrites `mapped_at` and `outbound_chars` on each mapping, and files marked `skipRedaction` are sent to Savant as written.
3. **Memo structure, citations, and links (`harness/memo_pipeline.py`, `harness/chains.py`, `harness/chat.py`, `app/web/src/lib/copyText.ts`):**
   - `memo_pipeline.py:798-805` (`memo_head`) opens every initial memo with `# Research memo — {doc.title}{title_note}`.
   - `chat.py:222-223` (`followup`) opens every follow-up's `section_md` with `## Follow-up {n}: {message.splitlines()[0][:120]}`.
   - `memo_pipeline.py:588-598` (`quote_block`) separates quoted subdivisions with `\n>\n`; `md_inline` (`memo_pipeline.py:601-604`) escapes Markdown punctuation with backslashes.
   - `memo_pipeline.py:697-710` (`cite`) percent-encodes keys with `urllib.parse.quote(key, safe="")` (e.g., `#src=D3%3A%C2%A7206.5&lines=12-18&cols=0-94`) and puts `line N` or `lines N–M` in the visible link label.
   - `chains.py:359-398` (`render`) emits `## Governing Provisions` tables with map-derived `Effect` summaries, `[**name**](#provision=n)` links, inline code status tags in headings/tables, and `*Exact wording not found here. Open the section to check it.*` when a quote is absent.
   - Saved memos can contain nested ordered/unordered lists holding indented paragraphs, blockquotes, and nested sub-lists.
   - `app/web/src/lib/copyText.ts:16-20` (`plainLinks`) strips `#src=...` and `#provision=...` links and unescapes Markdown escapes in the label (preserving `\|` for `#provision=` links).
4. **UI primitives & layout (`app/web/src/`):**
   - `app/web/src/components/ChatThread.tsx:206` sets `isChat = item.kind === "chat" || Object.keys(item.readers).length === 0`; only `isChat` renders the memo body and `Copy memo` (`ChatThread.tsx:381-403`). Evaluation runs render reader rounds instead.
   - `app/web/src/components/ui/dropdown-menu.tsx:148-174` exports `DropdownMenuCheckboxItem` and renders `data-slot="dropdown-menu-content"`; `context-menu.tsx` renders `data-slot="context-menu-content"`; `tooltip.tsx` renders `data-slot="tooltip-content"`.
   - `app/web/src/components/LegalMarkdown.tsx:52-88` renders `#src=` and `#provision=` as `<a>` anchors.
   - `app/web/src/App.tsx:584`, `627`, and `ChatThread.tsx:241` nest `h-screen w-screen overflow-hidden`, `overflow-hidden`, and `overflow-y-auto` scroll containers, and `App.tsx` renders `<ChatThread />` without a `key`.
   - `app/web/src/index.css` defines Obsidian & Gold light/dark tokens (`--foreground`, `--muted`, `--muted-foreground`, `--border`, `--citation`, `--citation-border`, etc.) and `.chat-prose`, with no `@media print` rules yet.

If any described behavior or named symbol differs in the working tree (ignoring harmless line-number shifts), stop and report before editing.

## Rollout

- **Branch base & workflow.** Cut `feat/memo-export-and-library` directly from current `main` (which matches every fact verified above). Never commit to `main`. If `background-research-jobs` lands on `main` first, whichever branch merges second must rebase onto `main`, re-verify the overlapping sections (`start_followup`, `ChatSidebar.tsx`, `ChatThread.tsx`, `App.tsx`), and rebuild `app/web/dist/` before merging. Do not merge `feat/memo-export-and-library` into `main` until after the Gemini audit passes.
- **Unmodified files.** Do not touch `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`. Keep the dictation button and send button in `AskChatView.tsx` and `ChatThread.tsx` unchanged.
- **Dependencies.** Zero new Python or npm dependencies.
- **Build artifact.** Rebuild `app/web/dist/` (`pnpm --dir app/web run build`) after frontend changes pass typecheck and unit tests.

## Design

### 1. Stdlib-Only Memo Export (`harness/export_memo.py`, new)

One self-contained Python module using only the standard library (`io`, `re`, `zipfile`, `datetime`, `xml.sax.saxutils`). It never reads `.env`, never makes network calls, and never exposes internal file paths.

#### Link stripping, de-duplication, and filenames

- `plain_links(md: str, keep_escapes: bool = False) -> str`:
  - Strips `[text](#src=...)` and `[text](#provision=...)` links to `text`.
  - When `keep_escapes=False` (default, matching clipboard copy), unescapes `md_inline` backslash escapes identically to `copyText.ts:plainLinks` (preserving `\|` in table cells for `#provision=` links).
  - When `keep_escapes=True`, keeps the label's `md_inline` backslash escapes intact so subsequent Markdown parsing (`.md` export, `.docx` parser, and browser print via `react-markdown` + `rehype-sanitize`) preserves literal `*`, `_`, and `<...>` characters in filenames or section labels (e.g., `Draft_<v2>_*final*.pdf`) instead of turning them into italics or dropping angle-bracketed text.
- `strip_leading_h1(md: str) -> str`: removes a leading `# ...` heading line (such as `# Research memo — <doc title>` from `memo_pipeline.memo_head`) plus any immediately following blank lines so exports do not duplicate the document title.
- `split_followup_section(section_md: str) -> tuple[str, str]`: splits a follow-up's `section_md` into `(heading_text, body_md)` when the first line starts with `## ` (returning `("", section_md)` otherwise) so exports can render the heading cleanly, place any full multi-line/long follow-up message directly below it as plain text, and render `body_md` as Markdown.
- `followup_extra_question(entry: dict) -> str | None`: `chat.followup` already writes `## Follow-up N: {message.splitlines()[0][:120]}` at the top of `section_md`. Return the full `message` only when it differs from that truncated first line (i.e., multi-line message or `len(message.strip()) > 120`), otherwise `None` so short follow-up questions are never duplicated.
- `export_filename(title_or_question: str, run: str, ext: str) -> str`:
  - Sanitizes the title/question into a lowercase ASCII slug (max 56 chars, fallback `"research-memo"`), appends `YYYY-MM-DD` parsed from `run` (if present), and returns `localmemo-<slug>-<date>.<ext>`.

#### Single-source verification & optional privacy footer (`build_footer`)

One Python function `build_footer(item: dict) -> dict` computes the exact footer strings used by `.md`, `.docx`, and the browser print view (via `item_detail(...)`, preventing any wording drift across formats):

- **`verification_note`** (always included):
  > *"Block-quoted passages are the source's own words. Effect notes, topic headings, and section summaries are not quotations; check them against the cited source."*
  (No blanket "verified word-for-word" or "No local-model legal conclusions" claims, because `chains.render`, `render_chain`, and `mp.related` include map summaries and occasional *"Exact wording not found here."* notes.)
- **`source_summary`** (always included when present):
  - Compact factual build line from `units`, `model`, and `build.seconds` (e.g., `"Compiled locally with qwen3.5:4b (42 passages across 12 sections, 1m 14s)."` — omitting missing fields cleanly).
- **`privacy_record`** (omitted by default; included **only** when `include_privacy=True` / `privacy=1` is requested):
  - Public-law chat: `"0 characters sent — nothing left this computer."`
  - Client-matter chat (wording that stays strictly true even when files use `skipRedaction` or the matter has been re-mapped, since `matters.run_send` records only the latest mapping):
    - When `outbound_chars` and/or `mapped_at` are recorded: `"0 characters sent by this research chat. The matter's documents were sent to Savant for mapping after approval in LocalMemo; most recent recorded mapping: N characters, YYYY-MM-DD."` (omitting whichever of `outbound_chars` or `mapped_at` is missing cleanly).
    - When neither is recorded: `"0 characters sent by this research chat. The matter's documents were sent to Savant for mapping after approval in LocalMemo."`
  - Recorded evaluation run: `"Recorded evaluation run (N characters sent to evaluation readers)."`

#### Export payload structure & plain-text treatment of user-typed fields

Built from the `item_detail(...)` dict. All user-typed or raw metadata fields (`title`, `doc_title`, `question`, follow-up heading text, and the full follow-up `message` when `followup_extra_question(entry)` is emitted) are treated strictly as **plain text** (never parsed as Markdown):
- **Header metadata:**
  - Document title: custom `title` if set, else `"Legal Research Memo"`.
  - Authority / Matter: `doc_title`.
  - Date: formatted UTC date from `created` (or `run` stamp).
  - Local model: formatted model name (e.g. `qwen3.5:4b`).
- **Question section:** full original `question`.
- **Research memo body:**
  - `plain_links(strip_leading_h1(item["memo"]), keep_escapes=True)`.
  - For chats with `followups`, split each `entry["section_md"]` via `split_followup_section` into `(heading_text, body_md)`: emit `heading_text` as a level-2 heading (plain text), emit `followup_extra_question(entry)` as plain text preserving line breaks when non-empty, and emit `plain_links(body_md, keep_escapes=True)` as Markdown.
- **Footer section:**
  - Always emit `footer["verification_note"]` and (if non-empty) `footer["source_summary"]`.
  - Emit `footer["privacy_record"]` **only** when `include_privacy=True`.

#### Markdown renderer (`render_markdown(item: dict, include_privacy: bool = False) -> str`)

- Emits clean, portable CommonMark/GFM with no `#src=`/`#provision=` anchors, no duplicated leading H1 or short follow-up questions, and the footer matching `include_privacy`.
- Escapes all plain-text user/metadata fields (`title`, `doc_title`, `question`, follow-up `heading_text`, and any emitted full follow-up `message`) with the same escaping rules as `memo_pipeline.md_inline` (escaping `\`, `` ` ``, `*`, `_`, `[`, `]`, `<`, `>`, `|`, and leading `#` on every line via `re.M`) so `<v2>`, `*x*`, `|`, and lines starting with `#` never become HTML tags, formatting, or headings in Markdown viewers.
- Passes memo and follow-up bodies through `plain_links(..., keep_escapes=True)`.

#### Word OOXML renderer (`render_docx(item: dict, include_privacy: bool = False) -> bytes`)

Generates a valid `.docx` ZIP package in memory (`io.BytesIO`, `zipfile.ZIP_DEFLATED`) containing:
- `[Content_Types].xml`
- `_rels/.rels`
- `word/_rels/document.xml.rels`
- `word/styles.xml` (Heading 1–4 with `keepNext`, Normal, Quote block with left border `#B88F2F` + light tint `#F7F5EE` + Georgia serif, ListParagraph, Table header shading, Metadata/Footer muted small text)
- `word/document.xml`

Plain-text fields (`title`, `doc_title`, `question`, follow-up `heading_text`, and any emitted full follow-up `message`) are written directly as plain OOXML text runs preserving line breaks (`<w:br/>` or separate paragraphs per line, bypassing the Markdown parser) so `<v2>`, `*x*`, `|`, and leading `#` render literally.

Indentation-aware Markdown-to-OOXML block & inline parser (operating on `plain_links(..., keep_escapes=True)` memo/follow-up bodies and covering every construct `memo_pipeline.py`, `chains.py`, and `chat.py` emit, including nested structures in real saved memos):
- **Block nesting & list indentation:** Track leading-space indentation depth (`list_indent_twips`). Ordered (`1. `) and unordered (`- ` / `* `) list items may contain indented continuation paragraphs, indented blockquotes (`>`), and further nested ordered/unordered sub-lists, each receiving cumulative `<w:ind w:left="..."/>` indentation so nested structure is preserved and no output paragraph ever begins with a literal `>`.
- **Headings** `#`..`######` → `Heading1`..`Heading4` (`keepNext` set), parsed through the inline tokenizer so inline code (e.g. `` #### 1. Clause `superseded` ``), bold, italic, and escapes render cleanly.
- **Blockquotes** (`>` lines, including multi-paragraph `>` / `>\n>` legal quotes from `memo_pipeline.quote_block`, both top-level and inside list items) → `Quote` paragraph style with left border, serif font, and additive indentation when nested inside a list.
- **GFM pipe tables** (`| ... |` with separator row `|---|---|`) → `<w:tbl>` with borders, cell padding, header row bold + shaded + `tblHeader` repeat across page breaks. Split cells on **unescaped** `|` only so `\|` inside a cell becomes a literal `|` without corrupting column alignment.
- **Horizontal rules** (`---`) → bottom-bordered spacer paragraph.
- **Single-pass left-to-right inline tokenizer** inside paragraphs, headings, quotes, list items, and table cells:
  1. Outside a code span, a backslash followed by a Markdown punctuation character (`\`, `` ` ``, `*`, `_`, `[`, `]`, `<`, `>`, `|`, `#`) is consumed first and emitted immediately as a literal text character that can never open or close emphasis or code spans (so `Draft\_\<v2\>\_\*final\*.pdf` emits literal `Draft_<v2>_*final*.pdf` with zero italics and zero dropped characters).
  2. An unescaped backtick opens an inline code span until the matching closing backtick; inside a code span, backslashes are left literal as written (CommonMark rules) and rendered with a monospace run.
  3. Unescaped `**...**` emits bold runs and unescaped `*...*` emits italic runs, scanning their inner content with the same escape-first tokenizer.
  4. All emitted run text is stripped of XML-illegal control characters (`[\x00-\x08\x0b\x0c\x0e-\x1f]`) and XML-escaped with `xml.sax.saxutils.escape`.

### 2. Chat Management, Path Hardening & Full-Text Search Backend (`harness/chat.py`, `harness/search_runs.py`, `app/server.py`)

#### Shared path validation helper & `do_GET` error handling (`app/server.py`)

- Extract `item_folder(run: str, model: str, qid: str, scope: str = "workspace") -> Path`:
  - Rejects any component failing `_SAFE.match(x)` or equal to `.` or `..` with `ChatError(HTTPStatus.BAD_REQUEST, "bad path")`.
  - Resolves `(runs_root(scope) / run / model / qid).resolve()` and asserts `runs_root(scope).resolve() in folder.parents` (else `ChatError(HTTPStatus.BAD_REQUEST, "bad path")`).
- Update `chat_folder()` to call `item_folder(run, model, qid, scope="workspace")` first, then enforce `_is_chat(run)` (403) and `(folder / "state.json").is_file()` (404).
- Use `item_folder()` in `GET /api/item/<run>/<model>/<qid>`, `GET /api/item/<run>/<model>/<qid>/export`, and `GET /api/demo/item/<run>/<model>/<qid>`.
- Add `except ChatError as e: return self._json({"error": e.message, **e.extra}, e.status)` to the outer `try` block in `Handler.do_GET` (which also covers `_get_demo` since it is dispatched inside `do_GET`'s `try`), ensuring bad/traversal paths on `/api/item`, `/api/item/.../export`, and `/api/demo/item` always return a clean JSON 400/404 response and never drop the connection.

#### Chat rename, atomic delete, retry cleanup & locking (`harness/chat.py`, `app/server.py`)

- **`harness/chat.py`:**
  - `MAX_TITLE_CHARS = 160`
  - `class DeleteIncompleteError(Exception)` for partial cleanup after the chat has been unlisted.
  - `rename(folder: Path, title: str) -> str | None`:
    - Validates `isinstance(title, str)`, normalizes whitespace (`" ".join(title.split())`), enforces `len <= MAX_TITLE_CHARS` (else raises `ValueError`).
    - Reads `question.json`, sets `q["title"] = cleaned` (or pops `"title"` if `cleaned == ""`), writes atomically via temp file in `folder` + `os.replace`.
    - Returns the stored title (`str | None`).
  - `delete(folder: Path, runs_root: Path) -> None`:
    - First atomically hides the chat from `list_runs()` by renaming `folder` to `staging = runs_root / f".deleting-{uuid.uuid4().hex[:12]}"` (outside `*-chat` glob patterns on the same filesystem), so a half-deleted chat can never remain listed.
    - Best-effort removes empty `<model>` parent and empty `<run>` grandparent only if they sit strictly inside `runs_root.resolve()`.
    - Removes `staging` via `shutil.rmtree(staging)`. If `shutil.rmtree` raises `OSError`, raises `DeleteIncompleteError("The chat was removed from your list, but some files could not be deleted right now. LocalMemo will retry removing them when it next starts.")`.
  - `cleanup_deleting(runs_root: Path) -> int`:
    - Scans `runs_root.glob(".deleting-*")` (verifying each resolved path is a direct child inside `runs_root.resolve()`), retries `shutil.rmtree` on each, catches `OSError` per entry so one locked file never prevents startup, and returns the number of leftover folders removed.
- **`app/server.py`:**
  - Call `chat.cleanup_deleting(RUNS)` during server startup in `main()` (alongside `matters.recover_stale()`).
  - **Strict `_chat_lock` discipline across all chat mutations and follow-ups:**
    - In `start_followup()`: after acquiring `_chat_lock` and checking `key in _chat_active`, re-check `(folder / "state.json").is_file()` and raise `ChatError(HTTPStatus.NOT_FOUND, "chat not found")` if the folder was deleted before the lock was acquired.
    - `PATCH /api/chat/<run>/<model>/<qid>`: checks path & `_is_chat` before reading body; parses JSON expecting `set(body) == {"title"}` and `isinstance(body["title"], str)` (400 otherwise); holds `_chat_lock` throughout re-checking `(folder / "state.json").is_file()` (404) and calling `chat.rename(folder, body["title"])`; invalidates the folder in `search_runs`; returns `{"run", "model", "id", "title"}`.
    - `DELETE /api/chat/<run>/<model>/<qid>`: holds `_chat_lock` throughout validating `chat_folder()`, checking `str(folder) in _chat_active` (**409 Conflict**: `"Cannot delete a chat while a follow-up is running."`), and calling `chat.delete(folder, RUNS)`. Always invalidates `search_runs` once renamed; if `chat.DeleteIncompleteError` is raised, returns **500 Internal Server Error** JSON `{"error": str(e), "removedFromList": True}`; otherwise returns `{"deleted": {"run", "model", "id"}}`.
    - Both return **403 Forbidden** for recorded evaluation runs (`*-memo-dialogue`), **404** if missing, enforce Host + Origin via `_gate()`, and are never exposed under `/api/demo/*`.
  - Update `list_runs()` to include `"title": q.get("title")` when present in `question.json`.
  - Update `item_detail()` to include `"title": q.get("title")` (when set), `"created": q.get("created")`, and (for workspace scope) `"export_footer": export_memo.build_footer(detail)`.
  - Add `GET /api/item/<run>/<model>/<qid>/export?format=docx|md[&privacy=1]`:
    - Workspace scope only (enforces `_host_ok`, `_origin_ok`, `item_folder`, never under `/api/demo/*`). Works for both workspace user chats and workspace evaluation runs.
    - Validates `format` in `("docx", "md")` (single value, else 400).
    - Validates optional `privacy` query parameter: absent → `include_privacy = False`; `privacy=1` → `include_privacy = True`; any other value (including empty or multiple values) → **400 Bad Request**.
    - Loads `item_detail(run, model, qid)` (404 if missing).
    - Renders via `export_memo.render_docx(item, include_privacy=include_privacy)` (`application/vnd.openxmlformats-officedocument.wordprocessingml.document`) or `export_memo.render_markdown(item, include_privacy=include_privacy)` (`text/markdown; charset=utf-8`), returning attachment headers (`Content-Disposition` with ASCII fallback + RFC 5987 `filename*=UTF-8''...`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`).

#### Full-text & citation search (`harness/search_runs.py`, new + `app/server.py`)

Create a focused stdlib module `harness/search_runs.py`:

- **Text & citation extraction (`extract_searchable(md: str)`):**
  - Parses `[label](#src=<raw_key>[&...])` and `[label](#provision=...)` links in a single pass while converting Markdown to clean plain text (`plain_body`):
    - For each `#src=` link: cuts `<raw_key>` at `&`, applies `urllib.parse.unquote(raw_key)` (e.g. `D3%3A%C2%A7206.5` → `D3:§206.5`, `s%201707B` → `s 1707B`), unescapes the visible label for plain-text search, and records its `(decoded_key, normalized_key, label_start, label_end)` position in the final `plain_body`.
    - Strips `#provision=` URLs while keeping their readable unescaped label text.
    - Strips Markdown syntax so snippets and phrase matching never choke on formatting: blockquote markers (`^>\s*`, including `\n>\n` between `quote_block` subdivisions), ATX heading hashes (`^#{1,6}\s+`), list bullets (`^[-*+]\s+`), table separator rows, table pipes `|`, emphasis/code delimiters (`**`, `*`, `` ` ``), and `md_inline` backslash escapes.
    - Collapses all whitespace runs to single spaces (adjusting recorded citation `(label_start, label_end)` spans accordingly).
- **Normalization & folding:**
  - `normalize_citation(s: str) -> str`: casefolds, removes `§`, collapses whitespace (and spaces adjacent to `:`), and normalizes `\bss ` to `s ` (so `D3:§206.5`, `D3:206.5`, and `206.5` all normalize cleanly against `D3%3A%C2%A7206.5`, and `s 1707B` against `s%201707B`).
  - `match_citation_key(norm_key: str, norm_q: str) -> Literal["exact", "partial", None]`:
    - Requires `len(norm_q) >= 2`.
    - **Exact (`"exact"`):** `norm_q == norm_key`, OR `norm_key` matches `^d\d+:(.+)$` and `norm_q` equals that full post-colon part (e.g. `206.5` matches `d3:206.5`, `schedule 2` matches `d1:schedule 2`).
    - **Partial (`"partial"`):** `norm_q` occurs in `norm_key` at valid key boundaries:
      - Start boundary: index 0 or immediately preceded by a separator (`:`, space, `.`, or `-`), and never starting in the middle of a number (cannot be preceded by a digit).
      - End boundary: end of string or immediately followed by a separator (`:`, space, `.`, or `-`), and never ending in the middle of a number or word (cannot be followed by an alphanumeric character).
      - Thus `206.5` matches `D3:§206.5` as `"exact"` and `206` matches as `"partial"`, whereas `06.5` does **not** match `D3:§206.5` and `30` does **not** match `s 305` or `130`.
  - `fold_with_map(text: str) -> tuple[str, list[int]]`: folds curly quotes (`“`/`”` → `"`, `‘`/`’` → `'`), en/em-dashes (`–`/`—` → `-`), non-breaking spaces (`\u00a0` → `" "`), and casefolds every character while storing `orig_idx[i]` mapping each position in the folded string back to the exact Python index in the original display text. Slicing the original display text for `{before, match, after}` therefore never drifts across casefold length changes or UTF-16 boundaries.
- **Cache design (no stale matter names, deleted matter fallback):**
  - Thread-safe per-folder cache keyed on `(memo_mtime_ns, qjson_mtime_ns, followups_mtime_ns)` stores **only** folder-derived fields: `title`, `question`, `doc`, `matter_title` (snapshot from `question.json`), `plain_body`, and `citations` (`list[(decoded_key, norm_key, start, end)]`).
  - `doc_title` is **never** cached across requests. `search(items, runs_root, query, resolve_live_doc_title, limit=50)` calls `resolve_live_doc_title(doc)` (memoised per `doc` handle within that single search call) and falls back cleanly:
    `doc_title = resolve_live_doc_title(doc) or entry["matter_title"] or ("Client matter" if doc.startswith("matter:") else doc)`.
    Renaming a matter takes effect immediately; deleting a matter still allows searching by its saved `matter_title` snapshot.
- **Matching, ranking, and `{before, match, after}` snippet contract:**
  - Normalize query (`q = " ".join(query.split())`). Empty returns `[]`.
  - **Ranking precedence:**
    1. Exact citation match (`match_in = "citation"`, rank 5)
    2. Title match (`match_in = "title"`, rank 4)
    3. Question match (`match_in = "question"`, rank 3)
    4. Partial boundary citation match (`match_in = "citation"`, rank 2)
    5. Document / matter name match (`match_in = "doc"`, rank 1)
    6. Memo / follow-up body match (`match_in = "memo"`, rank 0)
    Ties are broken by newest run order (matching `list_runs()`). Because partial citation hits rank below title and question, searching a short number like `30` still ranks a memo titled/asking about *"30 days"* above one that merely cites `s 30`.
  - **Citation snippets:** When a citation match wins, build `{before, match, after}` from `plain_body` centered on that citation's recorded `(label_start, label_end)` span so `snippet.match` is the visible citation label and `snippet.before` / `snippet.after` show ~75 characters of surrounding memo context (never a bare key).
  - **Exact phrase match:** Check folded query phrase across `title`, `question`, `doc_title`, and `plain_body` alongside citation matches, choosing the highest-ranked winning match; `orig_idx` slices `{before, match, after}` cleanly around the matched span (~75 chars context each side, with `…` when trimmed).
  - **Multi-word AND match:** When no single-phrase or citation match hits, split folded query into whitespace tokens; require every token to match at least one searchable field (including boundary-checked citation keys, `title`, `question`, `doc_title`, `plain_body`). Select the **highest-ranked field** containing at least one matching token (using citation label span if `citation` wins) and build `{before, match, after}` around the first matching token in that field.
- **`GET /api/search?q=<query>`** in `app/server.py`:
  - Workspace scope only (enforces `_host_ok`, `_origin_ok`; never under `/api/demo/*`).
  - Caps query length at 200 chars (400 if over cap); empty/whitespace query returns `{"query": "", "results": []}`.
  - Uses workspace `list_runs()` items so merged evaluation runs appear once, newest first.
  - Returns `{"query": q, "results": [{"run", "model", "id", "doc", "doc_title", "title", "question", "kind", "readers", "match_in", "snippet": {"before", "match", "after"}}]}`.
  - Never touches `.env`, `trace.jsonl`, or unasked client files—only already-saved research memos.

### 3. Frontend: Export Menu, Print Stylesheet, Chat Management & Search Results (`app/web/`)

#### Pure helper module: `app/web/src/lib/memoLibrary.ts` (zero imports, testable via `node --test`)

- `displayChatTitle(item: { title?: string; question: string }): string`: returns trimmed custom `title` if set, else the existing `chatTitle(question)` cleanup (move `chatTitle` here and import it in `ChatSidebar.tsx` so there is one definition).
- `isUserChat(item: { run: string; kind?: string }): boolean`: `item.kind === "chat" || item.run.endsWith("-chat")`.
- `exportUrl(item: { run: string; model: string; id: string }, format: "docx" | "md", includePrivacy = false): string`: builds `/api/item/.../export?format=<format>` and appends `&privacy=1` only when `includePrivacy` is `true`.
- `exportBaseName(titleOrQuestion: string, run: string): string`: mirrors Python's `export_filename` without extension (e.g., `localmemo-sustainability-reporting-2026-12-26`), used for `document.title` during browser print.
- `stripLeadingH1(md: string): string`, `splitFollowupSection(sectionMd: string): { heading: string; body: string }`, and `followupExtraQuestion(entry: { message: string }): string | null`: mirror `export_memo.py` so browser print view never duplicates the H1 or short follow-up questions and renders user-typed text safely as plain JSX.

#### Link stripping option (`app/web/src/lib/copyText.ts`)

- Extend `plainLinks(md: string, options?: { keepEscapes?: boolean }): string`:
  - Default (`keepEscapes` omitted or `false`) preserves exact existing clipboard behavior for `buildCopyText` and `Copy memo`.
  - When `{ keepEscapes: true }` is passed, removes `#src=` / `#provision=` link syntax while keeping `md_inline` backslash escapes intact so `react-markdown` + `rehype-sanitize` in the print view preserves literal `*`, `_`, and `<...>` characters in citation labels.

#### API client & types (`app/web/src/lib/api.ts`, `app/web/src/lib/types.ts`)

- Add optional `title?: string` to `RunItemSummary` and `ItemDetail`.
- Add optional `created?: string` and `export_footer?: { verification_note: string; source_summary: string; privacy_record: string }` to `ItemDetail`.
- Add `SearchSnippet { before: string; match: string; after: string }` and `SearchHit` interfaces matching `/api/search`.
- Add `renameChat(run, model, id, title)`, `deleteChat(run, model, id)`, and `searchMemos(query)`.

#### Export menu, Chat actions & Print PDF (`app/web/src/components/ChatThread.tsx`, `ChatHeader.tsx`, `ChatSidebar.tsx`, `InspectorPanel.tsx`, `App.tsx`, `app/web/src/index.css`)

- **Scope & item-type split (no broken evaluation-run print):**
  - Thread **Export** dropdown (`DownloadIcon`) renders **only for workspace user chats** (`scope === "workspace" && isChat`, beside **Copy memo** in `ChatThread.tsx:381-403`).
    - Menu items (`DropdownMenu` from `@/components/ui/dropdown-menu`):
      - **Word document (.docx)** → triggers file download via `window.location.assign(exportUrl(item, "docx", includePrivacy))`.
      - **Markdown (.md)** → triggers file download via `window.location.assign(exportUrl(item, "md", includePrivacy))`.
      - **Print / Save as PDF…** → sets `document.title = exportBaseName(item.title || item.question, item.run)`, defers `window.print()` until after the menu portal has closed (`requestAnimationFrame(() => requestAnimationFrame(() => window.print()))`), and restores the prior `document.title` on `window` `afterprint` (and on component unmount).
      - `DropdownMenuSeparator`
      - `DropdownMenuCheckboxItem` (`checked={includePrivacy}`, `onCheckedChange={setIncludePrivacy}`): **"Include privacy and mapping record"** (default unchecked; controls `.docx`, `.md`, and Print footer in this thread).
  - **Reset `includePrivacy` on thread change:** Because `App.tsx` renders `<ChatThread />` without a `key`, reset `setIncludePrivacy(false)` in the existing `useEffect` triggered by `[item?.run, item?.model, item?.id]` (alongside `setQuestionExpanded(false)` and `setTraceExpanded(false)`) so ticking the box for one chat never leaks into another matter's export.
  - For workspace user chats (`canFollowUp && isChat`), add a subtle **More (`…`)** dropdown menu beside Export with **Rename…** and **Delete…**.
  - Workspace recorded evaluation runs (`runs/*-memo-dialogue`) keep their read-only reader view in `ChatThread.tsx` without a Print/Export button (their `.docx` and `.md` exports are offered in the sidebar row menu with default footer). Demo items have no export, rename, or delete controls.
- **Link-free printable memo DOM + dark-mode-safe `@media print` (`ChatThread.tsx`, `ChatHeader.tsx`, `ChatSidebar.tsx`, `InspectorPanel.tsx`, `App.tsx`, `app/web/src/index.css`):**
  - Place `data-print-hide` explicitly on `ChatSidebar`'s `<aside>`, `ChatHeader`'s `<header>`, `InspectorPanel`'s `<aside>`, any top status/demo banner in `App.tsx`, and the interactive thread + composer wrapper in `ChatThread.tsx` — never rely on bare `header` or `aside` CSS selectors so a semantic `<header>` inside the printable memo cannot be hidden accidentally.
  - In `App.tsx`, mark **only** the direct ancestors of the thread canvas (the outer `h-screen w-screen overflow-hidden` container at `App.tsx:584` and the center workspace container at `App.tsx:627`) with `data-print-root`.
  - In `ChatThread.tsx`, mark the outer flex wrapper with `data-print-root`, wrap the interactive scrollable thread + follow-up composer in `data-print-hide`, and render the printable document (`data-print-document`, hidden on screen with Tailwind `hidden`) as a **sibling outside** the `data-print-hide` wrapper:
    1. **Legal memo header:** Title (`item.title || "Legal Research Memo"`), Authority / Matter (`itemDocName(item)`), Date (formatted from `item.created` or `item.run`), Local model (`formatModelName(item.model)`) — all rendered as plain JSX text nodes.
    2. **Question section:** full `item.question` rendered as plain JSX text with `whitespace-pre-wrap` (never collapsed, never passed through Markdown).
    3. **Link-stripped memo & follow-ups:**
       - Initial memo: `react-markdown` with `remarkGfm` + `rehypeSanitize` (no `LegalMarkdown` citation enhancer) over `plainLinks(stripLeadingH1(item.memo), { keepEscapes: true })`.
       - Each follow-up: split `f.section_md` via `splitFollowupSection(f.section_md)`; render `heading` as a plain JSX `<h2>` text node; if `followupExtraQuestion(f)` is non-null, render `f.message` directly below as a plain JSX `<p className="whitespace-pre-wrap">` text node; then render `plainLinks(body, { keepEscapes: true })` via `react-markdown` + `remarkGfm` + `rehypeSanitize`. Saved PDFs therefore contain **zero** `http://127.0.0.1/#src=...` or `#provision=...` hyperlinks, never expose internal matter keys, and preserve literal `<v2>`, `*x*`, `#`, and `|` in both user messages and citation labels.
    4. **Provenance & verification footer:** rendered verbatim as plain JSX text from `item.export_footer` (`verification_note`, `source_summary`, and—only when `includePrivacy` is checked—`privacy_record`).
  - Add `@media print` rules in `app/web/src/index.css` (without targeting generic Tailwind utility classes or bare `header`/`aside` tags):
    - `[data-print-hide], [data-sonner-toaster], [data-slot="dropdown-menu-content"], [data-slot="context-menu-content"], [data-slot="tooltip-content"] { display: none !important; }`
    - `html, body, #root, [data-print-root] { height: auto !important; min-height: 0 !important; overflow: visible !important; display: block !important; background: #fff !important; color: #111 !important; color-scheme: light; }`
    - On `[data-print-document]`: `display: block !important; color-scheme: light; background: #fff !important; color: #111 !important;` **and** reassign all `.chat-prose` design tokens to light values (`--background: #ffffff; --foreground: #111111; --muted: #f5f4f0; --muted-foreground: #555555; --border: #d4d1c7; --citation: #1d4ed8; --citation-border: #93c5fd;`) so every `.chat-prose` heading, paragraph, blockquote, code span, and table inherits crisp light-mode colors even when `.dark` is set on `<html>`.
    - Apply `@page { margin: 0.75in; }`, `break-after: avoid` on headings, and `break-inside: avoid` on table rows and short blockquotes.

#### Sidebar chat actions & full-text search (`app/web/src/components/ChatSidebar.tsx`, new `ChatRow.tsx`, new `ChatActionDialogs.tsx`, `app/web/src/App.tsx`)

- **`ChatRow.tsx` (new):**
  - Mirrors `MatterRow.tsx:65-160`: right-click `ContextMenu` and hover `MoreHorizontalIcon` button for workspace items (`scope === "workspace"`).
  - For **workspace user chats** (`isUserChat(it)`): **Export Word (.docx)**, **Export Markdown (.md)** (both using the default footer, i.e., `includePrivacy = false`), separator, **Rename…**, **Delete…** (destructive).
  - For **workspace recorded evaluation runs** (`!isUserChat(it)`): **Export Word (.docx)** and **Export Markdown (.md)** only (default footer; no Rename or Delete).
  - For **demo items** (`scope === "demo"`): plain button, no context menu or export/rename/delete actions.
  - Displays `displayChatTitle(it)` as the primary line.
- **`ChatActionDialogs.tsx` (new):**
  - `RenameChatDialog`: mirrors `RenameMatterDialog`, pre-filled with `item.title ?? ""` (placeholder showing auto-generated `chatTitle(item.question)`), allows clearing to restore default title, trims whitespace and enforces 160-char max.
  - `DeleteChatDialog`: mirrors `DeleteMatterDialog`, clearly states that deleting removes the saved memo and follow-ups from this machine (and never deletes the underlying client matter or its files).
- **Full-text & citation search in `ChatSidebar.tsx`:**
  - Update search input placeholder to `"Search memos & citations"`.
  - In `demo` scope, keep existing client-side filtering unchanged.
  - In `workspace` scope, when `query.trim().length >= 2`, debounce (`200ms`) a TanStack Query call to `GET /api/search?q=...`.
  - Render matching results with `displayChatTitle`, document name + date, and—when `match_in` is `"citation"` or `"memo"`—a 1-line snippet rendered safely with plain JSX `{hit.snippet.before}<mark ...>{hit.snippet.match}</mark>{hit.snippet.after}` plus a subtle badge (`Citation` / `Memo`), never `dangerouslySetInnerHTML`.
  - While typing 1 character or while the query loads, keep instant client-side filtering (matching `displayChatTitle(it)`, `it.question`, and `resolveDocName(it.doc)`) so the sidebar never flickers.
- **`App.tsx`:**
  - Pass `scope` and chat rename/delete callbacks to `ChatThread` and `ChatSidebar`.
  - On rename: invalidate `["runs"]`, `["item", "workspace", run, model, id]`, and `["search"]`; show toast.
  - On delete: invalidate `["runs"]` and `["search"]` (also when the server reports `removedFromList: true` on a partial cleanup error, surfacing the warning toast); if the deleted chat is currently open (`route.item` matches), navigate cleanly to `#ask`; show toast.

### 4. Docs

- Update `app/README.md` with the new export (`.docx`, `.md`, print PDF, optional privacy record), chat rename/delete, and full-text/citation search capabilities.

## Tests & Verification

### Automated Python tests (`tests/test_export_and_library.py`, new — stdlib `unittest`)

1. **Export (`harness/export_memo.py`):**
   - `plain_links` strips `#src=...` and `#provision=...` links identically to `copyText.ts` with `keep_escapes=False`, and preserves `md_inline` escapes with `keep_escapes=True` (tested on a citation to `Draft_<v2>_*final*.pdf`).
   - `export_filename` produces safe ASCII slugs, handles punctuation/unicode/empty titles, and appends the run date.
   - `build_footer` returns the accurate verification note (no overclaiming "verified word-for-word" or "No local-model legal conclusions"), factual source summary, and truthful privacy record for:
     - public-law chat,
     - client-matter chat with a `skipRedaction` file sent as written (never claiming "redacted"),
     - re-mapped client-matter chat whose `outbound_chars`/`mapped_at` were overwritten (states "most recent recorded mapping", never claiming "once"),
     - client-matter chat missing `outbound_chars`/`mapped_at`,
     - recorded evaluation run.
   - `render_markdown`:
     - Tested on a memo with a **Governing Provisions** table (`chains.render` format, Effect column, *"Exact wording not found here."*), a leading `# Research memo — ...` H1, a citation to `Draft_<v2>_*final*.pdf`, a short single-line follow-up, and a multi-line/>120-char follow-up containing `<v2>`, `*x*`, `|`, and a line starting with `#`.
     - Asserts leading H1 is not duplicated, short follow-up question appears once, long/multi-line follow-up includes its escaped full question text (no raw `<v2>`, `*x*`, or unescaped leading `#`), zero `#src=`/`#provision=` links remain, and the escaped citation filename stays intact (`Draft\_\<v2\>\_\*final\*.pdf`).
     - Asserts `include_privacy=False` (default) includes `verification_note` and omits `privacy_record`; `include_privacy=True` includes both.
   - `render_docx`:
     - Returns valid ZIP bytes; every XML part parses cleanly with `xml.etree.ElementTree.fromstring`.
     - **Package integrity:** asserts every `Target` in `_rels/.rels` and `word/_rels/document.xml.rels` resolves to a member present in the ZIP, and every `PartName` in `[Content_Types].xml` exists in the ZIP.
     - **Nested Markdown, single-pass escaping & plain-text follow-up fixture:** tests a numbered list containing an indented paragraph, an indented `>` blockquote, and a nested numbered sub-list; a Governing Provisions table containing `\|` inside a cell; a citation to `Draft_<v2>_*final*.pdf`; inline code containing a literal backslash (`` `a\*b` ``); inline code in a heading; bold/italic/code runs; XML special characters (`&`, `<`, `>`, quotes, `§`, em-dash); and a long/multi-line follow-up containing `<v2>`, `*x*`, and a line starting with `#`. Asserts:
       - No output `<w:p>` text starts with a literal `>`;
       - Nested items have greater `w:left` indentation than outer items;
       - Escaped `\|` stays inside its table cell;
       - `Draft_<v2>_*final*.pdf` appears literally with zero italic `<w:i/>` on `final` and no lost `<v2>`, and backslashes inside inline code spans stay literal;
       - The long follow-up's `<v2>`, `*x*`, and `#` line appear literally as plain runs preserving line breaks (no italics on `x`, no heading style on the `#` line);
       - Both `include_privacy=False` and `include_privacy=True` behave correctly.
2. **Chat rename, delete, startup cleanup, path validation & HTTP export (`harness/chat.py`, `app/server.py`):**
   - `PATCH /api/chat/<run>/<model>/<qid>` saves custom `title`, updates `GET /api/runs` and `GET /api/item/...`, and clears `title` when sent `""`. Rejects titles > 160 chars (400), unexpected JSON keys (400), evaluation runs (403), missing chats (404), and foreign `Origin` (403).
   - `DELETE /api/chat/<run>/<model>/<qid>` atomically renames out of `*-chat` visibility before `rmtree`, removes empty parent folders, removes item from `GET /api/runs`, and causes subsequent `GET /api/item/...` to return 404. Refuses with **409 Conflict** while active in `_chat_active`, and returns **403** on evaluation runs.
   - **`rmtree` failure & startup retry:** monkeypatch `shutil.rmtree` to raise `OSError` once during `DELETE`; assert HTTP 500 JSON with `removedFromList: true` and clear message, chat already absent from `GET /api/runs` and `GET /api/item/...` (404), leftover `.deleting-*` directory present under `RUNS`, and calling `chat.cleanup_deleting(RUNS)` removes it cleanly.
   - **Delete-then-follow-up concurrency/order:** verifies `start_followup` returns **404** cleanly when the chat folder is deleted before `_chat_lock` is acquired (no raw `FileNotFoundError` from the background thread).
   - **Path traversal hardening across all routes:** verifies plain `..` and percent-encoded `%2e%2e` segments return a valid JSON **400 or 404** (never an unhandled exception or dropped connection) on `GET /api/item/...`, `GET /api/item/.../export`, `GET /api/demo/item/...`, `PATCH /api/chat/...`, and `DELETE /api/chat/...`.
   - **Export HTTP route:** `GET /api/item/<run>/<model>/<qid>/export?format=docx` and `?format=md` (for both user chat and workspace evaluation run) return 200 with correct `Content-Type`, `Content-Disposition`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-store`. Verifies default omits privacy record, `&privacy=1` includes it, invalid `privacy` values (`privacy=0`, `privacy=true`, `privacy=`) return 400, bad `format` returns 400, missing item returns 404, and `/api/demo/.../export` returns 404.
3. **Full-text & citation search (`harness/search_runs.py` + HTTP):**
   - Fixture built from real `mp.cite` output (e.g., `[Labor Code, Section 206.5, lines 12–18](#src=D3%3A%C2%A7206.5&lines=12-18&cols=0-94)` and `[Corporations Act, s 1707B, line 40](#src=s%201707B&lines=40-40)`).
   - **Encoded, `§`-normalized & boundary-checked citation search:** `D3%3A%C2%A7206.5` found at top rank by `D3:§206.5`, `D3:206.5`, and `206.5`, while `06.5` does **not** match it; `s%201707B` found by `s 1707B`; searching `30` ranks a memo with `"30 days"` in its title/question above a memo whose only hit is a partial citation `s 30`; citation hit returns `{before, match, after}` with surrounding memo context (not a bare key).
   - **False-positive link URL rejection:** searching URL-only tokens (`cols=`, `#src=`, `%3A`, `&lines=`, `#provision=`) returns zero hits on memos containing those links.
   - **Markdown stripping & folding:** matches a phrase spanning two `\n>\n`-separated quoted subdivisions, folds straight quotes/hyphens against curly quotes/en-dashes, and emits clean snippets with no `>`, `**`, or raw escapes.
   - **Cross-field multi-word AND matching:** query with one term from `doc_title` and one term from `memo` matches and returns a valid `{before, match, after}` snippet from the highest-ranked matching field.
   - **Live matter rename & deleted matter fallback:** renaming a client matter immediately updates search hits (old name stops matching, new name matches); deleting a client matter still allows finding its saved chat by the `matter_title` snapshot in `question.json`.
   - Cache updates immediately on chat rename, follow-up append, and delete; query > 200 chars returns 400; foreign `Origin` returns 403; `/api/demo/search` returns 404.

### Automated Frontend tests (`app/web/tests/`)

- Add `app/web/tests/memo-library.test.mjs` testing `app/web/src/lib/memoLibrary.ts` (`displayChatTitle`, `isUserChat`, `exportUrl` with and without `includePrivacy`, `exportBaseName`, `stripLeadingH1`, `splitFollowupSection`, `followupExtraQuestion`) and `plainLinks(..., { keepEscapes: true })` on a citation to `Draft_<v2>_*final*.pdf` via `node --test`.
- Run `pnpm --dir app/web run build` (`tsc --noEmit && vite build`) cleanly.
- Run full Python suite: `.venv/bin/python -m unittest discover -s tests`.
- Run full Node suite: `node --test app/web/tests/*.test.mjs`.

### Manual / End-to-End Verification

1. **LibreOffice `.docx` verification:** Export a real saved memo (with Governing Provisions table, nested lists/blockquotes, and follow-ups) via `GET /api/item/.../export?format=docx`, convert it to PDF in a temporary directory with `soffice --headless --convert-to pdf --outdir /tmp/localmemo-docx-check <file.docx>`, and inspect the rendered PDF pages to confirm LibreOffice opens and formats headings, quotes, nested lists, tables, and footer cleanly with zero literal `>` markers or broken XML.
2. **Chrome Print-to-PDF in Dark Mode & Privacy Checkbox Reset:** Open a long multi-page research chat in Chrome with **Dark mode** enabled and a collapsed long question; use **Export → Print / Save as PDF…** (both with **"Include privacy and mapping record"** unchecked and checked) and verify:
   - All pages print cleanly without clipping to one viewport height, and none of the hidden interactive screen content reappears;
   - All text—including `.chat-prose` headings, blockquotes, tables, and inline code—renders in crisp light-mode dark ink on white paper;
   - Full question text, print header, and accurate footer (with/without privacy record per toggle) appear;
   - Sidebar, top bar, inspector panel, follow-up composer, buttons, Sonner toasts, and no open Export menu or tooltip appear in the PDF;
   - Suggested PDF filename matches `localmemo-<slug>-<date>` and `document.title` restores after printing;
   - Saved PDF contains no live `http://127.0.0.1` or `#src=`/`#provision=` hyperlinks, and any citation filename or user question containing `*`, `_`, `#`, or `<...>` renders literally;
   - After ticking **"Include privacy and mapping record"** on one chat and switching to a different chat in the sidebar, the checkbox resets to **unchecked**.

## Out of scope

- Exporting redacted copies or external chatbot handoff / de-anonymization (declined by user).
- Server-side PDF rendering engines (WeasyPrint, ReportLab, Playwright PDF) — browser `@media print` keeps zero new dependencies.
- Batch-exporting multiple memos at once or exporting Override Explorer tables.
- Modifying `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`.
