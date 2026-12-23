# AI Skills（跨客户端 AI Agent 技能与插件库）

个人与团队通用的跨客户端 **AI Agent Skills / Plugins** 仓库，统一收口 **28 个精选技能**（含 **自动省费与无损会话交接 `token-saver`**、**马克飞象 `marxico-markdown`** 与 **标准化容器部署 `docker-deploy-standard`**），一套仓库原生兼容：

- **Antigravity**（原生插件 `plugin.json` + 生命周期 `hooks.json` + 自动路由规则 `rules/AGENTS.md`）
- **OpenAI Codex / Codex CLI**（`~/.codex/skills/` + `~/.codex/AGENTS.md` 或项目级 `.agents/skills/` + `AGENTS.md`）
- **Claude Code**（`.claude-plugin/plugin.json` / `~/.claude/skills/` + `~/.claude/settings.json` Hooks + `CLAUDE.md`）
- **Cursor**（`.cursor/skills/` + `.cursor/rules/*.mdc`）
- **Gemini CLI**（`gemini-extension.json` + `GEMINI.md` + `skills/`）
- **通用开放 Agent Skills 生态**（`npx skills add mtl-123/ai-skills`）

---

## 一、仓库结构调整说明

### 调整前 vs 调整后

| 维度 | 调整前 | 调整后 |
| :--- | :--- | :--- |
| **技能目录** | 25 个技能平铺在仓库根目录，缺少统一边界 | 全部 28 个技能统一收口到标准目录 `skills/<skill-name>/`，与开放 Agent Skills 规范完全对齐 |
| **跨客户端清单** | 无插件清单，无法被主流客户端一键识别 | 新增 `plugin.json`、`hooks.json`（Antigravity）、`.claude-plugin/plugin.json`（Claude Code）、`gemini-extension.json`（Gemini CLI）、`.cursor/rules/`（Cursor） |
| **自动调用规则** | 无自动路由规则 | 新增 `rules/AGENTS.md`、`AGENTS.md`、`GEMINI.md`、`.cursor/rules/*.mdc`，支持写 Markdown 自动触发马克飞象语法、对话自动开启 Token-Saver 省费护栏 |
| **安装与卸载** | 需手工逐个复制文件夹 | 新增幂等脚本 `install.sh`，支持按客户端、按技能名、按分组安装，并无损卸载托管规则块与 Hooks |
| **文档与元信息** | 无 `README.md` 与 `LICENSE` | 补齐完整中文使用说明、分类目录与 `MIT LICENSE`，并同步更新 `.skills-manager/skills/*.json` 路径 |
| **核心自研技能** | 25 个技能 | 新增 `marxico-markdown`、`docker-deploy-standard` 与 `token-saver`（自动省费与无损会话交接插件） |

### 调整后的目录树

```text
ai-skills/
├── README.md                                  # 本使用说明与全量技能索引
├── LICENSE                                    # MIT 开源协议
├── .gitignore                                 # 忽略临时文件与本地预览 HTML
├── install.sh                                 # 跨客户端幂等安装/卸载脚本
├── plugin.json                                # Antigravity 原生插件清单
├── hooks.json                                 # Antigravity 生命周期 Hook（Token-Saver 自动生效）
├── gemini-extension.json                      # Gemini CLI 扩展清单
├── .claude-plugin/
│   └── plugin.json                            # Claude Code 插件清单
├── rules/
│   └── AGENTS.md                              # Antigravity 自动路由规则
├── AGENTS.md                                  # Codex / Codex CLI / 通用 Agent 路由规则
├── GEMINI.md                                  # Gemini CLI 路由规则
├── .cursor/
│   └── rules/
│       ├── marxico-markdown.mdc               # Cursor 马克飞象 alwaysApply 规则
│       └── token-saver.mdc                    # Cursor Token-Saver alwaysApply 规则
├── assets/
│   └── logo.svg                               # 插件集图标
├── .skills-manager/                           # Skills Manager 同步元数据（已对齐 skills/<name> 路径）
└── skills/                                    # 统一开放 Agent Skills 目录（共 28 个）
    ├── marxico-markdown/                      # ✨ 马克飞象 Markdown 语法 + custom.css + preview.py
    ├── token-saver/                           # ✨ 模型无关自动省费、死循环熔断、无损会话交接与跨项目调优
    ├── writing-guidelines/
    ├── archify/
    ├── agent-reach/
    ├── find-skills/
    ├── codebase-dead-file-audit/
    ├── docker-bind-mount-migration/
    ├── docker-deploy-standard/                # ✨ 标准化容器部署与 CI/CD 交付模板
    ├── docker-release-verify/
    ├── legacy-test-suite-revival/
    ├── remote-code-sync/
    ├── remote-host-recon/
    ├── deploy-to-vercel/
    ├── vercel-cli-with-tokens/
    ├── vercel-composition-patterns/
    ├── vercel-optimize/
    ├── vercel-react-best-practices/
    ├── vercel-react-native-skills/
    ├── vercel-react-view-transitions/
    ├── web-design-guidelines/
    ├── wecomcli-contact/
    ├── wecomcli-doc/
    ├── wecomcli-meeting/
    ├── wecomcli-msg/
    ├── wecomcli-schedule/
    ├── wecomcli-smartsheet/
    └── wecomcli-todo/
```

---

## 二、快速安装与使用指南

先拉取仓库：

```bash
git clone https://github.com/mtl-123/ai-skills.git
cd ai-skills
```

查看全部可用技能与分组：

```bash
./install.sh --list
```

### 1. Antigravity

```bash
# 方式 A：安装全部 28 个技能（作为一个全局插件 ai-skills，自动启用含 Token-Saver 钩子）
./install.sh --target antigravity

# 方式 B：只单独安装某个带自动规则/钩子的独立插件
./install.sh --target antigravity --skill token-saver
./install.sh --target antigravity --skill marxico-markdown

# 方式 C：仅安装到某个项目仓库（提交到 Git 供团队共享）
./install.sh --target antigravity --scope project --project /path/to/your-repo
```

> **提示**：如果你同时安装了 `ai-skills` 与独立的 `marxico-markdown` 两个插件，建议只保留其中一个以免 `marxico-markdown` 技能重复展示。

### 2. OpenAI Codex / Codex CLI

```bash
# 全局安装全部技能 + 自动路由规则（写入 ~/.codex/skills/ 与 ~/.codex/AGENTS.md）
./install.sh --target codex

# 只安装马克飞象（安装后 Codex 写 Markdown 即自动调用）
./install.sh --target codex --skill marxico-markdown

# 按分组安装（例如仅安装企业微信 CLI 套件或运维技能）
./install.sh --target codex --group wecom
./install.sh --target codex --group devops

# 安装到指定项目（写入 <repo>/.agents/skills/ 与 <repo>/AGENTS.md）
./install.sh --target codex --scope project --project /path/to/your-repo
```

### 3. Claude Code

```bash
# 方式 A：安装到全局（~/.claude/skills/ + ~/.claude/CLAUDE.md）
./install.sh --target claude

# 方式 B：安装到指定项目（.claude/skills/ + CLAUDE.md）
./install.sh --target claude --scope project --project /path/to/your-repo

# 方式 C：直接以插件目录启动 Claude Code（无需复制）
claude --plugin-dir /path/to/ai-skills
```

### 4. Cursor

```bash
# 全局安装（~/.cursor/skills/ + ~/.cursor/rules/marxico-markdown.mdc）
./install.sh --target cursor

# 项目级安装（.cursor/skills/ + .cursor/rules/marxico-markdown.mdc）
./install.sh --target cursor --scope project --project /path/to/your-repo
```

### 5. Gemini CLI

```bash
# 方式 A：通过安装脚本（~/.gemini/skills/ + ~/.gemini/GEMINI.md）
./install.sh --target gemini

# 方式 B：通过 Gemini CLI 原生扩展命令直接从 GitHub 安装
gemini extensions install https://github.com/mtl-123/ai-skills
```

### 6. 通用 Agent Skills / 一键全端安装

```bash
# 同时安装到 Antigravity + Codex + Claude Code + Cursor + Gemini CLI
./install.sh --target all

# 按开放标准安装到 .agents/skills/ + AGENTS.md
./install.sh --target agents --scope project --project /path/to/your-repo

# 使用社区 skills CLI（支持 20+ AI Agent）
npx skills add mtl-123/ai-skills
# 或只安装单个技能：
npx skills add mtl-123/ai-skills --skill marxico-markdown
```

### 7. 可选参数与干净卸载

- **仅装技能、不写入自动路由规则**：追加 `--no-rules`（例如 `./install.sh --target codex --no-rules`）。
- **无损卸载**：追加 `--uninstall`，只会删除对应技能目录以及 `<!-- marxico-markdown:start --> ... <!-- marxico-markdown:end -->` 托管块，**绝不影响你自己在 `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` 中写的其他规则**：
  ```bash
  ./install.sh --target codex --skill marxico-markdown --uninstall
  ./install.sh --target all --uninstall
  ```

---

## 三、全部 28 个技能分类总览

### 1. 文档写作与排版（`--group docs`，2 个）

| 技能名称 | 路径 | 功能说明 |
| :--- | :--- | :--- |
| `marxico-markdown` | `skills/marxico-markdown` | **马克飞象（maxiang.io）Markdown 全规范**：自动调用、`@(笔记本)[标签]`、`[TOC]`、LaTeX、`flow` 流程图、`sequence` 时序图、ENML 安全行内样式、配套 `custom.css` 与本地 HTML 预览脚本 |
| `writing-guidelines` | `skills/writing-guidelines` | 技术文档与文案风格、语气与可读性审计 |

### 2. 架构可视化与检索（`--group diagram`，3 个）

| 技能名称 | 路径 | 功能说明 |
| :--- | :--- | :--- |
| `archify` | `skills/archify` | 生成高质量且可视觉校验的架构图、流程图、时序图、数据流与状态机图 |
| `agent-reach` | `skills/agent-reach` | 网页、搜索、社媒、视频与技术资讯的多渠道检索策略 |
| `find-skills` | `skills/find-skills` | 帮助检索并安装开放生态中的 Agent Skills |

### 3. 运维部署与工程治理（`--group devops`，8 个）

| 技能名称 | 路径 | 功能说明 |
| :--- | :--- | :--- |
| `token-saver` | `skills/token-saver` | **模型无关自动省费与无损会话交接插件**：免代理、零依赖、不影响输入/输出/KV 缓存；内置 5 个生命周期 Hook（死循环熔断、短期重复读拦截含二次放行、大输出防护、KV 缓存骤降监测、高水位自动保鲜交接与新会话条件接力）及跨项目 `status --all` / `report` 调优报告 |
| `codebase-dead-file-audit` | `skills/codebase-dead-file-audit` | 代码库无用/死文件审计，并通过构建与测试闭环验证存废 |
| `docker-bind-mount-migration` | `skills/docker-bind-mount-migration` | 运行中容器 bind mount 数据目录的零丢失、保权限安全迁移 |
| `docker-deploy-standard` | `skills/docker-deploy-standard` | **标准化容器部署与 CI/CD 交付模板**：内置/外接库双模式 Compose、`init.sh`、宿主机 `./data/` 持久化、Nginx 反代、Schema 迁移与 Tag 发布流水线 |
| `docker-release-verify` | `skills/docker-release-verify` | Docker 镜像构建防缓存污染、回滚点留存与生产产物一致性校验 |
| `legacy-test-suite-revival` | `skills/legacy-test-suite-revival` | 遗留损坏测试套件修复与空库可重复执行的 E2E 闭环建设 |
| `remote-code-sync` | `skills/remote-code-sync` | 本地代码同步到远程 Linux 主机并执行远程编译与测试验证 |
| `remote-host-recon` | `skills/remote-host-recon` | SSH 登录远程 Linux 主机产出资源、进程与工具链环境勘察报告 |

### 4. 前端、React 与 Vercel 生态（`--group frontend`，8 个）

| 技能名称 | 路径 | 功能说明 |
| :--- | :--- | :--- |
| `deploy-to-vercel` | `skills/deploy-to-vercel` | 将 Web 应用与站点部署到 Vercel |
| `vercel-cli-with-tokens` | `skills/vercel-cli-with-tokens` | 基于 Token 认证的无交互 Vercel CLI 管理与部署 |
| `vercel-composition-patterns` | `skills/vercel-composition-patterns` | 可扩展的 React 组件组合设计模式 |
| `vercel-optimize` | `skills/vercel-optimize` | Vercel 部署项目的成本与性能调优 |
| `vercel-react-best-practices` | `skills/vercel-react-best-practices` | Vercel 工程团队 React / Next.js 性能优化最佳实践 |
| `vercel-react-native-skills` | `skills/vercel-react-native-skills` | React Native 与 Expo 性能、列表与原生交互最佳实践 |
| `vercel-react-view-transitions` | `skills/vercel-react-view-transitions` | React View Transition API 平滑过渡动画实现指南 |
| `web-design-guidelines` | `skills/web-design-guidelines` | Web UI 设计规范与无障碍合规审查 |

### 5. 企业微信 CLI 套件（`--group wecom`，7 个）

| 技能名称 | 路径 | 功能说明 |
| :--- | :--- | :--- |
| `wecomcli-contact` | `skills/wecomcli-contact` | 通讯录可见成员查询与姓名/别名本地筛选 |
| `wecomcli-doc` | `skills/wecomcli-doc` | 企业微信文档、在线表格、智能表格与智能文档创建/读写/导出 |
| `wecomcli-meeting` | `skills/wecomcli-meeting` | 预约会议创建、列表查询、详情查看、取消与成员更新 |
| `wecomcli-msg` | `skills/wecomcli-msg` | 会话列表、聊天记录与多媒体拉取及文本消息发送 |
| `wecomcli-schedule` | `skills/wecomcli-schedule` | 日程查询、空闲时间检查、创建、更新与提醒管理 |
| `wecomcli-smartsheet` | `skills/wecomcli-smartsheet` | 智能表格子表、字段定义与记录增删改查 |
| `wecomcli-todo` | `skills/wecomcli-todo` | 待办查询、创建、更新、指派与进度变更 |

---

## 四、`marxico-markdown` 专属样式与本地预览

### 1. 一次性同步样式到 `maxiang.io`

打开 `https://maxiang.io/` →「**设置 → 样式**」：

| 设置项 | 推荐值 |
| :--- | :--- |
| 代码高亮 | `Dark` |
| 显示代码块行号 | 按需勾选 |
| LaTeX 输出格式 | `PNG` |
| 字号 | `16` |
| 文档字体 | `"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", Arial, sans-serif` |
| 编辑器字体 | `"JetBrains Mono", "Fira Code", "Courier New", monospace` |
| 自定义渲染CSS | 完整复制 `skills/marxico-markdown/assets/custom.css` |

### 2. 本地生成预览 HTML（无需安装第三方依赖）

```bash
python3 skills/marxico-markdown/scripts/preview.py <你的文档.md> --line-numbers
```

会在同目录生成 `<你的文档>.marxico-preview.html`，浏览器打开即可查看套用 `custom.css`、Dark 代码高亮、KaTeX 数学公式、`flow` 流程图与 `sequence` 时序图后的效果，顶部工具条还支持一键复制自定义 CSS 和打印导出 PDF。

---

## 五、`docker-deploy-standard` 单独安装与使用方法

### 1. 单独安装该技能

```bash
# 方式 A：通过本仓库 install.sh 仅安装 docker-deploy-standard（不装其他技能）
./install.sh --target antigravity --skill docker-deploy-standard   # Antigravity
./install.sh --target codex --skill docker-deploy-standard         # Codex CLI
./install.sh --target claude --skill docker-deploy-standard        # Claude Code
./install.sh --target cursor --skill docker-deploy-standard        # Cursor

# 方式 B：使用社区 skills CLI 直接从 GitHub 安装单个技能
npx skills add mtl-123/ai-skills --skill docker-deploy-standard
```

### 2. 在新项目中使用

1. 安装后，在新项目根目录向 AI 助手发起指令：
   > “按 `docker-deploy-standard` 标准给我搭建这个项目的部署和 CI/CD 结构”
2. Agent 会自动读取 `skills/docker-deploy-standard/SKILL.md` 与 `templates/`，按项目名、数据库名、端口与镜像仓库替换占位符，自动生成：
   - `deploy/`（模式 A 内置库 4 容器 `docker-compose.yml`、模式 B 外接库 2 容器 `docker-compose.external.yml`、`init.sh`、`.env.example`、`config/`）
   - `.gitea/workflows/ci.yml` 与 `scripts/ci-release.sh`（Git Tag 驱动镜像推送与不含源码的纯部署包发布）
3. 在服务器解压部署包后，只需执行 `./init.sh internal`（或 `external`）→ 补全 `.env` 的 `VERSION` 与 `PUBLIC_BASE_URL` → `docker-compose up -d --wait` 即可完成上线。

---

## 六、`token-saver` 自动省费插件安装、验证与跨项目调优

> 完整图文与全参数手册（含流程图、时序图、24 项配置表与离线安装指南）见：[skills/token-saver/docs/Token-Saver-使用说明文档.marxico.md](skills/token-saver/docs/Token-Saver-使用说明文档.marxico.md)。

### 1. 单独安装（装完即自动运行，无需手动调用）

```bash
# Antigravity（推荐 · 自动安装 plugin.json + 5 个生命周期 hooks.json + 常驻规则）
./install.sh --target antigravity --skill token-saver

# Claude Code（自动写入 ~/.claude/settings.json 生命周期 Hook + CLAUDE.md 规则）
./install.sh --target claude --skill token-saver

# Cursor / Codex / 全端一键安装
./install.sh --target cursor --skill token-saver
./install.sh --target all --skill token-saver

# 仅安装到指定项目（提交到 Git 供全团队生效）
./install.sh --target antigravity --scope project --project /path/to/your-repo --skill token-saver
```

### 2. 核心原则与自动机制

- **四条零损耗红线**：不限制任何模型、不改写用户输入、不限制模型输出、不破坏 KV 缓存前缀（所有用户提醒均使用 `systemMessage: ""`，模型 0 额外输入）。
- **自动执行 5 件事**：
  1. **新会话启动回执 & 条件接力**（`SessionStart`）：自动显示启用横幅；若有未消费的 `.token-saver/handoff.md`，仅在续接场景参考，新开无关任务完全忽略；
  2. **真实硬拦截**（`PreToolUse`）：非轮询失败死循环第 3 次自动熔断（改码或执行任意不同成功命令即解除）、近 12 步未改动文件重复读拦截（模型坚持二次自动放行）、裸 `cat >50KB` 与无界 `git log` 拦截；
  3. **零干扰实时观测**（`PreInvocation`）：基于真实 `transcript.jsonl` 精确读取 `input + cache_read` 上下文、监测 KV 缓存骤降（<30%）与 >200k 长上下文空转连击；
  4. **高水位自动保鲜交接**（`Stop`）：超过 180 步或 190k tokens 自动兜底 1 次写入 `.token-saver/handoff.md`（继续跑 +40 步自动刷新），并按新会话真实上下文差值核算节省的百万级 Tokens；
  5. **生产级并发与无污染**：`fcntl.flock` 文件锁 + PID 原子写（通过 8 路并发压测），自动写入本地 `.git/info/exclude` 不脏 `git status`，日志自动轮转不胀盘。

### 3. 查看实时证明与跨项目实战调优报告

```bash
ENGINE=~/.gemini/config/plugins/token-saver/skills/token-saver/scripts/engine.py

# 查看当前项目实时水位、缓存命中率与省量
python3 "$ENGINE" status .

# 在任意目录查看本机全部已保护项目的全局看板
python3 "$ENGINE" status --all

# 查看近 30 天跨项目实战统计、规则误报（绕过率）体检与数据驱动调优建议
python3 "$ENGINE" report --days 30
```

---

## 七、后续维护与新增技能规范

新增技能时，只需：
1. 在 `skills/<new-skill-name>/` 下创建 `SKILL.md`（包含 `name` 与 `description` YAML frontmatter），附属脚本/资源放同级 `scripts/`、`assets/`、`references/`。
2. 在 `install.sh` 的 `group_skills()` 和本 `README.md` 索引中登记分组。
3. 重新运行 `./install.sh --target <client>` 即可将新技能同步到本机对应客户端。

## License

MIT
