from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
INSTALL_SH = Path(
    os.environ.get("TOKEN_SAVER_INSTALL_SH") or (ROOT / "token-saver" / "install.sh")
)


class TestTokenSaverEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.global_home = Path(self.tmp.name) / "global-home"
        self.global_home.mkdir()
        self.env = {**os.environ, "TOKEN_SAVER_HOME": str(self.global_home)}
        self.project = Path(self.tmp.name) / "demo-project"
        self.project.mkdir()
        # Install self-contained Token-Saver into the fresh project.
        proc = subprocess.run(
            ["bash", str(INSTALL_SH), str(self.project)],
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        self.assertIn("[OK] Antigravity", proc.stdout)
        self.assertIn("[OK] Claude Code", proc.stdout)
        self.assertIn("[OK] Cursor", proc.stdout)
        self.agents_dir = self.project / ".agents"
        self.engine = self.agents_dir / "skills" / "token-saver" / "scripts" / "engine.py"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_hook(self, payload: dict[str, Any]) -> dict[str, Any]:
        # Run from .agents/ exactly as Antigravity executes hooks.json!
        proc = subprocess.run(
            [sys.executable, "./skills/token-saver/scripts/engine.py"],
            cwd=self.agents_dir,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        return json.loads(proc.stdout)

    def test_auto_activation_and_any_model_compatibility(self) -> None:
        # Works with ANY arbitrary model name (no model restriction!).
        res = self._run_hook(
            {
                "conversationId": "conv-any-model",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "my-custom-local-llm-v9",
            }
        )
        step = res["injectSteps"][0]["systemMessage"]
        self.assertNotIn("terminationBehavior", res)
        self.assertIn("Token-Saver 已自动生效", step["metadata"]["user_markdown"])
        # Verify visible persistent proof files exist.
        self.assertTrue((self.project / ".token-saver" / "activity.log").is_file())
        self.assertTrue((self.project / ".token-saver" / "status.json").is_file())
        # Verify .gitignore automatically protects .token-saver/.
        self.assertIn(".token-saver/", (self.project / ".gitignore").read_text(encoding="utf-8"))

    def test_stuck_failing_loop_circuit_breaker_and_edit_reset(self) -> None:
        base = {
            "conversationId": "conv-loop",
            "workspacePaths": [str(self.project)],
            "cwd": str(self.project),
            "modelName": "deepseek-r1",
        }
        cmd_call = {"id": "t1", "name": "run_command", "args": {"CommandLine": "pytest tests/test_a.py"}}

        # Attempt 1 & 2 allowed, both fail in PostToolUse.
        for step in (1, 2):
            pre = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": step, "toolCall": cmd_call})
            self.assertEqual(pre["decision"], "allow")
            self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": step, "toolCall": cmd_call, "error": "exit status 1"})

        # Attempt 3 with NO code edit in between -> HARD DENIED!
        pre3 = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 3, "toolCall": cmd_call})
        self.assertEqual(pre3["decision"], "deny")
        self.assertIn("死循环熔断", pre3["reason"])

        # Next PreInvocation (mid-turn invocationNum=1) surfaces user-only banner with ZERO model tokens!
        inv = self._run_hook({**base, "hookEventName": "PreInvocation", "invocationNum": 1, "initialNumSteps": 4})
        step_msg = inv["injectSteps"][0]["systemMessage"]
        self.assertEqual(step_msg["systemMessage"], "")
        self.assertIn("死循环已自动熔断", step_msg["metadata"]["user_markdown"])

        # Polling commands (curl / docker ps) are NEVER blocked even after repeated failures!
        poll_call = {"id": "p1", "name": "run_command", "args": {"CommandLine": "curl -sf http://localhost:8080/health"}}
        for step in (7, 8, 9):
            res = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": step, "toolCall": poll_call})
            self.assertEqual(res["decision"], "allow")
            self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": step, "toolCall": poll_call, "error": "exit 7"})

        # Agent edits code -> streak resets -> running pytest is allowed again!
        edit_call = {"id": "t2", "name": "edit_file", "args": {"Path": str(self.project / "a.py")}}
        self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": 5, "toolCall": edit_call})
        pre4 = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 6, "toolCall": cmd_call})
        self.assertEqual(pre4["decision"], "allow")

    def test_redundant_read_and_context_bomb_blocked(self) -> None:
        app_py = self.project / "app.py"
        app_py.write_text("print('hello')\n" * 50, encoding="utf-8")
        big_log = self.project / "huge.log"
        big_log.write_text("ERROR line\n" * 8000, encoding="utf-8")  # >80KB

        base = {
            "conversationId": "conv-bloat",
            "workspacePaths": [str(self.project)],
            "cwd": str(self.project),
            "modelName": "qwen-3-coder",
        }
        read_call = {"id": "r1", "name": "read_file", "args": {"Path": str(app_py)}}

        # First read at step 30 allowed & cached.
        self.assertEqual(
            self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 30, "toolCall": read_call})["decision"],
            "allow",
        )
        self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": 30, "toolCall": read_call})

        # Second identical read of UNCHANGED file within 12 steps (30->35) -> DENIED once!
        r2 = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 35, "toolCall": read_call})
        self.assertEqual(r2["decision"], "deny")
        self.assertIn("短期重复读拦截", r2["reason"])

        # 1-time bypass: if the model insists immediately, ALLOW it so we never starve context!
        r2_insist = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 35, "toolCall": read_call})
        self.assertEqual(r2_insist["decision"], "allow")

        # Reading the same file 20 steps later (outside 12-step window) is ALWAYS ALLOWED!
        self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": 35, "toolCall": read_call})
        r_later = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 55, "toolCall": read_call})
        self.assertEqual(r_later["decision"], "allow")

        # Modify file mtime -> re-read is ALLOWED!
        time.sleep(0.02)
        app_py.write_text("print('updated')\n" * 50, encoding="utf-8")
        os.utime(app_py, None)
        r3 = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 36, "toolCall": read_call})
        self.assertEqual(r3["decision"], "allow")

        # Unbounded `cat huge.log` -> HARD DENIED; `cat huge.log | tail -n 20` -> ALLOWED.
        bomb1 = self._run_hook(
            {**base, "hookEventName": "PreToolUse", "stepIdx": 37, "toolCall": {"id": "s1", "name": "run_command", "args": {"CommandLine": "cat huge.log"}}}
        )
        self.assertEqual(bomb1["decision"], "deny")
        self.assertIn("大输出防护", bomb1["reason"])

        ok_tail = self._run_hook(
            {**base, "hookEventName": "PreToolUse", "stepIdx": 38, "toolCall": {"id": "s2", "name": "run_command", "args": {"CommandLine": "cat huge.log | tail -n 20"}}}
        )
        self.assertEqual(ok_tail["decision"], "allow")

        # Bare `git log` -> HARD DENIED; `git log -n 10 --oneline` -> ALLOWED.
        bomb2 = self._run_hook(
            {**base, "hookEventName": "PreToolUse", "stepIdx": 39, "toolCall": {"id": "s3", "name": "run_command", "args": {"CommandLine": "git log"}}}
        )
        self.assertEqual(bomb2["decision"], "deny")
        ok_git = self._run_hook(
            {**base, "hookEventName": "PreToolUse", "stepIdx": 40, "toolCall": {"id": "s4", "name": "run_command", "args": {"CommandLine": "git log -n 10 --oneline"}}}
        )
        self.assertEqual(ok_git["decision"], "allow")

    def test_epoch_handoff_auto_resume_compact_reset_and_status_cli(self) -> None:
        tr = self.project / "transcript.jsonl"
        # Use real Antigravity PLANNER_RESPONSE format (input_tokens + cache_read_tokens = 195,000!).
        tr.write_text(
            json.dumps(
                {
                    "step_index": 185,
                    "type": "PLANNER_RESPONSE",
                    "model": "model-beta",
                    "input_tokens": 3000,
                    "cache_read_tokens": 192000,
                    "output_tokens": 250,
                }
            )
            + "\n",
            encoding="utf-8",
        )

        # 1. Session 1 hits hard epoch (195k tokens) + model switch.
        self._run_hook(
            {
                "conversationId": "conv-epoch-1",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "model-alpha",
            }
        )
        inv = self._run_hook(
            {
                "conversationId": "conv-epoch-1",
                "hookEventName": "PreInvocation",
                "workspacePaths": [str(self.project)],
                "invocationNum": 0,
                "initialNumSteps": 185,
                "transcriptPath": str(tr),
                "modelName": "model-beta",
            }
        )
        msg = inv["injectSteps"][0]["systemMessage"]
        # PreInvocation keeps systemMessage empty (0 distraction to model) and merges switch+handoff into 1 banner!
        self.assertEqual(msg["systemMessage"], "")
        self.assertIn("缓存保护提醒", msg["metadata"]["user_markdown"])
        self.assertIn("handoff.md", msg["metadata"]["user_markdown"])
        self.assertEqual(len(msg["metadata"]["user_markdown"].splitlines()), 1)

        # 2. Stop hook enforces writing .token-saver/handoff.md ONCE when missing at hard epoch!
        stop_enforce = self._run_hook(
            {
                "conversationId": "conv-epoch-1",
                "hookEventName": "Stop",
                "workspacePaths": [str(self.project)],
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
            }
        )
        self.assertEqual(stop_enforce.get("decision"), "continue")
        self.assertIn("handoff.md", stop_enforce.get("reason", ""))

        # Second Stop call (continuationActive=True) MUST NOT loop!
        stop_done = self._run_hook(
            {
                "conversationId": "conv-epoch-1",
                "hookEventName": "Stop",
                "workspacePaths": [str(self.project)],
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": True,
            }
        )
        self.assertEqual(stop_done, {})

        # 3. Simulate /compact shrinking transcript from 195k -> 20k -> auto-reset!
        tr.write_text('{"prompt_tokens": 20000}\n', encoding="utf-8")
        inv_compact = self._run_hook(
            {
                "conversationId": "conv-epoch-1",
                "hookEventName": "PreInvocation",
                "workspacePaths": [str(self.project)],
                "invocationNum": 0,
                "initialNumSteps": 5,
                "transcriptPath": str(tr),
                "modelName": "model-beta",
            }
        )
        self.assertIn("上下文已压缩瘦身", inv_compact["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"])

        # 3. Write handoff.md -> next fresh session AUTOMATICALLY loads it and marks consumed!
        (self.project / ".token-saver" / "handoff.md").write_text(
            "# Handoff\nNext step: finish payment webhook test.\n", encoding="utf-8"
        )
        resumed = self._run_hook(
            {
                "conversationId": "conv-epoch-2",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "model-gamma",
            }
        )
        r_step = resumed["injectSteps"][0]["systemMessage"]
        self.assertIn("finish payment webhook test", r_step["systemMessage"])
        self.assertIn("完全忽略下方交接内容", r_step["systemMessage"])
        self.assertIn("已自动接力", r_step["metadata"]["user_markdown"])

        # Third session must NOT re-inject already-consumed handoff.
        third = self._run_hook(
            {
                "conversationId": "conv-epoch-3",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "model-gamma",
            }
        )
        self.assertEqual(third["injectSteps"][0]["systemMessage"]["systemMessage"], "")

        # 4. Claude Code PreToolUse deny dialect check.
        cc_deny = self._run_hook(
            {
                "session_id": "cc-1",
                "hook_event_name": "PreToolUse",
                "cwd": str(self.project),
                "tool_name": "Bash",
                "tool_input": {"command": "git log"},
            }
        )
        self.assertEqual(cc_deny["hookSpecificOutput"]["permissionDecision"], "deny")

        # 5. Status CLI displays clear execution proof.
        st_proc = subprocess.run(
            [sys.executable, str(self.engine), "status", str(self.project)],
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        self.assertIn("Token-Saver 执行证明与累计收益", st_proc.stdout)
        self.assertIn("自动拦截大输出炸弹  : 1", st_proc.stdout)

    def test_cache_drop_idle_streak_handoff_savings_and_global_report(self) -> None:
        tr = self.project / "tr_metrics.jsonl"

        # 1. Trigger cache-hit drop (<30% on 200k prompt) + 3-step >200k idle streak.
        for step_idx, (inp, cached, out) in enumerate(
            [
                (190000, 10000, 120),  # 5% cache hit -> cache drop + idle 1
                (10000, 200000, 110),  # idle 2
                (10000, 205000, 150),  # idle 3 -> triggers idle streak banner!
            ],
            start=200,
        ):
            tr.write_text(
                json.dumps(
                    {
                        "step_index": step_idx,
                        "type": "PLANNER_RESPONSE",
                        "model": "any-model",
                        "input_tokens": inp,
                        "cache_read_tokens": cached,
                        "output_tokens": out,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            self._run_hook(
                {
                    "conversationId": "conv-heavy",
                    "hookEventName": "PostToolUse",
                    "workspacePaths": [str(self.project)],
                    "stepIdx": step_idx,
                    "transcriptPath": str(tr),
                    "toolCall": {"id": f"x{step_idx}", "name": "run_command", "args": {"CommandLine": f"echo {step_idx}"}},
                }
            )

        inv = self._run_hook(
            {
                "conversationId": "conv-heavy",
                "hookEventName": "PreInvocation",
                "workspacePaths": [str(self.project)],
                "invocationNum": 1,
                "initialNumSteps": 203,
                "transcriptPath": str(tr),
            }
        )
        um = inv["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertEqual(inv["injectSteps"][0]["systemMessage"]["systemMessage"], "")
        self.assertIn("KV 缓存命中率骤降", um)
        self.assertIn("长上下文空转提醒", um)

        # 2. Write handoff.md via tracked write_file -> records handoff_meta.json (215k tokens).
        ho_path = self.project / ".token-saver" / "handoff.md"
        ho_path.write_text("# Handoff\nContinue work.\n", encoding="utf-8")
        self._run_hook(
            {
                "conversationId": "conv-heavy",
                "hookEventName": "PostToolUse",
                "workspacePaths": [str(self.project)],
                "stepIdx": 204,
                "transcriptPath": str(tr),
                "toolCall": {"id": "w1", "name": "write_file", "args": {"Path": str(ho_path)}},
            }
        )

        # 3. Fresh session resumes handoff.md and runs 10 light steps (~15k tokens) -> verifies real savings!
        resumed = self._run_hook(
            {
                "conversationId": "conv-fresh",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "any-model",
            }
        )
        self.assertIn("已自动接力", resumed["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"])
        tr_fresh = self.project / "tr_fresh.jsonl"
        tr_fresh.write_text(
            json.dumps(
                {
                    "step_index": 10,
                    "type": "PLANNER_RESPONSE",
                    "model": "any-model",
                    "input_tokens": 2000,
                    "cache_read_tokens": 13000,
                    "output_tokens": 500,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self._run_hook(
            {
                "conversationId": "conv-fresh",
                "hookEventName": "Stop",
                "workspacePaths": [str(self.project)],
                "stepIdx": 10,
                "transcriptPath": str(tr_fresh),
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
            }
        )

        # 4. Cross-project status --all AND telemetry report --json both verify real handoff savings & advice!
        # Also trigger a context bomb to assert its telemetry tokens_saved is accurately recorded (non-zero!).
        bomb_res = self._run_hook(
            {
                "conversationId": "conv-heavy",
                "hookEventName": "PreToolUse",
                "workspacePaths": [str(self.project)],
                "stepIdx": 205,
                "toolCall": {"id": "b1", "name": "run_command", "args": {"CommandLine": "git log"}},
            }
        )
        self.assertEqual(bomb_res["decision"], "deny")

        all_proc = subprocess.run(
            [sys.executable, str(self.engine), "status", "--all"],
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        self.assertIn("全局跨项目状态总览", all_proc.stdout)
        self.assertIn("demo-project", all_proc.stdout)

        rep_proc = subprocess.run(
            [sys.executable, str(self.engine), "report", "--days", "30", "--json"],
            capture_output=True,
            text=True,
            check=True,
            env=self.env,
        )
        rep = json.loads(rep_proc.stdout)
        self.assertGreaterEqual(rep["handoff_tokens_saved"], 1_500_000)
        self.assertGreaterEqual(rep["rules"]["context_bomb_blocked"]["tokens_saved"], 12000)
        self.assertGreaterEqual(rep["hard_block_tokens_saved"], 12000)
        self.assertEqual(rep["rules"]["cache_drop_detected"]["count"], 1)
        self.assertEqual(rep["rules"]["idle_streak_detected"]["count"], 1)
        self.assertTrue(len(rep["recommendations"]) >= 1)

    def test_parallel_concurrency_env_fix_reset_rotation_and_subagent_metrics(self) -> None:
        # 1. Parallel concurrency stress test: 8 concurrent OS processes writing PostToolUse read_cache!
        files = []
        for i in range(8):
            f = self.project / f"mod_{i}.py"
            f.write_text(f"x = {i}\n", encoding="utf-8")
            files.append(f)

        tr = self.project / "tr_par.jsonl"
        tr.write_text(
            json.dumps(
                {
                    "step_index": 50,
                    "type": "PLANNER_RESPONSE",
                    "model": "any-model",
                    "input_tokens": 5000,
                    "cache_read_tokens": 120000,
                    "output_tokens": 400,
                }
            )
            + "\n",
            encoding="utf-8",
        )

        def post_read(idx: int) -> dict[str, Any]:
            return self._run_hook(
                {
                    "conversationId": "conv-parallel",
                    "hookEventName": "PostToolUse",
                    "workspacePaths": [str(self.project)],
                    "stepIdx": 50 + idx,
                    "transcriptPath": str(tr),
                    "toolCall": {"id": f"r{idx}", "name": "read_file", "args": {"Path": str(files[idx])}},
                }
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(post_read, range(8)))
        self.assertEqual(len(results), 8)

        state = json.loads((self.project / ".token-saver" / ".state.json").read_text(encoding="utf-8"))
        sess = state["conv-parallel"]
        # File lock prevented lost updates across all 8 parallel processes!
        self.assertEqual(len(sess["read_cache"]), 8)
        self.assertEqual(sess["high_ctx_explore_calls"], 8)
        self.assertEqual(sess["high_ctx_subagent_calls"], 0)
        self.assertTrue(sess["last_transcript_sig"])

        # 2. Environment-fix shell command (e.g. pip install) resets failing pytest streak!
        base = {
            "conversationId": "conv-envfix",
            "workspacePaths": [str(self.project)],
            "cwd": str(self.project),
        }
        pytest_call = {"id": "t1", "name": "run_command", "args": {"CommandLine": "pytest"}}
        for s in (1, 2):
            self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": s, "toolCall": pytest_call})
            self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": s, "toolCall": pytest_call, "error": "exit 1"})

        # Different shell command succeeds (environment fix) -> clears failed_streak!
        fix_call = {"id": "t2", "name": "run_command", "args": {"CommandLine": "pip install requests"}}
        self._run_hook({**base, "hookEventName": "PostToolUse", "stepIdx": 3, "toolCall": fix_call})
        retry_after_fix = self._run_hook({**base, "hookEventName": "PreToolUse", "stepIdx": 4, "toolCall": pytest_call})
        self.assertEqual(retry_after_fix["decision"], "allow")

        # 3. Log rotation caps oversized activity.log safely.
        act_log = self.project / ".token-saver" / "activity.log"
        act_log.write_text(("x" * 200 + "\n") * 3000, encoding="utf-8")  # ~600KB > 512KB cap
        self._run_hook(
            {
                "conversationId": "conv-parallel",
                "hookEventName": "Stop",
                "workspacePaths": [str(self.project)],
                "stepIdx": 60,
                "transcriptPath": str(tr),
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
            }
        )
        self.assertLessEqual(len(act_log.read_text(encoding="utf-8").splitlines()), 1505)

    def test_n_model_switches_ping_pong_dedup_and_stop_handoff(self) -> None:
        # Part A: Single switch at 373k WITH fresh handoff.md -> single merged non-contradictory banner + ~7.4M!
        tr_big = self.project / "tr_373k.jsonl"
        tr_big.write_text(
            json.dumps(
                {
                    "step_index": 924,
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-neon-high",
                    "input_tokens": 3448,
                    "cache_read_tokens": 370000,
                    "output_tokens": 600,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self._run_hook(
            {
                "conversationId": "conv-dedup",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "gemini-4-neon-high",
            }
        )
        (self.project / ".token-saver" / "handoff.md").write_text("# Ready Handoff\n", encoding="utf-8")
        inv_dedup = self._run_hook(
            {
                "conversationId": "conv-dedup",
                "hookEventName": "PreInvocation",
                "workspacePaths": [str(self.project)],
                "invocationNum": 0,
                "initialNumSteps": 924,
                "transcriptPath": str(tr_big),
                "modelName": "gemini-4-hydrogen-high",
            }
        )
        um = inv_dedup["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertEqual(inv_dedup["injectSteps"][0]["systemMessage"]["systemMessage"], "")
        # Exactly 1 merged banner line — no duplicate "切换提醒" and no contradictory "先写 handoff.md"!
        self.assertEqual(len(um.splitlines()), 1)
        self.assertIn("已备好 `.token-saver/handoff.md`", um)
        self.assertNotIn("💡 **Token-Saver 切换提醒**", um)
        self.assertIn("~7.4M", um)

        # Part B: N-model ping-pong switching (A -> B -> A -> C -> B) at 90k tokens (<190k hard split).
        (self.project / ".token-saver" / "handoff.md").unlink()
        tr_mid = self.project / "tr_90k.jsonl"
        tr_mid.write_text(
            json.dumps(
                {
                    "step_index": 40,
                    "type": "PLANNER_RESPONSE",
                    "model": "model-A",
                    "input_tokens": 5000,
                    "cache_read_tokens": 85000,
                    "output_tokens": 500,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self._run_hook(
            {
                "conversationId": "conv-pingpong",
                "hookEventName": "SessionStart",
                "workspacePaths": [str(self.project)],
                "modelName": "model-A",
            }
        )

        # Sequence: A -> B (1), B -> A (2, back to initial!), A -> C (3), C -> B (4, back to B!), B -> B (no alert)
        transitions = [
            (41, "model-B", "缓存保护提醒"),
            (45, "model-A", "频繁切换模型告警（第 2 次"),
            (50, "model-C", "频繁切换模型告警（第 3 次"),
            (55, "model-B", "频繁切换模型告警（第 4 次"),
        ]
        for step_n, target_m, expected_phrase in transitions:
            res = self._run_hook(
                {
                    "conversationId": "conv-pingpong",
                    "hookEventName": "PreInvocation",
                    "workspacePaths": [str(self.project)],
                    "invocationNum": 0,
                    "initialNumSteps": step_n,
                    "transcriptPath": str(tr_mid),
                    "modelName": target_m,
                }
            )
            msg = res["injectSteps"][0]["systemMessage"]
            self.assertEqual(msg["systemMessage"], "")
            self.assertIn(expected_phrase, msg["metadata"]["user_markdown"])

        # Staying on model-B must NOT fire another switch alert!
        steady = self._run_hook(
            {
                "conversationId": "conv-pingpong",
                "hookEventName": "PreInvocation",
                "workspacePaths": [str(self.project)],
                "invocationNum": 0,
                "initialNumSteps": 56,
                "transcriptPath": str(tr_mid),
                "modelName": "model-B",
            }
        )
        self.assertEqual(steady, {})

        # Stop hook enforces 1-time handoff.md even at 90k tokens because model_switch_count >= 2!
        stop_sw = self._run_hook(
            {
                "conversationId": "conv-pingpong",
                "hookEventName": "Stop",
                "workspacePaths": [str(self.project)],
                "stepIdx": 56,
                "transcriptPath": str(tr_mid),
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
            }
        )
        self.assertEqual(stop_sw.get("decision"), "continue")
        self.assertIn("handoff.md", stop_sw.get("reason", ""))

        # Verify status & report record all switches and emit multi-switch recommendation.
        st_out = subprocess.check_output(
            [sys.executable, str(self.engine), "status", str(self.project)],
            text=True,
            env=self.env,
        )
        self.assertIn("中途切换模型次数    : 5", st_out)  # 1 from conv-dedup + 4 from conv-pingpong

        rep = json.loads(
            subprocess.check_output(
                [sys.executable, str(self.engine), "report", "--days", "30", "--json"],
                text=True,
                env=self.env,
            )
        )
        self.assertEqual(rep["rules"]["model_switch_detected"]["count"], 5)
        self.assertTrue(any("中途切换模型" in r for r in rep["recommendations"]))


if __name__ == "__main__":
    unittest.main()
