---
name: token-saver
description: >-
  Model-agnostic automatic token-saving and session-handoff skill. Automatically
  enforces loop circuit breaking, redundant-read/context-bomb blocking,
  KV-cache protection, and epoch-based session handoff (.token-saver/handoff.md)
  with visible execution receipts. Also use when the user asks to check
  Token-Saver status/logs or manually trigger a clean session handoff.
---

# Token-Saver Skill（模型无关 · 自动省费与无损交接）

本项目已安装自包含的 `token-saver` 自动化引擎（`./scripts/engine.py`），在每次对话启动、模型调用与工具执行前**自动运行**，无需手动调用，兼容任意模型。

## 自动执行的保护机制

1. **启动回执 & 自动接力（`SessionStart`）**：新会话自动显示启用横幅；若存在未消费的 `.token-saver/handoff.md`，自动注入上下文接力并标记已接力。
2. **真实硬拦截（`PreToolUse` + `PostToolUse`）**：
   - 自动熔断连续重复失败的重试死循环（第 3 次直接拦截，修改代码后自动解除）；
   - 高上下文时自动拦截重复读取未改动文件的同一片段；
   - 自动拦截无界大输出命令（如 >50KB `cat` 或无 `-n` 的 `git log`）。
3. **水位监控与缓存保护（`PreInvocation`）**：
   - 实时监测步数与上下文规模（优先读取真实 token 字段，无则按 transcript 估算，不依赖任何代理或特定模型）；
   - 检测中途切换模型并立即预警 KV 缓存失效；
   - 达到阶段阈值（默认 100/180 步或 140k/190k tokens）自动触发无损交接；`/compact` 瘦身后自动重置计数。

## 写入 `.token-saver/handoff.md` 规范（阶段收口时执行）

当自动钩子触发阶段收口，或用户需要切换模型/拆分长任务时：

1. 先完成当前最小原子操作（确保代码无语法错误）。
2. 可先生成含 `git status` / `git diff --stat` 的骨架：
   ```bash
   python3 .agents/skills/token-saver/scripts/engine.py handoff . "<触发原因>"
   ```
3. 将 `.token-saver/handoff.md` 精炼到 **100 行以内**，只保留 4 块信息：
   - **当前目标与进展**（2–3 句）
   - **已完成且已验证的改动**（精确文件路径 + 验证命令结果）
   - **不可破坏的关键约束 / 决策**
   - **下一步行动清单**（精确到目标文件，让新会话开局直奔主题）
4. 告知用户直接执行 `/compact` 或新开会话（新会话将在启动时自动加载 `.token-saver/handoff.md`）。

## 查看执行证明与跨项目实战调优报告

```bash
# 查看当前项目实时水位、缓存命中率、空转与省量
python3 .agents/skills/token-saver/scripts/engine.py status .

# 在任意目录查看本机全部已保护项目的全局总览
python3 /home/evan/tokens/token-saver/skills/token-saver/scripts/engine.py status --all

# 生成近 30 天跨项目实战统计、规则误报率体检与数据驱动调优建议
python3 /home/evan/tokens/token-saver/skills/token-saver/scripts/engine.py report --days 30
```
或直接查看本地项目 `.token-saver/activity.log` / `events.jsonl` 与全局 `~/.token-saver/telemetry.jsonl`。

## 自定义阈值（可选）

在项目根目录创建 `.token-saver/config.json`（或全局 `~/.token-saver/config.json`）可覆盖任意默认阈值（如 `step_checkpoint`、`context_hard_split_tokens`、`redundant_read_window_steps`、`polling_command_prefixes`、`handoff_refresh_steps`）。
