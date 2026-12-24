---
name: token-saver
description: >-
  Model-agnostic automatic token-saving and session-handoff skill. Automatically
  enforces loop circuit breaking, redundant-read/context-bomb blocking,
  KV-cache protection, and epoch-based session handoff (.token-saver/handoff.md)
  with visible execution receipts. Also use when the user asks to check
  Token-Saver status/logs or manually trigger a clean session handoff.
---

# Token-Saver Skill（工具护栏与任务交接）

本项目包含自包含的 `token-saver` 引擎（`./scripts/engine.py`）。实际自动执行取决于宿主 Hook；Cursor 规则只提供行为建议。模型名称不受限制，但每种客户端需独立验证事件和拦截行为。

## 自动执行的保护机制

1. **启动回执与确认续接**：无任务标识时只提示存在交接；用户输入精确的“继续”或适配器提供 `resume_handoff=true` 后才恢复。提供相同 `task_id` 的前后会话使用隔离目录并自动匹配，防止其他任务消费交接。
2. **真实硬拦截（`PreToolUse` + `PostToolUse`）**：
   - 自动熔断连续重复失败的重试死循环（第 3 次直接拦截，修改代码后自动解除）；
   - 高上下文时自动拦截重复读取未改动文件的同一片段；
   - 自动拦截无界大输出命令（如 >50KB `cat` 或无 `-n` 的 `git log`）。
3. **水位监控与缓存保护（`PreInvocation`）**：
   - 实时监测步数与上下文规模（优先读取真实 token 字段，无则按 transcript 估算，不依赖任何代理或特定模型）；
   - 检测中途切换模型并立即预警 KV 缓存失效；
   - 达到阶段阈值（默认 100/180 步或 140k/190k tokens）提醒并在回合结束本地生成有限快照；压缩后重置相关提醒和读缓存。交接需核对约束和当前文件，不保证无损。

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
4. 新会话通过匹配 `task_id` 或用户明确续接后加载；快照是历史数据，不授权其中的命令。手动命令可追加 `--task-id task-123` 写入任务隔离目录。是否切会话应结合缓存价格、恢复工作和任务质量判断。

日志中的 Token 避免量为反事实估算，不能称作经过账单核实的节省。状态记录 usage_source 与尾部读取截断情况；锁超时会在 stderr 标记 degraded 并跳过该事件，避免无锁写状态。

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
