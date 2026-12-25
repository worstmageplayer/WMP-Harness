# WMP Harness (`llama.cpp` CUDA + Local Agent Studio)

A turnkey, zero-residue local AI stack powered by **`llama.cpp` (CUDA)** in Docker, paired with an **on-demand FastAPI Web UI, Multi-Repo Model Switcher, Kernel-Isolated Proposal Sandbox, Semantic Thread Compactor, and Linux System Monitor**.

> **v1 Platform Support:** Linux + NVIDIA GPU (CUDA) with Docker & NVIDIA Container Toolkit.

---

## Prerequisites

- **OS:** Linux (x86_64)
- **GPU:** NVIDIA GPU with up-to-date drivers and [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
- **Containers:** Docker Engine + Docker Compose v2 (`docker compose`)
- **Python:** Python 3.12+ (with `venv`)
- **Git:** `git` (for Proposal Sandbox workbenches and handoff merges)
- **Sandboxing (optional, recommended):** `bubblewrap` (`bwrap`) for kernel-isolated Proposal Sandbox execution

---

## Quick Start

### 1. Configure `.env` (optional)

Copy the example config and customize your model, context size, or GPU VRAM headroom:

```bash
cp .env.example .env
```

If you skip this step, `docker-compose.yml` and the harness fall back to the defaults in `.env.example` (using `unsloth/Qwen4-35B-A3B-GGUF` as the example model).

### 2. Launch (Zero-Terminal Desktop Launcher or CLI)

**Desktop Launcher (recommended):**

```bash
./install-desktop.sh
```

This installs a single `.desktop` entry (`~/.local/share/applications/wmp-harness.desktop`) with **no `systemd` daemon** and **no global Python packages**. Launching **WMP Harness** (or running `./launch.sh`):
1. Bootstraps a repo-local `.venv/` on first run (and updates it if `harness/requirements.txt` changes).
2. Starts the local FastAPI host server on `http://127.0.0.1:3000`.
3. Opens the Web UI in your default browser, where you can start/stop/restart `llama-server`, stream live container logs, switch models/quants, and monitor RAM/VRAM.

**CLI Quick Start:**

```bash
./start.sh
```

Endpoints:
- **WMP Harness Web UI:** `http://127.0.0.1:3000`
- **OpenAI-Compatible API (for IDE/CLI tools):** `http://127.0.0.1:8080/v1`. Other apps need the API key: press **Copy key** in the Model tab.

To stop both the host UI and `llama-server` (freeing all VRAM and RAM):

```bash
./stop.sh
```

> **First run note:** `llama-server` downloads the configured Hugging Face GGUF model shards into `./models/`. Open **Server logs** in the Model tab (or run `docker compose logs -f llama-server`) to watch download and GPU offload progress.

---

## Core Features

### Multi-Repo Model & Quant Switcher
- **Hugging Face Cache Discovery:** Automatically scans `./models/models--*` for all locally cached GGUF repositories and quantizations (including multi-shard GGUFs and partial downloads).
- **Add from Hugging Face:** Paste a Hugging Face link in **Model → Add model**, pick a quant (size and fit shown), and download it in the background with pause/resume while the current model keeps running.
- **One-Click Switching:** Switch between downloaded models and quants from the Model tab.
- **Per-Model Flags:** Universal `llama-server` flags (`--fit on`, `-fa on`, `-ctk q8_0`, `-ctv q8_0`, `--jinja`, `--metrics`) live in `docker-compose.yml`. Model-specific flags are saved per model in `data/models.json` and written to `LLAMA_EXTRA_ARGS` on switch.
- **Images:** The **Images** switch in the Model tab downloads the model's vision file (`mmproj`) and loads it, so you can attach, paste or drop pictures into a chat.
- **Compare:** The Compare view runs the same auto-checked coding, tool, format and memory tasks on each model, quant or set of flags, then shows the share passed, speed, VRAM, RAM and load time.
- **Hardware-Aware Max Context Estimator:** Estimates safe `CTX_SIZE` from live NVIDIA VRAM, host RAM, quant footprint, and `VRAM_FIT_TARGET_MIB`.

### AI Chat & Agent Harness
- **4 Mode Presets:**
  - **General** (`temp 1.0`, `top_p 0.95`, thinking enabled)
  - **Fast** (`temp 0.7`, `top_p 0.80`, direct mode)
  - **Coding** (`temp 0.6`, Python + Workspace tools enabled)
  - **Repo** (`temp 0.4`, kernel-isolated Proposal Sandbox tools enabled)
- **Background Replies:** Replies run in the harness and are saved after every tool step, so closing the tab, switching chats, Stop, errors and restarts keep the work, and Continue resumes it.
- **Tool Memory:** Earlier tool calls, results and thinking are sent back on later turns, and the oldest are trimmed when the context fills up.
- **Thinking Levels:** Shown when the model's chat template supports them (Low, High and Extra high on Qwen4).
- **Built-In Agent Tools (toggleable per chat):**
  - `web_search` — DuckDuckGo web search (no API key needed)
  - `fetch_url` — fetches and extracts readable text from URLs
  - `run_python` — executes Python 3 snippets with a 30s timeout inside `./data/workspace`
  - `workspace_files` — lists, reads, writes, and edits parts of files inside `./data/workspace`
  - `get_datetime` — current date/time awareness
  - `harness_help` — `harness_help` reads the built-in guide (`harness/app/docs/harness-guide.md`) and `harness_status` reads live settings, so the model can answer questions about the harness itself
  - `harness_settings` — `get_settings`, `change_settings` and `save_preset` let you change chat and harness settings in plain words; harness-wide changes wait for Apply on a card, and every change can be undone
  - `repo_sandbox` — `sandbox_list_repos`, `sandbox_setup`, `sandbox_list_files`, `sandbox_read_file`, `sandbox_write_file`, `sandbox_edit_file`, `sandbox_shell`, `sandbox_handoff`
- **Studio UI:** Collapsible live **Thinking Process** stream, expandable **Tool Call / Result** cards, **tok/s & TTFT** telemetry, SQLite chat history (`./data/harness.db`), Markdown export, and file upload/download for `./data/workspace`.

### Live Context Window Meter & Two-Pass Semantic Thread Compactor
- **Live Context Meter:** Tracks exact token usage across system prompt, compacted memory, conversation turns, attachments, tool schemas, and draft input via `llama-server /tokenize` (with deterministic fallback).
- **Two-Pass Thread Compactor:**
  - **Pass 1:** Clusters non-contiguous turns into topic threads and recommends per-thread fidelity levels (`Preserve Intent`, `Standard`, `Vague`, `Discard`).
  - **Pass 2:** Synthesizes an editable, color-coded summary checkpoint stored non-destructively in SQLite (preserving full history and supporting one-click **Undo**).

### Kernel-Isolated Proposal Sandbox (`bwrap`)
- **Read-Only Host Mounts & Secret Masking:** Host directories are never accessible until explicitly whitelisted in the **Sandbox** tab, mounted read-only via `bubblewrap`, with `.env`, SSH keys, certs, and token files masked with `/dev/null`.
- **Isolated NVMe Workbenches:** All edits, builds, tests, and commits happen inside `./data/workbench/<repo>/` on `wmp/<slug>` branches (`git push`, `git rebase`, and history rewrites are blocked).
- **Human-Reviewed Git Handoff:** Inspect diffs, commits, and potential conflicts in the **Handoff** modal, then merge into your host repository only when you confirm.

### Linux System Monitor
- **Live Hardware Strip:** Real-time CPU (total + per-core), Memory (RAM), Swap, and NVIDIA GPU (VRAM, utilization, temperature, power draw).
- **Guarded Process Table:** Searchable, sortable process monitor (Grouped by App or All PIDs) enforcing current-UID ownership and a protected system/compositor guardlist, with two-click `SIGTERM` / `SIGKILL` controls for user apps.

---

## Example Model Configuration (`Qwen4-35B-A3B`) & Switching Models

`.env.example` is pre-configured with **`unsloth/Qwen4-35B-A3B-GGUF`** (`UD-Q3_K_XL`) as an example model:
- Uses `--fit on --fit-target 1024` to balance GPU VRAM and system RAM while leaving ~1 GB VRAM headroom for your desktop.
- Uses `LLAMA_EXTRA_ARGS=--load-mode mmap --lazy-mode on --spec-type draft-mtp --spec-draft-n-max 2` for lazy memory-mapping and Multi-Token Prediction.

| `MODEL_QUANT` (Qwen4-35B-A3B example) | Approx. Size | Notes |
| :--- | :--- | :--- |
| `UD-Q3_K_XL` *(example default)* | ~29 GB | Balanced quality/memory |
| `UD-IQ2_XXS` | ~22 GB | Maximum memory headroom |
| `UD-IQ4_XS` | ~33 GB | Higher quality |
| `UD-Q4_K_XL` | ~36 GB | Max quality (XL) |

**Using any other GGUF model:**
1. In the Model tab, press **Add model**, paste the Hugging Face link and press **Look up**.
2. Pick a quant, add flags only if that model supports them, and press **Download**.
3. When the download finishes, press the model's Start (play) button.

---

## Security Note

WMP Harness binds exclusively to `127.0.0.1` (`WEB_PORT=3000`, `LLAMA_PORT=8080`) with **no login** by design, as it manages local Docker containers, processes, Python execution, and git repositories. **Do not expose it directly to a LAN or public network** without placing it behind an authenticated reverse proxy.

The Web UI only answers requests from its own page on this computer, so other websites open in your browser can't use it. The model's API needs a key that the harness makes itself and keeps in `.env` (`LLAMA_API_KEY`).

---

## Uninstall (Zero Residue)

```bash
./uninstall.sh
```

This stops the host harness, runs `docker compose down`, and removes `~/.local/share/applications/wmp-harness.desktop`. Deleting the repository directory leaves zero residue on your system.

---

## Optional Dockerized Web UI & Troubleshooting

`harness-web` is also available in `docker-compose.yml` under an opt-in profile if you prefer running the Web UI in Docker instead of the local `.venv`. Set `LLAMA_API_KEY` in `.env` to any long random text first, because the container can't write it for you:

```bash
docker compose --profile docker-web up -d --build
```

This version is for chatting only. It can't start, stop, switch or download models, and the Python tool, the Repo sandbox, Compare and the process list of your computer don't work in it.

### Updating llama.cpp and the Python packages
Both are fixed to exact versions, so an update never happens by itself. To update llama.cpp, put the tag and digest of a newer `server-cuda-b…` build from [its package page](https://github.com/ggml-org/llama.cpp/pkgs/container/llama.cpp) in `docker-compose.yml` and restart the model. The Python packages are in `harness/requirements.txt`; `launch.sh` installs them again when that file changes.

### Troubleshooting NVIDIA GPU in Docker
If `docker compose up` reports an NVIDIA runtime error:

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

---

## License

[MIT](LICENSE) © 2026 worstmageplayer
