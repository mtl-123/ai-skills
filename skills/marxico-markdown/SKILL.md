---
name: marxico-markdown
description: >-
  Write, format, style, and locally preview Markdown documents using Marxico
  (马克飞象, https://maxiang.io/) syntax for Evernote/印象笔记, including
  notebook/tag headers, [TOC], LaTeX, flowchart.js (`flow`), js-sequence-diagrams
  (`sequence`), ENML-safe inline HTML styles, custom rendering CSS management,
  and local HTML preview generation.
---

# 马克飞象（Marxico）Markdown 完整规范

本技能用于确保所有撰写的 Markdown 文档与 `.md` 文件完全兼容 **马克飞象（`https://maxiang.io/`）** 与 **印象笔记（Evernote ENML）**，并与本技能目录内置的 `assets/custom.css` 样式体系及 `scripts/preview.py` 本地预览脚本保持联动。

---

## 一、标准文档骨架

新建或整理完整文档时，按以下结构组织：

```markdown
# 文档标题（必须作为首个标题，马克飞象自动提取为印象笔记标题）

@(笔记本名称)[标签1|标签2|标签3]

简短导语：一句话说明文档背景、目的或核心结论。

---

[TOC]

## 一级正文章节

正文内容……
```

> **规则细节**
> - **笔记本与标签**：紧跟在一级标题后，格式为 `@(笔记本)[标签A|标签B]`；多个标签用 `|` 分隔，避免多余空格。若用户未指定笔记本和标签，根据主题合理推断简洁中文名称（如 `@(技术文档)[架构|笔记]`）。
> - **目录 `[TOC]`**：超过 2 个二级章节的文档自动在导语与分隔线 `---` 之后插入 `[TOC]`；极短便签（< 15 行且无多级标题）可省略。

---

## 二、马克飞象专属与核心语法速查

### 1. 基础排版
- **强调**：`**粗体**`、`*斜体*`、`~~删除线~~`、`` `行内代码` ``。
- **引用与提示块**：使用 `>`，推荐以 `> **提示：**`、`> **注意：**` 开头，与 `assets/custom.css` 的浅绿提示块样式自动匹配。
- **水平分割线**：使用 `---` 区分导语、正文与附录。

### 2. 代码块
必须显式标注语言标识（如 `python`、`go`、`typescript`、`bash`、`sql`、`json`、`yaml`），以匹配马克飞象 `Dark` 代码高亮主题：

````markdown
```python
def greet(name: str) -> str:
    return f"Hello, {name}"
```
````

### 3. LaTeX 数学公式
- 行内公式：使用单个美元符号包裹，例如 `$\Gamma(n) = (n-1)!\quad\forall n\in\mathbb{N}$`。
- 块级公式：使用双美元符号独立成段：

```markdown
$$
x = \dfrac{-b \pm \sqrt{b^2 - 4ac}}{2a}
$$
```

- 文本中若出现字面货币符号 `$` 且同段存在其他 `$`，注意避免误触公式解析（尽量写作 `USD`、`元` 或置于行内代码中）。

### 4. 表格（带对齐）
始终写明对齐标记（`:---` 左对齐、`---:` 右对齐、`:---:` 居中）：

```markdown
| 项目 | 数值 | 数量 |
| :--- | ---: | :---: |
| Computer | 1600 USD | 5 |
| Phone | 12 USD | 12 |
```

### 5. 流程图（`flow` / `flowchart.js` 语法）
**必须使用 ```` ```flow ````**（严禁误用 Mermaid `flowchart TD`）：

````markdown
```flow
st=>start: 开始
op=>operation: 执行处理
cond=>condition: 是否通过？
sub=>subroutine: 调用子流程
io=>inputoutput: 输出结果
e=>end: 结束

st->op->cond
cond(yes)->io->e
cond(no)->sub->op
```
````

可用节点类型：`start`、`end`、`operation`、`subroutine`、`condition`、`inputoutput`。条件分支必须使用 `cond(yes)->...` 与 `cond(no)->...`（可用 `cond(yes, right)->...` 调整方向）。

### 6. 时序图（`sequence` / `js-sequence-diagrams` 语法）
**必须使用 ```` ```sequence ````**（严禁误用 Mermaid `sequenceDiagram`）：

````markdown
```sequence
Title: 请求处理流程
Client->Server: 发起请求
Note right of Server: 校验参数与鉴权
Server-->Client: 返回响应结果
```
````

箭头语法：`->` 实线实心箭头、`-->` 虚线实心箭头、`->>` 实线空心箭头、`-->>` 虚线空心箭头；注释支持 `Note left of A:`、`Note right of A:`、`Note over A,B:`。

### 7. 复选框（Todo List）
```markdown
- [x] 已完成事项
- [ ] 待办事项
```
> 注：印象笔记端勾选复选框无法回写，如需提醒读者可附注“请在马克飞象中修改原文”。

### 8. 参考式链接与脚注
- **参考式链接**：正文用 `[链接文字][1]`，文末统一汇总 `[1]: https://example.com`，保持正文整洁。
- **脚注**：正文用 `[^note1]`，文末用 `[^note1]: 脚注说明内容`。
- **ENML 限制意识**：印象笔记 ENML 会移除 HTML `id` 属性，导致 `[TOC]` 和脚注在印象笔记端无法点击跳转，因此正文不要依赖“点击某锚点跳转”的交互假设。

---

## 三、配套样式体系与 ENML 安全行内 HTML

### 1. 马克飞象「设置 → 样式」配套推荐
本技能目录维护了一套可直接粘贴到 `https://maxiang.io/` 的自定义渲染样式文件：
- 相对本 `SKILL.md` 的路径：`assets/custom.css`
- 配套客户端设置（与 `assets/custom.css` 视觉一致）：
  - **代码高亮**：`Dark`
  - **显示代码块行号**：按需开启
  - **LaTeX 输出格式**：`PNG`
  - **字号**：`16`
  - **文档字体**：`"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", Arial, sans-serif`
  - **编辑器字体**：`"JetBrains Mono", "Fira Code", "Courier New", monospace`

当用户要求修改整体样式（字体、主色调、标题线、表格颜色、引用块风格）时，直接编辑本技能目录下的 `assets/custom.css`，并在回复中给出完整可复制 CSS 提示用户粘贴到马克飞象「自定义渲染CSS」。

### 2. 允许的 ENML 安全行内 HTML（按需使用，切忌滥用）
默认优先使用纯 Markdown 语义；仅在需要局部视觉强调或图片排版控制时，使用印象笔记 ENML 支持的安全内联样式：

- **重点警示文字**：
  `<span style="color: #c92a2a; font-weight: 600;">关键警告内容</span>`
- **正向/状态标签**：
  `<span style="display: inline-block; padding: 1px 8px; border-radius: 4px; background: #e6f4ee; color: #1f7a5a; font-size: 0.88em; font-weight: 600;">已完成</span>`
- **告警/摘要卡片**（需要区别于普通引用块时）：
  ```html
  <div style="padding: 10px 14px; margin: 12px 0; background: #fff8eb; border-left: 4px solid #d97706; border-radius: 4px; color: #78350f;">
    <strong>注意：</strong>这里是需要高亮提醒的重要事项。
  </div>
  ```
- **图片居中与限宽**：
  ```html
  <p style="text-align: center;">
    <img src="图片地址" alt="图片说明" style="max-width: 85%; border-radius: 6px;" />
  </p>
  ```

### 3. 严禁写入正文的不兼容标签
- 严禁在 `.md` 正文嵌入 `<style>`、`<script>`、`<iframe>`、`<link rel="stylesheet">`。
- 严禁依赖 `class="..."` 或 `id="..."` 实现正文效果（印象笔记同步时会剥离，除非规则写在马克飞象的「自定义渲染CSS」里由其服务端内联）。

---

## 四、本地 HTML 预览脚本

如需在本地直接查看套用 `assets/custom.css`、Dark 代码高亮、LaTeX、流程图和时序图后的渲染效果，运行本技能目录同级的 `scripts/preview.py`（默认自动加载同级 `assets/custom.css`）：

```bash
python3 <skill目录>/scripts/preview.py \
  <input.md> \
  [-o <output.html>] \
  [--css <自定义.css>] \
  [--line-numbers]
```

- 默认在输入文件同目录生成 `<文件名>.marxico-preview.html`。
- 预览页内置 `assets/custom.css`、Dark 代码高亮、KaTeX、`flowchart.js`、`js-sequence-diagrams`，并提供顶部工具条支持一键复制当前 `custom.css` 到剪贴板（打印/导出 PDF 时自动隐藏工具条）。

---

## 五、输出前自检清单

1. 第一行是否为 `# 标题`，第二行是否包含 `@(笔记本)[标签]`？
2. 较长文档是否添加了 `---` 与 `[TOC]`？
3. 所有代码块是否标注了语言？流程图与时序图是否使用了 ```` ```flow ```` 和 ```` ```sequence ```` 而非 Mermaid？
4. 所有行内 HTML 是否仅使用 ENML 安全标签与内联 `style`，未混入 `<style>` / `<script>` / `id`？
5. 文末的参考链接 `[1]: ...` 与脚注 `[^id]: ...` 编号是否与正文一一对应？
