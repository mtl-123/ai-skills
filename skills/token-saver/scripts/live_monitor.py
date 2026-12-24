#!/usr/bin/env python3
"""Token-Saver Zero-LLM-Token Real-Time Monitor Daemon.

Continuously watches Antigravity transcripts under ~/.gemini/antigravity/brain/
and ~/.token-saver/ with ZERO LLM calls and ZERO API quota usage (<0.1% CPU).

Outputs (refreshed every interval, default 30s):
  - ~/.token-saver/live_dashboard.md   : Human-readable live token burn dashboard
  - ~/.token-saver/live_snapshot.json  : Structured JSON snapshot for scripts
  - ~/.token-saver/live_alerts.log     : Spike & cold-cache alert feed

Usage:
  python3 live_monitor.py --once               # Print current live snapshot and exit
  python3 live_monitor.py --watch --interval 30 # Run continuously in background
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

CST = timezone(timedelta(hours=8))


def _global_home() -> Path:
    env_home = os.environ.get("TOKEN_SAVER_HOME", "").strip()
    d = Path(env_home).expanduser().resolve() if env_home else (Path.home() / ".token-saver")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _brain_dir() -> Path:
    env_brain = os.environ.get("TOKEN_SAVER_BRAIN_DIR", "").strip()
    if env_brain:
        return Path(env_brain).expanduser().resolve()
    return Path.home() / ".gemini" / "antigravity" / "brain"


def _load_cid_project_map() -> dict[str, str]:
    cid_map: dict[str, str] = {}
    reg = _global_home() / "registry.json"
    if reg.is_file():
        try:
            projects = json.loads(reg.read_text(encoding="utf-8")).get("projects") or {}
            for p_str in projects:
                st = Path(p_str) / ".token-saver" / "status.json"
                if not st.is_file():
                    continue
                try:
                    data = json.loads(st.read_text(encoding="utf-8"))
                    name = Path(p_str).name
                    for sid in data.get("sessions") or {}:
                        cid_map[sid] = name
                except Exception:
                    pass
        except Exception:
            pass
    return cid_map


def _parse_iso(ts_str: str) -> float:
    if not ts_str:
        return 0.0
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


class LiveMonitor:
    def __init__(self, days: int = 2) -> None:
        self.days = max(1, days)
        self._file_cache: dict[str, tuple[str, list[dict[str, Any]], str]] = {}
        self._seen_cold_keys: set[str] = set()
        self._seen_high_ctx: set[str] = set()
        self._first_scan = True

    def _scan_transcript(self, conv_dir: Path, cid_map: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
        tr = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        try:
            st = tr.stat()
        except OSError:
            return [], cid_map.get(conv_dir.name, "")
        sig = f"{st.st_size}:{st.st_mtime_ns}"
        key = str(tr)
        cached = self._file_cache.get(key)
        if cached and cached[0] == sig:
            return cached[1], cid_map.get(conv_dir.name) or cached[2]

        proj = cid_map.get(conv_dir.name, "")
        records: list[dict[str, Any]] = []
        prev_model = ""
        try:
            for line in tr.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip().startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if not proj and obj.get("type") == "USER_INPUT":
                    txt = str(obj.get("content") or "")
                    for cand in ("welfare", "ai-memory-service-kit", "BridgeGate", "tokens", "ai-skills", "innovate"):
                        if cand in txt:
                            proj = cand
                            break
                if obj.get("type") != "PLANNER_RESPONSE":
                    continue
                inp = int(obj.get("input_tokens") or 0)
                cr = int(obj.get("cache_read_tokens") or 0)
                ot = int(obj.get("output_tokens") or 0)
                tot = inp + cr
                if tot <= 0:
                    continue
                ts = _parse_iso(str(obj.get("created_at") or ""))
                model = str(obj.get("model") or "unknown")
                switched = bool(prev_model and model != prev_model)
                prev_model = model
                records.append(
                    {
                        "cid": conv_dir.name,
                        "step": int(obj.get("step_index") or 0),
                        "ts": ts,
                        "model": model,
                        "switched": switched,
                        "uncached": inp,
                        "cached": cr,
                        "total_in": tot,
                        "output": ot,
                        "cold": bool(tot >= 50000 and cr == 0),
                        "gt200k": bool(tot >= 200000),
                        "idle": bool(tot >= 200000 and ot < 300),
                    }
                )
        except OSError:
            pass
        self._file_cache[key] = (sig, records, proj)
        return records, proj or "(unknown)"

    def collect(self) -> dict[str, Any]:
        now = time.time()
        cutoff = now - self.days * 86400.0
        cut_5m = now - 300.0
        cut_1h = now - 3600.0
        today_start = datetime.now(CST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        brain = _brain_dir()
        cid_map = _load_cid_project_map()
        win_5m = {"calls": 0, "uncached": 0, "cached": 0, "output": 0, "cold_cnt": 0, "cold_u": 0}
        win_1h = {"calls": 0, "uncached": 0, "cached": 0, "output": 0, "cold_cnt": 0, "cold_u": 0}
        win_today = {"calls": 0, "uncached": 0, "cached": 0, "output": 0, "cold_cnt": 0, "cold_u": 0, "gt200k": 0, "idle": 0}
        by_model: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"calls": 0, "uncached": 0, "cached": 0, "output": 0, "cold_cnt": 0, "cold_u": 0}
        )
        by_proj: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"calls": 0, "uncached": 0, "cached": 0, "output": 0, "cold_u": 0, "max_ctx": 0, "sessions": set()}
        )
        convs: list[dict[str, Any]] = []
        new_alerts: list[str] = []

        if brain.is_dir():
            for conv in sorted(brain.iterdir()):
                if not conv.is_dir():
                    continue
                tr = conv / ".system_generated" / "logs" / "transcript.jsonl"
                try:
                    if not tr.is_file() or tr.stat().st_mtime < cutoff:
                        continue
                except OSError:
                    continue
                recs, proj = self._scan_transcript(conv, cid_map)
                recent_recs = [r for r in recs if r["ts"] >= cutoff]
                if not recent_recs:
                    continue

                c_u = c_c = c_o = c_calls = c_cold = c_cold_u = c_sw = c_gt200k = c_idle = 0
                c_max = 0
                c_last_ts = 0.0
                c_last_ctx = 0
                c_last_model = ""
                for r in recent_recs:
                    c_calls += 1
                    c_u += r["uncached"]
                    c_c += r["cached"]
                    c_o += r["output"]
                    c_max = max(c_max, r["total_in"])
                    if r["ts"] >= c_last_ts:
                        c_last_ts = r["ts"]
                        c_last_ctx = r["total_in"]
                        c_last_model = r["model"]
                    if r["cold"]:
                        c_cold += 1
                        c_cold_u += r["uncached"]
                        cold_key = f"{conv.name}:{r['step']}"
                        if not self._first_scan and cold_key not in self._seen_cold_keys and r["uncached"] >= 150000:
                            new_alerts.append(
                                f"[COLD_CACHE] {proj} ({conv.name[:8]} step={r['step']}) "
                                f"cold uncached={r['uncached']:,} model={r['model']}"
                            )
                        self._seen_cold_keys.add(cold_key)
                    if r["switched"]:
                        c_sw += 1
                    if r["gt200k"]:
                        c_gt200k += 1
                    if r["idle"]:
                        c_idle += 1

                    # Window aggregations
                    if r["ts"] >= cut_5m:
                        win_5m["calls"] += 1
                        win_5m["uncached"] += r["uncached"]
                        win_5m["cached"] += r["cached"]
                        win_5m["output"] += r["output"]
                        if r["cold"]:
                            win_5m["cold_cnt"] += 1
                            win_5m["cold_u"] += r["uncached"]
                    if r["ts"] >= cut_1h:
                        win_1h["calls"] += 1
                        win_1h["uncached"] += r["uncached"]
                        win_1h["cached"] += r["cached"]
                        win_1h["output"] += r["output"]
                        if r["cold"]:
                            win_1h["cold_cnt"] += 1
                            win_1h["cold_u"] += r["uncached"]
                    if r["ts"] >= today_start:
                        win_today["calls"] += 1
                        win_today["uncached"] += r["uncached"]
                        win_today["cached"] += r["cached"]
                        win_today["output"] += r["output"]
                        if r["cold"]:
                            win_today["cold_cnt"] += 1
                            win_today["cold_u"] += r["uncached"]
                        if r["gt200k"]:
                            win_today["gt200k"] += 1
                        if r["idle"]:
                            win_today["idle"] += 1

                    bm = by_model[r["model"]]
                    bm["calls"] += 1
                    bm["uncached"] += r["uncached"]
                    bm["cached"] += r["cached"]
                    bm["output"] += r["output"]
                    if r["cold"]:
                        bm["cold_cnt"] += 1
                        bm["cold_u"] += r["uncached"]

                    bp = by_proj[proj]
                    bp["calls"] += 1
                    bp["uncached"] += r["uncached"]
                    bp["cached"] += r["cached"]
                    bp["output"] += r["output"]
                    bp["max_ctx"] = max(bp["max_ctx"], r["total_in"])
                    bp["sessions"].add(conv.name)
                    if r["cold"]:
                        bp["cold_u"] += r["uncached"]

                if not self._first_scan and c_last_ctx >= 300000 and conv.name not in self._seen_high_ctx:
                    new_alerts.append(
                        f"[HIGH_CTX] {proj} ({conv.name[:8]}) crossed {c_last_ctx:,} tokens — open new chat with handoff.md"
                    )
                    self._seen_high_ctx.add(conv.name)

                convs.append(
                    {
                        "cid": conv.name[:12],
                        "project": proj,
                        "model": c_last_model,
                        "calls": c_calls,
                        "last_ctx": c_last_ctx,
                        "max_ctx": c_max,
                        "uncached": c_u,
                        "cached": c_c,
                        "output": c_o,
                        "cache_hit_pct": round(c_c / (c_u + c_c) * 100, 1) if (c_u + c_c) else 0.0,
                        "cold_cnt": c_cold,
                        "cold_u": c_cold_u,
                        "switches": c_sw,
                        "gt200k": c_gt200k,
                        "idle": c_idle,
                        "last_active": datetime.fromtimestamp(c_last_ts, CST).strftime("%m-%d %H:%M") if c_last_ts else "",
                    }
                )

        self._first_scan = False
        convs.sort(key=lambda r: r["uncached"] + r["output"] * 4 + r["cached"] * 0.1, reverse=True)
        proj_list = [
            {
                "project": p,
                "sessions": len(v["sessions"]),
                "calls": v["calls"],
                "max_ctx": v["max_ctx"],
                "uncached": v["uncached"],
                "cached": v["cached"],
                "output": v["output"],
                "cold_u": v["cold_u"],
                "cache_hit_pct": round(v["cached"] / (v["uncached"] + v["cached"]) * 100, 1)
                if (v["uncached"] + v["cached"])
                else 0.0,
            }
            for p, v in sorted(
                by_proj.items(),
                key=lambda kv: kv[1]["uncached"] + kv[1]["output"] * 4 + kv[1]["cached"] * 0.1,
                reverse=True,
            )
        ]
        model_list = [
            {
                "model": m,
                **v,
                "cache_hit_pct": round(v["cached"] / (v["uncached"] + v["cached"]) * 100, 1)
                if (v["uncached"] + v["cached"])
                else 0.0,
            }
            for m, v in sorted(
                by_model.items(),
                key=lambda kv: kv[1]["uncached"] + kv[1]["output"] * 4 + kv[1]["cached"] * 0.1,
                reverse=True,
            )
        ]

        return {
            "updated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S CST"),
            "window_days": self.days,
            "last_5m": win_5m,
            "last_1h": win_1h,
            "today": win_today,
            "projects": proj_list,
            "models": model_list,
            "top_conversations": convs[:12],
            "new_alerts": new_alerts,
        }

    @staticmethod
    def render_markdown(snap: dict[str, Any]) -> str:
        def fmt_win(label: str, w: dict[str, Any]) -> str:
            tot = w["uncached"] + w["cached"]
            hit = f"{w['cached'] / tot * 100:.1f}%" if tot > 0 else "N/A"
            return (
                f"| {label} | {w['calls']} | {w['uncached']:,} | {w['cached']:,} | "
                f"{w['output']:,} | {hit} | {w['cold_cnt']} ({w['cold_u']:,}) |"
            )

        lines = [
            f"# Token-Saver 实时监控看板（0 LLM 消耗）",
            "",
            f"- 最后刷新：`{snap['updated_at']}`（统计窗口：近 `{snap['window_days']}` 天）",
            f"- 实时进程：纯本地 Python 扫描 `transcript.jsonl`，**0 次大模型调用、0 额度消耗**",
            "",
            "## 实时滚动消耗",
            "| 窗口 | 请求数 | 未缓存输入 | 缓存输入 | 输出 | 加权缓存命中 | 冷缓存重算 (tokens) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            fmt_win("最近 5 分钟", snap["last_5m"]),
            fmt_win("最近 1 小时", snap["last_1h"]),
            fmt_win("今日累计", snap["today"]),
            "",
            f"## 按项目分布（近 {snap['window_days']} 天）",
            "| 项目 | 会话 | 请求 | 峰值上下文 | 未缓存输入 | 缓存输入 | 输出 | 缓存命中 | 冷重算 |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for p in snap["projects"]:
            lines.append(
                f"| {p['project']} | {p['sessions']} | {p['calls']} | {p['max_ctx'] // 1000}k | "
                f"{p['uncached']:,} | {p['cached']:,} | {p['output']:,} | {p['cache_hit_pct']}% | {p['cold_u']:,} |"
            )
        lines.extend(
            [
                "",
                f"## 按模型分布（近 {snap['window_days']} 天）",
                "| 模型 | 请求 | 未缓存输入 | 缓存输入 | 输出 | 缓存命中 | 冷缓存重算 |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for m in snap["models"]:
            lines.append(
                f"| `{m['model']}` | {m['calls']} | {m['uncached']:,} | {m['cached']:,} | "
                f"{m['output']:,} | {m['cache_hit_pct']}% | {m['cold_cnt']} ({m['cold_u']:,}) |"
            )
        lines.extend(
            [
                "",
                "## Top 活跃会话（按加权消耗排序）",
                "| 会话 | 项目 | 当前上下文 | 峰值 | 请求 | 未缓存输入 | 缓存输入 | 冷重算 | 切模型 | 最近活跃 |",
                "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
            ]
        )
        for c in snap["top_conversations"]:
            lines.append(
                f"| `{c['cid']}` | {c['project']} | {c['last_ctx'] // 1000}k | {c['max_ctx'] // 1000}k | "
                f"{c['calls']} | {c['uncached']:,} | {c['cached']:,} | {c['cold_cnt']} ({c['cold_u'] // 1000}k) | "
                f"{c['switches']} | {c['last_active']} |"
            )
        lines.append("")
        return "\n".join(lines)

    def write_outputs(self, snap: dict[str, Any]) -> tuple[Path, Path]:
        home = _global_home()
        snap_path = home / "live_snapshot.json"
        md_path = home / "live_dashboard.md"
        tmp_j = snap_path.with_name(f".live_snapshot.{os.getpid()}.tmp")
        tmp_j.write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_j, snap_path)

        tmp_m = md_path.with_name(f".live_dashboard.{os.getpid()}.tmp")
        tmp_m.write_text(self.render_markdown(snap), encoding="utf-8")
        os.replace(tmp_m, md_path)

        if snap.get("new_alerts"):
            alert_log = home / "live_alerts.log"
            ts = snap["updated_at"]
            with alert_log.open("a", encoding="utf-8") as fh:
                for a in snap["new_alerts"]:
                    fh.write(f"[{ts}] {a}\n")
        return md_path, snap_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Token-Saver 0-LLM-Token Real-Time Monitor")
    parser.add_argument("--once", action="store_true", help="Run one scan, write dashboard, print summary, and exit.")
    parser.add_argument("--watch", action="store_true", help="Run continuously as a lightweight local daemon.")
    parser.add_argument("--interval", type=int, default=30, help="Polling interval in seconds (default: 30).")
    parser.add_argument("--days", type=int, default=2, help="Lookback window in days (default: 2).")
    parser.add_argument("--brain-dir", default="", help="Override brain transcripts directory.")
    parser.add_argument("--out-dir", default="", help="Override output directory (default: ~/.token-saver).")
    args = parser.parse_args(argv)
    if args.brain_dir:
        os.environ["TOKEN_SAVER_BRAIN_DIR"] = args.brain_dir
    if args.out_dir:
        os.environ["TOKEN_SAVER_HOME"] = args.out_dir

    mon = LiveMonitor(days=args.days)
    if not args.watch:
        snap = mon.collect()
        md_path, _ = mon.write_outputs(snap)
        print(mon.render_markdown(snap))
        print(f"Saved live dashboard -> {md_path}")
        return 0

    stop_flag = {"stop": False}

    def _on_sig(_signum: int, _frame: Any) -> None:
        stop_flag["stop"] = True

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

    pid_file = _global_home() / "live_monitor.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    print(f"[token-saver live_monitor] started pid={os.getpid()} interval={args.interval}s (0 LLM tokens)", flush=True)
    try:
        while not stop_flag["stop"]:
            snap = mon.collect()
            mon.write_outputs(snap)
            w5 = snap["last_5m"]
            wt = snap["today"]
            print(
                f"[{snap['updated_at']}] 5m: calls={w5['calls']} uncached={w5['uncached']:,} cached={w5['cached']:,} | "
                f"today: calls={wt['calls']} uncached={wt['uncached']:,} cached={wt['cached']:,} cold={wt['cold_cnt']}",
                flush=True,
            )
            for _ in range(max(1, args.interval)):
                if stop_flag["stop"]:
                    break
                time.sleep(1)
    finally:
        try:
            pid_file.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
