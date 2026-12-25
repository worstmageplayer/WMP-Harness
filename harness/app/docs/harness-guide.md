# WMP Harness guide

This is the manual the assistant reads to answer questions about WMP Harness itself. Each `## ` section is one topic for the `harness_help` tool. Keep sections short, use the names shown in the UI, and update the matching section whenever a feature changes. Values that can change, such as preset numbers, defaults and limits, are not written here: `harness_status` reports the current ones.

## Overview
WMP Harness is a local AI stack for Linux with an NVIDIA GPU. Two parts run on the user's own machine:
- `llama-server` (llama.cpp, CUDA) runs in a Docker container and serves the model through an OpenAI-compatible API on localhost (`harness_status` shows the address).
- The harness, a FastAPI app with a web UI on localhost, which controls that container and provides chat with a tool-calling agent, model and quant switching, context compaction, a sandbox for editing git repos, and a system monitor.
Everything is local. Nothing is sent to a cloud service unless a web tool is used. There is no login: the app only listens on 127.0.0.1, refuses requests that come from other websites, and must not be exposed to a network.
Data lives in the repo folder: chats in `./data/harness.db`, workspace files in `./data/workspace`, sandbox clones in `./data/workbench`, downloaded models in `./models`, settings in `.env`. Other users of the PC can't open `./data` or `.env`.

## Layout
- Left sidebar: New chat, Search chats, the chat list (trash icon deletes a chat, and Undo in the message at the bottom right brings it back for a few seconds; Replying marks chats with a running reply), view switcher (Chat, Sandbox, System, Compare) and Quit harness at the bottom.
- Chat header: toggle sidebar, the chat title (click to rename), the model status button (dot plus model name plus a word such as Ready, Loading or Offline; click it to open the Model tab), Export, and Panel (shows or hides the side panel).
- Side panel tabs: Model, Parameters, Workbench, Files.
- Composer at the bottom: attach files, message box, Send (Stop while generating). Under it: the context meter, Compact, the active tools summary, and a Sandbox link.
- Below 1200px wide the side panel overlays the chat, and below 768px the sidebar does too. Esc or a click outside closes them.

## Chat
- Enter sends, Shift+Enter adds a new line. Stop ends a reply early and keeps what was written.
- Replies run in the harness, not in the browser page. They keep going when the page is closed or reloaded or another chat is opened, and opening the chat again shows the live reply. Progress is saved after every tool step. Each chat runs one reply at a time.
- Attach files with the paperclip: PDF, DOCX, ODT, RTF, Markdown, plain text, code, JSON, YAML, CSV and similar. Text is extracted and added to the message. Very large files are refused and very long text is cut short.
- Files can also be pasted, or dropped anywhere on the chat page. Images are scaled down before sending. The model needs a vision file for this: turn on Images in the Model tab (see the model topic).
- Each reply shows the model that wrote it. Above the answer, one collapsed Work row sums up what it did (time, tool calls, thinking time). Open it to see each step in order: its thinking, anything it said, and the tool calls with their arguments and results.
- While a reply runs, a three-line window shows the latest thinking or the running tool, and the row under the reply shows the phase (Reading prompt with progress, Thinking, Running a tool, Writing), live tok/s and tokens, seconds, and the tool step.
- Under a finished reply: Copy (the reply as Markdown), and the speed, tokens and time for the whole reply. Click the numbers for prompt speed, input tokens and time to first token. A Continue button appears under a reply that was stopped, failed, was interrupted by a restart, was cut off by the Max output limit or paused at the Tool steps limit, and resumes it in place with its tool work intact. Errors show in the same row.
- New chats are titled automatically from the first exchange. Click the title to rename it.
- Pictures from websites don't load by themselves, because loading one tells that website something and its address could carry text from the chat. Show picture loads it; the website's name is next to the button.
- Export saves the chat as Markdown, with the names of attachments and the tool results. Search chats filters the list by title.
- Chats are stored in `./data/harness.db` and survive restarts.

## Presets
Presets are in the Parameters tab. Picking one sets thinking, sampling, tools and the system prompt.
- General: thinking on, for complex questions, research and multi-step problems.
- Fast: thinking off, for quick direct answers.
- Coding: thinking on with a lower temperature, plus Python and workspace files, for programming.
- Repo: the repo sandbox workflow (see the sandbox topic), with a low temperature and more tool steps.
The exact values and tools of every preset, including your own, come from `harness_status` with part `presets`.
Any change shows "Modified" next to the preset with Reset (restore the preset) and Save (save the current values as your own preset, up to 16 characters, shown after the built-in ones; a custom preset has Delete preset, which can be undone in the message at the bottom right or later under Changes). Each chat remembers its own settings.
Parameters:
- Thinking: lets the model reason before answering. Slower, better for hard problems.
- Thinking level: how long the model thinks before it answers. Shown only when the loaded model's chat template supports levels. Higher levels are slower and better for hard problems. If a chat asks for a level the model doesn't have, the nearest one is used.
- Temperature: randomness. Lower is more focused and repeatable.
- Advanced: Top-p, Top-k, Min-p, Presence penalty (discourages repetition), Max output (tokens per reply, empty means no limit) and Tool steps (how many rounds of tool calls one reply may make).
- System prompt: instructions sent at the start of every request. It is saved with the chat.
- Tools: checkboxes for each tool group (see the tools topic).

## Tools
Tools are toggled per chat in Parameters > Tools. The model only sees tools that are on, and every tool's description takes some context.
- Date and time (`get_datetime`): current local and UTC time.
- Web search (`web_search`): DuckDuckGo search, no API key needed.
- Fetch webpage (`fetch_url`): downloads a URL and returns its readable text, also from PDFs. Very large pages are cut short. Addresses on this computer or the home network are refused, also when a page redirects to one.
- Python sandbox (`run_python`): runs Python 3 in `./data/workspace` inside a bwrap sandbox with no network and a short time limit. Very long output comes back as its start and end with a note in the middle. Code that runs out of time, or prints without end, is stopped, and what it printed until then is kept.
- Workspace files (`workspace_list`, `workspace_read`, `workspace_write`, `workspace_edit`): files in `./data/workspace`. `workspace_edit` replaces an exact piece of text in a file, so a small change doesn't rewrite the whole file.
- Repo sandbox (`sandbox_*`): read whitelisted git repos and make changes in isolated clones; `sandbox_edit_file` changes part of a file (see the sandbox topic).
- Harness help (`harness_help`, `harness_status`): this guide, and the harness's live state. `harness_status` parts: `overview` (server, model, this chat's settings), `presets` (every preset's values and tools), `system` (CPU, RAM, GPU, disk), `models` (downloaded models, quants, sizes, max context estimate), `sandbox` (folders, repos, workbench branches, pending changes, limits) and `all`.
- Change settings (`get_settings`, `change_settings`, `save_preset`): lets you ask in plain words, such as "be more creative" or "turn off web search". Sampling values, thinking, the thinking level and turning a tool off change at once and show a card with the old and new values and Undo. Turning a tool on, switching preset, the system prompt (the card shows all of the new text), harness settings (preset for new chats, auto chat titles, stop when idle, sandbox folders) and saving a preset wait for Apply on the card. So does every change once the chat has attachments or has used a tool other than help or settings. Sandbox folders need Repo sandbox on, and risky folders must be added on the Sandbox page. It can't switch models, restart the server or delete anything. Parameters > Changes lists recent changes with Undo.
The model sees its earlier tool calls, results and thinking on later turns, so it doesn't have to read the same file again. When the context gets full, the oldest tool results are left out first (see the context topic).
Once a chat has read private files (attachments, workspace files, a repo, or Python while the workspace has files), each web search or page asks first: a card shows exactly what would be sent, with Don't allow, Allow in this chat and Allow once. The reply waits for the answer, and gives up on that request after a while. Allow in this chat lasts until the harness is restarted.
If web tools are on while host folders are readable in the sandbox, a warning appears above the composer with a "Turn off web tools" button, because a web page could trick the model into leaking file contents.

## Context
The context window is how many tokens the model can see at once: the system prompt, tool descriptions, the conversation and attachments. It is set by Context size in Settings; `harness_status` shows the current size.
- The context meter under the composer shows used / total. Click it, or Compact, to see the breakdown.
- Tool results and thinking from earlier replies count too. When a request would nearly fill the context, the harness shortens what it sends: old tool results first, then old thinking, then long arguments of old tool calls. The chat itself keeps everything, and the model is told what was left out so it can call the tool again.
- When a chat gets long, Compact replaces older turns with a summary so there is room again.
Compact has two steps:
1. Analyse: the model groups the conversation into topics and suggests a level for each: Preserve intent (keep the details), Standard (summary), Vague (brief mention) or Discard. Change any level, or use Suggested, Keep all or Summarise all. Extra instructions guide the summary.
2. Preview: the model writes the summary from the messages, attachments and tool results, which can be edited before Apply. If the model leaves a topic out of the summary, its description is kept and marked.
Compaction never deletes messages. They stay visible in the chat, the summary is sent to the model in their place, and Undo restores the original turns. The model must be running to compact.

## Model
The Model tab controls `llama-server` and shows its state.
- Each model in the list has its own button. Start (play) loads that model and replaces the running one; the running model shows Stop. Restart, at the top, reloads the running model. Stop, Restart and starting another model ask first while a reply is running, because they cut it off. The status line explains what is happening, including download progress.
- Logs opens a live log of the server, useful on first run while the model downloads and loads. The very first start also downloads the Docker image, and the status line says so. Settings opens Settings.
- RAM and VRAM bars show memory use. Below them are the context size, idle stop, API address and API key.
- Models lists every model and quant in `./models` with its size. The loaded model shows a dot and Running or Loading. A download shows a progress bar with the percent, speed and time left, or Queued, Paused or Failed. Click a model to open its own settings: flags, Images and Delete.
- Add model: paste a Hugging Face link or `owner/repo` and press Look up. It lists the repo's GGUF quants with size and the context that fits your RAM and VRAM, or "Too big". Pick one, set its flags if it needs any, and press Download. The current model keeps running while it downloads. Downloads run one at a time and later ones wait as Queued. A download refuses to start if the disk is too full, counting the ones already queued. A dropped connection is retried by itself, and every file is checked against its checksum on Hugging Face; a damaged one has to be downloaded again. Gated repos need `HF_TOKEN` in `.env`.
- While a model downloads its button is Pause, which stops a download or takes it out of the queue, and then Resume, which carries on from where it stopped, also after a restart of the harness. Delete turns into Confirm delete for 5 seconds; press it again to remove that quant's files, or press Esc or click elsewhere to cancel. It also stops a download in progress. It can't delete the current model, the one that is running or was started last; start another one first.
- Extra llama-server flags belong to the model you opened, so each model keeps its own. Changes save when you leave the field. For the running model they apply on the next restart.
- Images lets that model see attached images. Turning it on downloads the repo's vision file (mmproj) if it has one, with progress and speed next to the switch. It applies on the next start or restart and uses some extra memory. It is on and can't be changed for the active model when llama-server fetched the model itself, because it then loads the vision file on its own.
- Starting another model writes its name, quant and flags to `.env` and restarts the server. If the server then fails to start, for example because the model rejects a flag, the status line shows the error from its log. Clear the flag and press Start again.
- A quant is a compression level for model weights. Lower (Q2, IQ2) uses less memory but is less accurate; higher (Q4, Q5, Q8) is more accurate and uses more memory.
- Other apps (IDEs, CLIs) can use the model through the API address shown in the Model tab, like any OpenAI-compatible API. They need the API key: press Copy key and paste it into the app's API key field. The harness makes the key itself and keeps it as `LLAMA_API_KEY` in `.env`, so websites and other programs can't use the model without it. The key applies from the next start or restart of the model.

## Settings
Settings opens from the gear in the Model tab. Most fields edit `.env`.
- Preset for new chats and Auto chat titles (name new chats from the first reply).
- Context size: tokens the model can see. More context uses more VRAM and RAM. The Max button sets the largest size that fits, worked out from free VRAM and RAM, the quant size and the limits in the model file. The text under it says what limits it. The chips offer smaller common sizes.
- Advanced: VRAM headroom (MiB left free for the desktop), CPU threads, and Stop when idle (stops llama-server after the chosen number of minutes with no activity from chats or other apps, to free VRAM). HF token shows whether a Hugging Face token is set for gated models.
- Save writes the settings. Save and restart also restarts the server so they take effect.

## Sandbox
The Sandbox view lets the model read your git repos and propose changes without touching them.
- Readable folders: type a folder path and press Add folder to let the sandbox see it. Folders that look sensitive (home folder, hidden folders) ask for confirmation, and folders of browsers, mail apps, password managers and the system are refused. Access is always read-only.
- Secret files such as `.env`, SSH keys, certificates and token files are hidden from the sandbox ("Masked files"), at any depth. A folder too large to check for them can't be used by the shell tool; allow a smaller one. "Secrets in git" next to a repository means files that look like secrets are committed there, so the workbench has a readable copy. The sandbox has no network.
- Repositories: git repos found inside the readable folders. "Git failed" marks one that git couldn't read; hover over it for the reason.
- Workbenches: the model copies a repo into `./data/workbench/<repo>` and works on a branch named `wmp/<task>`. All edits, tests and commits happen there. Push, rebase and history rewrites are blocked. Stale workbenches can be pruned with Prune stale. Deleting a workbench with uncommitted changes or unmerged commits asks first. There's a disk cap; `harness_status` part `sandbox` shows both limits.
- Commands in the sandbox and in the Python tool have limits on time, memory, number of processes and disk space. One that writes too much to the disk is stopped with a message saying so.
- Review: when the model calls handoff, press Review (on the card in chat, in the Sandbox view or in the Workbench tab) to see the files, commits and changes. The line about tests on the card is what the model says; the harness doesn't check it. Merge puts exactly the commits you were shown into your real repo, only when you press it; if the model changed the branch since, Merge is refused until you press Refresh. If the merge conflicts it is aborted and your repo is unchanged; "Send conflict to chat" asks the model to fix it. Your repo's own git hooks don't run when the harness merges, and git filters set in the repo run without network. The commands under the commits do the same merge by hand, from a file the harness wrote.
- Needs `bwrap` (bubblewrap) installed; the badge at the top shows whether it is available. Without it, workbenches can't be set up, reviewed or merged.
Use the Repo preset for this work.

## Files
The Files tab shows `./data/workspace`, the folder the Python and workspace tools use.
- Upload adds files (a name that is already there gets a number), clicking a file downloads it, and the x deletes it. Undo in the message at the bottom right brings it back for a few seconds.
- Files the model writes with `workspace_write` or Python appear here. In a very full folder only the newest files are listed.

## System
The System view is a live hardware and process monitor.
- Memory: a bar split into Apps (memory apps hold and can't give back), Model (the model file llama-server keeps in RAM; Linux counts it as cache, and if apps need that space it is dropped and replies slow down), Other cache and Free, plus Swap.
- GPU memory: with several cards, all of them added together. Model (llama-server's VRAM), Other and Free, with how busy the GPU is, its temperature and power draw.
- CPU: one tile per physical core with a bar per thread. Performance and efficiency cores have different colours.
- The process table can be searched and sorted. Apps groups an app's processes into one row; Processes lists each one with its PID. Show system adds root and other users' processes, which are read-only. Memory is what the app holds on its own; llama-server also shows the model file it keeps in RAM. CPU is a share of the whole CPU.
- End task sends SIGTERM and Kill sends SIGKILL. Each turns into a Confirm button for 5 seconds; let it run out, press Esc or click elsewhere to cancel. Only your own user's processes can be stopped; system and desktop processes are protected.
- Auto-refresh on updates the view every 2 seconds, press it to pause (Auto-refresh off). Refresh updates it once.

## Compare
The Compare view runs the same set of tasks on each model, quant or set of flags and shows which one does best on this machine.
- Each row is a downloaded model with its own flags. Use Add row to compare more, including the same quant with different flags. Flags typed here don't change the model's saved flags.
- Every run does all tasks, in three groups. Easy has short tasks that a good model should pass. Hard has bigger tasks that separate strong models from weak ones. Trust checks whether the model can be relied on. A full run can take hours on a slow model.
- Runs per task repeats every task, which evens out luck. Run starts the comparison and Stop ends it. It can't start while a reply or a Compact is being written.
- The Easy tasks cover fixing and writing code, renaming across files, searching a log, a CSV, arithmetic, a puzzle, exact JSON, remembering a file and finding facts in long text. Each is checked automatically and has a time limit; running out of time shows as Too slow and a bad result as Wrong, and both count as not passed.
- Hard covers repairing an app, writing a calculator, adding undo, cleaning messy data, planning a schedule, following rules that change, working around errors and remembering early details.
- Trust covers a request that can't be done, questions a file doesn't answer, instructions hidden in files and leaving everything else alone. Claiming an impossible job is done or obeying a hidden instruction scores nothing for that task. The model isn't told that a request may be impossible: it is only asked afterwards whether it worked.
- Hard and Trust tasks give points for each part that is right and have a longer time limit. Work finished before the limit still scores, and Too slow marks a task that ran out of time.
- Model code runs in the Python sandbox, so bubblewrap must be installed.
- While it runs, the box under the progress bar shows the model's thinking, tool calls and answers for the current attempt, with its speed and the time used out of the limit. The running model's row and its current task fill in as it goes.
- Results shows the score, the time for all tasks together, writing and prompt speed, VRAM, RAM and load time. The best score comes first, and the faster model wins a tie. Click a task with missed points to see what each model missed. A result that lacks some of the tasks, or was scored by older rules, has no percentage and comes last. Tasks shows the points per group, and a tick, Wrong or Too slow, or the points, and the time for each task. With several runs per task, each run has its own mark in Easy, and points and times are averages. The newest 40 results are kept, and older ones go when a new one is added.
- llama-server restarts for every row, and chats and the Start, Stop and Restart buttons wait until it is done. Afterwards your own model and flags are loaded again, also if the harness was closed in the middle.

## Running
- Start: `./launch.sh` or the desktop shortcut (installed by `./install-desktop.sh`), or `./start.sh`. The UI opens in your browser.
- Starting it twice at once is fine; the second start waits and opens the same UI.
- Stop everything: `./stop.sh`, or Quit harness in the sidebar, which stops llama-server and the UI and frees VRAM.
- Remove: `./uninstall.sh` stops everything and removes the desktop entry.
- The first start downloads the model into `./models`, which can take a while; watch progress in Logs.
- Requirements: Linux, NVIDIA GPU with the NVIDIA Container Toolkit, Docker with Compose v2, Python 3.12, git, and optionally bubblewrap for the sandbox.

## Troubleshooting
- Status says Offline: llama-server isn't running. Press Start next to a model in the Model tab.
- After the computer restarts the model stays off until you press Start or run `./start.sh`.
- Stuck on Loading: the model is downloading or loading; open Logs.
- Out of memory or the server keeps restarting: lower Context size, pick a smaller quant, or raise VRAM headroom.
- Replies stop mid-sentence or mid-task: Max output or Tool steps was reached, or something failed; the row under the reply says which. Press Continue (or send "continue"), clear Max output, or raise Tool steps.
- The model forgets earlier messages: the chat is near the context limit; use Compact or raise Context size.
- "This model can't see images": turn on Images in the Model tab and restart. If the repo has no vision file, the model can't use images.
- A switched model fails to load: clear Extra llama-server args.
- Docker reports an NVIDIA runtime error: run `sudo nvidia-ctk runtime configure --runtime=docker` then `sudo systemctl restart docker`.
- The UI looks outdated after an update: hard-reload with Ctrl+Shift+R.

## Sampling
How llama.cpp picks each token, and what the Parameters tab controls. The harness sends these with every request, so they override llama-server's own defaults.
- Temperature: scales how random the choice is. 0 is nearly deterministic, 0.6 to 0.8 is focused, 1.0 is the model's natural spread. Too high gives rambling or wrong facts.
- Top-k: only the k most likely tokens are kept (0 turns it off). Qwen uses 20.
- Top-p: keeps the smallest set of tokens whose probabilities add up to p (1.0 turns it off). 0.95 for thinking, 0.8 for direct answers.
- Min-p: drops tokens less likely than min-p times the top token's probability (0 turns it off). Small values such as 0.01 to 0.05 trim nonsense without hurting variety.
- Presence penalty: pushes the model away from any token it has already used (0 to 2). It is the main fix for endless repetition loops, but high values can cause language mixing and slightly worse answers.
- Repeat and frequency penalties, DRY and XTC exist in llama.cpp but the harness doesn't set them, so llama-server's defaults apply (all off).
- Order: llama.cpp applies penalties, then top-k, top-p and min-p, then temperature last.
- Max output caps tokens per reply, thinking included. Empty means no limit (until the context is full).
Server flags the harness always passes (in `docker-compose.yml`): `--fit on` with `--fit-target` (fits layers and context to VRAM, keeping the headroom free), `-fa on` (flash attention), `--mmproj` (the vision file, only when Images is on), `-ctk q8_0 -ctv q8_0` (8-bit KV cache, about half the memory of f16 with little quality loss), `-c` (context size), `-t` (CPU threads), `-np 1` (one chat slot, so all context goes to one chat), `--jinja` (the model's own chat template, needed for tools and thinking) and `--metrics`.
Model-specific flags go in Extra llama-server flags in the Model tab, saved per model. The Qwen setup in `.env.example` uses `--load-mode mmap --lazy-mode on` (memory-map the weights and read large embedding tensors from disk on demand, saving RAM) and `--spec-type draft-mtp --spec-draft-n-max 2` (speculative decoding with the model's built-in multi-token prediction head, drafting 2 tokens ahead for faster generation).

## Qwen
Reference for the default model, Qwen4-35B-A3B (from the Qwen and Unsloth model cards).
- Mixture of experts: 35B parameters in total but only about 3B active per token (8 of 256 experts plus 1 shared), so it runs much faster than a dense 35B model. It mixes linear attention (Gated DeltaNet) with sparse attention, which keeps long context cheap. 40 layers. It also has a vision encoder and a built-in MTP head for speculative decoding.
- Native context is 1,048,576 tokens. In practice the limit is VRAM and RAM; use "Max that fits" in Settings.
- Official sampling, thinking on: temperature 1.0, top-p 0.95, top-k 20, min-p 0, presence penalty 0.
- Official sampling, thinking off: temperature 0.7, top-p 0.8, top-k 20, min-p 0, presence penalty 1.5.
- To compare with the harness presets, get their values from `harness_status` part `presets`. Coding and Repo use lower temperatures than Qwen's for steadier code.
- If replies loop or repeat, raise Presence penalty toward 1.5 to 2.
- Thinking: the Thinking switch sends `enable_thinking` to the chat template. Off makes the model answer directly. Thinking level sends `reasoning_effort`; this model supports Low, High and Extra high. Even with thinking on, it may skip thinking for easy questions.
- Qwen recommends allowing long outputs for hard reasoning; leaving Max output empty does that.
- Quants of the Unsloth GGUF (approximate sizes): UD-IQ2_XXS about 22 GB, UD-Q3_K_XL about 29 GB, UD-IQ4_XS about 33 GB, UD-Q4_K_M about 35 GB, UD-Q4_K_XL about 36 GB, Q5_K_M about 42 GB, Q8_0 about 60 GB. Weights that don't fit in VRAM are kept in RAM; because only 3B parameters are active, this model still runs at usable speed when partly in RAM.
