# Plan: cancelable, persistent background research jobs

## Context

On retail hardware, a local research memo takes **5–10 minutes** (`qwen3.5:4b` on an 8 GB GPU) to **6–34 minutes** (`qwen3.5:9b` on 16 GB Apple Silicon), as documented in `docs/RESEARCH.md` and `README.md`.

Today, long-running research jobs have three major operational gaps:

1. **Initial ask jobs are lost on navigation or reload.**
   - `AskChatView.tsx` keeps `submittedQuestion`, `logs`, `running`, and `esRef` purely in local React component state (`app/web/src/components/AskChatView.tsx:84-90`).
   - If the user navigates to read a previous memo, opens a client matter, or reloads the browser tab while a 10-minute run is in flight, the live view vanishes. Unlike follow-ups (which record `_chat_active` in `app/server.py:472` and reconnect on reload via `item.active_job`), initial ask jobs have no server-side discovery endpoint, no hash route, and no sidebar indicator.
   - `app/server.py:_new_job()` creates a single `queue.Queue()` per job (`app/server.py:688-697`). If two tabs (or a reconnecting browser tab while an old stream is still closing) attach to `/api/jobs/<id>/events`, they compete for `queue.Queue.get()` notifications.

2. **Running research jobs and follow-ups cannot be cancelled.**
   - Neither `app/server.py` nor `harness/` has a cancellation token or cancel route.
   - A typo in a question, picking the wrong matter, or needing to stop local GPU generation forces the user to wait out the entire run or kill `app/server.py`.
   - `harness/run_local.py:ollama_chat` (`:61-79`) uses a blocking `urllib.request.urlopen` with a 3600s timeout; there is no way to abort an in-flight Ollama generation call immediately.
   - `_jobs` in `app/server.py:135` is an unguarded global dict written by request and worker threads with no lock and no eviction of finished jobs.

3. **Concurrent research runs are not guarded across asks and follow-ups.**
   - Once users can navigate away from a running job, `start_job` has no concurrency guard and `_chat_active` only blocks a second follow-up in the same chat. On single-GPU retail hardware, running multiple research jobs at once queues or thrashes Ollama.
   - **Product decision (settled):** LocalMemo runs **one ask or follow-up at a time** and refuses a second with `409 Conflict` linking directly to the running job.

## Goal

A user can start a research question or follow-up, freely browse other memos or reload the page without losing sight of the running job, and cancel an in-flight research run or follow-up cleanly at any time—stopping local generation promptly and leaving no half-written chat behind.

- **One research job at a time.** Only one `ask` or `followup` job may run at once (held through `running` and `cancelling`). Starting a second returns `409` with the active job's `{job, kind, meta}` so the UI preserves the user's typed text (even across navigation) and offers a one-click **"Open running research"** action.
- **Stops generation promptly.** Closing the active Ollama TCP socket interrupts Ollama's Go HTTP handler (`r.Context().Done()`) so GPU compute stops promptly. Ollama retains model weights in VRAM for its normal `keep_alive` window (~5 minutes by default), keeping an immediate "Edit & ask again" warm without a cold reload, after which VRAM is reclaimed automatically.
- **Local-only, zero new dependencies.** `app/server.py` and `harness/` remain Python standard library only (for all new code); `app/web/` adds zero npm dependencies and makes zero external network requests.
- **No partial or corrupt chats; failure traces preserved.** Cancelling an initial ask job removes its incomplete folder under `runs/` (and prunes empty parent directories with `rmdir`) so it never appears in `Recents`. Ordinary errors keep the chat folder and `trace.jsonl` on disk for diagnosis (as today; `list_runs` only lists folders containing `memo.md`). Cancelling a follow-up leaves the existing chat's `state.json`, `memo.md`, and `followups.jsonl` untouched.
- **Demo isolation preserved.** Active-job polling, `#job=<id>` routing, and cancellation exist only in `workspace` scope; `/api/demo/*` stays strictly GET-only and read-only.
- **Unchanged composer controls.** The dictation button and send button in `AskChatView.tsx` and `ChatThread.tsx` remain unchanged.

## Facts about the code this plan relies on

Line numbers below are approximate signposts; **the named symbols, signatures, and described behaviors** are what must match in the working tree.

1. **`app/server.py` job registry, workers, and SSE:**
   - `_jobs: dict[str, dict] = {}` (~`:135`), `_new_job()` (~`:688-697`), `_stream(job_id)` (~`:1290-1312`).
   - `list_runs` (~`:224`) only lists chat folders containing `memo.md`.
   - `item_detail` (~`:310`) reads `"active_job": _chat_active.get(str(folder.resolve()))`.
   - `_local_model(model_name: str)` (~`:430-431`) takes a single argument; `tests/test_chat.py` (~`:260`) and `tests/test_matter_ask.py` (~`:308`) patch it with 1-arg lambdas (`lambda name: fake_model()`). Its signature MUST remain unchanged.
   - `start_job(doc_id, question, model_name, doc=None)` (~`:438-469`) creates `folder = RUNS / run / _model_folder(model_name) / qid` (`qid = f"live-{job_id}"`) inside the worker thread, sets `model.trace_path = folder / "trace.jsonl"`, and calls `chat.start(...)`.
   - `start_followup(run, model_folder, qid, message)` (~`:497-538`) guards per-chat concurrency with `_chat_active` + `_chat_lock` (~`:472-473`); `tests/test_chat.py` (~`:238`) accesses `server._chat_active` directly and (~`:263`) asserts `(409, d1["job"])`.
   - `start_map_job` (~`:708-720`) and `start_send_job` (~`:723-744`) register into `_jobs` only *after* `matters.begin_map` / `matters.begin_send` succeed. `matters.run_prepare` (`harness/matters.py` ~`:2211-2287`) ends a successful preparation with `emit("review_ready", ...)` (or `emit("done", skipped=True, ...)` when unchanged) and no subsequent `"done"` event.
   - `Handler.do_GET` (~`:835-893`) and `Handler.do_POST` (~`:1034-1061`) enforce `_host_ok()` and `_origin_ok()`.
2. **`harness/run_local.py` and `harness/run_branches.py`:**
   - `_post_json(host, path, payload, timeout=3600)` and `ollama_chat(host, payload, timeout=3600)` (`harness/run_local.py` ~`:61-79`).
   - `Model.__init__(self, name, host, num_ctx, chat_fn=rl.ollama_chat, show_fn=None)` (`harness/run_branches.py` ~`:363-382`) and `Model.chat(...)` (~`:389-409`).
   - Unit tests (`tests/test_chat.py` ~`:30-41`, `tests/test_matter_ask.py` ~`:42-52`) pass 3-argument `fake_chat_fn(host, payload, timeout=0)` into `rb.Model(..., chat_fn=fake_chat_fn)`. That signature MUST remain backward compatible.
3. **`harness/memo_pipeline.py`, `harness/research.py`, `harness/route_by_type.py`, `harness/chat.py` (broad exception audit):**
   - `memo_pipeline.fill_form` (`harness/memo_pipeline.py` ~`:159-165`) wraps `model.chat(...)` in `except Exception as exc:` and returns an error form—this MUST re-raise `CancelledError` first.
   - `memo_pipeline.read_units(...)` (~`:481-491`) iterates nodes and units calling `fill_form(model, ...)`.
   - `memo_pipeline.supplement(...)` (~`:994-1031`) iterates `requests`, `hits[:4]`, and `found` calling `fill_form(model, ...)`.
   - All other modules on the ask/follow-up path (`harness/route_by_type.py`, `harness/research.py`, `harness/chat.py`, `harness/rank_sections.py`, `harness/chains.py`) have **no** broad `except Exception` handlers around model calls. (`run_branches.decide` at ~`:1025`, handler at ~`:1046`, is CLI/eval-only, not called on the chat path, and will also re-raise `CancelledError` defensively.)
   - `chat.start(...)` (`harness/chat.py` ~`:168-184`) writes `question.json`, calls `research.answer(...)`, then writes `memo.md` and `state.json`.
   - `chat.followup(...)` (`harness/chat.py` ~`:195-234`) runs `supplement(...)` or `research.answer(...)` first, and writes `state.json`, `memo.md`, and `followups.jsonl` only after completion (~`:227-233`).
4. **Frontend:**
   - `app/web/src/main.tsx` (~`:7-14`) configures `QueryClient` with global `staleTime: 30_000` and `refetchOnWindowFocus: false`, wrapped in `<StrictMode>`; `envQuery` (`App.tsx` ~`:154-158`) overrides with `refetchOnWindowFocus: "always"`.
   - `app/web/src/lib/hash-route.ts` is zero-import and tested by `app/web/tests/hash-route.test.mjs` via `node --test`.
   - `app/web/src/lib/api.ts` (~`:80-101`) defines `RequestError` (currently keeps only `status` and `error`, dropping extra JSON fields).
   - `app/web/src/lib/askTarget.ts` (~`:27-29`) exports `matterHandle(matter)`.
   - `app/web/src/App.tsx` (~`:558-566`) computes `activeView` with `viewingMatter` taking precedence over other views; `ChatSidebar.tsx` (~`:37`) and `ChatHeader.tsx` (~`:22`) type `activeView` as `"ask" | "replay" | "matter" | "settings" | "demo"`.
   - `app/web/src/components/ChatThread.tsx` has `useFollowUp(item, onRefresh)` (~`:69-138`) which reconnects to `item.active_job` and `submitFollowUp` (~`:222-228`) which currently clears `draft` before `startFollowUp` resolves.
   - `app/web/package.json`, `app/web/pnpm-lock.yaml`, and `app/web/vite.config.ts` have local uncommitted `screensquire` dev edits and MUST NOT be modified.

If any named symbol, signature, or described behavior differs in the working tree, stop and report before editing.

## Rollout

- **Step 0 — Baseline verification before editing.**
  - Create and check out a feature branch (e.g. `feat/background-research-jobs`), never `main`.
  - Locate each named symbol listed in *Facts about the code* by search in the working tree and verify its signature and behavior.
  - Run the existing Python and Node test suites to confirm a green baseline before editing:
    - `.venv/bin/python -m unittest discover -s tests`
    - `node --test app/web/tests/*.test.mjs`
- **Untouched files.** Do not modify `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`.
- **Dependencies.** None (Python stdlib only; no new npm packages).
- **Build artifact.** Rebuild `app/web/dist/` (`pnpm --dir app/web run build`) after frontend changes pass typecheck and unit tests.

## Design

### 1. Cooperative + Immediate Socket Cancellation (`harness/run_local.py`, `harness/run_branches.py`, `harness/memo_pipeline.py`, `harness/research.py`, `harness/chat.py`)

#### `CancelledError` and `CancelToken` (`harness/run_local.py`)

Add a stdlib-only cancellation primitive in `harness/run_local.py` (re-exported from `harness/run_branches.py` for callers):

- `class CancelledError(Exception): pass`
- `class CancelToken`:
  - Holds `self._event = threading.Event()`, `self._lock = threading.Lock()`, and `self._aborts: list[Callable[[], None]] = []`.
  - `is_cancelled() -> bool`: returns `self._event.is_set()`.
  - `check() -> None`: raises `CancelledError("cancelled")` if `is_cancelled()`.
  - `cancel() -> None`: sets `_event` and snapshots + clears `_aborts` under `_lock`, then invokes each abort callback outside `_lock` (swallowing `OSError` / cleanup exceptions so every callback runs).
  - `abortable(abort_fn)` context manager: registers `abort_fn` under `_lock`; if `_event` is already set, immediately releases `_lock`, invokes `abort_fn()`, and raises `CancelledError`; on exit, removes `abort_fn` under `_lock`.

#### Race-free abortable Ollama HTTP transport (`harness/run_local.py`)

Add `_post_json_abortable(host: str, path: str, payload: dict, timeout: float, cancel_token: CancelToken) -> dict` using stdlib `http.client.HTTPConnection` / `HTTPSConnection`, `socket`, `ssl`, and `urllib.parse.urlparse`:

- Parse `host` (`http` or `https`, hostname, port, optional base path prefix).
- Hold a local mutable socket container `sock_lock = threading.Lock()`, `active_sock: list[socket.socket | None] = [None]`.
- Define `abort()`:
  - Read `s = active_sock[0]` under `sock_lock`.
  - If `s is not None`: call `s.shutdown(socket.SHUT_RDWR)` (ignoring `OSError`, e.g., `ENOTCONN` if still connecting) **before** `s.close()` (ignoring `OSError`). Calling `shutdown(SHUT_RDWR)` before `close()` is mandatory because `http.client.HTTPResponse` holds a `makefile()` reference (`_io_refs > 0`) to the socket; `close()` alone does not close the OS descriptor while `resp.read()` is blocked, whereas `shutdown(SHUT_RDWR)` immediately interrupts the blocked `recv()` / `connect()` / TLS handshake syscall.
  - Also call `conn.close()` (ignoring exceptions).
- Inside `with cancel_token.abortable(abort):`:
  1. **Explicit abortable multi-address connect** (`_connect_abortable`):
     - Resolve candidate addresses via `socket.getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)`.
     - Iterate over every `(af, socktype, proto, _, sa)` keeping `last_err: OSError | None = None`:
       - Call `cancel_token.check()`.
       - Create `s = socket.socket(af, socktype, proto)`, call `s.settimeout(timeout)`, store `active_sock[0] = s` under `sock_lock`, call `cancel_token.check()`, and attempt `s.connect(sa)`.
       - On `OSError as exc`: close `s` (ignoring `OSError`), clear `active_sock[0] = None` under `sock_lock`, call `cancel_token.check()` (so a cancel-induced error raises `CancelledError` immediately rather than trying the next address), record `last_err = exc`, and continue to the next address (matching `urllib` / `socket.create_connection`, e.g., falling through from refused `::1` to `127.0.0.1` when `OLLAMA_HOST=localhost`).
       - If all addresses fail, raise `last_err` (or `OSError("getaddrinfo returned empty list")`).
     - For `https`, wrap the connected socket with `ssl_sock = ssl.create_default_context().wrap_socket(s, server_hostname=hostname, do_handshake_on_connect=False)`, store `active_sock[0] = ssl_sock` under `sock_lock` **before** handshaking, call `cancel_token.check()`, and then call `ssl_sock.do_handshake()`. This ensures a cancel during the TLS handshake has the live wrapped socket to shut down and close.
     - Attach `conn.sock = ssl_sock` (for `https`) or `conn.sock = s` (for `http`) so `http.client` uses this exact socket without reconnecting.
     - Keeping `active_sock[0]` in a local variable guarantees a cancel during `resp.read()` still has the socket even if `http.client` sets `conn.sock = None` in `getresponse()` (e.g., on `Connection: close`).
  2. Call `cancel_token.check()` immediately after connect/handshake, before `conn.request("POST", ...)`.
  3. Call `conn.request("POST", full_path, body=body_bytes, headers={"Content-Type": "application/json"})`, `resp = conn.getresponse()`, and `raw = resp.read()`.
  4. Call `cancel_token.check()` immediately after `resp.read()` (before decoding/parsing JSON, because `shutdown(SHUT_RDWR)` during `resp.read()` can return a truncated body / EOF instead of raising `OSError`).
- Exception translation & cleanup:
  - In `except (OSError, http.client.HTTPException)`: if `cancel_token.is_cancelled()`, raise `CancelledError("cancelled")`; otherwise raise `ConnectionError(str(exc)) from exc`.
  - If `resp.status >= 400`: raise `OllamaHTTPError(resp.status, raw.decode("utf-8", "replace"))`, matching `_post_json`.
  - In `finally`: close `conn` and any remaining `active_sock[0]` (ignoring `OSError`).
- Update `ollama_chat(host: str, payload: dict, timeout: float = 3600, cancel_token: CancelToken | None = None) -> dict`:
  - When `cancel_token is None`, delegates to `_post_json` unchanged.
  - When `cancel_token` is provided, delegates to `_post_json_abortable`.

#### `Model`, exception safety, and pipeline checkpoints (`harness/run_branches.py`, `harness/memo_pipeline.py`, `harness/research.py`, `harness/chat.py`)

- **`harness/run_branches.py`:**
  - `Model.__init__` adds optional `cancel_token: rl.CancelToken | None = None` (stored as `self.cancel_token`).
  - `Model.chat(...)`:
    - Calls `if self.cancel_token is not None: self.cancel_token.check()` before calling `self.chat_fn`.
    - Calls `self.chat_fn(self.host, payload, timeout=timeout, cancel_token=self.cancel_token)` **only when** `self.chat_fn is rl.ollama_chat and self.cancel_token is not None`; otherwise calls `self.chat_fn(self.host, payload, timeout=timeout)` unchanged so every existing fake model and 3-arg test helper works without modification.
    - Calls `if self.cancel_token is not None: self.cancel_token.check()` after `self.chat_fn` returns (before incrementing `self.calls` / token counters or writing to `trace.jsonl`).
  - In `decide` (~`:1046`), add `except rl.CancelledError: raise` before `except Exception` defensively.
- **`harness/memo_pipeline.py`:**
  - Import `run_local as rl` (or use `rb.rl`) and add a small helper `_check_cancel(model)`: `tok = getattr(model, "cancel_token", None); if tok is not None: tok.check()`.
  - In `fill_form` (~`:159-165`), add `except rl.CancelledError: raise` immediately before `except Exception as exc:` so cancellation is never swallowed into an error form.
  - In `read_units` (~`:481-491`), call `_check_cancel(model)` before each unit's `fill_form(...)` AND once after the loop finishes (catching a cancel that landed during the last unit).
  - In `supplement` (~`:994-1031`), call `_check_cancel(model)` at the top of `for req in requests:`, inside `for j in hits[:4]:` (and before each unit `fill_form`), inside `for j, snippet in found:`, and once at the end of `supplement()`.
- **`harness/research.py`:**
  - In `answer` (~`:128-161`), call `_check_cancel(model)` before `rt.route(...)`, at the top of each `for n, p in enumerate(parts, 1):` iteration (covering code-only `quotes()` and multi-question runs), and once after the loop.
- **`harness/chat.py` (commit-point checkpoints):**
  - In `start` (~`:168-184`): call `_check_cancel(model)` before creating/writing `question.json`, and again **immediately before writing `memo.md` and `state.json`** (the **commit point** for initial asks).
  - In `followup` (~`:195-234`): call `_check_cancel(model)` **immediately before `save_state(folder, st)`** (the **commit point** for follow-ups, before any of `state.json`, `memo.md`, or `followups.jsonl` is touched).

### 2. Thread-Safe Job Registry, Single Research Slot, Multi-Subscriber SSE, Active Jobs & Cancel API (`app/server.py`)

#### Thread-safe `_jobs`, separation of `_new_job()` vs `_register_job()`, and `_finish_job()`

- Add `_jobs_lock = threading.Lock()` protecting all reads/writes to `_jobs`, and `TERMINAL_STATUSES = ("done", "error", "cancelled")`.
- Lock ordering invariant: whenever both locks are needed, always acquire `_chat_lock` before `_jobs_lock`, and never acquire `_chat_lock` or `_jobs_lock` while holding `job["cond"]`.
- Replace each job's single `queue.Queue()` with a `threading.Condition()` (`job["cond"]`) guarding `job["history"]`, `job["done"]`, `job["status"]`, `job["result"]`, `job["error"]`, and `job["finished_at"]`:
  - `_new_job(kind: str = "other", meta: dict | None = None)` constructs `(job_id, job, emit)` in memory **without inserting into `_jobs`**:
    ```python
    {
        "id": job_id,
        "kind": kind,                  # "ask" | "followup" | "map" | "send" | "pull" | "ocr" | "other"
        "status": "running",           # "running" | "cancelling" | "done" | "error" | "cancelled"
        "created_at": time.time(),
        "finished_at": None,
        "meta": dict(meta or {}),
        "result": None,                # set on done: e.g. {"run", "model", "id"}
        "error": None,                 # set on error: str error message from emit("error", text=...)
        "cancel_token": rl.CancelToken(),
        "cond": threading.Condition(),
        "history": [],
        "done": False,
    }
    ```
  - `_register_job(job: dict) -> None` acquires `_jobs_lock`, runs `_prune_jobs()`, and inserts `_jobs[job["id"]] = job`. Every job starter (`start_job`, `start_followup`, `start_map_job`, `start_send_job`, `start_pull`, `start_ocr_install`) calls `_register_job(job)` **only after** all synchronous validation and lock/guard checks (`begin_map`, `begin_send`, research slot claim, etc.) succeed—so refused requests never leave phantom jobs in `_jobs`.
  - `emit(kind, **data)` acquires `job["cond"]`, appends `ev = {"t": round(time.time(), 2), "kind": kind, **data}` to `job["history"]`, and if `kind in TERMINAL_STATUSES` and `job["status"] not in TERMINAL_STATUSES`, sets `job["status"] = kind` (capturing `result = {"run": data["run"], "model": data["model"], "id": data["id"]}` on `"done"` when present, and `job["error"] = str(data.get("text") or "")` on `"error"`). Then calls `job["cond"].notify_all()`.
  - `_finish_job(job)` is called in every worker's `finally` block (including `start_map_job`, `start_send_job`, `start_pull`, `start_ocr_install`, `start_job`, `start_followup`):
    - Acquires `job["cond"]`, sets `job["done"] = True` and `job["finished_at"] = time.time()`.
    - If `job["status"] not in TERMINAL_STATUSES` (e.g., `matters.run_prepare` exited cleanly after emitting `"review_ready"`), sets `job["status"] = "done"` **without appending any event to `job["history"]`** (preserving `"review_ready"` as the last history event).
    - Calls `job["cond"].notify_all()`.
- **Bounded memory (`_prune_jobs()`):** runs under `_jobs_lock` inside `_register_job()`: drops completed jobs (`job["done"] == True`) older than `JOB_TTL_SECONDS = 3600`, and trims oldest completed jobs beyond `MAX_FINISHED_JOBS = 100`. Running/cancelling jobs are never pruned.

#### Single research slot (`_research_active`) and release ordering

- Keep `_chat_active: dict[str, str] = {}` and `_chat_lock = threading.Lock()` (preserving existing test access in `tests/test_chat.py`), and add `_research_active: str | None = None` guarded by `_chat_lock`.
- Update `item_detail` to read `_chat_active.get(str(folder.resolve()))` under `_chat_lock`.
- Helper `_claim_research_slot(kind: str, meta: dict, chat_key: str | None = None) -> tuple[str, dict, callable]`:
  - Under `_chat_lock`:
    - Check `busy_id = _research_active or (chat_key and _chat_active.get(chat_key))`.
    - If `busy_id`: look up `busy_job` under `_jobs_lock` and raise:
      ```python
      ChatError(
          HTTPStatus.CONFLICT,
          "research is already running",
          job=busy_id,
          kind=busy_job["kind"] if busy_job else None,
          meta=busy_job["meta"] if busy_job else {},
      )
      ```
      creating and registering NO job.
    - Otherwise: `job_id, job, emit = _new_job(kind=kind, meta=meta)`, call `_register_job(job)`, set `_research_active = job_id`, and if `chat_key is not None`: `_chat_active[chat_key] = job_id`. Return `(job_id, job, emit)`.
- Helper `_release_research_slot(job_id: str, chat_key: str | None = None) -> None` (idempotent):
  - Under `_chat_lock`: clear `_research_active` if it equals `job_id`, and pop `chat_key` from `_chat_active` if its value equals `job_id`.
- **Mandatory release ordering in `start_job` and `start_followup`:**
  1. Finish any cleanup (for cancelled `start_job`: remove `folder` and prune empty parent dirs).
  2. Call `_release_research_slot(job_id, chat_key)` **before** emitting the terminal event (`"done"`, `"cancelled"`, or `"error"`).
  3. Emit the terminal event (`emit(...)`).
  4. In `finally`: call `_release_research_slot(job_id, chat_key)` again (idempotent safety net) and call `_finish_job(job)`.
  - This guarantees that a client sending a new `POST /api/ask` or `POST /api/chat/.../followup` immediately upon receiving `"cancelled"` / `"done"` / `"error"` never hits a spurious `409`.

#### `start_job` and `start_followup` validation, cancellation, and cleanup

- **`start_job(doc_id, question, model_name, doc=None)`:**
  - All synchronous validation runs **before** claiming the research slot (so 400/404/409(matter)/422 checks keep priority even if another research job is running):
    - If `doc is None`: validate `doc_id` (`get_doc(doc_id)` for matters, or validate `doc_id in DOC_IDS` for public docs).
    - Compute `extra = matter_snapshot(doc_id) if is_matter else None` and `doc_title = (extra or {}).get("matter_title") or _doc_field(doc_id, "title")`.
  - Claim slot via `_claim_research_slot(kind="ask", meta={"doc": doc_id, "doc_title": doc_title, "question": question, "model": model_name})`.
  - Inside `work()`:
    - Initialize `folder: Path | None = None`.
    - Before creating `folder`, call `job["cancel_token"].check()`.
    - Call `model = _local_model(model_name)` (**unchanged 1-arg signature**), then immediately set:
      ```python
      model.trace_path = folder / "trace.jsonl"
      model.cancel_token = job["cancel_token"]
      ```
    - On `rl.CancelledError`:
      - If `folder is not None and folder.exists()`: `shutil.rmtree(folder, ignore_errors=True)`, then prune empty `<model>` (`folder.parent`) and `<run>` (`folder.parent.parent`) directories using `Path.rmdir()` inside `try/except OSError` (never `shutil.rmtree` on parents).
      - Call `_release_research_slot(job_id)`.
      - Call `emit("cancelled", text="Research cancelled.")`.
    - On any other `Exception as e`:
      - Leave `folder` and `trace.jsonl` on disk untouched (diagnostic trace preserved; `list_runs` ignores folders without `memo.md`).
      - Call `_release_research_slot(job_id)`.
      - Call `emit("error", text=f"{type(e).__name__}: {e}")`.
    - On success:
      - Call `emit("stage", stage="memo", ...)`.
      - Call `_release_research_slot(job_id)`.
      - Call `emit("done", run=run, model=folder.parent.name, id=qid)`.
    - In `finally`: `_release_research_slot(job_id)` and `_finish_job(job)`.

- **`start_followup(run, model_folder, qid, message)`:**
  - All synchronous validation (`chat_folder`, non-empty `message`, `is_doc_handle`, `get_doc` for matters) runs **before** claiming the research slot.
  - Compute `doc_title` (from `_matter_detail(q)["doc_title"]` for matters or `_doc_field(doc_id, "title")` for public docs).
  - Claim slot via `_claim_research_slot(kind="followup", meta={"run": run, "model": model_folder, "id": qid, "doc": doc_id, "doc_title": doc_title, "message": message}, chat_key=str(folder))`.
  - Inside `work()`:
    - Call `model = _local_model(model_name)` (**unchanged 1-arg signature**), then immediately set `model.trace_path = folder / "trace.jsonl"` and `model.cancel_token = job["cancel_token"]`.
    - On `rl.CancelledError`: `_release_research_slot(job_id, key)`, then `emit("cancelled", text="Follow-up cancelled.")`. Because `chat.followup` checks the token before writing `state.json`/`memo.md`/`followups.jsonl`, all existing chat files remain untouched.
    - On other `Exception as e`: `_release_research_slot(job_id, key)`, then `emit("error", text=f"{type(e).__name__}: {e}")`.
    - On success: `emit("followup", entry=entry)`, `_release_research_slot(job_id, key)`, then `emit("done", run=run, model=model_folder, id=qid)`.
    - In `finally`: `_release_research_slot(job_id, key)` and `_finish_job(job)`.

#### Multi-subscriber SSE with `Last-Event-ID` and lock-free socket writes (`app/server.py:_stream`)

- Lookup `job` under `_jobs_lock` (raise `KeyError` -> 404 if missing).
- Parse optional `Last-Event-ID` request header: if it matches `r"[0-9]{1,9}"`, set `sent = int(raw) + 1`, else `sent = 0`.
- Send SSE headers (`Content-Type: text/event-stream`, `Cache-Control: no-store`).
- Loop:
  1. Acquire `job["cond"]`:
     - Clamp `if sent > len(job["history"]): sent = len(job["history"])`.
     - If `sent >= len(job["history"]) and not job["done"]`: `job["cond"].wait(timeout=15)`.
     - Snapshot `batch = list(job["history"][sent:])`, `start_idx = sent`, and `is_done = job["done"]`.
  2. **Release `job["cond"]` BEFORE any socket write or flush** (so a stalled browser tab can never block `emit()`, the research worker, or the cancel route).
  3. Outside the lock:
     - If `batch`: write each event as `id: {start_idx + offset}\ndata: {json.dumps(ev)}\n\n`, flush once, and advance `sent = start_idx + len(batch)`.
     - Else if `not is_done`: write `: keep-alive\n\n` and flush.
     - If `is_done`: return cleanly (since `_finish_job` sets `done = True` only after the last `emit()`, `batch` already included all remaining events).
  4. Catch `(BrokenPipeError, ConnectionResetError, OSError)` and return cleanly.

#### Cancel-versus-completion race & commit point

- `POST /api/jobs/<id>/cancel` acquires `job["cond"]`:
  - If `job["status"] in TERMINAL_STATUSES`: release `job["cond"]` and return `200 {"id": job_id, "status": job["status"]}` (idempotent; terminal status is never overwritten).
  - If `job["status"] == "cancelling"`: release `job["cond"]` and return `202 {"id": job_id, "status": "cancelling"}`.
  - If `job["status"] == "running"`: set `job["status"] = "cancelling"` atomically under `job["cond"]`, release `job["cond"]`, invoke `job["cancel_token"].cancel()`, and return `202 {"id": job_id, "status": "cancelling"}`.
- **Commit point:** the final `cancel_token.check()` in `chat.start` (immediately before writing `memo.md`/`state.json`) and in `chat.followup` (immediately before `save_state`). If cancel arrives *after* the commit point, the cancel route may return `202 {"status": "cancelling"}`, and the worker still finishes writing the files, transitions `status` to `"done"` via `emit("done", ...)`, and keeps the completed memo/follow-up on disk.

#### Disk fallback for `GET /api/jobs/<id>`

- If `job_id` is not in `_jobs` (e.g., evicted after the 1-hour TTL or after a server restart), and `re.fullmatch(r"[0-9a-f]{12}", job_id)`:
  - Search `RUNS.glob(f"*-chat/*/live-{job_id}/memo.md")` (newest first).
  - If found, read `_live_question(folder)` and `memo.stat().st_mtime` and return `200` with a `"done"` snapshot containing `result: {"run": run, "model": model_folder, "id": qid}`, `error: None`, and `meta: {"doc", "doc_title", "question", "model"}`.
  - Return `404` only when the job is neither in `_jobs` nor present as a completed `memo.md` on disk.

#### New HTTP endpoints (workspace `/api` only, covered by `_host_ok` + `_origin_ok`)

| Route | Method | Behavior |
|---|---|---|
| `/api/jobs/active` | `GET` | Returns `{"jobs": [...]}` containing all currently active (`status in ("running", "cancelling")`) `"ask"` and `"followup"` jobs, sorted newest first. Each entry: `{id, kind, status, created_at, meta}`. |
| `/api/jobs/<id>` | `GET` | Returns the snapshot of one job: `{id, kind, status, created_at, finished_at, meta, result, error, events_count}`, falling back to `RUNS/*-chat/*/live-<id>/memo.md` for completed asks after TTL eviction or restart (404 only if neither exists). |
| `/api/jobs/<id>/cancel` | `POST` | Cancels an `"ask"` or `"followup"` job. 404 if unknown; 409 if `kind not in ("ask", "followup")` (map/send/pull/ocr are not cancelled here); 200 `{id, status}` if already terminal (`done`/`error`/`cancelled`); otherwise atomically sets `status = "cancelling"` under `job["cond"]`, calls `cancel_token.cancel()`, and returns 202 `{id, status: "cancelling"}`. Body may be empty (reads `Content-Length` if present up to `MAX_JSON_BYTES`, like `_post_discard`). |

- None of these routes are registered under `/api/demo/*`.
- `GET /api/jobs/<id>` and `GET /api/jobs/active` never include secrets or raw document text, only metadata already shown in the UI.

### 3. Frontend: Reconnectable `#job=<id>` Route, Active Jobs in Sidebar, and Cancel Controls (`app/web/`)

#### Pure helper module: `app/web/src/lib/activeJobs.ts` (zero imports, testable via `node --test`)

- Defines `ActiveJob`, `JobSnapshot` (including `error?: string | null`), `BusyJobRef`, `ViewingTarget`, and pure helpers:
  - `activeAskJobs(jobs)` / `activeFollowupJobs(jobs)`
  - `chatKey(run, model, id)` -> `${run}/${model}/${id}`
  - `isViewingJob(job, viewing)` -> true if `job` is an `"ask"` matching `viewing.activeView === "job" && viewing.jobId === job.id`, or a `"followup"` matching `viewing.activeView === "replay" && viewing.item` equals `job.meta.{run, model, id}`
  - `jobTargetHash(job)` -> `#job=<id>` for `"ask"`, `#item=<run>/<model>/<id>` for `"followup"` (accepts both `ActiveJob` and the `409` busy payload `{id, kind, meta}`)
  - `formatElapsed(createdAtSec, nowMs)` -> `"0:42"`, `"5:18"`
  - `eventElapsedSec(eventTimeSec, createdAtSec)` -> `Math.max(0, Math.round(eventTimeSec - createdAtSec))`
  - `jobStatusLabel(job)` -> `"Cancelling…"` when `status === "cancelling"`, else `"Running"` / `"Follow-up"`
  - `endedJobsNeedingNotice(prevJobs, currentJobs, handledIds, viewing)`:
    - Pure decision helper returning every job present in `prevJobs` and absent from `currentJobs` that:
      1. is **not** in `handledIds`, AND
      2. `!isViewingJob(job, viewing)`.
    - Prevents redundant toasts when `ActiveJobView` or `ChatThread` handles a terminal event, marks the job handled synchronously, and navigates before `activeJobs` refreshes.

#### Hash routing (`app/web/src/lib/hash-route.ts`)

- Add `job?: string | null` to `HashState`.
- `parseHash`: recognizes `#job=<id>` in `workspace` scope (sets `mode: "replay"`, `item: null`, `job: decode(jobParam)`). In `demo` scope, ignores `job` and falls back to demo landing.
- `buildHash`: when `state.job && !demo`, returns `#job=${encodeURIComponent(state.job)}`.
- All existing hash formats (`#ask`, `#settings`, `#matter=<id>`, `#item=...`, `#scope=demo...`) remain completely unchanged.

#### API client & types (`app/web/src/lib/api.ts`, `app/web/src/lib/types.ts`)

- Extend `JobEvent["kind"]` with `"cancelled"`.
- Update `RequestError` (`api.ts`) to retain the parsed JSON response object (`readonly data?: Record<string, unknown>`) so `409` handlers can read `err.data?.job`, `err.data?.kind`, and `err.data?.meta`.
- Add `fetchActiveJobs(): Promise<{ jobs: ActiveJob[] }>`, `fetchJob(id: string, init?: { signal?: AbortSignal }): Promise<JobSnapshot>`, and `cancelJob(id: string): Promise<{ id: string; status: string }>`.

#### App integration, persistent drafts, single `settleEndedJob`, and shared cancel handler (`app/web/src/App.tsx`, `ChatHeader.tsx`, `ChatSidebar.tsx`)

- **Shared `ActiveView` union:** extend `activeView` in `App.tsx`, `ChatSidebar.tsx`, and `ChatHeader.tsx` to `"ask" | "replay" | "matter" | "settings" | "demo" | "job"`.
  - In `App.tsx`:
    ```ts
    const activeView =
      viewingMatter
        ? "matter"
        : route.mode === "settings"
          ? "settings"
          : scope === "workspace" && Boolean(route.job)
            ? "job"
            : route.mode === "replay" && Boolean(route.item)
              ? "replay"
              : scope === "demo"
                ? "demo"
                : "ask";
    ```
  - In `ChatHeader.tsx`: handle `activeView === "job"` by showing the running job's document name + `/ Research in progress` (or `"Research in progress"` if metadata has not loaded yet).
- **Job navigation handlers (`App.tsx`):**
  - `handleOpenJob(jobId: string)` and `handleSelectActiveJob(job: Pick<ActiveJob, "id" | "kind" | "meta">)` **always call `setViewingMatterId(null)`** so opening a job from a matter page immediately leaves the matter view and displays `#job=<id>` (for `"ask"`) or `#item=<run>/<model>/<id>` (for `"followup"`).
- **Persistent composer drafts in `App.tsx` (survive navigation & prevent cross-chat leakage):**
  - **Ask draft:** lift `askDraft: string` (default `""`) into `App.tsx` alongside `composerMatterId`, passing `question={askDraft}` and `onQuestionChange={setAskDraft}` to `AskChatView`. When a second ask is refused (`409`) and the user clicks **"Open running research"** and later returns to `#ask`, their typed question and selected matter are still intact.
  - **"Edit & ask again" (`handleEditAndAskAgain(doc: string | undefined, question: string)`):** maps `doc` (document handle) back to a matter id via `allMatters.find((m) => matterHandle(m) === doc)?.id ?? null`, clears `viewingMatterId`, and navigates to `#ask`. If `askDraft.trim()` is empty (or already equals `question.trim()`), directly sets `askDraft = question` and `composerMatterId`. If `askDraft.trim()` already holds different text, keeps the user's current `askDraft` intact and shows a toast `"You already have a draft question"` with a **"Replace draft"** action that overwrites `askDraft` and `composerMatterId`.
  - **Per-chat follow-up drafts (`followupDrafts: Record<string, string>`):** keyed by `chatKey(run, model, id)`. Pass `draft={followupDrafts[key] ?? ""}` and `onDraftChange={(v) => setFollowupDraft(key, v)}` to `ChatThread`. Each chat displays only its own draft, refused follow-up text survives clicking **"Open running research"** and returning, and cancelling/failing a follow-up restores `meta.message` into `followupDrafts[key]` only if `followupDrafts[key]` is empty.
- **Single App-level handled-job registry (`App.tsx`):**
  - Maintain one `handledJobIdsRef = React.useRef(new Set<string>())` with callbacks `markJobHandled(id: string)` and `isJobHandled(id: string)` passed to `ActiveJobView`, `ChatThread`, `settleEndedJob`, and the background watcher.
  - Both `ActiveJobView` and `ChatThread` call `markJobHandled(jobId)` **synchronously before** invalidating `["active-jobs"]` or navigating on any terminal event (`done`, `error`, `cancelled`), ensuring zero duplicate toasts and zero stale replay side effects across remounts.
- **One unified `settleEndedJob(job: ActiveJob)` function (`App.tsx`):**
  - Used by **both** the background completion watcher and `handleCancelJob` (for `200` terminal status or `404`), eliminating duplicate notices and preventing unexpected navigation:
    1. Read current viewing target from `viewingRef.current` (`{ activeView, jobId: route.job ?? null, item: route.item }`).
    2. If `isViewingJob(job, viewingRef.current)`: return early and leave the ending to the open view (`ActiveJobView` or `ChatThread`).
    3. If `isJobHandled(job.id)`: return early immediately.
    4. Synchronously call `markJobHandled(job.id)` **before** awaiting `fetchJob(job.id)`, and remove `job.id` from `cancellingJobIds`.
    5. Fetch `GET /api/jobs/<job.id>`. **Never navigate automatically**; only invalidate queries, restore drafts when applicable, and show a toast with an explicit action button:
       - **If `job.kind === "ask"`:**
         - `status === "done"` with `result`: invalidate `["runs"]`, toast `"Research memo ready"` with **"Open memo"** action navigating to `#item=<run>/<model>/<id>` (clearing `viewingMatterId`).
         - `status === "error"`: toast `snapshot.error || "Research failed"` (with question preview) and **"Edit & ask again"** action calling `handleEditAndAskAgain(meta.doc, meta.question)`.
         - `status === "cancelled"`: toast `"Research cancelled"` with **"Edit & ask again"** action calling `handleEditAndAskAgain(meta.doc, meta.question)`.
       - **If `job.kind === "followup"`:**
         - `status === "done"`: invalidate `["item", "workspace", run, model, id]`, toast `"Follow-up ready"` with **"Open chat"** action navigating to `#item=<run>/<model>/<id>` (clearing `viewingMatterId`).
         - `status === "error"` or `"cancelled"`: invalidate `["item", "workspace", run, model, id]`, restore `meta.message` into `followupDrafts[chatKey(run, model, id)]` if empty, and toast `snapshot.error || "Follow-up failed"` / `"Follow-up cancelled"` with **"Open chat"** action.
       - **If `404` (job vanished, e.g., server restarted while away):**
         - Toast `"Research interrupted — the server may have restarted"`.
         - For a `"followup"` with `job.meta.message`, restore it into `followupDrafts[chatKey(run, model, id)]` if empty and invalidate that chat's `item` query; for an `"ask"` with `job.meta.question`, offer **"Edit & ask again"** via `handleEditAndAskAgain`.
- **One shared cancel handler (`handleCancelJob(jobId: string)` in `App.tsx`):**
  - Shared by `ActiveJobView`, `ChatSidebar`, and `ChatThread`, backed by `cancellingJobIds: ReadonlySet<string>` state in `App.tsx` (so cancelling from the sidebar immediately updates `ActiveJobView` / `ChatThread` to `"Cancelling…"` and vice versa).
  - Adds `jobId` to `cancellingJobIds`, then calls `await cancelJob(jobId)`:
    - **`202` (`status === "cancelling"`):** calls `invalidateActiveJobs()`. (`jobId` stays in `cancellingJobIds` until the terminal event/snapshot clears it.)
    - **`200` with terminal status (`"done" | "error" | "cancelled"`) or `404`:** removes `jobId` from `cancellingJobIds`, calls `invalidateActiveJobs()`, looks up the job record from `activeJobs` / `prevActiveJobsRef`, and delegates to `settleEndedJob(job)` (which is a no-op if already handled or if the job's own view is currently open, and never navigates the user away from their current page).
    - **Network error / 5xx / 409 non-cancellable:** removes `jobId` from `cancellingJobIds` so the cancel button is **restored and retryable**, and shows `toast.error(err instanceof Error ? err.message : "Could not cancel research")`.
- **`activeJobsQuery` & background watcher (`App.tsx`):**
  - Query key `["active-jobs"]`, `enabled: scope === "workspace"`, `staleTime: 0`, `refetchOnWindowFocus: "always"` (matching `envQuery` so the global 30s `staleTime` never suppresses a focus refetch), and `refetchInterval: (q) => (q.state.data?.jobs.length ? 3000 : false)` so idle polling is zero.
  - Helper `invalidateActiveJobs = () => void queryClient.invalidateQueries({ queryKey: ["active-jobs"] })`, invoked whenever an ask starts, a follow-up starts, a cancel runs, or any job reaches a terminal event.
  - On each settled `activeJobsQuery` payload, computes `ended = endedJobsNeedingNotice(prevActiveJobsRef.current, currentJobs, handledJobIdsRef.current, viewingRef.current)`, updates `prevActiveJobsRef.current = currentJobs`, and calls `void settleEndedJob(prevJob)` for each `prevJob` in `ended`.

#### `AskChatView.tsx` composer & refusal handling

- Remove local streaming state (`submittedQuestion`, `logs`, `running`, `esRef`) and use App-controlled `question` / `onQuestionChange` props (persisting across navigation).
- Add a synchronous `submittingRef = React.useRef(false)` alongside `submitting` state (for button disabled UI), and a **StrictMode-safe** `mountedRef`:
  ```ts
  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  ```
  (Setting `mountedRef.current = true` inside the effect body ensures React `<StrictMode>`'s dev double-invocation leaves `mountedRef.current === true` while mounted.)
- At the top of `handleSubmit`, return early if `submittingRef.current` is true; set `submittingRef.current = true` synchronously before `await startAskJob(...)` and clear it in `finally`. This blocks rapid double `Ctrl+Enter` presses before React re-renders.
- **Do NOT clear `question` before `startAskJob(...)` succeeds.**
- On success (`{ job }`): clear `question` **only if** `questionRef.current.trim() === trimmed`, and call `onJobStarted(job, { navigate: mountedRef.current })` (which always invalidates `["active-jobs"]`, and navigates to `#job=<id>` / clears `viewingMatterId` **only if `mountedRef.current` is still true**—if the user already left `#ask` while the POST was in flight, do not hijack navigation).
- On ANY refusal/error from `startAskJob(...)`:
  - Keep `question` and `selectedMatterId` completely intact (stored in App state, so clicking **"Open running research"** and returning keeps the text).
  - Call `onAskRefused?.()` (refreshes matters and invalidates `["active-jobs"]`).
  - If `err instanceof RequestError && err.status === 409 && typeof err.data?.job === "string"`: show `toast.error(err.message)` with an **"Open running research"** action using `jobTargetHash` / `onOpenRunningJob(...)`.
  - Otherwise: show `toast.error(err instanceof Error ? err.message : "Failed to start research")`.
- Leave the dictation button and send button unchanged.

#### `ActiveJobView.tsx` (new)

- **StrictMode- and switch-safe async reconnect:**
  - Store callback props (`onJobDone`, `onActiveJobsChange`, `markJobHandled`, etc.) in refs so the effect depends strictly on `[jobId]`.
  - The effect creates a local `let cancelled = false` flag, an `AbortController` (`ac`), and a local `let effectEs: EventSource | null = null`, passing `{ signal: ac.signal }` to `fetchJob`.
  - Cleanup sets `cancelled = true`, calls `ac.abort()`, and closes `effectEs` (clearing `esRef.current` if it points to `effectEs`).
  - Check `if (cancelled) return;` after **every** `await` (both initial `fetchJob` and the refetch inside `es.onerror`), and open a new `EventSource` **only when** `!cancelled && esRef.current === null`.
- On mount for `jobId`: fetches `GET /api/jobs/<jobId>` first:
  - If `404`: shows a clear state ("This research run is no longer available—the server may have restarted.") with a **"New research"** button.
  - If `status === "done"` and `result`: calls `markJobHandled(jobId)` synchronously, then calls `onJobDone(run, model, id)` (handles reload after completion, including after TTL eviction or server restart via the disk fallback).
  - If `status === "cancelled"` or `"error"`: calls `markJobHandled(jobId)` and renders the final state (displaying `snapshot.error` on error) with **"Edit & ask again"** and **"New research"** buttons.
  - If `status === "running"` or `"cancelling"`: initializes `cancelling = (status === "cancelling" || cancellingJobIds.has(jobId))`, stores `createdAt = snapshot.created_at`, and opens `EventSource(/api/jobs/<jobId>/events)` (if `!cancelled && esRef.current === null`).
- **Stream replay & elapsed time:**
  - Tracks `lastEventIdRef` (integer from `evt.lastEventId`) so any duplicate event on reconnect is ignored (working together with server-side `Last-Event-ID` resumption).
  - Computes each log line's elapsed seconds via `eventElapsedSec(data.t, createdAt)` (not `Date.now()`).
  - Displays the submitted question bubble, target matter/authority name, live elapsed timer (`formatElapsed(createdAt, nowMs)`), streaming progress log, and a **Cancel research** button (`variant="outline"`, disabled as **"Cancelling…"** while `cancelling || cancellingJobIds.has(jobId)`, calling App's shared `onCancelJob(jobId)`).
- **Terminal events & `CLOSED` recovery:**
  - Treats `"done"` arriving even while `cancelling === true` as a normal completion: calls `markJobHandled(jobId)` synchronously, closes `EventSource`, calls `onActiveJobsChange()`, and calls `onJobDone(run, model, id)`.
  - On `"cancelled"` or `"error"`: calls `markJobHandled(jobId)` synchronously, closes `EventSource`, calls `onActiveJobsChange()`, and shows final state with **"Edit & ask again"** and **"New research"** buttons.
  - On `es.onerror` when `es.readyState === EventSource.CLOSED` (before a terminal event was handled): refetches `GET /api/jobs/<jobId>` with `ac.signal`; after `await`, checks `if (cancelled) return;` and transitions to `"done"` (navigate to memo), `"cancelled"`/`"error"` (show final state), or `404` (show missing state).
- Navigating away via the sidebar closes the `EventSource` cleanly without cancelling the server job.

#### `ChatSidebar.tsx`

- In `workspace` scope, when `activeJobs.length > 0`, renders a compact **"In progress"** section above Matters/Recents:
  - Each row shows a small animated spinner, truncated question/message, target document name, live elapsed time (`formatElapsed(job.created_at, nowMs)`), status (`"Cancelling…"` when `job.status === "cancelling" || cancellingJobIds.has(job.id)`), click to open (`onSelectActiveJob(job)`), and a compact **Stop** icon button (`SquareIcon`, `aria-label="Cancel research"`, disabled while cancelling, calling App's shared `onCancelJob(job.id)`).
  - Highlights the row when currently viewing that `#job=<id>` or `#item=<run>/<model>/<id>`.

#### `ChatThread.tsx` (`useFollowUp`)

- Uses App's shared `markJobHandled` / `isJobHandled` callbacks, shared `onCancelJob` + `cancellingJobIds`, and App-managed per-chat `draft` / `onDraftChange` keyed by `currentChatKey = item ? chatKey(item.run, item.model, item.id) : null`.
- Store all callback props (`onRefresh`, `onActiveJobsChange`, `onFollowUpStarted`, `markJobHandled`, `isJobHandled`, `onSetDraftForChat`, `onOpenRunningJob`) in a `callbacksRef` updated on each render so effects never re-run when `App` re-renders with new inline callbacks.
- Track `activeJobId: string | null`, `cancelling: boolean`, `pending: string | null`, `submittingRef = React.useRef(false)`, `draftRef` (current draft value), and a **StrictMode-safe** `currentChatKeyRef`:
  ```ts
  React.useEffect(() => {
    currentChatKeyRef.current = currentChatKey;
    return () => {
      currentChatKeyRef.current = null;
    };
  }, [currentChatKey]);
  ```
- **Chat-switch & unmount cleanup effect (keyed strictly on `[currentChatKey]`):**
  - Resets `running`, `activeJobId`, `cancelling`, `pending`, `lines` and closes `esRef.current` when switching chats or unmounting.
- **Submitting a follow-up (`submitFollowUp`, switch-safe):**
  - Return early if `!text || followUp.running || submittingRef.current || !item`. Set `submittingRef.current = true` synchronously **before** awaiting `startFollowUp(...)`, and clear it in `finally` (blocks double `Ctrl+Enter`).
  - Capture `const submittedChatKey = chatKey(item.run, item.model, item.id);` before `await startFollowUp(...)`.
  - Do NOT clear `draft` before `startFollowUp(...)` resolves.
  - On success (`{ job }`):
    - Clear `submittedChatKey`'s draft **only if** it still equals `text`, and always call `callbacksRef.current.onFollowUpStarted?.()` (invalidates `["active-jobs"]`).
    - Check `if (currentChatKeyRef.current !== submittedChatKey) return;` — if the user already switched to another chat (or unmounted) while the POST was in flight, skip attaching `EventSource` and skip all local view state (the sidebar and App background watcher track the job).
    - Otherwise, set `pending = text`, `activeJobId = job`, `running = true`, and open `EventSource` for `job`.
  - On refusal (`catch`):
    - Clear `pending` to `null` only if `currentChatKeyRef.current === submittedChatKey`.
    - Preserve/save `text` under `submittedChatKey` in `followupDrafts` (so even if the user switched away before the refusal returned, their text is kept under the original chat's key!).
    - Show toast—if `err instanceof RequestError && err.status === 409 && typeof err.data?.job === "string"`, include an **"Open running research"** action using `jobTargetHash` / `onOpenRunningJob(...)`.
- **Shared terminal-snapshot reconciliation inside `useFollowUp` (`reconcileSnapshot(jobId, snapshot, ownerChatKey)`):**
  - Used both by the reconnect effect AND by the `es.onerror` (`readyState === EventSource.CLOSED`) refetch so neither path drops errors or cancelled drafts:
    - If `callbacksRef.current.isJobHandled(jobId)` is already true: clear running/pending state and call `onRefresh?.()` + `onActiveJobsChange?.()` without repeating toasts or draft restores.
    - If `snapshot.status === "done"`: call `markJobHandled(jobId)` synchronously, clear running/pending/lines, call `onRefresh?.()` and `onActiveJobsChange?.()`.
    - If `snapshot.status === "cancelled"`: call `markJobHandled(jobId)` synchronously, clear running/pending/lines, restore `snapshot.meta.message` into `followupDrafts[ownerChatKey]` when that chat's draft is empty, show `toast("Follow-up cancelled")`, and call `onRefresh?.()` + `onActiveJobsChange?.()`.
    - If `snapshot.status === "error"`: call `markJobHandled(jobId)` synchronously, clear running/activeJobId/cancelling, restore `snapshot.meta.message` into `followupDrafts[ownerChatKey]` when that chat's draft is empty, append `{ kind: "error", text: snapshot.error || "The follow-up failed" }`, show `toast.error(snapshot.error || "The follow-up failed")`, and call `onRefresh?.()` + `onActiveJobsChange?.()`.
- **StrictMode- and switch-safe reconnect effect (keyed strictly on `[currentChatKey, item?.active_job]`):**
  - Depends ONLY on `[currentChatKey, item?.active_job]` (reads callbacks via `callbacksRef`), so `active-jobs` refreshes after `send()` NEVER trigger cleanup or close a stream opened by `send()`.
  - Creates a local `let cancelled = false`, `const ac = new AbortController()`, and `let effectEs: EventSource | null = null`. Cleanup sets `cancelled = true`, calls `ac.abort()`, and closes **only `effectEs`** (clearing `esRef.current` only if `esRef.current === effectEs`).
  - If `!currentChatKey || !item?.active_job` or `esRef.current !== null` (already streaming from `send()`), return early.
  - If `callbacksRef.current.isJobHandled(item.active_job)`, call `callbacksRef.current.onRefresh?.()` and return.
  - Fetch `GET /api/jobs/<item.active_job>` with `{ signal: ac.signal }`; check `if (cancelled) return;` after `await`:
    - If `snapshot.status` is terminal (`"done" | "cancelled" | "error"`): call `reconcileSnapshot(jobId, snapshot, currentChatKey)` (which re-checks `isJobHandled(jobId)` after the `await`, restores `meta.message` and shows the toast/error when not yet handled, then marks handled and refreshes).
    - If `snapshot.status` is `"running"` or `"cancelling"` and `!cancelled && esRef.current === null`: populate `pending` from `snapshot.meta.message`, set `cancelling = (snapshot.status === "cancelling")`, and open `effectEs = new EventSource(...)`, assigning `esRef.current = effectEs`, with `lastEventIdRef` deduplication (matching `ActiveJobView`).
- **Stream events & `CLOSED` recovery:**
  - On `done` (including after `cancelling` due to the commit-point race): call `markJobHandled(jobId)` synchronously, close `EventSource`, clear `running`/`activeJobId`/`cancelling`/`pending`/`lines`, call `onRefresh?.()` and `onActiveJobsChange?.()`.
  - On `cancelled`: if `isJobHandled(jobId)` return; call `markJobHandled(jobId)` synchronously, close `EventSource`, clear `running`/`activeJobId`/`cancelling`/`pending`/`lines`, call `onRefresh?.()` (clears `item.active_job`) and `onActiveJobsChange?.()`, restore the cancelled message into `followupDrafts[ownerChatKey]` if that chat's draft is empty, and show `toast("Follow-up cancelled")`.
  - On `error`: call `markJobHandled(jobId)` synchronously, close `EventSource`, clear `running`/`activeJobId`/`cancelling`, keep error line visible, restore the message into `followupDrafts[ownerChatKey]` if empty, call `onRefresh?.()` and `onActiveJobsChange?.()`.
  - On `es.onerror` when `es.readyState === EventSource.CLOSED` before a terminal event: refetch `GET /api/jobs/<jobId>` with `ac.signal`; check `if (cancelled) return;` after `await`, then call `reconcileSnapshot(jobId, snapshot, ownerChatKey)` (or on `404`, clear running state, restore pending message if empty, toast interruption, and call `onRefresh?.()`).
- While `followUp.running && followUp.jobId`, render a compact **Stop** button (disabled as **"Cancelling…"** while `followUp.cancelling || cancellingJobIds.has(followUp.jobId)`) beside `"Working on your follow-up locally…"` calling App's shared `onCancelJob(followUp.jobId)`.
- Leave the follow-up composer's send button unchanged.

### 4. Docs

- Update `app/README.md` to document `#job=<id>`, active-job reconnection on reload, one-at-a-time research execution, and cancelling in-flight research/follow-ups.

## Tests

### Python (`tests/test_jobs.py`, new — stdlib `unittest`)

Uses the committed FAR text/index (or synthetic fixture) with fake local models and local loopback stub servers—no live Ollama or external network calls.

1. **`CancelToken` and abortable transport:**
   - `CancelToken.check()` raises `CancelledError` once `cancel()` is called.
   - `abortable()` immediately fires and raises if already cancelled; unregisters cleanly on normal exit.
   - **Cancel while response headers are stalled:** local `ThreadingHTTPServer` accepts request and blocks before headers; `cancel()` from another thread unblocks `ollama_chat` in `< 1s` with `CancelledError`.
   - **Cancel while response body is stalled (with `Connection: close`):** stub sends `HTTP/1.1 200 OK`, `Connection: close`, `Content-Length: 1000`, partial body, then stalls (exercising `http.client` clearing `conn.sock = None`); `cancel()` unblocks `ollama_chat` in `< 1s` with `CancelledError`.
   - **Cancel during connect:** pause `socket.socket.connect` on a gate until closed/shut down; `cancel()` aborts connect immediately with `CancelledError` and never invokes `conn.request()`.
   - **Multi-address fallthrough:** patch `socket.getaddrinfo` to return a refused loopback address followed by the working stub server's address; assert `_post_json_abortable` falls through to the working address and returns the parsed JSON response.
   - Non-cancelled HTTP 500 still raises `OllamaHTTPError`; non-cancelled network error raises `ConnectionError`.
2. **`Model`, `fill_form`, and pipeline cancellation:**
   - A 3-arg `fake_chat_fn(host, payload, timeout=0)` works unchanged when `model.cancel_token` is set; `_local_model` remains a 1-arg function compatible with existing tests.
   - **Cancel during the LAST unit of `memo_pipeline.build()`:** cancels inside the final unit's `chat_fn` call; asserts `CancelledError` propagates out of `fill_form`, `read_units`, and `build()` (not swallowed into an error form).
   - **Cancel during a fetch follow-up (`supplement()`):** cancels during `fill_form` inside `supplement()`; asserts `CancelledError` propagates and existing `state.json`, `memo.md`, and `followups.jsonl` are byte-for-byte unchanged.
   - Cancelled call does not increment `model.calls` or append a line to `trace.jsonl`.
3. **Single research slot & concurrency guards:**
   - Ask while ask is running -> `409` with `{job, kind: "ask", meta}` and no second job created.
   - Follow-up while ask is running -> `409` with `{job, kind: "ask", meta}`.
   - Ask while follow-up is running -> `409` with `{job, kind: "followup", meta}`.
   - Follow-ups in **two different chats** at once -> second returns `409` with `{job, kind: "followup", meta}`.
   - **Two simultaneous POSTs** (synchronized with a `threading.Barrier`) -> exactly one returns `202` and the other returns `409` referencing the winner's `job`.
   - **Validation priority:** while a job is running, a `400` / `404` / `422` request still returns `400` / `404` / `422` (not `409`).
   - **Slot release & ordering:** slot is freed after `done`, `error`, and `cancelled`; a `POST /api/ask` or `POST /api/chat/.../followup` sent **immediately** upon receiving the `"cancelled"` SSE event returns `202` (not `409`).
4. **Server job lifecycle, cancel-vs-completion race, error preservation, map jobs, disk fallback, and SSE:**
   - `GET /api/jobs/active` returns running/cancelling `ask` and `followup` jobs, and stops returning them once finished or cancelled.
   - `GET /api/jobs/<id>` returns snapshot including `result` after completion and `error` after failure; after evicting the completed job from `server._jobs`, `GET /api/jobs/<id>` still returns `200` `status: "done"` with `{run, model, id}` and `error: None` via disk fallback (`RUNS/*-chat/*/live-<id>/memo.md`); truly unknown id returns `404`.
   - **Multi-subscriber SSE + `Last-Event-ID`:** two concurrent HTTP subscribers connected to `GET /api/jobs/<id>/events` both receive every event with `id: 0`, `id: 1`, ..., and a reconnect with `Last-Event-ID: 1` receives only events with index `>= 2`.
   - **Lock-free SSE write under a genuinely blocked writer:** run `_stream` against a fake `wfile` whose `write()` sets a `write_started` event and blocks on a `release_write` event. While `write()` is blocked, assert that `emit()` returns promptly (`< 0.5s`), `POST /api/jobs/<id>/cancel` responds promptly (`< 0.5s`), and a second real HTTP subscriber receives every event through completion before `release_write` is set.
   - `POST /api/jobs/<id>/cancel` on a running `ask` returns `202`, emits `kind: "cancelled"`, removes the incomplete folder and empty parent dirs (leaving sibling runs untouched), and `GET /api/runs` does not list it.
   - **Ordinary error preserves trace:** a failing `ask` job emits `kind: "error"`, sets `error` on `GET /api/jobs/<id>`, leaves its folder and `trace.jsonl` on disk, and does not appear in `GET /api/runs`.
   - `POST /api/jobs/<id>/cancel` on a running `followup` returns `202`, emits `kind: "cancelled"`, clears `_chat_active` and `_research_active`, and leaves `state.json`, `memo.md`, and `followups.jsonl` byte-for-byte identical.
   - **Cancel-after-commit race:** pause right after the commit point (during file write), call `POST /api/jobs/<id>/cancel` -> `202 {"status": "cancelling"}`, resume -> job finishes `"done"`, memo is preserved on disk, and a subsequent cancel returns `200 {"status": "done"}` without overwriting `"done"`.
   - **Idempotency & kind guard:** cancel on an already-terminal job returns `200` with its terminal status; unknown id returns `404`; non-cancellable kind (`"pull"`, `"map"`, `"send"`, `"ocr"`) returns `409`.
   - **Map job registration & `review_ready`:** a refused `start_map_job` / `POST /api/matters/<id>/map` adds nothing to `server._jobs`; a completed `run_prepare` ending with `review_ready` finishes with `job["done"] == True`, `job["status"] == "done"`, and `history[-1]["kind"] == "review_ready"`.
   - **Security & demo isolation:** foreign `Origin` or bad `Host` on `/api/jobs/active`, `/api/jobs/<id>`, and `/api/jobs/<id>/cancel` returns `403`; `/api/demo/jobs/active` returns `404`.

### Frontend (`app/web/tests/`)

- Extend `app/web/tests/hash-route.test.mjs` for `#job=<id>` parsing/building and demo-scope rejection.
- Add `app/web/tests/active-jobs.test.mjs` testing `app/web/src/lib/activeJobs.ts` via `node --test`, including:
  - `activeAskJobs`, `activeFollowupJobs`, `chatKey`, `isViewingJob`, `jobTargetHash` (for both `ActiveJob` and `409` busy payloads), `formatElapsed`, `eventElapsedSec`, `jobStatusLabel`,
  - `endedJobsNeedingNotice`: normal completion where `ActiveJobView` marks the job handled and navigates to `#item=...` before `activeJobs` refreshes (no redundant toast), viewed job error marked handled before leaving (no duplicate toast), unviewed `"ask"` and `"followup"` endings (returned for notice), and currently viewed `"ask"` / `"followup"` (excluded).
- Run `pnpm --dir app/web run build` (`tsc --noEmit && vite build`) cleanly.
- Run full Python suite: `.venv/bin/python -m unittest discover -s tests`.
- Run full Node suite: `node --test app/web/tests/*.test.mjs`.

### Manual verification with real Ollama

1. Start Ollama with the configured local model (`qwen3.5:4b` or `qwen3.5:9b`) and start `.venv/bin/python app/server.py`.
2. Verify on the Vite dev server (`pnpm --dir app/web run dev`, which runs React `<StrictMode>`) that submitting a research question immediately opens `#job=<id>` and streams cleanly without duplicate events.
3. Start a multi-unit research question on a public statute or mapped matter; confirm `#job=<id>` opens and the sidebar **In progress** row appears.
4. Navigate to a past memo and reload the browser tab; confirm the sidebar row persists and clicking it reattaches to `#job=<id>` without duplicate log lines and with accurate elapsed timestamps.
5. Switch quickly back and forth between the running job (`#job=<id>`) and another chat or matter (and, in a separate run, between a chat with a running follow-up and another chat); confirm no stale stream attaches to the wrong view and no duplicate log entries appear.
6. Start a new follow-up in a chat and leave the chat open while the sidebar **In progress** list refreshes; confirm the follow-up keeps streaming continuously to completion without stalling on `"Working…"`.
7. While a job is running, type a second ask (or follow-up in another chat), submit it to trigger the `409` refusal, click **"Open running research"** in the toast, then return to `#ask` (or the original chat); confirm the typed text is still preserved (and also test rapid double `Ctrl+Enter`).
8. Click **Cancel research** mid-generation (both from `#job=<id>` and from the sidebar while viewing another page); confirm the UI reaches the cancelled state within a couple of seconds without moving the user off another page, GPU compute stops promptly (`nvidia-smi` utilization drops to ~0% on CUDA GPUs, or GPU idle in Activity Monitor on Apple Silicon; `ollama ps` shows no active generation and retains the model only for its default keep-alive window), and no partial memo appears in **Recents**.
9. Click **Edit & ask again** (and for a follow-up cancelled from the sidebar while on another page, reopen the chat) and verify the original question/follow-up text is pre-filled and a new run starts cleanly.

## Out of scope

- Cancelling Savant mapping (`send`), model pulls (`pull`), or OCR installs (`ocr`).
- Running multiple research jobs concurrently (settled product decision: one ask or follow-up at a time).
- Resuming an in-flight research run across a full Python server restart (completed memos remain reachable via `#job=<id>` disk fallback; interrupted in-flight runs show a clean "not found / restart" state).
- Changing local model selection, context window persistence, or Savant spend tracking.
- Modifying `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`.
