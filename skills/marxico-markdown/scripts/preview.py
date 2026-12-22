#!/usr/bin/env python3
"""
Marxico (马克飞象) Local HTML Preview Generator

Converts a Marxico-flavored Markdown file into a standalone preview HTML file
that applies the bundled custom.css, renders @(Notebook)[Tags], [TOC], GFM
tables/checkboxes, footnotes, Dark code highlighting (with optional line
numbers), LaTeX math (KaTeX), `flow` diagrams (flowchart.js), and `sequence`
diagrams (js-sequence-diagrams).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path


def resolve_default_css() -> Path:
    """Prefer skill-local assets/custom.css so standalone skill installs work."""
    script_dir = Path(__file__).resolve()
    candidates = [
        script_dir.parents[1] / "assets" / "custom.css",
        script_dir.parents[3] / "assets" / "custom.css"
        if len(script_dir.parents) > 3
        else script_dir.parents[1] / "assets" / "custom.css",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


DEFAULT_CSS_PATH = resolve_default_css()


def extract_title_and_meta(md_text: str) -> tuple[str, str, list[str], str]:
    """Extract first H1 title and optional @(Notebook)[Tag1|Tag2] line."""
    lines = md_text.splitlines()
    title = "马克飞象预览"
    notebook = ""
    tags: list[str] = []
    cleaned_lines: list[str] = []
    meta_consumed = False

    meta_re = re.compile(r"^\s*@\(([^)]*)\)(?:\[([^\]]*)\])?\s*$")
    h1_re = re.compile(r"^\s*#\s+(.+?)\s*$")

    for idx, line in enumerate(lines):
        if title == "马克飞象预览":
            m_h1 = h1_re.match(line)
            if m_h1:
                title = m_h1.group(1).strip()
        if not meta_consumed and idx < 8:
            m_meta = meta_re.match(line)
            if m_meta:
                notebook = m_meta.group(1).strip()
                raw_tags = (m_meta.group(2) or "").strip()
                if raw_tags:
                    tags = [t.strip() for t in raw_tags.split("|") if t.strip()]
                meta_consumed = True
                continue
        cleaned_lines.append(line)

    return title, notebook, tags, "\n".join(cleaned_lines)


def build_html(
    md_text: str,
    custom_css: str,
    title: str,
    notebook: str,
    tags: list[str],
    line_numbers: bool,
) -> str:
    safe_title = html.escape(title)
    safe_md_json = json.dumps(md_text, ensure_ascii=False).replace("</", "<\\/")
    safe_css_json = json.dumps(custom_css, ensure_ascii=False).replace("</", "<\\/")
    safe_css_inline = custom_css.replace("</style", "<\\/style")

    meta_parts: list[str] = []
    if notebook:
        meta_parts.append(
            f'<span class="mx-pill mx-pill-nb">📓 {html.escape(notebook)}</span>'
        )
    for tag in tags:
        meta_parts.append(
            f'<span class="mx-pill mx-pill-tag"># {html.escape(tag)}</span>'
        )
    meta_html = (
        f'<div class="mx-meta-bar">{"".join(meta_parts)}</div>' if meta_parts else ""
    )

    ln_checked = "checked" if line_numbers else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} - 马克飞象预览</title>

  <!-- Highlight.js Dark Theme -->
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.10.0/styles/atom-one-dark.min.css" />
  <!-- KaTeX -->
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" />

  <style id="marxico-shell-css">
    :root {{
      --mx-bg: #f3f6f4;
      --mx-paper: #ffffff;
      --mx-border: #dce5e0;
      --mx-brand: #1f7a5a;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: var(--mx-bg);
    }}
    .mx-toolbar {{
      position: sticky;
      top: 0;
      z-index: 20;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 20px;
      background: rgba(255, 255, 255, 0.94);
      backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--mx-border);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      font-size: 13px;
      color: #374151;
    }}
    .mx-toolbar-left {{
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 600;
      color: var(--mx-brand);
    }}
    .mx-toolbar-right {{
      display: flex;
      align-items: center;
      gap: 12px;
    }}
    .mx-btn {{
      cursor: pointer;
      border: 1px solid var(--mx-border);
      background: #ffffff;
      color: #1f2937;
      padding: 5px 11px;
      border-radius: 6px;
      font-size: 12px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }}
    .mx-btn:hover {{
      background: #eef5f2;
      border-color: var(--mx-brand);
    }}
    .mx-toggle {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      cursor: pointer;
      user-select: none;
    }}
    .mx-page {{
      max-width: 880px;
      margin: 28px auto 56px;
      padding: 40px 48px;
      background: var(--mx-paper);
      border: 1px solid var(--mx-border);
      border-radius: 12px;
      box-shadow: 0 6px 24px rgba(15, 23, 42, 0.05);
    }}
    .mx-meta-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 18px;
    }}
    .mx-pill {{
      display: inline-flex;
      align-items: center;
      padding: 2px 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 500;
    }}
    .mx-pill-nb {{
      background: #e6f4ee;
      color: #165941;
      border: 1px solid #bde0d1;
    }}
    .mx-pill-tag {{
      background: #f3f4f6;
      color: #4b5563;
      border: 1px solid #e5e7eb;
    }}
    .mx-diagram {{
      margin: 1.2em 0;
      padding: 16px;
      overflow-x: auto;
      text-align: center;
      background: #fcfdfd;
      border: 1px solid #e5ebe8;
      border-radius: 8px;
    }}
    .mx-diagram svg {{
      max-width: 100%;
      height: auto;
    }}
    .mx-diagram-fallback {{
      text-align: left;
      font-size: 12px;
      color: #991b1b;
      background: #fef2f2;
      padding: 10px 12px;
      border-radius: 6px;
    }}
    /* Optional code line numbers */
    body.show-line-numbers pre code {{
      counter-reset: mx-ln;
    }}
    body.show-line-numbers pre code .mx-code-line {{
      display: block;
    }}
    body.show-line-numbers pre code .mx-code-line::before {{
      counter-increment: mx-ln;
      content: counter(mx-ln);
      display: inline-block;
      width: 2.6em;
      margin-right: 1em;
      padding-right: 0.6em;
      text-align: right;
      color: #6b7280;
      border-right: 1px solid #374151;
      user-select: none;
    }}
    .mx-offline-banner {{
      display: none;
      margin-bottom: 16px;
      padding: 10px 14px;
      border-radius: 6px;
      background: #fff8eb;
      border: 1px solid #f59e0b;
      color: #92400e;
      font-size: 13px;
    }}
    @media (max-width: 640px) {{
      .mx-page {{
        margin: 0;
        border-radius: 0;
        border: none;
        padding: 20px 18px;
      }}
    }}
    @media print {{
      .mx-toolbar {{ display: none !important; }}
      .mx-page {{
        margin: 0;
        padding: 0;
        border: none;
        box-shadow: none;
        max-width: 100%;
      }}
      body {{ background: #ffffff !important; }}
    }}
  </style>

  <!-- Bundled Marxico Custom CSS (synced with assets/custom.css) -->
  <style id="marxico-custom-css">
{safe_css_inline}
  </style>
</head>
<body class="{('show-line-numbers' if line_numbers else '')}">
  <div class="mx-toolbar">
    <div class="mx-toolbar-left">
      <span>马克飞象本地预览</span>
    </div>
    <div class="mx-toolbar-right">
      <label class="mx-toggle">
        <input id="toggle-ln" type="checkbox" {ln_checked} />
        <span>显示代码块行号</span>
      </label>
      <button id="copy-css-btn" class="mx-btn" type="button">复制自定义 CSS</button>
      <button class="mx-btn" type="button" onclick="window.print()">打印 / 导出 PDF</button>
    </div>
  </div>

  <main class="mx-page">
    <div id="offline-banner" class="mx-offline-banner">
      未加载到在线渲染库（marked / KaTeX / flowchart.js），当前以纯文本回退模式显示。联网打开本文件即可完整渲染公式与图表。
    </div>
    {meta_html}
    <article id="marxico-content"></article>
  </main>

  <script id="md-source" type="application/json">{safe_md_json}</script>
  <script id="css-source" type="application/json">{safe_css_json}</script>

  <!-- Rendering Libraries -->
  <script src="https://cdn.jsdelivr.net/npm/marked@14.1.3/marked.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/highlight.js@11.10.0/lib/common.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/raphael@2.3.0/raphael.min.js"></script>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/flowchart/1.18.0/flowchart.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/underscore@1.13.7/underscore-umd-min.js"></script>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/js-sequence-diagrams/1.0.6/sequence-diagram-min.js"></script>

  <script>
    (function () {{
      const mdRaw = JSON.parse(document.getElementById("md-source").textContent);
      const cssRaw = JSON.parse(document.getElementById("css-source").textContent);
      const container = document.getElementById("marxico-content");

      // Toolbar interactions
      const toggleLn = document.getElementById("toggle-ln");
      toggleLn.addEventListener("change", () => {{
        document.body.classList.toggle("show-line-numbers", toggleLn.checked);
      }});

      const copyBtn = document.getElementById("copy-css-btn");
      copyBtn.addEventListener("click", async () => {{
        try {{
          await navigator.clipboard.writeText(cssRaw);
          copyBtn.textContent = "已复制 CSS ✓";
          setTimeout(() => (copyBtn.textContent = "复制自定义 CSS"), 1800);
        }} catch (_) {{
          const ta = document.createElement("textarea");
          ta.value = cssRaw;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
          copyBtn.textContent = "已复制 CSS ✓";
          setTimeout(() => (copyBtn.textContent = "复制自定义 CSS"), 1800);
        }}
      }});

      if (typeof window.marked === "undefined") {{
        document.getElementById("offline-banner").style.display = "block";
        const pre = document.createElement("pre");
        pre.textContent = mdRaw;
        container.appendChild(pre);
        return;
      }}

      // 1. Protect fenced code blocks before math/footnote pre-processing
      const fencedBlocks = [];
      let work = mdRaw.replace(/(^|\\n)(```[^\\n]*\\n[\\s\\S]*?\\n```)(?=\\n|$)/g, (m, lead, blk) => {{
        const idx = fencedBlocks.length;
        fencedBlocks.push(blk);
        return `${{lead}}@@MX_FENCE_${{idx}}@@`;
      }});

      // 2. Extract footnotes [^id]: definition
      const footnotes = new Map();
      work = work.replace(/^\\[\\^([^\\]]+)\\]:\\s*(.+)$/gm, (_, id, body) => {{
        footnotes.set(id.trim(), body.trim());
        return "";
      }});

      // 3. Protect display math $$...$$ and inline math $...$
      const mathTokens = [];
      work = work.replace(/\\$\\$([\\s\\S]+?)\\$\\$/g, (_, expr) => {{
        const idx = mathTokens.length;
        mathTokens.push({{ display: true, expr: expr.trim() }});
        return `@@MX_MATH_${{idx}}@@`;
      }});
      work = work.replace(/(^|[^\\\\$])\\$([^\\n$]+?)\\$(?!\\$)/g, (m, pre, expr) => {{
        const idx = mathTokens.length;
        mathTokens.push({{ display: false, expr: expr.trim() }});
        return `${{pre}}@@MX_MATH_${{idx}}@@`;
      }});

      // 4. Replace [TOC] placeholder
      work = work.replace(/^\\s*\\[TOC\\]\\s*$/gm, '<div class="toc" id="mx-toc-placeholder"></div>');

      // 5. Replace inline footnote references [^id]
      const fnOrder = [];
      work = work.replace(/\\[\\^([^\\]]+)\\]/g, (m, id) => {{
        const key = id.trim();
        if (!footnotes.has(key)) return m;
        let num = fnOrder.indexOf(key) + 1;
        if (num === 0) {{
          fnOrder.push(key);
          num = fnOrder.length;
        }}
        return `<sup><a href="#fn-${{num}}" id="fnref-${{num}}">[${{num}}]</a></sup>`;
      }});

      // 6. Restore fenced blocks
      work = work.replace(/@@MX_FENCE_(\\d+)@@/g, (_, i) => fencedBlocks[Number(i)]);

      // 7. Render Markdown
      marked.setOptions({{ gfm: true, breaks: false }});
      let renderedHtml = marked.parse(work);

      // 8. Restore math with KaTeX
      renderedHtml = renderedHtml.replace(/@@MX_MATH_(\\d+)@@/g, (_, i) => {{
        const item = mathTokens[Number(i)];
        if (typeof window.katex !== "undefined") {{
          try {{
            return window.katex.renderToString(item.expr, {{
              displayMode: item.display,
              throwOnError: false,
            }});
          }} catch (e) {{
            return `<code>${{item.expr}}</code>`;
          }}
        }}
        return item.display ? `<pre>${{item.expr}}</pre>` : `<code>${{item.expr}}</code>`;
      }});

      // 9. Append footnotes section if used
      if (fnOrder.length > 0) {{
        const items = fnOrder
          .map((key, idx) => {{
            const num = idx + 1;
            const bodyHtml = marked.parseInline(footnotes.get(key) || "");
            return `<li id="fn-${{num}}">${{bodyHtml}} <a href="#fnref-${{num}}">↩</a></li>`;
          }})
          .join("");
        renderedHtml += `<section class="footnotes"><ol>${{items}}</ol></section>`;
      }}

      container.innerHTML = renderedHtml;

      // 10. Build [TOC]
      const headings = Array.from(container.querySelectorAll("h1, h2, h3, h4"));
      headings.forEach((h, i) => {{
        if (!h.id) h.id = `mx-h-${{i + 1}}`;
      }});
      const tocEl = container.querySelector("#mx-toc-placeholder");
      if (tocEl) {{
        const tocItems = headings
          .filter((h) => h.tagName !== "H1")
          .map((h) => {{
            const level = Number(h.tagName.slice(1)) - 2;
            const indent = Math.max(0, level) * 16;
            return `<li style="margin-left:${{indent}}px;list-style:none;"><a href="#${{h.id}}">${{h.textContent}}</a></li>`;
          }})
          .join("");
        tocEl.innerHTML = tocItems
          ? `<div style="font-weight:600;margin-bottom:6px;">目录</div><ul style="margin:0;padding-left:4px;">${{tocItems}}</ul>`
          : "";
      }}

      // 11. Render ```flow, ```sequence, and highlight normal code blocks
      const codeBlocks = Array.from(container.querySelectorAll("pre > code"));
      codeBlocks.forEach((codeEl, idx) => {{
        const pre = codeEl.parentElement;
        const cls = codeEl.className || "";
        const rawCode = codeEl.textContent || "";

        if (/\\blanguage-flow\\b/.test(cls)) {{
          const box = document.createElement("div");
          box.className = "mx-diagram";
          box.id = `mx-flow-${{idx}}`;
          pre.replaceWith(box);
          if (typeof window.flowchart !== "undefined") {{
            try {{
              const chart = window.flowchart.parse(rawCode);
              chart.drawSVG(box.id, {{
                "line-width": 2,
                "font-size": 14,
                "font-color": "#1f2937",
                "line-color": "#1f7a5a",
                "element-color": "#1f7a5a",
                fill: "#f3faf7",
                "yes-text": "是 / Yes",
                "no-text": "否 / No",
              }});
            }} catch (err) {{
              box.innerHTML = `<div class="mx-diagram-fallback">流程图解析失败：${{err.message}}</div><pre><code>${{rawCode}}</code></pre>`;
            }}
          }} else {{
            box.innerHTML = `<div class="mx-diagram-fallback">flowchart.js 未加载</div><pre><code>${{rawCode}}</code></pre>`;
          }}
          return;
        }}

        if (/\\blanguage-sequence\\b/.test(cls)) {{
          const box = document.createElement("div");
          box.className = "mx-diagram";
          box.id = `mx-seq-${{idx}}`;
          pre.replaceWith(box);
          if (typeof window.Diagram !== "undefined") {{
            try {{
              const diagram = window.Diagram.parse(rawCode);
              diagram.drawSVG(box.id, {{ theme: "simple" }});
            }} catch (err) {{
              box.innerHTML = `<div class="mx-diagram-fallback">时序图解析失败：${{err.message}}</div><pre><code>${{rawCode}}</code></pre>`;
            }}
          }} else {{
            box.innerHTML = `<div class="mx-diagram-fallback">js-sequence-diagrams 未加载</div><pre><code>${{rawCode}}</code></pre>`;
          }}
          return;
        }}

        if (typeof window.hljs !== "undefined") {{
          window.hljs.highlightElement(codeEl);
        }}

        // Wrap lines so toggling line numbers works seamlessly
        const lines = codeEl.innerHTML.replace(/\\n$/, "").split("\\n");
        codeEl.innerHTML = lines
          .map((line) => `<span class="mx-code-line">${{line || " "}}</span>`)
          .join("");
      }});
    }})();
  </script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render a Marxico Markdown file to a standalone HTML preview."
    )
    parser.add_argument("input", help="Path to the input .md file")
    parser.add_argument(
        "-o",
        "--output",
        help="Path to the output .html file (defaults to <input>.marxico-preview.html)",
    )
    parser.add_argument(
        "--css",
        default=str(DEFAULT_CSS_PATH),
        help="Path to custom CSS file (defaults to bundled skills/marxico-markdown/assets/custom.css)",
    )
    parser.add_argument(
        "--line-numbers",
        action="store_true",
        help="Enable code block line numbers by default",
    )
    args = parser.parse_args()

    in_path = Path(args.input).expanduser().resolve()
    if not in_path.is_file():
        print(f"Error: input file not found: {in_path}", file=sys.stderr)
        return 1

    css_path = Path(args.css).expanduser().resolve()
    custom_css = css_path.read_text(encoding="utf-8") if css_path.is_file() else ""

    out_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else in_path.with_name(f"{in_path.stem}.marxico-preview.html")
    )

    md_raw = in_path.read_text(encoding="utf-8")
    title, notebook, tags, cleaned_md = extract_title_and_meta(md_raw)
    rendered = build_html(
        md_text=cleaned_md,
        custom_css=custom_css,
        title=title,
        notebook=notebook,
        tags=tags,
        line_numbers=args.line_numbers,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
    print(f"Preview generated: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
