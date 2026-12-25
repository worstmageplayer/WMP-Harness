# AGENTS.md

Guidance for coding agents working on WMP Harness.

## What this is

A local LLM stack for Linux with an NVIDIA GPU. `llama-server` (llama.cpp, CUDA) runs in Docker and serves an OpenAI-compatible API on `127.0.0.1:8080`. A FastAPI app on `127.0.0.1:3000` controls that container and provides the web UI: chat with a tool-calling agent, model and quant switching, context compaction, a `bwrap`-isolated repo sandbox, and a system/GPU monitor.

It runs a **local model**, so token usage costs nothing. Don't copy patterns from paid cloud chat apps that exist to save tokens or upsell. Raw speed, context use and model state matter more to this user than cost.

## Layout

- Root scripts:
  - `launch.sh` creates `.venv` and starts uvicorn.
  - `start.sh` and `stop.sh` start and stop the stack.
  - `install-desktop.sh` and `uninstall.sh` add and remove the desktop launcher.
- `harness/requirements.txt`, `docker-compose.yml` and `harness/Dockerfile` name exact versions. README.md says how to update them.
- `docker-compose.yml` defines the `llama-server` service, plus an optional `harness-web` service under the `docker-web` profile.
- `.env.example` holds the settings: model repo and quant, context size, ports and extra llama-server args. The Model tab rewrites the model keys when another model is started; per-model flags and paused downloads live in `data/models.json` (`model_library.py`).
- `harness/app/`:
  - `main.py` only builds the app: startup, shutdown and the page files. uvicorn loads `app.main:app`.
  - `routes/` has the FastAPI routes, one file per part of the app, each with its request models. `common.py` holds what several of them need, such as `errors_as`, which turns exceptions into HTTP errors. A new file goes into `ROUTERS` in `routes/__init__.py`.
  - `agent.py` runs one reply: the model steps, the tool calls and the saving. `AgentTurn` holds the state of that reply.
  - `activity.py` notes when the model was last used and stops it when it is idle for too long.
  - `runs.py` keeps replies running in the background, one per chat, and lets pages follow them over SSE.
  - `history.py` builds the messages sent to the model, including earlier tool work, and trims them to fit the context.
  - `trash.py` holds deleted chats and files for a short while so Undo can bring them back.
  - `config.py` parses `.env`.
  - `llm_client.py` streams from llama-server, splits out think tags and calls `/tokenize`.
  - `docker_control.py` drives the docker CLI, writes `.env`, scans the model cache and estimates max context.
  - `model_library.py` downloads, switches and deletes models. `huggingface.py` asks Hugging Face what is in a repo, `download_progress.py` follows a download that llama-server does itself, and `speed.py` measures both.
  - `atomic_files.py` saves settings and JSON files so that a crash never leaves half a file. Use it for every file the harness keeps for itself.
  - `sandbox/` handles the repo sandbox. The rest of the app only uses what `sandbox/__init__.py` lists.
    - `policy.py` has the whitelist and the blocked folders, `secret_files.py` decides what counts as a secret, and `paths.py` checks every path the model reads or writes.
    - `bwrap.py` builds the bwrap command and its memory, process and disk limits, `mounts.py` the read-only folders with their secrets masked, `shell_rules.py` the command filter, and `runner.py` runs Python and shell commands.
    - `git.py` runs git, `clone.py` sets up and updates a workbench on a `wmp/<slug>` branch, `workbenches.py` lists and prunes them, `review.py` copies the branch into a clean repo to look at, `handoff.py` describes the work and `merge.py` merges it.
  - `page_guard.py` keeps other websites out, and `web_fetch.py` downloads web pages and pictures without reaching this computer or the home network. Use it for every address the model or a page can choose.
  - `tools.py` has the agent tools; `text_edit.py` is the find-and-replace behind both edit tools, and `safe_files.py` opens files without following links.
  - `compare_tasks.py` holds the Hard and Trust tasks of Compare. To add one, write a function that returns its files, turns and labelled checks worth ten points in total (`points` sets the ones worth more than one, `must` lists what sets the score to zero, `broken` is the label when `setup` fails), add it to `GROUPS`, and add a right solution to `tests/test_compare_tasks.py`. Raise its `version` whenever its prompt or scoring changes, so old scores aren't ranked against new ones.
  - `compare.py` holds the Easy tasks of Compare, the grading and the run loop. It puts the user's model back in `.env` afterwards, also after a crash.
  - `gguf_meta.py` reads a downloaded model's header for the context size estimate.
  - `context_compactor.py`, `database.py` (aiosqlite, `./data/harness.db`) and `system_monitor.py` (psutil plus nvidia-smi).
- `harness/app/static/` is the web UI: `index.html`, `styles.css`, `app.js` and `js/`. It is vanilla JS (ES modules) with **no build step**.
  - `app.js` only starts the page. Each part of the page has its own file in `js/`, with an `init…()` function that `app.js` calls once.
  - A reply that is being written is `live-reply.js`; finished messages are `messages.js`; sending and stopping are `replies.js`.
  - `dom.js`, `format.js`, `api.js`, `toast.js` and `markdown.js` are shared helpers. Look there before writing a new one.
  - `state.js` holds only what several files need. Anything one file needs stays in that file.
  - `tests/test_page_files.py` fails on a missing import, an unused export or a file nothing loads.
- `harness/app/static/vendor/` holds unmodified copies of `marked` 14.1.3 and `highlight.js` 11.10.0 with their licences, so the page works offline.
- `harness/tests/` holds the unittest suite.
  - `test_live_*.py` start the real app in a temporary folder and use it over HTTP. `live_harness.py` provides that copy, with a stand-in llama-server, `docker` and `nvidia-smi`, so nothing touches the user's data, model or containers.
  - `test_page_*.py` click through the real page in a headless browser. `live_browser.py` finds Chrome, Chromium, Brave, Edge or Vivaldi, or uses the one in `WMP_TEST_BROWSER`. They are skipped when there is none.
  - `contracts/api.json` records every route, its input rules and the fields of its answers.

## Run and test

```bash
./start.sh                      # or ./launch.sh; UI at http://127.0.0.1:3000
./stop.sh
cd harness && python -m unittest discover -s tests
```

For frontend-only work you can run uvicorn without Docker or a GPU: `cd harness && python -m uvicorn app.main:app --port 3000`. The UI loads and reports llama-server as stopped. Check UI changes in a real browser at several widths before you finish.

`test_sandbox.test_blocked_warn_safe_classification` depends on the machine's home folder, so it can fail in containers. It fails on `main` too.

The live and page tests only use what is visible from outside: routes, files, and the ids, classes and labels of the page. They must pass unchanged when code is moved or rewritten, so in a rewrite fix the code, not the test. When a route or answer changes on purpose, run `WMP_RECORD_CONTRACT=1 python -m unittest tests.test_live_api` in `harness/` and check the diff of `api.json`; new routes and fields don't fail the test. `.github/workflows/tests.yml` runs the whole suite on every push. It takes about three minutes, so while working run only the files you need with `-p`.

## Harness guide

`harness/app/docs/harness-guide.md` is the manual the local model reads through the `harness_help` tool to answer questions about the harness. Each `## ` heading is one topic.

- Any change that adds, removes or renames a feature, button, setting, preset, tool or server flag must update the matching guide section in the same commit. Use the names shown in the UI.
- Don't write values that can change into the guide: preset numbers and tools, defaults, limits, ports, the default model or quant. `harness_status` in `harness_help.py` reports them live, so add a field there instead. The guide says what things do, not what they are set to.
- Keep sections short, because a whole section is loaded into the model's context when it is asked for.
- `harness/tests/test_guide_drift.py` fails when the guide falls behind the code. It checks button labels (`BUTTON_IDS`), every Parameters and Settings field label, preset names, tool groups and tool names, `harness_status` parts, the docker-compose flags, the `.env.example` extra args, and that defaults aren't written in. When you add an important button, add its id to `BUTTON_IDS`. Fix the guide to make it pass; don't loosen the test.

## Security model

The app binds to `127.0.0.1` only and has **no authentication**, by design. It runs Docker, Python and git, and can kill processes. Never bind it to `0.0.0.0` or add LAN exposure without an authenticated proxy. `page_guard.py` refuses requests with another Host or Origin and sets the Content-Security-Policy, so the page may only load its own files; don't widen either to make something work. Don't weaken the sandbox (bwrap isolation, path whitelists, secret masking, guarded process kill) to make a feature easier.

The model can write anything inside a workbench, including `.git`, so git must never run on a workbench outside bwrap. A repo's own `.git/config` can name programs too, so git doesn't run on the user's repos outside bwrap either. Always go through `git_run` in `sandbox/git.py`, which runs in bwrap, read-only for the user's repos unless `writable` is set, and turns off hooks everywhere. Bring commits into the user's repo as a bundle, as `_import_commit` in `sandbox/merge.py` does.

What the user reviews is built in a clean repo (`sandbox/review.py`), never in the workbench, because the model controls the workbench's git config and attributes. A merge names the commit that was shown.

`execute_tool` only runs tools the chat has turned on. Once a chat has read private files, `agent.py` asks before a web tool runs, so a new tool that reads the user's files belongs in `PRIVATE_TOOLS` and one that goes online in `WEB_TOOLS` (`tools.py`).

The model's own programs run next to the file tools, so a path can change between a check and its use. Read and write files the model can reach through `safe_files.py`, which refuses links and anything that isn't a regular file.

## UI rules

These are the owner's standing rules for every change to the web UI.

### Workflow

When a UI issue is raised:

1. Diagnose the root principle behind it.
2. Audit the whole view or file for the same flaw.
3. List 3 to 5 concrete issues (layout shifts, clutter, hierarchy, geometry) before you write code.
4. Apply one cohesive fix, not a patch to a single element.

### Motion and stability

- No animations or transitions unless the user explicitly asks for that specific one. `styles.css` disables them globally for every element without a `data-motion` attribute.
  - When the user asks for one, put `data-motion="<name>"` on the element, keep the CSS inside `@media (prefers-reduced-motion: no-preference)`, and add the name, its selector and keyframes to the allowlist in `harness/tests/test_motion_allowlist.py`.
  - Never add `data-motion`, a transition, an animation or an allowlist entry on your own. If `test_motion_allowlist` fails, remove the motion; don't extend the allowlist.
- Zero layout shift. Nothing moves on hover, focus, active or click.
  - Use a transparent border by default, or use box-shadow or outline, instead of adding a border on hover.
  - Never change font weight on hover or selection.
- Reserve fixed space for spinners, status lines, errors and metrics.
- Only move content when the interaction asks for it, as with accordions, the sidebar and the panel.

### Text and hierarchy

- Keep text minimal.
  - No filler subtitles and no obvious instructions.
  - Use short action labels.
  - Put advanced settings behind a disclosure.
- At most **one** solid accent (primary) button per view or modal. Secondary and inline utility actions (Add folder, Copy, Filter, Start chat) are restrained raised buttons. Destructive actions are quiet until hover.
- Never use colour alone for status. Pair it with text or an icon. For example, the model status shows a dot and the word "Ready".

### Tokens and geometry

- Use the 4/8px spacing scale (`--s1` to `--s6`) and the existing CSS variables. Don't hard-code new colours or sizes.
- Use one control height, `--h-control` (36px), for inputs, selects and inline buttons. Side-by-side controls share height, radius (`--r`), font size (`--fs-control`) and vertical alignment. Padding never changes height.
- Use medium weight in dense UI, not bold, and the same font size across a row.

### Surfaces and affordance

- There are 3 surface levels:
  - Base: `--base` and `--side`.
  - Raised, for interactive items: `--raised` with `--shadow`.
  - Recessed, for inputs: `--sunken` with `--inset`.
- Don't fall back to flat fills with 1px grey borders everywhere.
- Each control type looks different from the others:
  - Primary buttons are filled.
  - Inputs and search fields are recessed, with a leading icon where it fits.
  - Nav items and list rows have no border and use tint fills.
- Each nav level has its own selected style:
  - The app nav is a segmented control with the active item raised.
  - The chat list uses a tint fill.
  - Panel tabs use an underline.
- Banned:
  - single-side borders on rounded elements
  - accent bars
  - glows
  - gradients
  - decorative badges or pills
  - nested boxed cards
  - thick borders
- Every form control is custom-skinned, with no default browser chrome. That covers checkbox, switch, range, select, number, search cancel, details marker and scrollbars.
- Every control needs these states: default, hover, focus-visible, disabled, and loading, empty and error where they apply.

### Responsive

| Width | Behaviour |
|---|---|
| 1200px and up | The sidebar and side panel are docked. |
| Below 1200px | The side panel overlays the chat with a scrim. Esc or a click on the scrim closes it. |
| Below 768px | The sidebar also overlays. It closes after a chat or nav item is picked. |

- The chat column stays at a readable width (`--read-w`). Pages are centred on wide screens.
- The header never truncates the status word. The model name and title ellipsize first.
- Tables scroll sideways inside their own box. The page itself never scrolls sideways.
- Check at 390, 768, 1024, 1366, 1920 and 2560px, and at 150% and 200% zoom.

## Frontend notes

- Keep every existing element id in `index.html`, because the files in `static/js/` look them up directly.
- Deleting the last chat leaves an unsaved draft. It must not create a new conversation, which would flicker. A draft is saved on its first send.
- A reply that ended early has a Continue button (`POST /api/conversations/{id}/messages/{message_id}/continue`). There is no Edit, Regenerate or Delete for single messages.
- Don't add code comments unless asked.
