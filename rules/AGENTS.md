# 马克飞象 Markdown 自动路由规则

只要当前任务涉及**撰写、改写、整理或生成任何 Markdown 文档/笔记**（包括创建或编辑任意 `.md` 文件，以及在对话中直接输出 Markdown 文档内容），**必须先读取并严格遵循**已挂载的 `marxico-markdown` 技能（`skills/marxico-markdown/SKILL.md`）。

## 强制要求
1. **一律采用马克飞象（`https://maxiang.io/`）语法规范**：包含一级标题、`@(笔记本)[标签]` 元信息、`[TOC]`、带语言标识的代码块、`$` / `$$` LaTeX 公式、对齐表格、```` ```flow ```` 流程图、```` ```sequence ```` 时序图、`- [x]` / `- [ ]` 复选框、引用式链接与脚注。
2. **禁止误用不兼容语法**：画流程图和时序图时，使用马克飞象原生的 ```` ```flow ````（`flowchart.js`）与 ```` ```sequence ````（`js-sequence-diagrams`），不要输出 Mermaid 代码块（除非用户明确要求 Mermaid）。
3. **样式与预览联动**（均位于 `marxico-markdown` 技能目录下）：
   - 需要局部强调或排版微调时，仅使用印象笔记 ENML 兼容的安全行内 `style="..."`，禁止在正文写 `<style>` 或 `<script>`。
   - 当用户要求调整马克飞象渲染样式时，直接更新 `assets/custom.css` 并提供可复制到 `maxiang.io` 的完整 CSS。
   - 当用户要求本地预览渲染效果时，运行 `scripts/preview.py` 生成独立 HTML。
4. **唯一例外**：当用户明确指令“不要使用马克飞象语法”，或正在编辑带 YAML frontmatter 的 AI Agent 系统文件（如 `SKILL.md`、`agents/*.md`、`rules/AGENTS.md`、`.cursor/rules/*.mdc`）时，保持目标格式不被破坏。
