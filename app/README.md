# LocalMemo — local web app

The app runs on this computer only. It listens on 127.0.0.1, refuses requests that name any other host, and uses only the Python standard library.

## Start it

```bash
python3 install.py                        # once: .venv, Ollama check, model, optional Savant key
.venv/bin/python app/server.py            # then open http://127.0.0.1:8765/
```

The server reads `.env` itself at start-up (a variable already set in the shell wins), so there is no need to export it. **Settings → Setup** shows the same checklist as `install.py --check`: Ollama, the local model (it can download `qwen3.5:4b` or `qwen3.5:9b` through Ollama), the public-law text, and the Savant key, which it can save or remove. The key is written to `.env` with owner-only permissions and is never shown, logged or sent to the browser.

Live questions need Ollama running with the local model. The model is the one picked in Settings, else `LOCALMEMO_MODEL` from `.env`, else the one recommended for this computer's hardware.

## Settings, spend and the monthly budget

Settings are kept in `settings.json` in the repository root (git-ignored, owner-only permissions), so every browser on this computer sees the same ones. Settings an older version kept in the browser are moved there once. `GET /api/settings` returns them (`persisted` is false until something is saved) and `PATCH /api/settings` changes one or more:

| Setting | Values | Default |
|---|---|---|
| `localModel` | an Ollama model name; `""` for the default above | `""` |
| `contextWindow` | 32768, 65536 or 131072 tokens | 65536 |
| `monthlyBudgetUsd` | 0 (no cap) to 100,000 | 50 |
| `budgetEnforcement` | `warn` or `block` | `warn` |

- `contextWindow` applies to research questions and follow-ups. The redaction model and the OCR check always use 8,192 tokens.
- `localModel` is also the redaction model, unless `SAVANT_NAMES_MODEL` is set. A redaction that is running keeps the model it started with.
- **Spend:** each completed Savant call adds one line to `runs/usage.jsonl` (git-ignored): time, matter or document id, token counts and estimated cost. It never holds a matter name, a file name or any text. `GET /api/usage[?month=YYYY-MM]` gives the month's totals (months are in UTC), public against client mapping, the cost of each matter, all-time totals and the latest calls. Deleting a matter keeps its spend, shown as "Deleted matter". If a line cannot be written, the map goes on and its log says so.
- **Prices** are estimates at SubQ Savant 1.5 standard rates, in USD per million tokens: $0.10 input, $0.01 cached input, $0.50 output (reasoning included). To change them, set `SAVANT_INPUT_USD_PER_M`, `SAVANT_CACHED_INPUT_USD_PER_M` or `SAVANT_OUTPUT_USD_PER_M` in `.env`. Lines already written keep the cost they were given.
- **Budget:** "Approve and send" is checked against the month's spend, sends under way and this send's estimated input (its output is not known yet). Over the cap, `POST /api/matters/<id>/approve` answers 409 with `code: "budget_exceeded"` and the review stays as it is. With `warn` you can confirm and send (`confirmBudget: true`); with `block` you must raise the cap first.
- **Command line:** `build_map.py` and `build_terms.py` record what they spend, but are never stopped by the budget. `map_private_test.py`, a benchmark, does not record.

## Demo data (no setup needed)

A fresh clone has no `runs/` (git-ignored), so its own "Past research" starts empty. The launch screen therefore offers **Go to workspace** or **View demo data**, and the demo is always reachable from **Settings → Demo data** (with **Exit demo** in the banner and in Settings).

- The demo is read-only: three worked examples on public law (memos, evaluation reader rounds, clickable sources) from the committed `demo/` bundle, served under `/api/demo/*` (GET only). In demo there are no live questions, client matters or dictation, and nothing from your workspace is shown.
- A demo view has its own address, for example `#scope=demo&item=<run>/<model>/<id>`.
- Rebuild the bundle from the local runs with `.venv/bin/python scripts/build_demo_bundle.py`. It copies memos unchanged and pre-extracts the cited provisions into `demo/sources.json`; its citation patterns mirror `app/web/src/lib/citations.tsx`, so keep the two in step.
- Tests: `tests/test_demo.py` (Python) and `app/web/tests/*.test.mjs` (`node --test`, Node 22.18 or later).

## What it shows

- **Past research:** your chats (`runs/*-chat`), and any recorded evaluation runs (`runs/*-memo-dialogue`).
  - A chat shows the memo, then each follow-up and its answer. Each view also shows the pipeline (map by Savant,
    once; read by the local model; verify and write by Python), the memo, and what left the computer: for a chat,
    "0 characters sent".
  - A recorded evaluation run also shows each evaluation reader's rounds, what it asked for and what Python returned.
    If a later run re-read the same memo, that question appears once, with every reader's answer.
  - Every reference, such as [s 254WA] or 16.505, opens the source text.
  - Each view has its own address (`#item=<run>/<model>/<question>&tab=…&src=…`), so a demo can jump straight to it.
- **Ask a question:** the local model builds a memo on this computer. Nothing is sent anywhere.
  - Progress streams live on its own address (`#job=<id>`), and active research appears under **In progress** in the sidebar so you can read other memos or reload the page without losing sight of it. Once finished, a `#job=<id>` link still resolves to the saved memo even after a server restart.
  - One research question or follow-up runs at a time (protecting consumer GPUs from contention); starting a second while one is running returns 409 with a link to the running job.
  - Running questions and follow-ups can be cancelled from the sidebar, the job view, or the chat thread (`POST /api/jobs/<id>/cancel`), aborting the in-flight Ollama request and removing any incomplete ask folder (or leaving an existing chat untouched on a cancelled follow-up).
  - The chat is saved in `runs/<stamp>-chat/` (`memo.md`, `state.json`, `followups.jsonl`).
  - **Follow-ups:** name a provision or put a term in quotes, and Python fetches its exact text; ask anything else,
    and the local model researches it and adds a section to the memo. A follow-up still running when the page is
    reloaded is picked up again.
  - **Client matters follow the map first.** The question's words and the local model's search terms pick the map
    entries to start from; Python follows Savant's links from clause to clause to law; the local model judges each
    linked law. Its "no" moves a law down and labels it, but never removes it. Notes taken from the map say so.
  - A law added to a matter is split at its own section headings ("Labor Code Section 206.5"; or, for a file in the
    Statute / Regulation category, "Section 12", "Article 6" or "12. Title"), and cited as [D3:§206.5]. A matter
    mapped before this is re-indexed on this computer the first time it is asked about; it is not mapped again.
  - "Do you have access to ...?" is answered from the matter's file list, without the local model.
  - **Copy question + memo** copies the question, the memo and its follow-ups, to paste into any chat app you choose.
  - **Export** saves the memo and its follow-ups as Word (`.docx`) or Markdown (`.md`), or prints it (**Print / Save as
    PDF…**, always in light colours). Links that only work in the app become plain text. Every export ends with a note
    on what is quoted and what is a summary; tick **Include privacy and mapping record** to add what left the computer
    (off by default, and off again when you open another chat). The files come from
    `GET /api/item/<run>/<model>/<id>/export?format=docx|md[&privacy=1]`, written by `harness/export_memo.py` with the
    standard library only. A recorded evaluation run can be exported from its menu in the sidebar.
  - **Rename and delete:** right-click a chat in Recents, or use its "…" button (`PATCH` with `{"title"}` and `DELETE` on
    `/api/chat/<run>/<model>/<id>`). An empty title goes back to the question. Deleting removes the memo and its
    follow-ups from this computer, never the matter or its files, and is refused while a follow-up is running. If some
    files cannot be removed, the chat is still off the list and the next start tries again. Recorded evaluation runs
    are read-only.
- **Search memos & citations:** from two characters, the sidebar searches every saved memo on this computer
  (`GET /api/search?q=…`, `harness/search_runs.py`): titles, questions, matter names, the words of memos and
  follow-ups, and cited provisions, with or without `§` (`D3:206.5`, `206.5`, `s 1707B`). A provision cited in full
  comes first.
- A banner says when LocalMemo's Python files changed after the server started (`restart_needed` in `/api/env`).
- **Client matters:** a private matter groups a client's case files (TXT, MD, PDF, DOCX, EML, CSV, XLSX, HTML, XML).
  - What is read from each (`harness/doc_extract.py`, standard library only). Anything left out or worth checking is
    shown as a warning under the file:
    - **Word (`.docx`):** paragraphs, tables (cells joined by ` | `), text boxes, content controls, footnotes,
      endnotes, comments, headers and footers. Unaccepted insertions are kept and deletions left out, with a warning.
      Word's automatic clause numbers are not in the file's text, so they are missing: save as PDF in Word if you need
      them for citations. Notes are numbered 1, 2, 3 in order; custom symbols and numbering that restarts in each
      section are not reproduced.
    - **Email (`.eml`):** the main headers and the body. Attachments, attached emails included, are listed but not
      read: upload them separately. Outlook `.msg` files are refused: save as `.eml` or PDF.
    - **CSV and Excel (`.csv`, `.xlsx`):** one line for each row, up to 50,000 rows. Excel dates, times and durations
      are written out (`2026-03-14`, `09:00:00`, `30:00:00`); a date Excel cannot show stays a number, with a warning.
      Formulas give their last saved value. Hidden sheets, rows and columns are included, with a warning.
    - Text over 12 million characters is refused, not cut short.
  - A Word file added by an older version says so, with **Read again** (`POST /api/matters/<id>/files/<fid>/reextract`).
    The matter needs a new map only if the text changed.
  - The category of a file can be changed in its row (`PATCH /api/matters/<id>/files/<fid>` with `{"category"}`). It is
    part of what Savant reads, so a mapped matter must be prepared again; changing it back restores the map without a
    new call.
  - Click a file's name to preview its extracted text with line numbers and search
    (`GET /api/matters/<id>/files/<fid>/text?from=&count=&q=`). PDFs and images also have **Open original**.
  - Files and their extracted text are kept in `matters/<id>/` (git-ignored) and never leave the machine.
  - "Redact and review" redacts every file on this machine (the matter's redaction list, patterns, and a local
    name model in Ollama, the local model unless `SAVANT_NAMES_MODEL` is set) and checks the outgoing text.
    Nothing is sent yet: the matter waits for approval.
  - "Review redaction" shows each file's original and redacted text side by side, with every replacement marked,
    and a search box that counts a term in both. A term still present can be added to the redaction list, which
    redacts again. "Approve and send" sends exactly the reviewed prompt, as one redacted request to Savant.
    Changing a file or the redaction list discards the review (plan: `docs/plans/redaction-review.md`). Savant sees a fixed title and `Document N (category)` labels, never matter or
    file names. The map is restored and indexed locally. An unchanged matter is not sent again.
  - The final leak check repairs what it can: it widens the redaction to the whole word ("Widened automatically" in
    the review). Anything left blocks the review, which is kept: "Fix in the document" opens it at each place, with
    one click to redact the word or the whole line. Selecting text in either column redacts exactly that text, in
    every redacted file. "Approve and send" stays off until nothing is left; there is no way to send anyway
    (plan: `docs/plans/recoverable-redaction.md`).
  - The local model's answers are kept in `matters/<id>/labels.local.json`, so redacting again asks only about new
    phrases.
  - If Ollama or the model is missing, mapping stops before anything is sent.
  - "Review overrides" (on any matter with a map, including the three public authorities) opens the Override
    Explorer: cards of *affected provision → kind of change → overriding provision*, filtered by kind and by
    "silent" (the changing text never names the rule). Each card shows where to find both quotes: a section label
    for public law, or the file and line for a client matter, and "Show in source" opens the text around the quote
    with it highlighted. Client quotes are located in your own files each time the view opens; nothing is sent
    anywhere (plan: `docs/plans/override-explorer.md`).
  - Asking: once a matter is mapped, `POST /api/ask` takes `{"doc": "matter:<id>", "question": …}` (plan:
    `docs/plans/ask-own-matters.md`). The memo is built from the corpus frozen when Savant mapped it
    (`matters/<id>/corpus.txt`, checked against `corpus.json`), by the local model only: no Savant call, and the
    SubQ key is not used. A matter that cannot be asked is refused before any job starts: 400 for a malformed
    handle, 404 if it does not exist, 409 while it is unmapped, waiting for approval, mapping, failed or changed
    since its map (`askable`/`askableReason` on `GET /api/matters` say which), and 422 if its saved files are
    damaged. Follow-ups and `GET /api/source/matter:<id>/<key>` (keys such as `D1:9.1`, `D2:Schedule 2`) work
    the same way. A chat keeps the matter's name and map record, so it stays readable after the matter is deleted.
  - Control over redaction (plan: `docs/plans/redaction-control.md`): `PATCH /api/matters/<id>/files/<fid>`
    with `{"skipRedaction": true|false}` sends a file as is (no name model, no replacements; the review and
    approval say so). `neverRedact` on a matter lists values to leave as written, of any kind (names,
    patterns, the matter number, text the final check widened); they are skipped wherever they appear as a whole.
    A term also on the Redaction list is refused (422).
    `POST /api/matters/<id>/review/edit` changes a waiting review without a new model pass (ops `keep`, `unkeep`,
    `add`, `kind`, `merge`, and `exact`/`unexact` for text redacted as it is written, `exactRedactions` on the
    matter); it stages a new review id and never touches the last map. Both discard an approval.

## Path to a desktop program

The layers are kept apart so packaging later is a wrap, not a rewrite:

1. **Engine:** `harness/`, plain Python.
2. **Local server:** `app/server.py`, standard library only.
3. **Interface:** `app/web/`, a Vite + React + shadcn/ui app (see `docs/ui-brief.md`). Its build, `app/web/dist/`, is served by the local server. Everything is bundled; the page loads nothing from other sites, so no outside script ever sees the private text. If no build exists the server answers with a short JSON error.

To package it:

- Bundle steps 1–2 with PyInstaller (or a similar tool), and show step 3 in a native window (Tauri or Electron) instead of a browser.
- `install.py` already checks for Ollama and pulls the model; a packaged installer would do the same.
- Keys move from `.env` to the operating system's keychain.
- The only internet use is building a map (sent to Savant): of a public document, or of a client matter after its
  redaction is reviewed. Questions, memos and follow-ups never leave the computer.


## OCR (scanned PDFs and images)

Optional. Without it, a PDF whose pages are only images (a scan, or a "Microsoft: Print to PDF" file) and PNG, JPEG, TIFF and WebP images are refused with a message that links to **Settings → OCR**.

Install: answer yes to the OCR question in `python3 install.py`, or click **Turn on OCR** in Settings (then restart the server), or run

```
.venv/bin/pip install --only-binary=:all: -r requirements-ocr.txt
.venv/bin/python scripts/check_ocr.py --selftest
```

- `harness/ocr.py` decides which PDF pages need OCR (with `pypdf`), renders them at 300 DPI with pypdfium2 and reads them with RapidOCR (PP-OCRv6 models, which ship inside the `rapidocr` wheel). It never downloads anything. `harness/platforms.py` lists where OCR and dictation have builds.
- Files are read one at a time by a background worker per matter (`harness/matters.py`). `POST /api/matters/<id>/files` answers 202 for a file being read; `GET /api/matters` shows progress (`textStatus`, `ocr`, `ocrActive`). A matter cannot be mapped or asked while a file is being read or has failed.
- Afterwards the local model flags lines that look misread (flags only; the text is never changed). `GET /api/matters/<id>/files/<fid>/ocr` lists flagged lines with the lines around them, and `/raw` returns the original file.
- `GET .../ocr/<page>/<line>/image` is a picture of a flagged line on its page, with the unclear part outlined. `PATCH .../ocr/<page>/<line>` with `{"text"}` records the user's decision: the same text confirms the line, other text corrects it, `""` removes it. A correction rewrites that line of the stored text and marks the matter as needing a map. Files read before positions were stored have the page read again the first time its picture is shown.
- Not offered on Windows on ARM (no `pyclipper` build).

## Dictation

Speak a question instead of typing it. Speech is transcribed on this computer by faster-whisper (`small.en`, CPU, about 640 MB of RAM, roughly real-time speed). No audio or text leaves the machine, nothing is saved, and dictated text is only put in the box: you still press Send.

Dictation works on Windows, Linux and Apple Silicon Macs, with LocalMemo's supported Pythons (3.12–3.14). It does not run on Intel Macs: its speech-detection package, onnxruntime, has no build for them, so the installer says so instead of offering it. The supported Python range is set by the same package, which has no build for Python 3.15 yet.

Install (once): answer yes to the dictation question in `python3 install.py`, or run

```
.venv/bin/pip install --only-binary=:all: -r requirements-dictation.txt
.venv/bin/python scripts/install_dictation.py
```

The installer shows the model (about 480 MB), where it is cached, and downloads only after you type `yes`. Without a terminal it downloads only if `LOCALMEMO_STT_ALLOW_DOWNLOAD=1` is set. The running server never downloads anything. Browser audio is decoded in memory by PyAV, which bundles the FFmpeg libraries it needs, so no `ffmpeg` program is required.

- `--model base.en` on the installer, and `LOCALMEMO_STT_MODEL=base.en` on the server, use the smaller model (about 150 MB) if `small.en` is too slow.
- `LOCALMEMO_DICTATION=off` hides the microphone button.
- In the app: click the microphone, or press Alt+M (Option+M on a Mac) while the box has focus. It stops after 60 s without speech.
