import asyncio
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

import psutil

# Hard-protected system, desktop, audio, portal, display-manager, and container processes
PROTECTED_NAMES: frozenset[str] = frozenset(
    {
        "hyprland",
        "systemd",
        "init",
        "dbus-daemon",
        "dbus-broker",
        "pipewire",
        "wireplumber",
        "pipewire-pulse",
        "xdg-desktop-portal",
        "polkit",
        "polkitd",
        "sddm",
        "gdm",
        "gdm-session-worker",
        "gdm-wayland-session",
        "lightdm",
        "greetd",
        "ly",
        "xwayland",
        "waybar",
        "swaync",
        "dunst",
        "mako",
        "dockerd",
        "containerd",
        "containerd-shim",
        "containerd-shim-runc-v2",
        "networkmanager",
        "wpa_supplicant",
        "sshd",
        "login",
        "seatd",
        "udevd",
        "systemd-udevd",
        "journald",
        "systemd-journald",
    }
)

PROTECTED_PREFIXES: tuple[str, ...] = (
    "systemd-",
    "xdg-desktop-portal",
    "polkit",
    "containerd-shim",
    "dbus-broker",
)

_FIREFOX_HELPERS: frozenset[str] = frozenset(
    {
        "firefox",
        "firefox-bin",
        "web content",
        "isolated web co",
        "privileged cont",
        "webextensions",
        "rdd process",
        "socket process",
        "utility process",
        "gpu process",
    }
)

_APP_NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("llama-server", "llama-server"),
    ("antigravity", "Antigravity"),
    ("google-chrome", "Google Chrome"),
    ("chrome", "Google Chrome"),
    ("chromium", "Chromium"),
    ("brave", "Brave"),
    ("vivaldi", "Vivaldi"),
    ("firefox", "Firefox"),
    ("zen-bin", "Zen Browser"),
    ("librewolf", "LibreWolf"),
    ("code-insiders", "VS Code Insiders"),
    ("code", "VS Code"),
    ("cursor", "Cursor"),
    ("discord", "Discord"),
    ("vesktop", "Vesktop"),
    ("obsidian", "Obsidian"),
    ("spotify", "Spotify"),
    ("slack", "Slack"),
    ("telegram", "Telegram"),
    ("steam", "Steam"),
    ("kitty", "Kitty"),
    ("alacritty", "Alacritty"),
    ("ghostty", "Ghostty"),
    ("wezterm", "WezTerm"),
    ("foot", "Foot"),
    ("uvicorn", "WMP Harness"),
)

MODEL_PROCESS_NAMES: frozenset[str] = frozenset({"llama-server"})

_CPU_SYSFS = Path("/sys/devices/system/cpu")
_CPU_LAYOUT: list[dict[str, Any]] | None = None

# Cache psutil.Process instances by (pid, create_time) so cpu_percent(interval=None) is accurate and non-blocking
_PROC_CACHE: dict[int, tuple[float, psutil.Process]] = {}

# Prime global per-CPU counters once at import time
try:
    psutil.cpu_percent(interval=None, percpu=True)
except Exception:
    pass


def _parse_float(raw: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned or cleaned.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]", "-"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _get_self_and_ancestors() -> set[int]:
    """Return PID of the current harness server and all of its ancestor PIDs."""
    protected_pids: set[int] = {os.getpid()}
    try:
        cur = psutil.Process(os.getpid())
        seen = 0
        while cur is not None and seen < 64:
            protected_pids.add(cur.pid)
            parent = cur.parent()
            if parent is None or parent.pid == cur.pid:
                break
            cur = parent
            seen += 1
    except Exception:
        pass
    return protected_pids


def _classify_protection(
    *,
    pid: int,
    ppid: int,
    name: str,
    exe: str,
    cmdline: list[str],
    uid: int | None,
    current_uid: int,
    self_and_ancestors: set[int],
) -> tuple[bool, str | None]:
    if pid <= 1:
        return True, "System init process (PID 1)"

    if pid in self_and_ancestors:
        return True, "Harness server / ancestor process"

    if pid == 2 or ppid == 2:
        return True, "Linux kernel thread"

    if uid is None or uid != current_uid:
        return True, "System / another user process (read-only)"

    name_low = (name or "").strip().lower()
    exe_base = Path(exe).name.lower() if exe else ""
    candidates = [c for c in (name_low, exe_base) if c]

    # Protect harness uvicorn instance even if spawned differently
    cmd_joined = " ".join(cmdline).lower()
    if any(c == "uvicorn" for c in candidates) and "app.main:app" in cmd_joined:
        return True, "Harness server process (uvicorn)"
    if "uvicorn" in cmd_joined and "app.main:app" in cmd_joined:
        return True, "Harness server process (uvicorn)"

    for cand in candidates:
        if cand in PROTECTED_NAMES:
            return True, f"Protected desktop/system process ({cand})"
        for prefix in PROTECTED_PREFIXES:
            if cand.startswith(prefix):
                return True, f"Protected desktop/system process ({cand})"

    return False, None


def _normalize_app_group(name: str, exe: str, cmdline: list[str]) -> str:
    name_low = (name or "").strip().lower()
    exe_low = (exe or "").strip().lower()
    exe_base = Path(exe).name.lower() if exe else ""
    cmd_joined = " ".join(cmdline[:4]).lower()

    if "uvicorn" in cmd_joined and "app.main:app" in cmd_joined:
        return "WMP Harness"

    if name_low in _FIREFOX_HELPERS and ("firefox" in exe_low or name_low.startswith("firefox")):
        return "Firefox"

    # Match well-known multi-process apps by exe path or process name
    for needle, label in _APP_NAME_HINTS:
        if exe_base == needle or name_low == needle:
            return label
        if exe_low and f"/{needle}/" in exe_low:
            return label
        if needle in ("chromium", "chrome", "brave", "vivaldi", "discord", "vesktop", "obsidian", "spotify", "slack", "antigravity", "cursor"):
            if needle in exe_base or needle in name_low:
                return label

    # Electron/Chromium helper fallback using executable basename
    if exe_base and name_low in ("zygote", "gpu-process", "utility", "renderer", "crashpad_handler", "chrome_crashpad"):
        return exe_base

    return name or exe_base or "unknown"


def _query_gpu_sync() -> dict[str, Any]:
    fallback: dict[str, Any] = {
        "available": False,
        "name": None,
        "gpu_util_pct": None,
        "vram_used_mib": None,
        "vram_total_mib": None,
        "vram_pct": None,
        "temp_c": None,
        "power_w": None,
        "power_limit_w": None,
    }
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,enforced.power.limit",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return fallback

    if res.returncode != 0 or not res.stdout.strip():
        return fallback

    first_line = res.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in first_line.split(",")]
    if len(parts) < 7:
        return fallback

    name = parts[0] or "NVIDIA GPU"
    gpu_util = _parse_float(parts[1])
    vram_used = _parse_float(parts[2])
    vram_total = _parse_float(parts[3])
    temp_c = _parse_float(parts[4])
    power_w = _parse_float(parts[5])
    power_limit = _parse_float(parts[6])
    if power_limit is None and len(parts) >= 8:
        power_limit = _parse_float(parts[7])

    vram_pct: float | None = None
    if vram_used is not None and vram_total is not None and vram_total > 0:
        vram_pct = round((vram_used / vram_total) * 100.0, 1)

    return {
        "available": True,
        "name": name,
        "gpu_util_pct": round(gpu_util, 1) if gpu_util is not None else None,
        "vram_used_mib": round(vram_used, 1) if vram_used is not None else None,
        "vram_total_mib": round(vram_total, 1) if vram_total is not None else None,
        "vram_pct": vram_pct,
        "temp_c": round(temp_c, 1) if temp_c is not None else None,
        "power_w": round(power_w, 1) if power_w is not None else None,
        "power_limit_w": round(power_limit, 1) if power_limit is not None else None,
    }


def _query_gpu_pid_vram_sync() -> dict[int, float]:
    """Merge per-PID GPU VRAM (MiB) from compute-apps and pmon (compute + graphics)."""
    compute_map: dict[int, float] = {}
    pmon_map: dict[int, float] = {}

    # 1. Compute apps CSV
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 2:
                    continue
                try:
                    pid = int(parts[0])
                except ValueError:
                    continue
                mem = _parse_float(parts[1])
                if mem is not None and mem > 0:
                    compute_map[pid] = compute_map.get(pid, 0.0) + mem
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass

    # 2. pmon (captures both C compute and G graphics memory per PID)
    try:
        res = subprocess.run(
            ["nvidia-smi", "pmon", "-c", "1", "-s", "m"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            pid_idx = 1
            fb_idx = 3
            for line in res.stdout.splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped.startswith("#"):
                    tokens = stripped.lstrip("#").split()
                    if "pid" in tokens and "fb" in tokens:
                        pid_idx = tokens.index("pid")
                        fb_idx = tokens.index("fb")
                    continue
                cols = stripped.split()
                if len(cols) <= max(pid_idx, fb_idx):
                    continue
                if cols[pid_idx] == "-":
                    continue
                try:
                    pid = int(cols[pid_idx])
                except ValueError:
                    continue
                fb_val = _parse_float(cols[fb_idx])
                if fb_val is not None and fb_val > 0:
                    pmon_map[pid] = pmon_map.get(pid, 0.0) + fb_val
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass

    merged: dict[int, float] = {}
    for pid in set(compute_map.keys()) | set(pmon_map.keys()):
        merged[pid] = round(max(compute_map.get(pid, 0.0), pmon_map.get(pid, 0.0)), 1)
    return merged


def _parse_cpu_list(raw: str) -> set[int]:
    cpus: set[int] = set()
    for part in raw.strip().split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            cpus.update(range(int(lo), int(hi) + 1))
        else:
            cpus.add(int(part))
    return cpus


def _read_sysfs(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _build_cpu_layout(logical_count: int, sysfs: Path = _CPU_SYSFS) -> list[dict[str, Any]]:
    efficient: set[int] = set()
    atom = _read_sysfs(sysfs.parent.parent / "cpu_atom" / "cpus")
    if atom:
        try:
            efficient = _parse_cpu_list(atom)
        except ValueError:
            efficient = set()
    if not efficient:
        capacities: dict[int, int] = {}
        for cpu in range(logical_count):
            raw = _read_sysfs(sysfs / f"cpu{cpu}" / "cpu_capacity")
            if raw and raw.isdigit():
                capacities[cpu] = int(raw)
        if len(capacities) == logical_count and len(set(capacities.values())) > 1:
            top = max(capacities.values())
            efficient = {cpu for cpu, cap in capacities.items() if cap < top}

    cores: dict[tuple[str, int, int], list[int]] = {}
    for cpu in range(logical_count):
        package = _read_sysfs(sysfs / f"cpu{cpu}" / "topology" / "physical_package_id")
        core_id = _read_sysfs(sysfs / f"cpu{cpu}" / "topology" / "core_id")
        try:
            pkg_n = int(package) if package is not None else 0
            core_n = int(core_id) if core_id is not None else cpu
        except ValueError:
            pkg_n, core_n = 0, cpu
        kind = "e" if cpu in efficient else "p"
        cores.setdefault((kind, pkg_n, core_n), []).append(cpu)

    ordered = sorted(cores.items(), key=lambda kv: (kv[0][0] != "p", kv[0][1], min(kv[1])))
    return [{"type": key[0], "threads": sorted(threads)} for key, threads in ordered]


def get_cpu_layout(logical_count: int) -> list[dict[str, Any]]:
    global _CPU_LAYOUT
    if _CPU_LAYOUT is None or sum(len(c["threads"]) for c in _CPU_LAYOUT) != logical_count:
        _CPU_LAYOUT = _build_cpu_layout(logical_count)
    return _CPU_LAYOUT


def _private_and_shared_mib(mem_info: Any) -> tuple[float, float]:
    if not mem_info:
        return 0.0, 0.0
    rss = float(mem_info.rss)
    shared = float(getattr(mem_info, "shared", 0) or 0)
    shared = min(shared, rss)
    mib = 1024 * 1024
    return round((rss - shared) / mib, 1), round(shared / mib, 1)


def _is_model_process(name: str) -> bool:
    return (name or "").strip().lower() in MODEL_PROCESS_NAMES


def _model_process_usage() -> tuple[list[int], float]:
    pids: list[int] = []
    file_mib = 0.0
    for proc in psutil.process_iter(attrs=["pid", "name", "memory_info"]):
        try:
            if not _is_model_process(str(proc.info.get("name") or "")):
                continue
            pids.append(int(proc.info["pid"]))
            file_mib += _private_and_shared_mib(proc.info.get("memory_info"))[1]
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return pids, file_mib


def _query_compute_vram_sync() -> dict[int, float]:
    out: dict[int, float] = {}
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,used_gpu_memory", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return out
    if res.returncode != 0:
        return out
    for line in res.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        mem = _parse_float(parts[1])
        if mem:
            out[pid] = out.get(pid, 0.0) + mem
    return out


def memory_taken_by_others() -> dict[str, float]:
    vm = psutil.virtual_memory()
    gpu = _query_gpu_sync()
    pids: list[int] = []
    model_ram_mib = 0.0
    for proc in psutil.process_iter(attrs=["pid", "name", "memory_info"]):
        if _is_model_process(str(proc.info.get("name") or "")):
            pids.append(int(proc.info["pid"]))
            model_ram_mib += _private_and_shared_mib(proc.info.get("memory_info"))[0]
    vram_mib = float(gpu.get("vram_used_mib") or 0.0)
    if pids and vram_mib:
        compute = _query_compute_vram_sync()
        model_vram_mib = sum(compute.get(pid, 0.0) for pid in pids)
        vram_mib = max(0.0, vram_mib - model_vram_mib) if model_vram_mib else 0.0
    return {"vram_mib": vram_mib, "ram_mib": max(0.0, (vm.total - vm.available) / 1024**2 - model_ram_mib)}


async def get_gpu_telemetry() -> dict[str, Any]:
    return await asyncio.to_thread(_query_gpu_sync)


def _get_telemetry_sync() -> dict[str, Any]:
    per_core = psutil.cpu_percent(interval=None, percpu=True)
    cpu_total = round(sum(per_core) / len(per_core), 1) if per_core else round(psutil.cpu_percent(interval=None), 1)
    try:
        load_1, load_5, load_15 = os.getloadavg()
        load_avg = [round(load_1, 2), round(load_5, 2), round(load_15, 2)]
    except OSError:
        load_avg = [0.0, 0.0, 0.0]

    freq = psutil.cpu_freq()
    freq_mhz = round(freq.current, 0) if freq and freq.current else None
    freq_max_mhz = round(freq.max, 0) if freq and freq.max else None

    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    gpu = _query_gpu_sync()
    model_pids, model_file_mib = _model_process_usage()
    if gpu.get("available") and model_pids:
        compute = _query_compute_vram_sync()
        gpu["model_vram_mib"] = round(sum(compute.get(pid, 0.0) for pid in model_pids), 1)
    else:
        gpu["model_vram_mib"] = 0.0

    gb = 1024**3
    mib = 1024**2
    reclaimable = max(0.0, float(vm.available) - float(vm.free))
    model_bytes = min(model_file_mib * mib, reclaimable)
    logical = psutil.cpu_count(logical=True) or len(per_core)
    return {
        "timestamp": time.time(),
        "cpu": {
            "total_pct": cpu_total,
            "per_core_pct": [round(float(x), 1) for x in per_core],
            "cores_physical": psutil.cpu_count(logical=False) or 0,
            "cores_logical": psutil.cpu_count(logical=True) or len(per_core),
            "load_avg": load_avg,
            "freq_mhz": freq_mhz,
            "freq_max_mhz": freq_max_mhz,
            "layout": get_cpu_layout(len(per_core) or logical),
        },
        "ram": {
            "total_gb": round(vm.total / gb, 2),
            "used_gb": round(vm.used / gb, 2),
            "available_gb": round(vm.available / gb, 2),
            "free_gb": round(vm.free / gb, 2),
            "total_mib": round(vm.total / mib, 1),
            "used_mib": round(vm.used / mib, 1),
            "percent": round(vm.percent, 1),
            "model_gb": round(model_bytes / gb, 2),
            "cache_gb": round((reclaimable - model_bytes) / gb, 2),
        },
        "swap": {
            "total_gb": round(sw.total / gb, 2),
            "used_gb": round(sw.used / gb, 2),
            "free_gb": round(sw.free / gb, 2),
            "percent": round(sw.percent, 1),
        },
        "gpu": gpu,
    }


def get_model_ram_gb() -> float | None:
    total = 0
    for proc in psutil.process_iter(attrs=["name", "memory_info"]):
        if _is_model_process(str(proc.info.get("name") or "")) and proc.info.get("memory_info"):
            total += proc.info["memory_info"].rss
    return round(total / 1024**3, 1) if total else None


async def get_telemetry() -> dict[str, Any]:
    return await asyncio.to_thread(_get_telemetry_sync)


def _get_processes_sync(grouped: bool = True, include_system: bool = False) -> dict[str, Any]:
    current_uid = os.getuid()
    self_and_ancestors = _get_self_and_ancestors()
    vram_map = _query_gpu_pid_vram_sync()
    logical = psutil.cpu_count(logical=True) or 1
    active_pids: set[int] = set()
    rows: list[dict[str, Any]] = []

    for proc in psutil.process_iter(
        attrs=["pid", "ppid", "name", "username", "uids", "status", "memory_info", "cmdline", "exe", "create_time"]
    ):
        try:
            info = proc.info
            pid = int(info["pid"])
            active_pids.add(pid)
            create_time = float(info.get("create_time") or 0.0)

            cached = _PROC_CACHE.get(pid)
            if cached is None or cached[0] != create_time:
                proc.cpu_percent(interval=None)
                _PROC_CACHE[pid] = (create_time, proc)
                cpu_pct = 0.0
            else:
                cpu_pct = float(cached[1].cpu_percent(interval=None)) / logical

            ppid = int(info.get("ppid") or 0)
            name = str(info.get("name") or f"pid-{pid}")
            username = str(info.get("username") or "unknown")
            uids = info.get("uids")
            real_uid = int(uids.real) if uids is not None else None
            is_own_user = real_uid == current_uid
            status = str(info.get("status") or "unknown")
            private_mib, shared_mib = _private_and_shared_mib(info.get("memory_info"))
            model_mib = shared_mib if _is_model_process(name) else 0.0
            vram_mib = round(vram_map.get(pid, 0.0), 1)
            exe = str(info.get("exe") or "")
            cmdline_raw = info.get("cmdline") or []
            cmdline = [str(c) for c in cmdline_raw if c]

            protected, protected_reason = _classify_protection(
                pid=pid,
                ppid=ppid,
                name=name,
                exe=exe,
                cmdline=cmdline,
                uid=real_uid,
                current_uid=current_uid,
                self_and_ancestors=self_and_ancestors,
            )

            # Filter out non-user / kernel processes unless include_system is enabled
            # Exception: always surface GPU VRAM consumers (e.g. Docker llama-server) as read-only
            if not include_system and not is_own_user and vram_mib <= 0:
                continue
            if not include_system and (pid == 2 or ppid == 2):
                continue

            cmd_preview = " ".join(cmdline)[:220] if cmdline else (exe or name)
            rows.append(
                {
                    "id": str(pid),
                    "pid": pid,
                    "ppid": ppid,
                    "pids": [pid],
                    "pid_count": 1,
                    "name": name,
                    "group": _normalize_app_group(name, exe, cmdline),
                    "username": username,
                    "status": status,
                    "ram_mib": private_mib,
                    "model_mib": model_mib,
                    "vram_mib": vram_mib,
                    "cpu_pct": round(cpu_pct, 1),
                    "is_own_user": is_own_user,
                    "protected": protected,
                    "protected_reason": protected_reason,
                    "command": cmd_preview,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    stale = [pid for pid in _PROC_CACHE if pid not in active_pids]
    for pid in stale:
        _PROC_CACHE.pop(pid, None)

    if not grouped:
        rows.sort(key=lambda r: (r["ram_mib"] + r["model_mib"], r["vram_mib"], r["cpu_pct"]), reverse=True)
        return {
            "grouped": False,
            "include_system": include_system,
            "count": len(rows),
            "processes": rows,
        }

    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        # Separate user vs non-user processes with same name so ownership is never blurred
        key = f"{r['group']}::{'user' if r['is_own_user'] else 'sys'}"
        groups.setdefault(key, []).append(r)

    grouped_rows: list[dict[str, Any]] = []
    for key, members in groups.items():
        members.sort(key=lambda m: (m["ram_mib"] + m["model_mib"], m["vram_mib"], m["cpu_pct"]), reverse=True)
        lead = members[0]
        all_own = all(m["is_own_user"] for m in members)
        any_protected = any(m["protected"] for m in members) or not all_own
        reason = next((m["protected_reason"] for m in members if m["protected_reason"]), None)
        if any_protected and not reason:
            reason = "Contains protected or system process"

        any_running = any(m["status"] == "running" for m in members)
        pids_sorted = sorted(m["pid"] for m in members)
        grouped_rows.append(
            {
                "id": key,
                "pid": lead["pid"],
                "ppid": lead["ppid"],
                "pids": pids_sorted,
                "pid_count": len(pids_sorted),
                "name": lead["group"],
                "username": lead["username"],
                "status": "running" if any_running else lead["status"],
                "ram_mib": round(sum(m["ram_mib"] for m in members), 1),
                "model_mib": round(sum(m["model_mib"] for m in members), 1),
                "vram_mib": round(sum(m["vram_mib"] for m in members), 1),
                "cpu_pct": round(sum(m["cpu_pct"] for m in members), 1),
                "is_own_user": all_own,
                "protected": any_protected,
                "protected_reason": reason,
                "command": lead["command"],
            }
        )

    grouped_rows.sort(key=lambda r: (r["ram_mib"] + r["model_mib"], r["vram_mib"], r["cpu_pct"]), reverse=True)
    return {
        "grouped": True,
        "include_system": include_system,
        "count": len(grouped_rows),
        "total_pids": len(rows),
        "processes": grouped_rows,
    }


async def get_processes(grouped: bool = True, include_system: bool = False) -> dict[str, Any]:
    return await asyncio.to_thread(_get_processes_sync, grouped, include_system)


class ProtectedProcessError(PermissionError):
    def __init__(self, message: str, refused: list[dict[str, Any]]):
        super().__init__(message)
        self.refused = refused


def _terminate_pids_sync(pids: list[int], force: bool = False) -> dict[str, Any]:
    unique_pids = list(dict.fromkeys(int(p) for p in pids))
    if not unique_pids:
        raise ValueError("At least one PID is required.")

    current_uid = os.getuid()
    self_and_ancestors = _get_self_and_ancestors()
    vram_map = _query_gpu_pid_vram_sync()

    refused: list[dict[str, Any]] = []
    targets: list[tuple[int, psutil.Process, float, float]] = []
    results: list[dict[str, Any]] = []

    # Pass 1: Strictly validate every single PID before signaling any process
    for pid in unique_pids:
        if pid <= 1:
            refused.append({"pid": pid, "status": "refused", "reason": "System init / invalid PID is protected"})
            continue
        if pid in self_and_ancestors:
            refused.append({"pid": pid, "status": "refused", "reason": "Harness server and ancestor PIDs are protected"})
            continue

        try:
            proc = psutil.Process(pid)
            uids = proc.uids()
            real_uid = int(uids.real)
            eff_uid = int(uids.effective)
            if real_uid != current_uid or eff_uid != current_uid:
                refused.append({"pid": pid, "status": "refused", "reason": "Process is not owned by the current user"})
                continue

            name = proc.name()
            ppid = proc.ppid()
            try:
                exe = proc.exe()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                exe = ""
            try:
                cmdline = proc.cmdline()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                cmdline = []

            protected, reason = _classify_protection(
                pid=pid,
                ppid=ppid,
                name=name,
                exe=exe,
                cmdline=cmdline,
                uid=real_uid,
                current_uid=current_uid,
                self_and_ancestors=self_and_ancestors,
            )
            if protected:
                refused.append({"pid": pid, "status": "refused", "reason": reason or "Protected system/desktop process"})
                continue

            ram_mib = _private_and_shared_mib(proc.memory_info())[0]
            vram_mib = round(vram_map.get(pid, 0.0), 1)
            targets.append((pid, proc, ram_mib, vram_mib))
        except psutil.NoSuchProcess:
            results.append({"pid": pid, "status": "already_exited", "reason": "Process already exited"})
        except psutil.AccessDenied:
            refused.append({"pid": pid, "status": "refused", "reason": "Access denied"})

    if refused:
        first_reason = refused[0]["reason"]
        raise ProtectedProcessError(f"Refused to terminate protected/unauthorized PID(s): {first_reason}", refused)

    # Pass 2: Send SIGTERM or SIGKILL to validated user processes
    sig = signal.SIGKILL if force else signal.SIGTERM
    sig_name = "SIGKILL" if force else "SIGTERM"
    signaled_procs: list[psutil.Process] = []
    freed_ram = 0.0
    freed_vram = 0.0
    proc_meta: dict[int, tuple[float, float]] = {}

    for pid, proc, ram_mib, vram_mib in targets:
        try:
            proc.send_signal(sig)
            signaled_procs.append(proc)
            proc_meta[pid] = (ram_mib, vram_mib)
        except psutil.NoSuchProcess:
            results.append({"pid": pid, "status": "already_exited", "reason": "Process already exited"})
        except psutil.AccessDenied as exc:
            results.append({"pid": pid, "status": "refused", "reason": f"Access denied: {exc}"})
        except Exception as exc:
            results.append({"pid": pid, "status": "error", "reason": str(exc)})

    if signaled_procs:
        gone, alive = psutil.wait_procs(signaled_procs, timeout=0.6)
        for p in gone:
            ram_m, vram_m = proc_meta.get(p.pid, (0.0, 0.0))
            freed_ram += ram_m
            freed_vram += vram_m
            results.append({"pid": p.pid, "status": "terminated", "signal": sig_name})
        for p in alive:
            ram_m, vram_m = proc_meta.get(p.pid, (0.0, 0.0))
            freed_ram += ram_m
            freed_vram += vram_m
            try:
                is_zombie = p.status() == psutil.STATUS_ZOMBIE
            except psutil.NoSuchProcess:
                is_zombie = True
            if is_zombie:
                results.append({"pid": p.pid, "status": "terminated", "signal": sig_name})
            else:
                results.append(
                    {
                        "pid": p.pid,
                        "status": "signaled",
                        "signal": sig_name,
                        "detail": "Signal delivered; process is still shutting down",
                    }
                )

    return {
        "ok": True,
        "signal": sig_name,
        "freed_ram_mib_est": round(freed_ram, 1),
        "freed_vram_mib_est": round(freed_vram, 1),
        "results": results,
    }


async def terminate_pids(pids: list[int], force: bool = False) -> dict[str, Any]:
    return await asyncio.to_thread(_terminate_pids_sync, pids, force)
