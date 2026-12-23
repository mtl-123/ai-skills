# Token-Saver 离线安装与完整使用说明文档

@(技术文档)[Token-Saver|LLM成本优化|离线部署|Agent技能]

**Token-Saver** 是一套面向 Coding Agent（Antigravity / Claude Code / Cursor 等）的**模型无关、零外部依赖、免手动调用**自动省费与无损会话交接插件（已收录于 [ai-skills][2] 跨客户端技能库）。本文档涵盖在线/离线部署、自动生效验证、核心保护原理、全量配置参数、跨项目数据调优及常见排查。

---

[TOC]

## 一、背景与核心设计原则

在高频使用 AI 编程助手的真实账单中，成本并非由“请求次数多”主导，而是由三个乘数共同放大：

$$
\text{单会话总成本} \propto \text{会话步数} \times \text{平均上下文规模} \times \text{模型单价}
$$

- **超长会话失控（主因）**：少数超过 300–500 步不收口的会话，每步重读数十万历史上下文，往往吃掉总账单的 60%–70%。
- **高上下文空转（放大器）**：在超过 200k tokens 的上下文中连续执行微小读文件、盲目重试或无界大日志输出。
- **中途换模型击穿 KV 缓存（放大器）**：大上下文会话中途切换模型会直接使 95%+ 的提示词前缀缓存失效，导致整段历史重新按全价计费。

<div style="padding: 10px 14px; margin: 12px 0; background: #fff8eb; border-left: 4px solid #d97706; border-radius: 4px; color: #78350f;">
  <strong>四条硬性设计红线（严守不降效果）：</strong><br/>
  1. <strong>绝不篡改用户输入</strong>：不截断、不滑动压缩历史消息；<br/>
  2. <strong>绝不限制模型输出</strong>：不压低输出长度，不打断推理过程；<br/>
  3. <strong>绝不破坏 KV 缓存前缀</strong>：所有面向用户的提示均采用 <code>systemMessage: ""</code>，模型 0 额外输入；<br/>
  4. <strong>不限制任何模型</strong>：兼容 Claude、GPT、Gemini、DeepSeek、Qwen 及任意本地/私有模型，无需网关或代理。
</div>

### 客户端支持矩阵

| 客户端 / 工具 | 自动加载机制 | 硬拦截（死循环/大输出） | 自动交接与接力 | 零依赖离线运行 |
| :--- | :--- | :---: | :---: | :---: |
| **Antigravity** | 全局插件或 `.agents/hooks.json` + `rules/` | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">完整支持</span> | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">完整支持</span> | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">支持</span> |
| **Claude Code** | `.claude/settings.json` Hooks | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">完整支持</span> | 提示注入支持 | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">支持</span> |
| **Cursor / Windsurf / Cline** | `.cursor/rules/token-saver.mdc` 常驻规则 | 规则软约束 | 手动读 `handoff.md` | <span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">支持</span> |

---

## 二、核心原理与自动闭环流程

Token-Saver 通过宿主原生的 5 个生命周期 Hook 挂载零依赖 Python 引擎 `engine.py`，在不引入任何网络代理单点故障的前提下，完成**实时硬拦截、零干扰观测、阶段自动交接、新会话条件接力**与**跨项目数据统计**[^failopen]。

### 1. 工具调用与回合保护决策流

```flow
st=>start: 模型发起工具调用或回合事件
pre=>operation: PreToolUse 实时检测
poll=>condition: 属于轮询白名单命令？
fail=>condition: 同一失败命令连错>=2次且无修复？
reread=>condition: 近12步重复读未改动文件？
insist=>condition: 模型坚持二次重试？
bomb=>condition: 裸cat>50KB或无界git log？
deny=>operation: 返回deny熔断并记录省量
allow=>operation: 放行执行并记录PostToolUse
stop=>operation: Stop汇总遥测与高水位兜底写handoff
e=>end: 零干扰完成本轮

st->pre->poll
poll(yes)->allow->stop->e
poll(no)->fail
fail(yes)->deny->stop
fail(no)->reread
reread(yes)->insist
insist(yes)->allow
insist(no)->deny
reread(no)->bomb
bomb(yes)->deny
bomb(no)->allow
```

### 2. 高水位无损交接与新会话自动接力时序

```sequence
Title: 高水位自动保鲜交接与新会话条件接力流程
User->Agent: 在旧会话持续开发（达到 180 步或 190k tokens）
Agent->Hook: PreInvocation (invocationNum=0)
Hook-->User: 纯前端提示水位已高（systemMessage为空，0打扰模型）
Agent->Agent: 正常完成当前原子开发与验证
Agent->Hook: Stop (准备结束本轮)
Note right of Hook: 检查 .token-saver/handoff.md 是否缺失或超40步陈旧
Hook-->Agent: decision=continue（仅兜底1次，绝不循环）
Agent->Hook: 写入精炼交接 .token-saver/handoff.md (<=100行)
Hook-->User: 提示可点击「新建对话」或执行 /compact
User->Agent: 在同窗口点击「新建对话」
Agent->Hook: SessionStart
Note right of Hook: 条件注入 handoff.md 并标记已消费；新无关任务自动忽略
Hook-->User: 显示「已自动接力 handoff.md，上下文归零重启」
Agent->User: 从 ~5k 上下文满血继续，Stop自动核算真实节省 Tokens
```

### 3. 五大生命周期 Hook 职责一览

| Hook 事件 | 触发时机 | 自动执行的动作 | 是否占用模型输入 |
| :--- | :--- | :--- | :---: |
| `SessionStart` | 新建会话启动第 0 秒 | 渲染启用横幅；若存在未消费的 `.token-saver/handoff.md` 则以**条件措辞**自动接力并标记已消费 | 无交接时 **0 tokens**；有交接时仅 ~500 tokens |
| `PreToolUse` | 每次工具调用前 | ① 非轮询失败死循环熔断；② 近 12 步内未改动文件重复读拦截（二次坚持自动放行）；③ 无界大输出命令拦截 | 放行时 **0 tokens** |
| `PostToolUse` | 每次工具调用后 | 记录工具报错、成功编辑或**任意不同成功 Shell 命令**清空失败计数、更新文件 `mtime` 缓存、统计高上下文探索与子代理委派次数 | **0 tokens** |
| `PreInvocation` | 每次模型调用前 | 读取真实 `transcript.jsonl` 精确上下文（`input + cache_read`）；监测 KV 缓存骤降（<30%）、>200k 空转连击、中途换模型与 `/compact` 瘦身重置 | **0 tokens**（`systemMessage: ""`，纯前端横幅） |
| `Stop` | 每轮对话结束时 | 落盘本地与全局遥测（`~/.token-saver/telemetry.jsonl`）；核算无感交接真实省量；超 180 步 / 190k 且缺少新鲜交接时兜底 1 次写盘 | 正常结束 **0 tokens** |

---

## 三、离线包结构与运行环境要求

### 1. 环境要求
- **操作系统**：Linux / macOS（完整支持 `fcntl.flock` 并发文件锁）；Windows 也可运行（自动降级跳过 POSIX 锁）。
- **Python 版本**：`Python 3.10+`（仅使用 Python 标准库，**零 `pip install`，零联网请求**）。
- **磁盘空间**：离线包不足 100 KB；运行日志内置自动轮转上限（单项目 `activity.log` 512 KB、`events.jsonl` 2 MB，全局 `telemetry.jsonl` 10 MB）。

### 2. 离线包目录清单

```text
token-saver-v1.0.0-offline/
├── VERSION                          # 版本号标识
├── 使用说明文档.marxico.md           # 本文档（符合马克飞象规范，支持导入印象笔记）
├── install.sh                       # 离线一键安装/卸载脚本（支持全局复制、单项目安装、卸载）
├── verify_offline.sh                # 离线环境与安装后一键自检脚本
├── plugin.json                      # Antigravity 原生插件清单
├── hooks.json                       # 5 个生命周期 Hook 声明
├── rules/
│   └── AGENTS.md                    # 常驻省费与防膨胀规则（trigger: always_on）
├── skills/
│   └── token-saver/
│       ├── SKILL.md                 # 阶段交接与状态查账技能说明
│       └── scripts/
│           └── engine.py            # 自包含核心引擎（Hook + 遥测 + 状态/报告 CLI）
├── integrations/
│   └── cursor-token-saver.mdc       # Cursor / Windsurf / Cline 常驻规则模板
├── examples/
│   └── config.example.json          # 全量可选配置模板
└── tests/
    └── test_token_saver.py          # 离线端到端与 8 路并发压测套件
```

### 3. 离线传输与完整性校验

将离线包（`.tar.gz` 或 `.zip`）与 `SHA256SUMS.txt` 拷贝到目标离线机器后，先校验完整性再解压：

```bash
# 1. 校验压缩包完整性（输出 OK 即无篡改、无损传输）
sha256sum -c SHA256SUMS.txt

# 2. 解压（二选一）
tar -xzf token-saver-v1.0.0-offline.tar.gz
# 或：unzip token-saver-v1.0.0-offline.zip

cd token-saver-v1.0.0-offline
```

---

## 四、安装与卸载指南（在线 / 离线全覆盖）

### 方式 0：通过 GitHub `ai-skills` 仓库在线安装（推荐 · 支持多客户端）

```bash
git clone https://github.com/mtl-123/ai-skills.git
cd ai-skills

# Antigravity：单独安装为全局插件（含 5 个自动 Hook + 常驻规则）
./install.sh --target antigravity --skill token-saver

# Claude Code / Cursor / Codex / 全端一键安装
./install.sh --target claude --skill token-saver
./install.sh --target cursor --skill token-saver
./install.sh --target all --skill token-saver

# 仅安装到指定项目（可随 Git 仓库分发）
./install.sh --target antigravity --scope project --project /path/to/your-project --skill token-saver
```

也可直接通过开放生态 CLI 安装技能目录：`npx skills add mtl-123/ai-skills --skill token-saver`（如需自动生命周期 Hook，建议优先使用上方 `./install.sh`）。

### 方式 A：离线包全局安装到本机 Antigravity（推荐 · 无网环境）

离线安装模式下，`--global` 默认采用**完整复制**到 `~/.gemini/config/plugins/token-saver`，安装完成后即可删除临时解压目录，不影响插件运行：

```bash
bash install.sh --global
```

> **提示：** 若你是插件开发者、希望修改源码实时生效，可改用软链模式：`bash install.sh --global --link`。

安装完成后，本机**任意项目**在 Antigravity 中开新对话都会自动生效；且引擎首次在某个 Git 仓库写入 `.token-saver/` 时，会自动将其加入该仓库本地的 `.git/info/exclude`，**绝不污染团队项目的 `git status`**[^gitexclude]。

### 方式 B：单项目自包含安装（适合随 Git 仓库分发给全团队）

将 Token-Saver 完整安装进指定项目根目录，同时适配 Antigravity、Claude Code 和 Cursor：

```bash
bash install.sh /path/to/your-project
```

该命令会自动写入：
- `<project>/.agents/hooks.json`、`<project>/.agents/rules/token-saver.md`、`<project>/.agents/skills/token-saver/`（Antigravity 自动发现）
- `<project>/.claude/settings.json`（智能合并，不覆盖项目已有 Hooks）
- `<project>/.cursor/rules/token-saver.mdc`（Cursor `alwaysApply` 规则）
- `<project>/.gitignore`（自动追加 `.token-saver/`）

如需跳过 Claude Code 或 Cursor 集成，可附加参数：

```bash
bash install.sh /path/to/your-project --no-claude --no-cursor
```

### 方式 C：安装后离线一键自检

无需联网，运行随包附带的 `verify_offline.sh`，自动检查 Python 版本、文件完整性并跑通全部端到端与 8 路并发压测：

```bash
bash verify_offline.sh
```

看到 `ALL OFFLINE CHECKS PASSED` 即证明本机环境 100% 就绪。

### 卸载方法

```bash
# 在线仓库方式卸载
./install.sh --target antigravity --skill token-saver --uninstall
./install.sh --target all --skill token-saver --uninstall

# 离线包方式卸载全局插件
bash install.sh --uninstall --global

# 离线包方式卸载指定项目的本地安装（保留运行日志，如需彻底清空可手动删除 .token-saver/）
bash install.sh --uninstall /path/to/your-project
```

---

## 五、如何确认“的确自动生效了”（4 重执行证明）

安装后**无需手动调用任何命令或斜杠指令**，你可以通过以下 4 种方式直接验证执行事实：

1. **新会话启动横幅**：在任意项目点击「新建对话」，开局界面会自动内联显示：
   > 🛡️ **Token-Saver 已自动生效**（兼容任意模型 · 不影响输入/输出/缓存 · 日志见 `.token-saver/activity.log`）
2. **拦截与高水位内联提示**：当发生死循环熔断、短期重复读拦截、大输出炸弹拦截、KV 缓存骤降、>200k 空转连击或阶段收口时，对话界面直接弹出对应提示横幅。
3. **项目本地账本**：每个运行过对话的项目下自动维护 `.token-saver/activity.log`（可读流水）、`.token-saver/status.json`（汇总指标）和 `.token-saver/events.jsonl`（结构化事件）。
4. **随时一条命令查账（CLI 速查）**：

```bash
# 简写变量（全局安装路径；单项目安装时改为 ./.agents/skills/token-saver/scripts/engine.py）
ENGINE=~/.gemini/config/plugins/token-saver/skills/token-saver/scripts/engine.py

# 1. 查看当前项目实时水位、缓存命中率、拦截与交接省量
python3 "$ENGINE" status .

# 2. 在任意目录查看本机所有已保护项目的全局实时看板
python3 "$ENGINE" status --all

# 3. 查看近 30 天跨项目实战统计、规则误报率体检与数据驱动调优建议
python3 "$ENGINE" report --days 30

# 4. 导出 JSON 格式报告（便于做周报或二次分析）
python3 "$ENGINE" report --days 14 --json

# 5. 手动生成当前项目的 git 锚定交接骨架
python3 "$ENGINE" handoff . "手动阶段收口"
```

---

## 六、日常最佳使用习惯（把省钱效果拉到最大）

Token-Saver 会自动把所有苦活累活做完，你只需配合 1 个最轻量的习惯，就能把 60%–70% 的超长会话账单直接打掉：

| 操作方式 | 何时使用 | 上下文变化 | 效果影响 |
| :--- | :--- | :--- | :--- |
| **同窗口点「新建对话」**（推荐） | 看到 `✂️ 阶段收口` 或 `💡 切换提醒`（通常在 180 步 / 190k 左右），或准备开启下一个独立功能/Bug | 瞬间从 ~200k–370k 降回 **~5k**，且 `SessionStart` 自动条件接力 `handoff.md` | **零损失**（去掉无关旧噪音，往往更专注） |
| **原会话输入 `/compact`** | 强依赖当前多轮连续微调、暂时不想切对话 | 压缩后大幅瘦身，`Token-Saver` 自动检测到上下文下降 >45% 后重置计数 | 几乎无损，但长远不如新建对话干净 |
| **什么都不做、直接新开无关任务** | 突然想在同一个项目问一个毫不相干的问题 | `SessionStart` 采用条件措辞，模型会自动忽略旧 `handoff.md`，绝不串台 | **零污染** |

> **注意：** 如需切换模型（例如从某高价模型切到另一款模型），**切忌**在 >80k 上下文的旧会话里直接切换——会直接击穿整段 KV 缓存。正确做法是等本轮收尾生成 `handoff.md` 后，新开对话再选目标模型。

---

## 七、全量配置参数说明（可选）

无需任何配置即可开箱使用。如需自定义阈值，按以下优先级读取配置（前者覆盖后者）：

1. 单项目覆盖：`<project>/.token-saver/config.json`
2. 项目插件内置：`<project>/.agents/skills/token-saver/config.json`
3. 本机全局覆盖：`~/.token-saver/config.json`
4. `engine.py` 内置默认值

### 参数明细表

| 参数名 | 默认值 | 说明 | 调优建议 |
| :--- | :---: | :--- | :--- |
| `enabled` | `true` | 总开关 | 临时关闭某项目保护可设为 `false` |
| `show_session_start_banner` | `true` | 新会话是否显示启动确认横幅 | 习惯后若想极致安静可设为 `false` |
| `show_intervention_banners` | `true` | 拦截/水位/缓存告警是否内联显示 | 推荐保持 `true` |
| `step_checkpoint` | `100` | 软水位步数提示线 | 长重构项目可放宽到 `120` |
| `step_hard_split` | `180` | 硬水位步数（触发 `Stop` 兜底写交接） | 想更早省钱可收到 `140` |
| `context_checkpoint_tokens` | `140000` | 软水位上下文阈值（tokens） | 建议保持 `120000–150000` |
| `context_hard_split_tokens` | `190000` | 硬水位上下文阈值（tokens） | 超过 200k 单价通常跃升，建议不高于 `190000` |
| `model_switch_min_steps` | `15` | 监测中途换模型的最小步数 | 避免开局换模型误报 |
| `model_switch_min_tokens` | `60000` | 监测中途换模型的最小上下文 | 低于 60k 换模型缓存损失较小 |
| `max_consecutive_failed_same_call` | `2` | 同一失败命令连错几次后熔断下一次 | `2` 表示第 3 次完全相同重试会被拦 |
| `max_consecutive_identical_call` | `4` | 6 步间隔内同一无错调用连刷几次熔断 | 防止无意义空转 |
| `block_redundant_read_min_steps` | `25` | 启用短期重复读拦截的最小步数 | 前 25 步低上下文不拦截 |
| `block_redundant_read_min_tokens` | `70000` | 启用短期重复读拦截的最小上下文 | 低上下文不拦截 |
| `redundant_read_window_steps` | `12` | 短期重复读判定窗口（步数） | 若 `report` 显示绕过率 ≥25%，调小至 `6` |
| `redundant_read_window_seconds` | `300` | 短期重复读判定窗口（秒） | 默认 5 分钟 |
| `context_bomb_file_bytes` | `50000` | 裸 `cat` 触发大输出拦截的文件体积 | 默认 50 KB（约 12.5k tokens） |
| `context_bomb_min_tokens` | `50000` | 触发大输出拦截的最小上下文 | >12k token 炸弹无论上下文大小都会拦 |
| `low_cache_min_tokens` | `50000` | 监测 KV 缓存骤降的最小上下文 | 小上下文忽略 |
| `low_cache_hit_ratio` | `0.30` | KV 缓存命中率告警下限（30%） | 正常会话通常 90%–99% |
| `idle_step_min_tokens` | `200000` | 空转检测的上下文下限 | 对应 200k 高费率台阶 |
| `idle_step_max_output_tokens` | `300` | 空转检测的单步输出上限 | 连续 3 步才提醒，过滤单次小编辑 |
| `idle_streak_alert_threshold` | `3` | 连续几步空转才弹提醒 | 默认 `3` 步 |
| `handoff_ttl_hours` | `48` | `handoff.md` 自动接力有效期（小时） | 超期不自动注入，防陈旧上下文 |
| `handoff_refresh_steps` | `40` | 写完交接后原会话又跑多少步自动刷新 | 保证交接文档始终保鲜 |
| `polling_command_prefixes` | 见模板 | 豁免死循环熔断的状态轮询命令前缀 | 可按需追加内部运维查询命令 |

### 配置示例（严格控费模式）

保存至 `~/.token-saver/config.json`（全局）或 `<project>/.token-saver/config.json`（单项目）：

```json
{
  "step_checkpoint": 80,
  "step_hard_split": 140,
  "context_checkpoint_tokens": 120000,
  "context_hard_split_tokens": 160000,
  "redundant_read_window_steps": 8,
  "handoff_refresh_steps": 30,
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
    "systemctl status"
  ]
}
```

---

## 八、跨项目数据收集与持续调优闭环

每次对话结束后，引擎自动将脱敏的量化指标追加到本地 `~/.token-saver/telemetry.jsonl`（**不记录任何源码或对话正文**），通过 `engine.py report --days 30` 驱动持续优化：

| 监测指标 | 统计含义 | 自动调优触发条件与建议 |
| :--- | :--- | :--- |
| **重复读绕过率** | `redundant_read_bypassed / redundant_read_blocked` | 绕过率 ≥25% 时，自动建议将 `redundant_read_window_steps` 从 `12` 降到 `6` |
| **平均 KV 缓存命中率** | 所有回合 `cache_read_tokens / total_prompt` 均值 | 低于 85% 时，自动标出缓存骤降与中途换模型次数以便定位诱因 |
| **平均切换水位** | 新会话接力时旧会话的 `old_tokens` 均值 | 均值 ≥220k 时，建议将 `context_hard_split_tokens` 下调至 `160000` |
| **高上下文子代理隔离率** | >100k 时 `subagent / (subagent + explore)` | 主会话探索 ≥10 次且子代理占比 <10% 时，提醒将多文件排查更多交给子代理 |
| **累计真实省量** | 硬拦截省量 + 无感交接切会话省量（按新会话前 30 步真实上下文差值累加） | 量化每个项目的实际 Token 节省收益 |

---

## 九、边界说明、稳定性保障与常见排查（FAQ）

### 1. 客观边界（透明告知）
- **不会替你强制关闭会话**：插件会在高水位自动写好并保鲜 `.token-saver/handoff.md`，但点击「新建对话」或输入 `/compact` 的最终决定权永远在你手里。
- **不会私自替你降级模型**：为了死守“不限制模型、不影响效果”，插件永远不会在后台篡改你选择的模型。

### 2. 生产级稳定性设计
- **并行安全**：采用 `fcntl.flock` 有界超时文件锁（0.4 秒防死锁）+ `PID` 独立临时文件原子 `os.replace`，通过 8 路并发子进程压测零丢状态。
- **零阻塞 Fail-Open**：所有 Hook 入口外层全量异常兜底，任何极端异常均立刻返回 `{}` 放行，绝不卡死或破坏 IDE 正常对话。
- **低延迟快读**：按 `transcript.jsonl` 的 `(size, mtime_ns)` 缓存跳过无变化读取，仅在文件更新时先读末尾 32 KB，单次 Hook 耗时通常 <15 ms。

### 3. 常见排查（FAQ）

1. **运行 `status .` 提示“尚未在本项目产生执行记录”？**
   - 检查终端当前目录是否是实际跑过对话的项目根目录；建议直接用 `python3 "$ENGINE" status --all` 一键查看本机全部已记录项目。
2. **装完后当前正在聊的旧会话没弹出启动横幅？**
   - `SessionStart` 仅在**新建对话**启动时触发；旧会话在下一轮工具调用或回合结束时就会自动开始记录并生效，无需重启软件。
3. **全局安装后，别的项目 `git status` 会不会多出 `.token-saver/`？**
   - 不会。引擎首次在 Git 仓库创建 `.token-saver/` 时会自动追加到该仓库本地的 `.git/info/exclude`；如果某旧目录是在升级前创建的，手动执行一次 `echo '.token-saver/' >> .git/info/exclude` 即可。
4. **某条自定义的内部轮询命令被当成失败死循环拦截了怎么办？**
   - 将该命令前缀加入到 `~/.token-saver/config.json` 的 `polling_command_prefixes` 数组中即可永久豁免。
5. **想临时重置某个项目的统计或清除未消费的交接文件？**
   - 直接删除该项目下的 `.token-saver/handoff.md`（取消自动接力）或整个 `.token-saver/` 目录即可，下次对话会自动重建。

---

## 十、离线部署验收清单

请在离线机器完成安装后逐项核对（如需勾选更新，请在 [马克飞象][1] 中修改原文）：

- [ ] 执行 `sha256sum -c SHA256SUMS.txt` 校验离线包完整性通过
- [ ] 执行 `bash verify_offline.sh` 输出 `ALL OFFLINE CHECKS PASSED`
- [ ] 完成 `bash install.sh --global`（或单项目 `bash install.sh <project>`）安装
- [ ] 在任意项目点击「新建对话」，确认界面出现 `🛡️ Token-Saver 已自动生效` 横幅
- [ ] 跑完 1 轮对话后执行 `status --all`，确认项目水位、步数与缓存命中率正常显示
- [ ] 使用 1–2 周后执行 `report --days 14`，按报告建议决定是否微调 `~/.token-saver/config.json`

---

[^failopen]: Antigravity 用户级与工作区级 Hook 默认采用 fail-open 策略：即使脚本异常或超时，也不会阻断正常开发流程。
[^gitexclude]: `.git/info/exclude` 是 Git 原生提供的本地专属忽略文件，不会出现在 `git diff` 中，也不会影响仓库内的 `.gitignore`。

[1]: https://maxiang.io/
[2]: https://github.com/mtl-123/ai-skills
