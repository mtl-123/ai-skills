#!/usr/bin/env python3
"""Token-Saver: Self-contained, model-agnostic automatic token & session optimizer.

Zero external dependencies (Python 3 stdlib only). Works with ANY LLM model
without a proxy or manual invocation via Agent Lifecycle Hooks, while strictly
preserving user input, model output, and KV cache hit rate:
  - SessionStart  : Visible activation receipt + auto-resume from .token-saver/handoff.md
  - PreToolUse    : Narrow, zero-quality-loss circuit breakers (non-polling stuck retry
                    loops, short-window redundant reads with 1-time bypass, context bombs)
  - PostToolUse   : Records tool errors, file edits, handoff freshness, and read cache
  - PreInvocation : Monitors real transcript tokens, KV cache-hit drops, >200k idle
                    streaks, and model switches; user-only banners use systemMessage=""
                    so the model sees ZERO distraction tokens mid-turn
  - Stop          : Persists cross-project telemetry, enforces 1-time handoff.md write
                    at hard epoch (with auto-refresh after +40 steps), and accounts real
                    handoff token savings
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # Non-POSIX (Windows) graceful fallback
    fcntl = None  # type: ignore[assignment]

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "show_session_start_banner": True,
    "show_intervention_banners": True,
    "step_checkpoint": 100,
    "step_hard_split": 180,
    "context_checkpoint_tokens": 140000,
    "context_hard_split_tokens": 190000,
    "model_switch_min_steps": 15,
    "model_switch_min_tokens": 60000,
    "max_consecutive_failed_same_call": 2,
    "max_consecutive_identical_call": 4,
    "block_redundant_read_min_steps": 25,
    "block_redundant_read_min_tokens": 70000,
    "redundant_read_window_steps": 12,
    "redundant_read_window_seconds": 300,
    "context_bomb_file_bytes": 50000,
    "context_bomb_min_tokens": 50000,
    "low_cache_min_tokens": 50000,
    "low_cache_hit_ratio": 0.30,
    "idle_step_min_tokens": 200000,
    "idle_step_max_output_tokens": 300,
    "idle_streak_alert_threshold": 3,
    "handoff_ttl_hours": 48,
    "handoff_refresh_steps": 40,
    "polling_command_prefixes": [
        "curl ",
        "wget ",
        "docker ps",
        "docker logs",
        "docker inspect",
        "kubectl ",
        "ps ",
        "ss ",
        "lsof ",
        "gh ",
        "git status",
        "sleep ",
    ],
}

READ_TOOLS = {"read_file", "view_file", "read", "cat_file"}
EDIT_TOOLS = {
    "edit_file",
    "write_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "apply_edits",
    "mcp_agy-fast_fast_apply_edits",
    "edit",
    "write",
    "multiedit",
    "apply_patch",
}
SHELL_TOOLS = {"run_command", "bash", "execute_command", "shell", "terminal"}
SUBAGENT_TOOLS = {"invoke_subagent", "task", "agent", "swarm", "run_workflow"}
EXPLORE_TOOLS = READ_TOOLS | {
    "grep",
    "glob",
    "find_by_name",
    "grep_search",
    "list_dir",
    "mcp_agy-fast_fast_batch_search",
    "mcp_agy-fast_fast_quick_outline",
    "mcp_agy-fast_fast_read_slices",
}

MAX_ACTIVITY_LOG_BYTES = 512 * 1024
MAX_EVENTS_JSONL_BYTES = 2 * 1024 * 1024
MAX_TELEMETRY_BYTES = 10 * 1024 * 1024


@contextlib.contextmanager
def _file_lock(lock_path: Path, timeout: float = 0.4) -> Iterator[None]:
    """Bounded non-deadlocking advisory file lock for parallel tool-call safety."""
    if fcntl is None:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = -1
    acquired = False
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o666)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.005)
        yield
    except OSError:
        yield
    finally:
        if acquired and fd >= 0:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _rotate_if_large(path: Path, max_bytes: int, keep_lines: int) -> None:
    """Keep append-only logs bounded without external logrotate."""
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        trimmed = "\n".join(lines[-keep_lines:]) + "\n"
        tmp = path.with_name(f".{path.name}.{os.getpid()}.rot.tmp")
        tmp.write_text(trimmed, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _global_home() -> Path:
    env_home = os.environ.get("TOKEN_SAVER_HOME", "").strip()
    d = Path(env_home).expanduser().resolve() if env_home else (Path.home() / ".token-saver")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_workspace(payload: dict[str, Any]) -> Path:
    ws = payload.get("workspacePaths")
    if isinstance(ws, list) and ws and isinstance(ws[0], str) and ws[0].strip():
        return Path(ws[0]).resolve()
    cwd = str(payload.get("cwd") or "").strip()
    if cwd:
        return Path(cwd).resolve()
    return Path.cwd().resolve()


def _ensure_git_exclude(workspace: Path) -> None:
    """Add .token-saver/ to local .git/info/exclude so global plugin never dirties git status."""
    git_dir = workspace / ".git"
    if git_dir.is_file():
        try:
            content = git_dir.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                git_dir = (workspace / content.split(":", 1)[1].strip()).resolve()
        except OSError:
            return
    if not git_dir.is_dir():
        return
    exclude = git_dir / "info" / "exclude"
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        if ".token-saver/" not in existing.splitlines():
            prefix = "" if (not existing or existing.endswith("\n")) else "\n"
            with exclude.open("a", encoding="utf-8") as fh:
                fh.write(f"{prefix}# Token-Saver local runtime files\n.token-saver/\n")
    except OSError:
        pass


def _runtime_dir(workspace: Path) -> Path:
    d = workspace / ".token-saver"
    created = not d.exists()
    d.mkdir(parents=True, exist_ok=True)
    if created:
        _ensure_git_exclude(workspace)
    return d


def _load_settings(workspace: Path) -> dict[str, Any]:
    cfg = dict(DEFAULT_SETTINGS)
    for candidate in (
        workspace / ".token-saver" / "config.json",
        workspace / ".agents" / "skills" / "token-saver" / "config.json",
        _global_home() / "config.json",
    ):
        if candidate.is_file():
            try:
                user_cfg = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(user_cfg, dict):
                    cfg.update(user_cfg)
                break
            except Exception:
                pass
    return cfg


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns() % 100000}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _append_activity(rt_dir: Path, session_id: str, event: str, detail: str) -> None:
    try:
        log_path = rt_dir / "activity.log"
        line = f"[{_now_iso()}] [{session_id[:12]}] [{event}] {detail}\n"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        _rotate_if_large(log_path, MAX_ACTIVITY_LOG_BYTES, 1500)
    except OSError:
        pass


def _append_telemetry(
    rt_dir: Path, workspace: Path, session_id: str, kind: str, data: dict[str, Any]
) -> None:
    """Append a structured JSONL telemetry record locally AND to ~/.token-saver/telemetry.jsonl."""
    record = {
        "ts": round(time.time(), 3),
        "time": _now_iso(),
        "project": str(workspace),
        "project_name": workspace.name,
        "session_id": session_id,
        "kind": kind,
        **data,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    local_ev = rt_dir / "events.jsonl"
    try:
        with local_ev.open("a", encoding="utf-8") as fh:
            fh.write(line)
        _rotate_if_large(local_ev, MAX_EVENTS_JSONL_BYTES, 2000)
    except OSError:
        pass

    g_home = _global_home()
    g_tel = g_home / "telemetry.jsonl"
    with _file_lock(g_home / ".lock"):
        try:
            with g_tel.open("a", encoding="utf-8") as fh:
                fh.write(line)
            _rotate_if_large(g_tel, MAX_TELEMETRY_BYTES, 8000)
        except OSError:
            pass


def _register_project(workspace: Path) -> None:
    g_home = _global_home()
    reg_path = g_home / "registry.json"
    with _file_lock(g_home / ".lock"):
        reg = _load_json(reg_path)
        projects = reg.get("projects") if isinstance(reg.get("projects"), dict) else {}
        key = str(workspace)
        projects[key] = {"name": workspace.name, "last_seen": _now_iso()}
        _save_json(reg_path, {"projects": projects})


def _extract_tokens_from_obj(obj: dict[str, Any]) -> tuple[int, int, int, str, int, bool]:
    """Return (total_prompt, cached_tokens, output_tokens, model, step_index, has_cache_field)."""
    model = str(obj.get("model") or "").strip()
    step_idx = int(obj.get("step_index") or 0) if isinstance(obj.get("step_index"), int) else 0
    sources: list[dict[str, Any]] = [obj]
    for nested_key in ("usage", "message", "response"):
        sub = obj.get(nested_key)
        if isinstance(sub, dict):
            sources.append(sub)
            if isinstance(sub.get("usage"), dict):
                sources.append(sub["usage"])
            if not model and isinstance(sub.get("model"), str):
                model = sub["model"].strip()

    for src in sources:
        # 1. OpenAI-style prompt_tokens (already includes cached tokens).
        pt = (
            src.get("prompt_tokens")
            if isinstance(src.get("prompt_tokens"), int)
            else src.get("promptTokens")
        )
        if isinstance(pt, int) and pt > 0:
            cached = 0
            has_cache = False
            ptd = src.get("prompt_tokens_details")
            if isinstance(ptd, dict) and isinstance(ptd.get("cached_tokens"), int):
                cached = ptd["cached_tokens"]
                has_cache = True
            elif isinstance(src.get("cached_tokens"), int):
                cached = src["cached_tokens"]
                has_cache = True
            out = src.get("completion_tokens") or src.get("output_tokens") or 0
            return pt, min(pt, max(0, int(cached))), max(0, int(out)), model, step_idx, has_cache

        # 2. Antigravity / Anthropic-style input_tokens + cache_read_tokens (+ cache_creation_tokens).
        inp = (
            src.get("input_tokens")
            if isinstance(src.get("input_tokens"), int)
            else src.get("inputTokens")
        )
        if isinstance(inp, int) and inp >= 0:
            has_cache = any(
                k in src
                for k in ("cache_read_tokens", "cache_read_input_tokens", "cacheReadTokens")
            )
            cache_read = int(
                src.get("cache_read_tokens")
                or src.get("cache_read_input_tokens")
                or src.get("cacheReadTokens")
                or 0
            )
            cache_create = int(
                src.get("cache_creation_tokens")
                or src.get("cache_creation_input_tokens")
                or 0
            )
            total_p = inp + cache_read + cache_create
            if total_p > 0:
                out = int(src.get("output_tokens") or src.get("outputTokens") or 0)
                return total_p, max(0, cache_read), max(0, out), model, step_idx, has_cache

    return 0, 0, 0, model, step_idx, False


def _extract_transcript_metrics(
    transcript_path: str, prev_sig: str = ""
) -> tuple[int, int, int, str, int, bool, str, bool]:
    """Model-agnostic exact context extraction from local JSONL transcript.

    Returns (prompt_tokens, cached_tokens, output_tokens, model, usage_step_idx,
             has_cache_field, file_sig, was_unchanged).
    Skips disk read completely when (size, mtime_ns) matches prev_sig.
    """
    if not transcript_path:
        return 0, 0, 0, "", 0, False, "", False
    p = Path(transcript_path)
    try:
        st = p.stat()
    except OSError:
        return 0, 0, 0, "", 0, False, "", False

    file_sig = f"{st.st_size}:{st.st_mtime_ns}"
    if prev_sig and file_sig == prev_sig:
        return 0, 0, 0, "", 0, False, file_sig, True

    size = st.st_size
    try:
        # Read small 32KB tail first for <5ms latency; expand to 131KB only if needed.
        for window in (32768, 131072):
            read_len = min(size, window)
            with p.open("rb") as fh:
                if size > read_len:
                    fh.seek(size - read_len)
                tail = fh.read(read_len).decode("utf-8", errors="ignore")

            for line in reversed(tail.splitlines()):
                s = line.strip()
                if not s.startswith("{"):
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                pt, cached, out, model, step_idx, has_cache = _extract_tokens_from_obj(obj)
                if pt > 0:
                    return pt, cached, out, model, step_idx, has_cache, file_sig, False
            if size <= window:
                break

        return int(size / 5.5), 0, 0, "", 0, False, file_sig, False
    except OSError:
        return 0, 0, 0, "", 0, False, file_sig, False


def _canonical_tool_sig(tool_name: str, args: Any) -> str:
    norm_name = tool_name.strip().lower()
    try:
        norm_args = json.dumps(args or {}, sort_keys=True, ensure_ascii=False)
    except TypeError:
        norm_args = str(args)
    digest = hashlib.sha256(f"{norm_name}|{norm_args}".encode("utf-8")).hexdigest()[:16]
    return f"{norm_name}:{digest}"


def _extract_read_target(args: dict[str, Any]) -> tuple[str, str]:
    path = str(
        args.get("Path")
        or args.get("path")
        or args.get("file_path")
        or args.get("AbsolutePath")
        or ""
    ).strip()
    start = args.get("StartLine") or args.get("start_line") or args.get("offset") or ""
    end = args.get("EndLine") or args.get("end_line") or args.get("limit") or ""
    return path, f"{start}:{end}"


def _extract_shell_cmd(args: dict[str, Any]) -> str:
    return str(
        args.get("CommandLine")
        or args.get("command")
        or args.get("cmd")
        or ""
    ).strip()


def _is_polling_command(cmd: str, prefixes: list[str]) -> bool:
    s = cmd.strip().lower()
    if not s:
        return False
    return any(s.startswith(p.lower()) for p in prefixes)


def _detect_context_bomb(
    cmd: str, workspace: Path, max_file_bytes: int
) -> tuple[bool, str, int]:
    """Detect unbounded shell dumps that pour tens of thousands of tokens into context."""
    s = cmd.strip()
    if not s:
        return False, "", 0

    if re.search(r"(^|[;&|]\s*)git\s+log(\s|$)", s):
        has_limit = bool(
            re.search(
                r"(\s-n\s*\d+|\s-\d+|\s--max-count|\s--since|\|\s*(head|tail|wc|rg|grep))",
                s,
            )
        )
        if not has_limit:
            return (
                True,
                "未限制条数的 `git log` 会将大量提交历史灌入上下文。请改用 `git log -n 20 --oneline`。",
                12000,
            )

    if "|" not in s and ">" not in s:
        try:
            tokens = shlex.split(s)
        except ValueError:
            tokens = s.split()
        if len(tokens) == 2 and tokens[0] in ("cat", "nl"):
            target = Path(tokens[1])
            if not target.is_absolute():
                target = workspace / target
            if target.is_file():
                try:
                    fsize = target.stat().st_size
                    if fsize >= max_file_bytes:
                        est_tok = fsize // 4
                        return (
                            True,
                            (
                                f"`cat {tokens[1]}` 将直接把约 {fsize // 1024}KB (~{est_tok:,} tokens) "
                                "整文件灌入上下文。请改用按行分段读取（`read_file` 指定起止行）或 `grep`/`head`/`tail`。"
                            ),
                            est_tok,
                        )
                except OSError:
                    pass

    return False, "", 0


def _read_active_handoff(rt_dir: Path, ttl_hours: float) -> str | None:
    hp = rt_dir / "handoff.md"
    if not hp.is_file():
        return None
    try:
        age_sec = time.time() - hp.stat().st_mtime
        if age_sec > ttl_hours * 3600.0:
            return None
        text = hp.read_text(encoding="utf-8").strip()
        if not text or "<!-- token-saver:consumed -->" in text:
            return None
        return text
    except OSError:
        return None


def _is_handoff_fresh_for_session(
    rt_dir: Path, sess: dict[str, Any], cfg: dict[str, Any]
) -> bool:
    """Return True only if an unconsumed handoff.md exists AND isn't stale by +N steps."""
    if _read_active_handoff(rt_dir, float(cfg.get("handoff_ttl_hours", 48))) is None:
        return False
    written_step = int(sess.get("handoff_written_step") or 0)
    refresh_gap = int(cfg.get("handoff_refresh_steps", 40))
    cur_steps = int(sess.get("steps") or 0)
    if written_step > 0 and (cur_steps - written_step) >= refresh_gap:
        return False
    return True


def _mark_handoff_consumed(rt_dir: Path, session_id: str) -> None:
    hp = rt_dir / "handoff.md"
    if not hp.is_file():
        return
    try:
        text = hp.read_text(encoding="utf-8")
        if "<!-- token-saver:consumed -->" not in text:
            text += (
                f"\n\n<!-- token-saver:consumed -->\n"
                f"<!-- resumed_by: {session_id} at {_now_iso()} -->\n"
            )
            hp.write_text(text, encoding="utf-8")
    except OSError:
        pass


def _clean_user_prompt(raw: str) -> str:
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, flags=re.S)
    text = m.group(1) if m else raw
    text = re.sub(r"<ADDITIONAL_METADATA>.*", "", text, flags=re.S)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:220]


def _extract_recent_context_from_transcript(
    transcript_path: str,
) -> tuple[list[str], list[str]]:
    """Extract last 3 user prompts & last 2 assistant conclusions purely locally (0 LLM tokens)."""
    if not transcript_path:
        return [], []
    p = Path(transcript_path)
    if not p.is_file():
        return [], []
    try:
        size = p.stat().st_size
        read_len = min(size, 262144)
        with p.open("rb") as fh:
            if size > read_len:
                fh.seek(size - read_len)
            tail = fh.read(read_len).decode("utf-8", errors="ignore")
    except OSError:
        return [], []

    users: list[str] = []
    replies: list[str] = []
    for line in tail.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        t = obj.get("type")
        content = str(obj.get("content") or "").strip()
        if t == "USER_INPUT" and content:
            cleaned = _clean_user_prompt(content)
            if cleaned:
                users.append(cleaned)
        elif t == "PLANNER_RESPONSE" and content:
            compact = re.sub(r"\s+", " ", content).strip()
            if compact:
                replies.append(compact[:360])
    return users[-3:], replies[-2:]


def _auto_write_local_handoff(
    *,
    workspace: Path,
    rt_dir: Path,
    transcript_path: str,
    session_id: str,
    steps: int,
    tokens: int,
    model: str,
) -> bool:
    """Generate/refresh .token-saver/handoff.md purely in Python (0 extra LLM calls, 0 tokens!)."""
    branch, status, diff_stat = "", "", ""
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--short"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
        diff_stat = subprocess.check_output(
            ["git", "diff", "--stat"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip()
    except Exception:
        pass

    users, replies = _extract_recent_context_from_transcript(transcript_path)
    status_lines = status.splitlines()[:25] if status else []
    diff_lines = diff_stat.splitlines()[:20] if diff_stat else []

    lines: list[str] = [
        f"# Token-Saver 自动交接 ({_now_iso()})",
        "<!-- token-saver:auto-local -->",
        "",
        f"- 工作区: `{workspace}` | 分支: `{branch or 'N/A'}`",
        f"- 来源会话: `{session_id[:12]}` ({steps} 步 / ~{tokens // 1000}k tokens / `{model or 'auto'}`)",
        "",
    ]
    if users:
        lines.append("## 最近用户需求")
        for u in users:
            lines.append(f"- {u}")
        lines.append("")
    if replies:
        lines.append("## 最新进展与结论")
        for r in replies:
            lines.append(f"- {r}")
        lines.append("")
    if status_lines:
        lines.append("## 当前工作区变更 (`git status --short`)")
        lines.append("```text")
        lines.extend(status_lines)
        lines.append("```")
        lines.append("")
    if diff_lines:
        lines.append("## Diff 摘要 (`git diff --stat`)")
        lines.append("```text")
        lines.extend(diff_lines)
        lines.append("```")
        lines.append("")

    hp = rt_dir / "handoff.md"
    try:
        tmp = hp.with_name(f".handoff.{os.getpid()}.tmp")
        tmp.write_text("\n".join(lines[:95]) + "\n", encoding="utf-8")
        os.replace(tmp, hp)
        _save_handoff_meta(rt_dir, session_id, steps, tokens)
        return True
    except OSError:
        return False


def _save_handoff_meta(rt_dir: Path, session_id: str, steps: int, tokens: int) -> None:
    _save_json(
        rt_dir / "handoff_meta.json",
        {
            "source_session_id": session_id,
            "source_steps": steps,
            "source_tokens": tokens,
            "written_at": _now_iso(),
            "ts": time.time(),
        },
    )


def _update_global_status(
    rt_dir: Path, workspace: Path, session_id: str, sess: dict[str, Any]
) -> None:
    status_path = rt_dir / "status.json"
    st = _load_json(status_path)
    sessions_map = st.get("sessions") or {}
    est_tok = int(sess.get("est_tokens", 0))
    cached_tok = int(sess.get("cached_tokens", 0))
    cache_ratio = round(cached_tok / est_tok, 4) if est_tok > 0 and cached_tok > 0 else None

    sessions_map[session_id] = {
        "model": sess.get("last_model") or sess.get("initial_model") or "any",
        "steps": int(sess.get("steps", 0)),
        "est_tokens": est_tok,
        "cache_hit_ratio": cache_ratio,
        "loops_blocked": int(sess.get("loops_blocked", 0)),
        "redundant_reads_blocked": int(sess.get("redundant_reads_blocked", 0)),
        "redundant_reads_bypassed": int(sess.get("redundant_reads_bypassed", 0)),
        "context_bombs_blocked": int(sess.get("context_bombs_blocked", 0)),
        "cache_drops_detected": int(sess.get("cache_drops_detected", 0)),
        "cache_miss_tokens_burned": int(sess.get("cache_miss_tokens_burned", 0)),
        "idle_steps_detected": int(sess.get("idle_steps_detected", 0)),
        "model_switch_count": int(sess.get("model_switch_count", 0)),
        "model_switch_tokens_at_risk": int(sess.get("model_switch_tokens_at_risk", 0)),
        "handoffs_triggered": int(sess.get("handoffs_triggered", 0)),
        "handoff_tokens_saved": int(sess.get("handoff_tokens_saved", 0)),
        "high_ctx_explore_calls": int(sess.get("high_ctx_explore_calls", 0)),
        "high_ctx_subagent_calls": int(sess.get("high_ctx_subagent_calls", 0)),
        "estimated_tokens_saved": int(sess.get("estimated_tokens_saved", 0)),
        "updated_at": _now_iso(),
    }

    totals: dict[str, int] = {"sessions_protected": len(sessions_map)}
    for key in (
        "loops_blocked",
        "redundant_reads_blocked",
        "redundant_reads_bypassed",
        "context_bombs_blocked",
        "cache_drops_detected",
        "cache_miss_tokens_burned",
        "idle_steps_detected",
        "model_switch_count",
        "model_switch_tokens_at_risk",
        "handoffs_triggered",
        "handoff_tokens_saved",
        "estimated_tokens_saved",
    ):
        totals[key] = sum(int(v.get(key, 0)) for v in sessions_map.values())

    if len(sessions_map) > 50:
        keep = sorted(
            sessions_map.items(),
            key=lambda kv: str(kv[1].get("updated_at", "")),
            reverse=True,
        )[:50]
        sessions_map = dict(keep)

    _save_json(
        status_path,
        {
            "project": str(workspace),
            "last_active_at": _now_iso(),
            "last_session_id": session_id,
            "totals": totals,
            "sessions": sessions_map,
        },
    )
    _register_project(workspace)


def _format_inject(
    *,
    is_antigravity: bool,
    event_name: str,
    system_text: str,
    user_markdown: str,
) -> dict[str, Any]:
    if is_antigravity:
        res: dict[str, Any] = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": system_text,
                        "metadata": {"user_markdown": user_markdown},
                    }
                }
            ]
        }
        if event_name in ("PreInvocation", "PostInvocation"):
            res["terminationBehavior"] = ""
        return res
    combined = f"{user_markdown}\n\n{system_text}".strip()
    if not combined:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": event_name or "UserPromptSubmit",
            "additionalContext": combined,
        }
    }


def _detect_handoff_write(tool_args: dict[str, Any]) -> bool:
    for key in ("Path", "path", "file_path", "TargetFile", "AbsolutePath"):
        val = str(tool_args.get(key) or "")
        if val.replace("\\", "/").endswith(".token-saver/handoff.md"):
            return True
    edits = tool_args.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and str(item.get("path") or "").replace("\\", "/").endswith(
                ".token-saver/handoff.md"
            ):
                return True
    return False


def handle_hook(payload: dict[str, Any]) -> dict[str, Any]:
    is_antigravity = "conversationId" in payload or "hookEventName" in payload
    session_id = str(
        payload.get("conversationId") or payload.get("session_id") or ""
    ).strip()
    event_name = str(
        payload.get("hookEventName") or payload.get("hook_event_name") or ""
    ).strip()
    if not session_id or not event_name:
        return {}

    workspace = _resolve_workspace(payload)
    cfg = _load_settings(workspace)
    if not cfg.get("enabled", True):
        return {}

    rt_dir = _runtime_dir(workspace)
    with _file_lock(rt_dir / ".lock"):
        return _handle_hook_locked(
            payload=payload,
            is_antigravity=is_antigravity,
            session_id=session_id,
            event_name=event_name,
            workspace=workspace,
            cfg=cfg,
            rt_dir=rt_dir,
        )


def _handle_hook_locked(
    *,
    payload: dict[str, Any],
    is_antigravity: bool,
    session_id: str,
    event_name: str,
    workspace: Path,
    cfg: dict[str, Any],
    rt_dir: Path,
) -> dict[str, Any]:
    state_path = rt_dir / ".state.json"
    all_state = _load_json(state_path)
    sess: dict[str, Any] = all_state.get(session_id) or {
        "created_at": time.time(),
        "initial_model": "",
        "active_model": "",
        "last_model": "",
        "model_history": [],
        "model_switch_count": 0,
        "model_switch_tokens_at_risk": 0,
        "pending_model_switch": None,
        "steps": 0,
        "est_tokens": 0,
        "cached_tokens": 0,
        "last_output_tokens": 0,
        "peak_tokens": 0,
        "last_transcript_sig": "",
        "fired_buckets": [],
        "pending_banners": [],
        "read_cache": {},
        "last_denied_read_key": "",
        "last_call_sig": "",
        "last_call_step": 0,
        "identical_streak": 0,
        "failed_sig": "",
        "failed_streak": 0,
        "loops_blocked": 0,
        "redundant_reads_blocked": 0,
        "redundant_reads_bypassed": 0,
        "context_bombs_blocked": 0,
        "cache_drops_detected": 0,
        "cache_miss_tokens_burned": 0,
        "idle_steps_detected": 0,
        "idle_streak": 0,
        "last_usage_step_seen": -1,
        "last_usage_ts": 0.0,
        "handoffs_triggered": 0,
        "handoff_written_step": 0,
        "handoff_written_tokens": 0,
        "resumed_from_tokens": 0,
        "resumed_from_session": "",
        "resumed_accounted_steps": 0,
        "handoff_tokens_saved": 0,
        "high_ctx_explore_calls": 0,
        "high_ctx_subagent_calls": 0,
        "estimated_tokens_saved": 0,
        "high_ctx_reads_this_turn": 0,
        "stop_handoff_forced": False,
    }

    prev_active_model = str(sess.get("active_model") or sess.get("last_model") or "")
    model_name = str(payload.get("modelName") or payload.get("model") or "").strip()

    transcript_path = str(
        payload.get("transcriptPath") or payload.get("transcript_path") or ""
    ).strip()
    (
        est_tokens,
        cached_tokens,
        last_out_tokens,
        tr_model,
        usage_step_idx,
        has_cache,
        tr_sig,
        tr_unchanged,
    ) = _extract_transcript_metrics(transcript_path, str(sess.get("last_transcript_sig") or ""))
    if tr_sig:
        sess["last_transcript_sig"] = tr_sig
    if not tr_unchanged and est_tokens > 0:
        sess["est_tokens"] = est_tokens
        sess["cached_tokens"] = cached_tokens
        sess["last_output_tokens"] = last_out_tokens
        if event_name not in ("PreInvocation", "UserPromptSubmit"):
            sess["peak_tokens"] = max(int(sess.get("peak_tokens", 0)), est_tokens)

    effective_model = model_name if (model_name and model_name.lower() != "auto") else ""
    if not effective_model and not tr_unchanged and tr_model:
        effective_model = tr_model

    step_hint = int(payload.get("initialNumSteps") or payload.get("stepIdx") or 0)
    if step_hint > sess.get("steps", 0):
        sess["steps"] = step_hint

    # Detect ANY model transition (A->B, B->A ping-pong, A->B->C->D N-switches!).
    if effective_model:
        if not sess.get("initial_model"):
            sess["initial_model"] = effective_model
        history: list[str] = list(sess.get("model_history") or [])
        if not history:
            history = [prev_active_model] if prev_active_model else [effective_model]
        if prev_active_model and effective_model != prev_active_model:
            cur_steps = int(sess.get("steps", 0))
            cur_tokens = int(sess.get("est_tokens", 0))
            history.append(effective_model)
            sess["model_history"] = history[-10:]
            if (
                cur_steps >= int(cfg.get("model_switch_min_steps", 15))
                or cur_tokens >= int(cfg.get("model_switch_min_tokens", 60000))
            ):
                sess["model_switch_count"] = int(sess.get("model_switch_count", 0)) + 1
                sess["model_switch_tokens_at_risk"] = (
                    int(sess.get("model_switch_tokens_at_risk", 0)) + cur_tokens
                )
                sess["pending_model_switch"] = {
                    "from": prev_active_model,
                    "to": effective_model,
                    "count": int(sess["model_switch_count"]),
                    "steps": cur_steps,
                    "tokens": cur_tokens,
                    "path": " → ".join(sess["model_history"][-5:]),
                    "at_risk_total": int(sess["model_switch_tokens_at_risk"]),
                }
                _append_activity(
                    rt_dir,
                    session_id,
                    "MODEL_SWITCH",
                    (
                        f"#{sess['model_switch_count']} {prev_active_model} -> {effective_model} "
                        f"at steps={cur_steps} tokens={cur_tokens}"
                    ),
                )
                _append_telemetry(
                    rt_dir,
                    workspace,
                    session_id,
                    "intervention",
                    {
                        "rule": "model_switch_detected",
                        "from_model": prev_active_model,
                        "to_model": effective_model,
                        "switch_count": int(sess["model_switch_count"]),
                        "context_tokens": cur_tokens,
                        "estimated_tokens_saved": 0,
                    },
                )
        else:
            sess["model_history"] = history[-10:]
        sess["active_model"] = effective_model
        sess["last_model"] = effective_model
        model_name = effective_model

    # Evaluate exact per-step cache-hit drop and >200k idle streak ONCE per new usage step.
    if est_tokens > 0 and usage_step_idx > int(sess.get("last_usage_step_seen", -1)):
        prev_usage_ts = float(sess.get("last_usage_ts") or 0.0)
        now_ts = time.time()
        idle_gap_sec = (now_ts - prev_usage_ts) if prev_usage_ts > 0 else 0.0
        sess["last_usage_step_seen"] = usage_step_idx
        sess["last_usage_ts"] = now_ts

        # 1. Exact KV cache-hit drop detector (zero model impact!).
        if has_cache and est_tokens >= int(cfg.get("low_cache_min_tokens", 50000)):
            ratio = cached_tokens / est_tokens
            if ratio < float(cfg.get("low_cache_hit_ratio", 0.30)):
                sess["cache_drops_detected"] = int(sess.get("cache_drops_detected", 0)) + 1
                uncached_burned = max(0, est_tokens - cached_tokens)
                sess["cache_miss_tokens_burned"] = (
                    int(sess.get("cache_miss_tokens_burned", 0)) + uncached_burned
                )
                if sess.get("pending_model_switch") is not None or (
                    sess.get("initial_model") and sess.get("last_model") != sess.get("initial_model")
                ):
                    cause = "中途切换模型击穿前缀"
                    cause_code = "model_switch"
                elif idle_gap_sec >= 240.0:
                    mins = max(4, int(idle_gap_sec // 60))
                    cause = f"空闲约 {mins} 分钟导致服务端 KV 缓存过期"
                    cause_code = "idle_ttl_expired"
                else:
                    cause = "系统提示/前缀变动或服务端缓存淘汰"
                    cause_code = "prefix_or_eviction"
                banners = list(sess.get("pending_banners") or [])
                banners.append(
                    f"📉 **KV 缓存命中率骤降**：当前 {est_tokens:,} tokens 仅命中 **{ratio * 100:.1f}%**"
                    f"（重算 ~{uncached_burned // 1000}k，原因：{cause}）。"
                )
                sess["pending_banners"] = banners[-5:]
                _append_activity(
                    rt_dir,
                    session_id,
                    "CACHE_DROP",
                    (
                        f"prompt={est_tokens} cached={cached_tokens} ratio={ratio:.3f} "
                        f"cause={cause_code} model={sess.get('last_model')}"
                    ),
                )
                _append_telemetry(
                    rt_dir,
                    workspace,
                    session_id,
                    "intervention",
                    {
                        "rule": "cache_drop_detected",
                        "cause": cause_code,
                        "context_tokens": est_tokens,
                        "cached_tokens": cached_tokens,
                        "uncached_burned": uncached_burned,
                        "cache_hit_ratio": round(ratio, 4),
                        "model": sess.get("last_model"),
                        "estimated_tokens_saved": 0,
                    },
                )

        # 2. Exact >200k long-context idle-step streak detector (zero model impact!).
        idle_min_tok = int(cfg.get("idle_step_min_tokens", 200000))
        idle_max_out = int(cfg.get("idle_step_max_output_tokens", 300))
        if est_tokens >= idle_min_tok and 0 < last_out_tokens < idle_max_out:
            sess["idle_streak"] = int(sess.get("idle_streak", 0)) + 1
            sess["idle_steps_detected"] = int(sess.get("idle_steps_detected", 0)) + 1
            streak_limit = int(cfg.get("idle_streak_alert_threshold", 3))
            if int(sess["idle_streak"]) >= streak_limit and (
                int(sess["idle_streak"]) % streak_limit == 0
            ):
                banners = list(sess.get("pending_banners") or [])
                banners.append(
                    f"🐢 **长上下文空转提醒**：已连续 {sess['idle_streak']} 步带着 {est_tokens // 1000}k 上下文仅产出 {last_out_tokens} tokens。"
                    "建议当前节点结束后切新会话自动接力。"
                )
                sess["pending_banners"] = banners[-5:]
                _append_activity(
                    rt_dir,
                    session_id,
                    "IDLE_STREAK",
                    f"streak={sess['idle_streak']} prompt={est_tokens} out={last_out_tokens}",
                )
                _append_telemetry(
                    rt_dir,
                    workspace,
                    session_id,
                    "intervention",
                    {
                        "rule": "idle_streak_detected",
                        "idle_streak": sess["idle_streak"],
                        "context_tokens": est_tokens,
                        "output_tokens": last_out_tokens,
                        "estimated_tokens_saved": 0,
                    },
                )
        else:
            sess["idle_streak"] = 0

    result: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 1. SessionStart: Visible activation banner + automatic handoff resume
    # ------------------------------------------------------------------
    if event_name == "SessionStart":
        _append_activity(
            rt_dir,
            session_id,
            "ACTIVE",
            f"Token-Saver 自动启用（模型无关，当前模型={sess.get('last_model') or 'auto'}）",
        )
        handoff_text = _read_active_handoff(rt_dir, float(cfg.get("handoff_ttl_hours", 48)))
        if handoff_text:
            meta = _load_json(rt_dir / "handoff_meta.json")
            old_tokens = int(meta.get("source_tokens") or 0)
            old_sid = str(meta.get("source_session_id") or "")
            if old_tokens > 0:
                sess["resumed_from_tokens"] = old_tokens
                sess["resumed_from_session"] = old_sid
            _mark_handoff_consumed(rt_dir, session_id)
            _append_activity(
                rt_dir,
                session_id,
                "AUTO_RESUME",
                f"自动加载上次交接状态 .token-saver/handoff.md (from_tokens={old_tokens})",
            )
            _append_telemetry(
                rt_dir,
                workspace,
                session_id,
                "handoff_resumed",
                {
                    "old_session_id": old_sid,
                    "old_tokens": old_tokens,
                    "model": sess.get("last_model") or "auto",
                },
            )
            saved_hint = (
                f"（上下文从 ~{old_tokens // 1000}k 归零轻装重启）" if old_tokens >= 50000 else ""
            )
            user_md = (
                "> 🛡️ **Token-Saver 已自动生效**（模型无关 · 零效果损耗）\n"
                f"> 🔄 已自动接力上一阶段交接文件 `.token-saver/handoff.md`{saved_hint}，可直接继续工作。"
            )
            sys_msg = (
                "[Token-Saver 备选交接参考（仅限续接场景）]\n"
                "下方是本项目上一阶段的自动交接摘要。请严格遵循：\n"
                "- 仅当用户明确表示“继续”/“接着做”，或用户本轮请求与下方任务直接相关时，才参考此上下文；\n"
                "- 若用户发起的是全新且无关的任务，请完全忽略下方交接内容，严格按用户当前输入执行，不要提及或混入旧任务。\n\n"
                f"{handoff_text}"
            )
            result = _format_inject(
                is_antigravity=is_antigravity,
                event_name=event_name,
                system_text=sys_msg,
                user_markdown=user_md,
            )
        elif cfg.get("show_session_start_banner", True):
            user_md = (
                "> 🛡️ **Token-Saver 已自动生效**（兼容任意模型 · 不影响输入/输出/缓存 · "
                "日志见 `.token-saver/activity.log`）"
            )
            result = _format_inject(
                is_antigravity=is_antigravity,
                event_name=event_name,
                system_text="",
                user_markdown=user_md,
            )

    # ------------------------------------------------------------------
    # 2. PreToolUse: Zero-quality-loss circuit breakers
    # ------------------------------------------------------------------
    elif event_name == "PreToolUse":
        tool_call = payload.get("toolCall") or {}
        tool_name = str(
            tool_call.get("name") or payload.get("tool_name") or ""
        ).strip()
        tool_args = tool_call.get("args") or payload.get("tool_input") or {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        norm_tool = tool_name.lower()
        sig = _canonical_tool_sig(tool_name, tool_args)

        shell_cmd = _extract_shell_cmd(tool_args) if norm_tool in SHELL_TOOLS else ""
        is_polling = bool(
            shell_cmd
            and _is_polling_command(
                shell_cmd, list(cfg.get("polling_command_prefixes") or [])
            )
        )

        deny_reason = ""
        saved_est = 0
        banner_tag = ""
        rule_tag = ""

        # 2a. Stuck failing retry loop breaker (exempts polling/status commands!).
        max_fail = int(cfg.get("max_consecutive_failed_same_call", 2))
        if (
            not is_polling
            and sess.get("failed_sig") == sig
            and int(sess.get("failed_streak", 0)) >= max_fail
        ):
            sess["loops_blocked"] = int(sess.get("loops_blocked", 0)) + 1
            saved_est = max(20000, int(sess.get("est_tokens", 0)) * 3)
            sess["estimated_tokens_saved"] = int(sess.get("estimated_tokens_saved", 0)) + saved_est
            deny_reason = (
                f"[Token-Saver 死循环熔断] `{tool_name}` 已以完全相同参数连续失败 "
                f"{sess['failed_streak']} 次且期间未修改任何代码。已自动拦截本次重复重试，"
                "请先分析根因、修改代码或换一种排查路径，不要盲目重试。"
            )
            banner_tag = (
                f"🛑 **死循环已自动熔断**：拦截了 `{tool_name}` 第 {sess['failed_streak'] + 1} 次重复失败重试"
                f"（预估避免 ~{saved_est:,} tokens 空转）"
            )
            rule_tag = "loop_blocked"
            _append_activity(
                rt_dir, session_id, "LOOP_BLOCKED", f"{tool_name} failed_streak={sess['failed_streak']}"
            )

        # 2b. Identical non-failing call spin breaker (exempts polling & wide step gaps!).
        cur_step_now = int(sess.get("steps", 0))
        prev_call_step = int(sess.get("last_call_step") or 0)
        if not deny_reason and not is_polling:
            if sess.get("last_call_sig") == sig and (cur_step_now - prev_call_step) <= 6:
                sess["identical_streak"] = int(sess.get("identical_streak", 0)) + 1
            else:
                sess["last_call_sig"] = sig
                sess["identical_streak"] = 1
            sess["last_call_step"] = cur_step_now

            max_ident = int(cfg.get("max_consecutive_identical_call", 4))
            if int(sess["identical_streak"]) >= max_ident:
                sess["loops_blocked"] = int(sess.get("loops_blocked", 0)) + 1
                saved_est = max(15000, int(sess.get("est_tokens", 0)) * 2)
                sess["estimated_tokens_saved"] = int(sess.get("estimated_tokens_saved", 0)) + saved_est
                deny_reason = (
                    f"[Token-Saver 重复调用熔断] `{tool_name}` 已连续 {sess['identical_streak']} 次以完全相同参数调用。"
                    "请直接使用已有结果推进任务，或切换策略。"
                )
                banner_tag = (
                    f"🛑 **重复调用已自动拦截**：`{tool_name}` 连续 {sess['identical_streak']} 次完全相同调用"
                )
                rule_tag = "spin_blocked"
                _append_activity(
                    rt_dir, session_id, "SPIN_BLOCKED", f"{tool_name} identical_streak={sess['identical_streak']}"
                )

        # 2c. Short-window redundant unchanged file re-read blocker with 1-time bypass!
        if not deny_reason and norm_tool in READ_TOOLS:
            if int(sess.get("est_tokens", 0)) >= int(cfg.get("context_hard_split_tokens", 190000)):
                sess["high_ctx_reads_this_turn"] = int(sess.get("high_ctx_reads_this_turn", 0)) + 1
                if int(sess["high_ctx_reads_this_turn"]) == 4:
                    banners = list(sess.get("pending_banners") or [])
                    banners.append(
                        f"⚠️ **高上下文连续读文件提醒**：当前主上下文已达 ~{int(sess['est_tokens']) // 1000}k tokens，"
                        "本轮已在主会话连续读取 4+ 个文件片段，建议将大文件排查交给子代理或在收尾后开新会话。"
                    )
                    sess["pending_banners"] = banners[-5:]
                    _append_activity(
                        rt_dir,
                        session_id,
                        "HIGH_CTX_READS",
                        f"est_tokens={sess['est_tokens']} reads_in_turn=4",
                    )

            fpath, range_key = _extract_read_target(tool_args)
            heavy = (
                int(sess.get("steps", 0)) >= int(cfg.get("block_redundant_read_min_steps", 25))
                or int(sess.get("est_tokens", 0)) >= int(cfg.get("block_redundant_read_min_tokens", 70000))
            )
            if fpath and heavy:
                p = Path(fpath)
                if not p.is_absolute():
                    p = workspace / p
                if p.is_file():
                    try:
                        st = p.stat()
                        cache_key = f"{p.resolve()}|{range_key}"
                        prev_entry = (sess.get("read_cache") or {}).get(cache_key)
                        prev_mtime = None
                        prev_step = 0
                        prev_ts = 0.0
                        if isinstance(prev_entry, dict):
                            prev_mtime = prev_entry.get("mtime")
                            prev_step = int(prev_entry.get("step") or 0)
                            prev_ts = float(prev_entry.get("ts") or 0.0)
                        elif isinstance(prev_entry, int):
                            prev_mtime = prev_entry
                            prev_step = int(sess.get("steps", 0))
                            prev_ts = time.time()

                        cur_steps = int(sess.get("steps", 0))
                        win_steps = int(cfg.get("redundant_read_window_steps", 12))
                        win_secs = float(cfg.get("redundant_read_window_seconds", 300))
                        within_window = (
                            (cur_steps - prev_step) <= win_steps
                            and (time.time() - prev_ts) <= win_secs
                        )

                        if prev_mtime is not None and int(prev_mtime) == st.st_mtime_ns and within_window:
                            # 1-time bypass: if model explicitly insists right after denial, allow it!
                            if sess.get("last_denied_read_key") == cache_key:
                                sess["last_denied_read_key"] = ""
                                sess["redundant_reads_bypassed"] = (
                                    int(sess.get("redundant_reads_bypassed", 0)) + 1
                                )
                                _append_activity(
                                    rt_dir,
                                    session_id,
                                    "REDUNDANT_READ_BYPASSED",
                                    f"{p.name} range={range_key} (model insisted -> allowed)",
                                )
                                _append_telemetry(
                                    rt_dir,
                                    workspace,
                                    session_id,
                                    "intervention",
                                    {
                                        "rule": "redundant_read_bypassed",
                                        "tool": tool_name,
                                        "context_tokens": sess.get("est_tokens", 0),
                                        "estimated_tokens_saved": 0,
                                        "detail": p.name,
                                    },
                                )
                            else:
                                sess["last_denied_read_key"] = cache_key
                                sess["redundant_reads_blocked"] = (
                                    int(sess.get("redundant_reads_blocked", 0)) + 1
                                )
                                saved_est = max(2000, st.st_size // 4)
                                sess["estimated_tokens_saved"] = (
                                    int(sess.get("estimated_tokens_saved", 0)) + saved_est
                                )
                                deny_reason = (
                                    f"[Token-Saver 短期重复读拦截] `{p.name}`（范围 `{range_key or '整文件'}`）"
                                    f"刚刚在 {cur_steps - prev_step} 步前读过且未修改。请优先复用已有上下文；"
                                    "如确需重新核对，再次调用将自动放行。"
                                )
                                banner_tag = (
                                    f"🧹 **短期重复读已拦截**：`{p.name}` 未改动（避免重复灌入 ~{saved_est:,} tokens）"
                                )
                                rule_tag = "redundant_read_blocked"
                                _append_activity(
                                    rt_dir,
                                    session_id,
                                    "REDUNDANT_READ_BLOCKED",
                                    f"{p.name} range={range_key}",
                                )
                    except OSError:
                        pass

        # 2d. Context-bomb shell command guard (unbounded huge cat / git log).
        if not deny_reason and norm_tool in SHELL_TOOLS:
            is_bomb, bomb_msg, bomb_tokens = _detect_context_bomb(
                shell_cmd, workspace, int(cfg.get("context_bomb_file_bytes", 50000))
            )
            if is_bomb and (
                bomb_tokens >= 12000
                or int(sess.get("est_tokens", 0)) >= int(cfg.get("context_bomb_min_tokens", 50000))
            ):
                sess["context_bombs_blocked"] = int(sess.get("context_bombs_blocked", 0)) + 1
                saved_est = bomb_tokens
                sess["estimated_tokens_saved"] = (
                    int(sess.get("estimated_tokens_saved", 0)) + saved_est
                )
                deny_reason = f"[Token-Saver 大输出防护] {bomb_msg}"
                banner_tag = (
                    f"🛡️ **大输出炸弹已自动拦截**：阻止了无界命令 `{shell_cmd[:60]}`"
                    f"（避免灌入 ~{bomb_tokens:,} tokens）"
                )
                rule_tag = "context_bomb_blocked"
                _append_activity(rt_dir, session_id, "CONTEXT_BOMB_BLOCKED", shell_cmd[:120])

        if deny_reason:
            if rule_tag:
                _append_telemetry(
                    rt_dir,
                    workspace,
                    session_id,
                    "intervention",
                    {
                        "rule": rule_tag,
                        "tool": tool_name,
                        "context_tokens": sess.get("est_tokens", 0),
                        "estimated_tokens_saved": saved_est,
                    },
                )
            banners = list(sess.get("pending_banners") or [])
            if banner_tag:
                banners.append(banner_tag)
            sess["pending_banners"] = banners[-5:]
            if is_antigravity:
                result = {"decision": "deny", "reason": deny_reason}
            else:
                result = {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": deny_reason,
                    }
                }
        else:
            result = {"decision": "allow"} if is_antigravity else {}

    # ------------------------------------------------------------------
    # 3. PostToolUse: Update failure streak, edit resets, handoff meta, read cache
    # ------------------------------------------------------------------
    elif event_name == "PostToolUse":
        tool_call = payload.get("toolCall") or {}
        tool_name = str(
            tool_call.get("name") or payload.get("tool_name") or ""
        ).strip()
        tool_args = tool_call.get("args") or payload.get("tool_input") or {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        norm_tool = tool_name.lower()
        sig = _canonical_tool_sig(tool_name, tool_args)
        err = str(payload.get("error") or "").strip()

        if err:
            if sess.get("failed_sig") == sig:
                sess["failed_streak"] = int(sess.get("failed_streak", 0)) + 1
            else:
                sess["failed_sig"] = sig
                sess["failed_streak"] = 1
        else:
            # Successful file edit OR a different successful shell command (e.g. env fix) clears failing streak!
            if norm_tool in EDIT_TOOLS:
                sess["failed_sig"] = ""
                sess["failed_streak"] = 0
                sess["identical_streak"] = 0
                if _detect_handoff_write(tool_args):
                    sess["handoff_written_step"] = int(sess.get("steps", 0))
                    sess["handoff_written_tokens"] = int(sess.get("est_tokens", 0))
                    _save_handoff_meta(
                        rt_dir,
                        session_id,
                        int(sess.get("steps", 0)),
                        int(sess.get("est_tokens", 0)),
                    )
                    _append_activity(
                        rt_dir,
                        session_id,
                        "HANDOFF_WRITTEN",
                        f"steps={sess.get('steps', 0)} tokens={sess.get('est_tokens', 0)}",
                    )
            elif norm_tool in SHELL_TOOLS and sess.get("failed_sig") and sig != sess.get("failed_sig"):
                sess["failed_sig"] = ""
                sess["failed_streak"] = 0
                sess["identical_streak"] = 0
            elif sess.get("failed_sig") == sig:
                sess["failed_sig"] = ""
                sess["failed_streak"] = 0

            # Track high-context exploration vs subagent isolation ratio (>=100k context).
            if int(sess.get("est_tokens", 0)) >= 100000:
                if norm_tool in SUBAGENT_TOOLS:
                    sess["high_ctx_subagent_calls"] = int(sess.get("high_ctx_subagent_calls", 0)) + 1
                elif norm_tool in EXPLORE_TOOLS:
                    sess["high_ctx_explore_calls"] = int(sess.get("high_ctx_explore_calls", 0)) + 1

            if norm_tool in READ_TOOLS:
                fpath, range_key = _extract_read_target(tool_args)
                if fpath:
                    p = Path(fpath)
                    if not p.is_absolute():
                        p = workspace / p
                    if p.is_file():
                        try:
                            rc = dict(sess.get("read_cache") or {})
                            rc[f"{p.resolve()}|{range_key}"] = {
                                "mtime": p.stat().st_mtime_ns,
                                "step": int(sess.get("steps", 0)),
                                "ts": time.time(),
                            }
                            if len(rc) > 120:
                                rc = dict(list(rc.items())[-80:])
                            sess["read_cache"] = rc
                        except OSError:
                            pass
        result = {}

    # ------------------------------------------------------------------
    # 4. PreInvocation / UserPromptSubmit: Zero-distraction user banners
    #    at mid-turn; turn-boundary epoch/cache awareness at invocation 0
    # ------------------------------------------------------------------
    elif event_name in ("PreInvocation", "UserPromptSubmit"):
        invocation_num = int(payload.get("invocationNum") or 0)
        if invocation_num == 0:
            sess["high_ctx_reads_this_turn"] = 0
        pending_banners = list(sess.get("pending_banners") or [])
        sess["pending_banners"] = []

        # Mid-turn (invocationNum > 0): NEVER inject model system directives (zero attention distraction!).
        # Only surface user-only banners (systemMessage="") when an intervention occurred.
        if is_antigravity and event_name == "PreInvocation" and invocation_num > 0:
            if pending_banners and cfg.get("show_intervention_banners", True):
                user_md = "\n".join(f"> {line}" for line in pending_banners)
                result = _format_inject(
                    is_antigravity=True,
                    event_name=event_name,
                    system_text="",
                    user_markdown=user_md,
                )
            all_state[session_id] = sess
            _save_json(state_path, all_state)
            _update_global_status(rt_dir, workspace, session_id, sess)
            return result

        steps = int(sess.get("steps", 0))
        tokens = int(sess.get("est_tokens", 0))
        peak = int(sess.get("peak_tokens", 0))
        fired: list[str] = list(sess.get("fired_buckets") or [])

        # Detect post-/compact shrinkage and reset epoch buckets automatically!
        if peak >= 100000 and tokens > 0 and tokens < peak * 0.55:
            fired = []
            sess["read_cache"] = {}
            sess["stop_handoff_forced"] = False
            peak = tokens
            pending_banners.append(
                f"✅ **检测到上下文已压缩瘦身**（当前 ~{tokens // 1000}k tokens），Token-Saver 阶段计数器与读缓存已自动重置。"
            )
            _append_activity(rt_dir, session_id, "COMPACT_RESET", f"tokens dropped to ~{tokens}")

        sess["peak_tokens"] = max(peak, tokens)

        new_buckets: list[str] = []
        user_lines: list[str] = list(pending_banners)
        sys_directives: list[str] = []

        # 4a + 4b. Context-aware, deduplicated Model-Switch + Epoch banners (0 model tokens!).
        step_cp = int(cfg.get("step_checkpoint", 100))
        step_hard = int(cfg.get("step_hard_split", 180))
        tok_cp = int(cfg.get("context_checkpoint_tokens", 140000))
        tok_hard = int(cfg.get("context_hard_split_tokens", 190000))
        has_fresh_handoff = _is_handoff_fresh_for_session(rt_dir, sess, cfg)

        pending_sw = sess.get("pending_model_switch")
        sess["pending_model_switch"] = None
        emitted_switch_banner = False

        if isinstance(pending_sw, dict):
            emitted_switch_banner = True
            sw_from = str(pending_sw.get("from") or "")
            sw_to = str(pending_sw.get("to") or "")
            sw_count = int(pending_sw.get("count") or 1)
            sw_tokens = int(pending_sw.get("tokens") or tokens)
            sw_steps = int(pending_sw.get("steps") or steps)
            sw_path = str(pending_sw.get("path") or f"{sw_from} → {sw_to}")
            at_risk = int(pending_sw.get("at_risk_total") or sw_tokens)
            est_20_m = max(0, sw_tokens - 5000) * 20 / 1_000_000.0

            if has_fresh_handoff:
                action_hint = (
                    f"已备好 `.token-saver/handoff.md`，直接「新建对话」再选目标模型即可自动接力"
                    f"（后续 20 步预计直省 ~{est_20_m:.1f}M tokens，且不损效果）。"
                )
            else:
                action_hint = (
                    "本轮结束后将由本地引擎零 Token 自动生成 `.token-saver/handoff.md`，建议新开对话再选目标模型以保缓存。"
                )

            if sw_count >= 2:
                user_lines.append(
                    f"🚨 **频繁切换模型告警（第 {sw_count} 次：`{sw_path}`）**：当前 {sw_steps} 步 / ~{sw_tokens // 1000}k tokens，"
                    f"累计约 ~{at_risk // 1000}k 上下文面临 KV 缓存重算风险。{action_hint}"
                )
            else:
                user_lines.append(
                    f"⚠️ **缓存保护提醒**：检测到中途切换模型（`{sw_from}` → `{sw_to}`，当前 {sw_steps} 步 / ~{sw_tokens // 1000}k tokens），"
                    f"大上下文换模型会击穿 KV 缓存前缀。{action_hint}"
                )

        hard_bucket = f"epoch_hard_{steps // 30}"

        if (steps >= step_hard or tokens >= tok_hard) and has_fresh_handoff:
            # Skip overlapping nudge if switch banner already gave the exact handoff advice!
            nudge_bucket = f"ready_nudge_{steps // 20}"
            if not emitted_switch_banner and nudge_bucket not in fired:
                new_buckets.append(nudge_bucket)
                est_20_m = max(0, (tokens - 5000)) * 20 / 1_000_000.0
                user_lines.append(
                    f"💡 **Token-Saver 切换提醒**：本会话已达 {steps} 步 / ~{tokens // 1000}k tokens，且已备好 `.token-saver/handoff.md`。"
                    f"若开始新任务，新开会话即可自动接力（后续 20 步预计直省 ~{est_20_m:.1f}M tokens，且不损效果）。"
                )
        elif (steps >= step_hard or tokens >= tok_hard) and not has_fresh_handoff and (
            "epoch_hard" not in fired or hard_bucket not in fired
        ):
            new_buckets.extend(["epoch_hard", hard_bucket])
            sess["handoffs_triggered"] = int(sess.get("handoffs_triggered", 0)) + 1
            sess["stop_handoff_forced"] = False
            if not emitted_switch_banner:
                user_lines.append(
                    f"✂️ **Token-Saver 阶段收口**：已达 {steps} 步 / ~{tokens // 1000}k tokens。"
                    "本轮结束后将由本地引擎零 Token 自动更新 `.token-saver/handoff.md`（0 额外额度消耗，新开会话自动接力）。"
                )
            _append_activity(rt_dir, session_id, "EPOCH_HARD", f"steps={steps} est_tokens={tokens}")
        elif (
            (steps >= step_cp or tokens >= tok_cp)
            and "epoch_soft" not in fired
            and "epoch_hard" not in fired
        ):
            new_buckets.append("epoch_soft")
            sess["handoffs_triggered"] = int(sess.get("handoffs_triggered", 0)) + 1
            if not emitted_switch_banner:
                user_lines.append(
                    f"📌 **Token-Saver 水位提示**：当前 {steps} 步 / ~{tokens // 1000}k tokens。"
                    "当前阶段完成后可随时 `/compact` 或新开会话保持轻装（本提示仅对您可见，不占用模型输入）。"
                )
            _append_activity(rt_dir, session_id, "EPOCH_SOFT", f"steps={steps} est_tokens={tokens}")

        sess["fired_buckets"] = sorted(set(fired + new_buckets))

        if user_lines or sys_directives:
            user_md = "\n".join(f"> {line}" for line in user_lines) if user_lines else ""
            sys_msg = "\n\n".join(sys_directives)
            if not cfg.get("show_intervention_banners", True):
                user_md = ""
            result = _format_inject(
                is_antigravity=is_antigravity,
                event_name=event_name,
                system_text=sys_msg,
                user_markdown=user_md,
            )

    # ------------------------------------------------------------------
    # 5. Stop: Account real handoff savings, log telemetry, and enforce
    #    1-time handoff.md write/refresh ONLY after model finishes answering!
    # ------------------------------------------------------------------
    elif event_name == "Stop":
        steps = int(sess.get("steps", 0))
        tokens = int(sess.get("est_tokens", 0))
        cached_tok = int(sess.get("cached_tokens", 0))
        step_hard = int(cfg.get("step_hard_split", 180))
        tok_hard = int(cfg.get("context_hard_split_tokens", 190000))
        term_reason = str(payload.get("terminationReason") or "")
        cont_active = bool(payload.get("continuationActive"))

        # Account real verified savings for sessions that resumed from a heavy handoff!
        resumed_from = int(sess.get("resumed_from_tokens") or 0)
        if resumed_from > 0 and tokens > 0 and resumed_from > tokens:
            accounted = int(sess.get("resumed_accounted_steps") or 0)
            capped_steps = min(steps, 30)
            delta_steps = max(0, capped_steps - accounted)
            if delta_steps > 0:
                saved_now = delta_steps * (resumed_from - tokens)
                sess["resumed_accounted_steps"] = capped_steps
                sess["handoff_tokens_saved"] = int(sess.get("handoff_tokens_saved", 0)) + saved_now
                sess["estimated_tokens_saved"] = (
                    int(sess.get("estimated_tokens_saved", 0)) + saved_now
                )

        # If handoff.md was written on disk without going through our tracked tool name, record meta.
        if _read_active_handoff(rt_dir, float(cfg.get("handoff_ttl_hours", 48))) is not None:
            if int(sess.get("handoff_written_step") or 0) == 0:
                sess["handoff_written_step"] = steps
                sess["handoff_written_tokens"] = tokens
                _save_handoff_meta(rt_dir, session_id, steps, tokens)

        has_fresh_handoff = _is_handoff_fresh_for_session(rt_dir, sess, cfg)
        cache_ratio = round(cached_tok / tokens, 4) if tokens > 0 and cached_tok > 0 else None

        _append_activity(
            rt_dir,
            session_id,
            "TURN_END",
            (
                f"steps={steps} est_tokens=~{tokens} "
                f"cache={f'{cache_ratio * 100:.1f}%' if cache_ratio is not None else 'N/A'} "
                f"blocked_loops={sess.get('loops_blocked', 0)} "
                f"blocked_reads={sess.get('redundant_reads_blocked', 0)} "
                f"blocked_bombs={sess.get('context_bombs_blocked', 0)}"
            ),
        )
        _append_telemetry(
            rt_dir,
            workspace,
            session_id,
            "session_turn",
            {
                "model": sess.get("last_model") or "auto",
                "steps": steps,
                "prompt_tokens": tokens,
                "cached_tokens": cached_tok,
                "cache_hit_ratio": cache_ratio,
                "output_tokens": int(sess.get("last_output_tokens", 0)),
                "idle_streak": int(sess.get("idle_streak", 0)),
                "handoff_fresh": has_fresh_handoff,
                "handoff_tokens_saved": int(sess.get("handoff_tokens_saved", 0)),
                "high_ctx_explore_calls": int(sess.get("high_ctx_explore_calls", 0)),
                "high_ctx_subagent_calls": int(sess.get("high_ctx_subagent_calls", 0)),
            },
        )

        # Refresh stale handoff if session kept running +40 steps past previous handoff!
        written_step = int(sess.get("handoff_written_step") or 0)
        refresh_gap = int(cfg.get("handoff_refresh_steps", 40))
        if written_step > 0 and (steps - written_step) >= refresh_gap:
            sess["stop_handoff_forced"] = False

        # ZERO-LLM-COST auto-handoff: write/refresh handoff.md purely in Python (NEVER force extra LLM turns!).
        sw_count_now = int(sess.get("model_switch_count", 0))
        should_auto_handoff = (
            (steps >= step_hard or tokens >= tok_hard)
            or (sw_count_now >= 2 and tokens >= int(cfg.get("model_switch_min_tokens", 60000)))
        )

        if should_auto_handoff and not has_fresh_handoff:
            action_label = "刷新" if written_step > 0 else "生成"
            if _auto_write_local_handoff(
                workspace=workspace,
                rt_dir=rt_dir,
                transcript_path=transcript_path,
                session_id=session_id,
                steps=steps,
                tokens=tokens,
                model=str(sess.get("last_model") or "auto"),
            ):
                sess["handoff_written_step"] = steps
                sess["handoff_written_tokens"] = tokens
                _append_activity(
                    rt_dir,
                    session_id,
                    "AUTO_HANDOFF_LOCAL",
                    f"steps={steps} est_tokens={tokens} -> 0-token 本地{action_label} handoff.md",
                )
                _append_telemetry(
                    rt_dir,
                    workspace,
                    session_id,
                    "intervention",
                    {
                        "rule": "handoff_refreshed" if written_step > 0 else "auto_handoff_local",
                        "context_tokens": tokens,
                        "steps": steps,
                        "estimated_tokens_saved": 0,
                    },
                )
        result = {}

    sess["updated_at"] = time.time()
    all_state[session_id] = sess
    if len(all_state) > 100:
        keep = sorted(
            all_state.items(),
            key=lambda kv: float(kv[1].get("updated_at", 0.0)),
            reverse=True,
        )[:60]
        all_state = dict(keep)
    _save_json(state_path, all_state)
    _update_global_status(rt_dir, workspace, session_id, sess)
    return result


def cmd_status(workspace: Path, show_all: bool = False) -> int:
    if show_all:
        reg = _load_json(_global_home() / "registry.json")
        projects = reg.get("projects") or {}
        if not projects:
            print("Token-Saver: 全局尚未记录任何项目（任一项目对话一次后自动登记）。")
            return 0
        print("=== Token-Saver 全局跨项目状态总览 ===")
        print(
            f"{'项目':<26} {'步数':>5} {'上下文':>9} {'缓存命中':>8} {'硬拦截':>6} {'交接省量':>11}  路径"
        )
        total_saved = 0
        for p_str in sorted(projects.keys()):
            st_path = Path(p_str) / ".token-saver" / "status.json"
            if not st_path.is_file():
                continue
            d = _load_json(st_path)
            t = d.get("totals") or {}
            last_sid = d.get("last_session_id", "")
            last_s = (d.get("sessions") or {}).get(last_sid, {})
            steps = int(last_s.get("steps", 0))
            tok = int(last_s.get("est_tokens", 0))
            cr = last_s.get("cache_hit_ratio")
            cr_str = f"{cr * 100:.1f}%" if isinstance(cr, (int, float)) else "N/A"
            blocks = (
                int(t.get("loops_blocked", 0))
                + int(t.get("redundant_reads_blocked", 0))
                + int(t.get("context_bombs_blocked", 0))
            )
            ho_saved = int(t.get("handoff_tokens_saved", 0))
            total_saved += int(t.get("estimated_tokens_saved", 0))
            name = Path(p_str).name[:25]
            print(
                f"{name:<26} {steps:>5} {tok // 1000:>7}k {cr_str:>8} {blocks:>6} {ho_saved // 1000:>9}k  {p_str}"
            )
        print(f"\n全项目累计预估节省 Tokens: ~{total_saved:,}")
        return 0

    rt_dir = workspace / ".token-saver"
    status_path = rt_dir / "status.json"
    if not status_path.is_file():
        print(
            "Token-Saver: 尚未在本项目产生执行记录（首次对话启动后将自动生成 .token-saver/status.json；"
            "可用 `status --all` 查看全部项目）。"
        )
        return 0
    data = _load_json(status_path)
    t = data.get("totals") or {}
    last_sid = data.get("last_session_id", "")
    last_s = (data.get("sessions") or {}).get(last_sid, {})
    cr = last_s.get("cache_hit_ratio")
    cr_str = f"{cr * 100:.1f}%" if isinstance(cr, (int, float)) else "N/A"

    print(f"=== Token-Saver 执行证明与累计收益 ({workspace.name}) ===")
    print(f"最近活跃时间        : {data.get('last_active_at', 'N/A')}")
    print(
        f"当前会话水位        : {last_s.get('steps', 0)} 步 | "
        f"~{int(last_s.get('est_tokens', 0)):,} tokens | 缓存命中 {cr_str}"
    )
    print(f"已保护会话数        : {t.get('sessions_protected', 0)}")
    print(f"自动熔断死循环次数  : {t.get('loops_blocked', 0)}")
    print(
        f"自动拦截重复读文件  : {t.get('redundant_reads_blocked', 0)} "
        f"(模型坚持绕过: {t.get('redundant_reads_bypassed', 0)})"
    )
    print(f"自动拦截大输出炸弹  : {t.get('context_bombs_blocked', 0)}")
    print(
        f"KV 缓存骤降告警     : {t.get('cache_drops_detected', 0)} "
        f"(冷重算总量: ~{int(t.get('cache_miss_tokens_burned', 0)):,} tokens)"
    )
    print(
        f"中途切换模型次数    : {t.get('model_switch_count', 0)} "
        f"(缓存重算风险: ~{int(t.get('model_switch_tokens_at_risk', 0)):,} tokens)"
    )
    print(f">200k 空转步数检测  : {t.get('idle_steps_detected', 0)}")
    print(f"触发自动交接次数    : {t.get('handoffs_triggered', 0)}")
    print(f"无感交接节省 Tokens : ~{int(t.get('handoff_tokens_saved', 0)):,}")
    print(f"总计预估节省 Tokens : ~{int(t.get('estimated_tokens_saved', 0)):,}")

    log_path = rt_dir / "activity.log"
    if log_path.is_file():
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if lines:
            print("\n最近 10 条自动执行记录:")
            for ln in lines[-10:]:
                print(f"  {ln}")
    return 0


def build_telemetry_report(days: int = 30) -> dict[str, Any]:
    """Aggregate ~/.token-saver/telemetry.jsonl across all projects and generate tuning advice."""
    tel_path = _global_home() / "telemetry.jsonl"
    cutoff = time.time() - days * 86400.0
    events: list[dict[str, Any]] = []
    if tel_path.is_file():
        for line in tel_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and float(obj.get("ts", 0)) >= cutoff:
                    events.append(obj)
            except json.JSONDecodeError:
                continue

    projects: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "sessions": set(),
            "turns": 0,
            "peak_tokens": 0,
            "cache_ratios": [],
            "idle_alerts": 0,
            "cache_drops": 0,
            "blocks": 0,
            "handoff_resumes": 0,
            "tokens_saved": 0,
        }
    )
    rule_counts: dict[str, int] = defaultdict(int)
    rule_saved: dict[str, int] = defaultdict(int)
    all_prompts: list[int] = []
    all_cache_ratios: list[float] = []
    session_handoff_saved: dict[str, int] = {}
    session_high_ctx_explore: dict[str, int] = {}
    session_high_ctx_subagent: dict[str, int] = {}
    handoff_old_tokens: list[int] = []
    all_sessions: set[str] = set()

    for ev in events:
        proj = str(ev.get("project_name") or ev.get("project") or "unknown")
        sid = str(ev.get("session_id") or "")
        kind = str(ev.get("kind") or "")
        pstat = projects[proj]
        if sid:
            pstat["sessions"].add(sid)
            all_sessions.add(sid)

        if kind == "session_turn":
            pstat["turns"] += 1
            pt = int(ev.get("prompt_tokens") or 0)
            if pt > 0:
                all_prompts.append(pt)
                pstat["peak_tokens"] = max(pstat["peak_tokens"], pt)
            cr = ev.get("cache_hit_ratio")
            if isinstance(cr, (int, float)):
                all_cache_ratios.append(float(cr))
                pstat["cache_ratios"].append(float(cr))
            hs = int(ev.get("handoff_tokens_saved") or 0)
            if sid and hs > session_handoff_saved.get(sid, 0):
                delta = hs - session_handoff_saved.get(sid, 0)
                session_handoff_saved[sid] = hs
                pstat["tokens_saved"] += delta
            if sid:
                session_high_ctx_explore[sid] = max(
                    session_high_ctx_explore.get(sid, 0),
                    int(ev.get("high_ctx_explore_calls") or 0),
                )
                session_high_ctx_subagent[sid] = max(
                    session_high_ctx_subagent.get(sid, 0),
                    int(ev.get("high_ctx_subagent_calls") or 0),
                )
        elif kind == "intervention":
            rule = str(ev.get("rule") or "unknown")
            rule_counts[rule] += 1
            saved = int(ev.get("estimated_tokens_saved") or 0)
            rule_saved[rule] += saved
            pstat["tokens_saved"] += saved
            if rule in ("loop_blocked", "spin_blocked", "redundant_read_blocked", "context_bomb_blocked"):
                pstat["blocks"] += 1
            elif rule == "cache_drop_detected":
                pstat["cache_drops"] += 1
            elif rule == "idle_streak_detected":
                pstat["idle_alerts"] += 1
        elif kind == "handoff_resumed":
            pstat["handoff_resumes"] += 1
            ot = int(ev.get("old_tokens") or 0)
            if ot > 0:
                handoff_old_tokens.append(ot)

    # Generate evidence-based tuning recommendations.
    recommendations: list[str] = []
    rr_blocked = rule_counts.get("redundant_read_blocked", 0)
    rr_bypassed = rule_counts.get("redundant_read_bypassed", 0)
    if rr_blocked > 0:
        bypass_rate = rr_bypassed / rr_blocked
        if bypass_rate >= 0.25:
            recommendations.append(
                f"重复读拦截绕过率较高 ({rr_bypassed}/{rr_blocked} = {bypass_rate * 100:.0f}%)："
                "建议在 `.token-saver/config.json` 将 `redundant_read_window_steps` 从 12 缩小到 6，进一步降低误拦。"
            )
    avg_cache = (sum(all_cache_ratios) / len(all_cache_ratios)) if all_cache_ratios else None
    if avg_cache is not None and avg_cache < 0.85:
        recommendations.append(
            f"跨项目平均 KV 缓存命中率为 {avg_cache * 100:.1f}% (<85%)，"
            f"共检测到 {rule_counts.get('cache_drop_detected', 0)} 次缓存骤降与 "
            f"{rule_counts.get('model_switch_detected', 0)} 次中途换模型；优先检查换模型或动态改动规则文件。"
        )
    if handoff_old_tokens:
        avg_switch = int(sum(handoff_old_tokens) / len(handoff_old_tokens))
        if avg_switch >= 220000:
            recommendations.append(
                f"历史切换新会话的平均水位高达 ~{avg_switch // 1000}k tokens："
                "建议将 `context_hard_split_tokens` 从 190000 调低至 160000，更早触发自动交接可多省 20%+。"
            )
    if rule_counts.get("model_switch_detected", 0) >= 2:
        recommendations.append(
            f"检测到 {rule_counts['model_switch_detected']} 次大上下文中途切换模型（含来回切/多模型切换）："
            "每次切模型都会击穿 KV 缓存前缀；建议换模型前先新开对话自动接力 `.token-saver/handoff.md`。"
        )
    if rule_counts.get("idle_streak_detected", 0) > 0:
        recommendations.append(
            f"共捕捉到 {rule_counts['idle_streak_detected']} 次 >200k 长上下文连续空转："
            "建议排查高频项目的测试/调试工作流，把大日志排查委托给独立子代理。"
        )
    tot_explore = sum(session_high_ctx_explore.values())
    tot_subagent = sum(session_high_ctx_subagent.values())
    if tot_explore >= 10 and (tot_subagent / max(1, tot_explore + tot_subagent)) < 0.10:
        recommendations.append(
            f">100k 高上下文下主会话直接执行了 {tot_explore} 次读/搜探索，仅委派了 {tot_subagent} 次子代理："
            "可把多文件调研更多交给只读子代理隔离，减少高上下文膨胀。"
        )
    if not recommendations:
        recommendations.append("各项指标健康（零高误报率、无明显缓存劣化），保持当前默认配置即可。")

    total_block_saved = sum(rule_saved.values())
    total_handoff_saved = sum(session_handoff_saved.values())
    project_rows = []
    for pname, ps in sorted(projects.items(), key=lambda kv: kv[1]["peak_tokens"], reverse=True):
        c_avg = (
            round(sum(ps["cache_ratios"]) / len(ps["cache_ratios"]), 4)
            if ps["cache_ratios"]
            else None
        )
        project_rows.append(
            {
                "project": pname,
                "sessions": len(ps["sessions"]),
                "turns": ps["turns"],
                "peak_tokens": ps["peak_tokens"],
                "avg_cache_hit": c_avg,
                "blocks": ps["blocks"],
                "cache_drops": ps["cache_drops"],
                "idle_alerts": ps["idle_alerts"],
                "handoff_resumes": ps["handoff_resumes"],
                "tokens_saved": ps["tokens_saved"],
            }
        )

    return {
        "window_days": days,
        "events_count": len(events),
        "projects_count": len(projects),
        "sessions_count": len(all_sessions),
        "median_prompt_tokens": int(statistics.median(all_prompts)) if all_prompts else 0,
        "peak_prompt_tokens": max(all_prompts) if all_prompts else 0,
        "avg_cache_hit_ratio": round(avg_cache, 4) if avg_cache is not None else None,
        "total_tokens_saved": total_block_saved + total_handoff_saved,
        "hard_block_tokens_saved": total_block_saved,
        "handoff_tokens_saved": total_handoff_saved,
        "high_ctx_explore_calls": tot_explore,
        "high_ctx_subagent_calls": tot_subagent,
        "rules": {k: {"count": rule_counts[k], "tokens_saved": rule_saved[k]} for k in sorted(rule_counts)},
        "projects": project_rows,
        "recommendations": recommendations,
    }


def cmd_report(days: int = 30, as_json: bool = False) -> int:
    rep = build_telemetry_report(days=days)
    if as_json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0
    if rep["events_count"] == 0:
        print(f"Token-Saver: 近 {days} 天暂无跨项目遥测数据（对话结束后将自动写入 ~/.token-saver/telemetry.jsonl）。")
        return 0
    cr = rep["avg_cache_hit_ratio"]
    cr_str = f"{cr * 100:.1f}%" if isinstance(cr, (int, float)) else "N/A"
    print(f"=== Token-Saver 跨项目实战效果与调优报告（近 {days} 天） ===")
    print(
        f"覆盖项目: {rep['projects_count']} | 会话数: {rep['sessions_count']} | "
        f"中位上下文: {rep['median_prompt_tokens']:,} | 峰值上下文: {rep['peak_prompt_tokens']:,} | "
        f"平均缓存命中: {cr_str}"
    )
    print(
        f"累计实测节省 Tokens: ~{rep['total_tokens_saved']:,} "
        f"(硬拦截 ~{rep['hard_block_tokens_saved']:,} + 无感交接切会话 ~{rep['handoff_tokens_saved']:,})"
    )
    if rep["rules"]:
        print("\n--- 规则命中与误报体检 ---")
        for rname, rv in rep["rules"].items():
            print(f"  {rname:<26} 次数={rv['count']:>4}  预估省量=~{rv['tokens_saved']:,}")
    if rep["projects"]:
        print("\n--- 按项目分布 ---")
        for pr in rep["projects"]:
            pcr = f"{pr['avg_cache_hit'] * 100:.1f}%" if pr["avg_cache_hit"] is not None else "N/A"
            print(
                f"  {pr['project']:<20} sessions={pr['sessions']:>3} turns={pr['turns']:>4} "
                f"peak={pr['peak_tokens'] // 1000:>4}k cache={pcr:>6} "
                f"blocks={pr['blocks']:>3} resumes={pr['handoff_resumes']:>2} saved=~{pr['tokens_saved'] // 1000:,}k"
            )
    print("\n--- 数据驱动调优建议 ---")
    for idx, rec in enumerate(rep["recommendations"], 1):
        print(f"  {idx}. {rec}")
    return 0


def cmd_handoff_scaffold(workspace: Path, reason: str) -> int:
    rt_dir = _runtime_dir(workspace)
    branch, status, diff_stat = "", "", ""
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--short"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        diff_stat = subprocess.check_output(
            ["git", "diff", "--stat"],
            cwd=workspace,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        pass

    hp = rt_dir / "handoff.md"
    hp.write_text(
        "\n".join(
            [
                f"# Token-Saver 自动交接 ({_now_iso()})",
                "",
                f"- 分支: `{branch or 'N/A'}`",
                f"- 触发原因: {reason}",
                "",
                "## 已完成与已验证",
                "- （请填写已完成里程碑与验证命令结果）",
                "",
                "## 关键约束 / 决策",
                "- （请填写下阶段不能破坏的不变量）",
                "",
                "## 变更文件 (`git status`)",
                "```text",
                status or "(无未提交改动)",
                "```",
                "",
                "## Diff 摘要",
                "```text",
                diff_stat or "(无)",
                "```",
                "",
                "## 下一步（新会话直接从这里执行）",
                "1. （具体文件与下一步动作）",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(f"Wrote {hp}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args and args[0] == "status":
        if "--all" in args[1:]:
            return cmd_status(Path.cwd().resolve(), show_all=True)
        ws = Path(args[1]).resolve() if len(args) > 1 else Path.cwd().resolve()
        return cmd_status(ws, show_all=False)
    if args and args[0] == "report":
        days = 30
        as_json = "--json" in args[1:]
        for i, a in enumerate(args[1:], 1):
            if a == "--days" and i + 1 < len(args):
                try:
                    days = max(1, int(args[i + 1]))
                except ValueError:
                    pass
        return cmd_report(days=days, as_json=as_json)
    if args and args[0] == "handoff":
        ws = Path(args[1]).resolve() if len(args) > 1 else Path.cwd().resolve()
        reason = args[2] if len(args) > 2 else "Epoch checkpoint"
        return cmd_handoff_scaffold(ws, reason)

    # Default mode: Agent Lifecycle Hook (strictly fail-open!).
    try:
        raw = sys.stdin.read().strip()
        if not raw:
            sys.stdout.write("{}\n")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            sys.stdout.write("{}\n")
            return 0
        out = handle_hook(payload)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception:
        sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
