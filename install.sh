#!/usr/bin/env bash
set -euo pipefail

# ai-skills cross-agent installer & uninstaller
# Supports: Antigravity, OpenAI Codex / Codex CLI, Claude Code, Cursor, Gemini CLI, Generic (.agents)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_DIR="${SCRIPT_DIR}/skills"
RULE_SRC="${SCRIPT_DIR}/AGENTS.md"
CURSOR_RULE_SRC="${SCRIPT_DIR}/.cursor/rules/marxico-markdown.mdc"
TOKEN_SAVER_RULE_SRC="${SCRIPT_DIR}/skills/token-saver/rules/AGENTS.md"
TOKEN_SAVER_CURSOR_RULE_SRC="${SCRIPT_DIR}/.cursor/rules/token-saver.mdc"
TOKEN_SAVER_HOOKS_SRC="${SCRIPT_DIR}/skills/token-saver/hooks.json"

TARGET=""
SCOPE="global"
PROJECT_DIR="${PWD}"
SKILL_SPEC="all"
GROUP_SPEC=""
NO_RULES=0
UNINSTALL=0
LIST_ONLY=0

MARKER_START="<!-- marxico-markdown:start -->"
MARKER_END="<!-- marxico-markdown:end -->"
TS_MARKER_START="<!-- token-saver:start -->"
TS_MARKER_END="<!-- token-saver:end -->"

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --list                        List all available skills and groups
  --target <client>             antigravity | codex | claude | cursor | gemini | agents | all
  --scope global|project        Install globally (~/*) or into a project directory (default: global)
  --project <dir>               Project root when --scope project (default: current directory)
  --skill <all|a,b,...>         Install all skills or comma-separated skill names (default: all)
  --group <name>                Install a predefined group: docs | diagram | devops | frontend | wecom
  --no-rules                    Do not install auto-routing rules (AGENTS.md / CLAUDE.md / .mdc)
  --uninstall                   Remove selected skills/plugins and managed rule block
  -h, --help                    Show this help message

Examples:
  ./install.sh --list
  ./install.sh --target antigravity
  ./install.sh --target codex --skill marxico-markdown
  ./install.sh --target codex --group wecom
  ./install.sh --target claude --scope project --project /path/to/repo
  ./install.sh --target all
  ./install.sh --target codex --skill marxico-markdown --uninstall
EOF
}

group_skills() {
  case "$1" in
    docs)
      echo "marxico-markdown writing-guidelines"
      ;;
    diagram)
      echo "archify agent-reach find-skills"
      ;;
    devops)
      echo "codebase-dead-file-audit docker-bind-mount-migration docker-deploy-standard docker-release-verify legacy-test-suite-revival remote-code-sync remote-host-recon token-saver"
      ;;
    frontend)
      echo "deploy-to-vercel vercel-cli-with-tokens vercel-composition-patterns vercel-optimize vercel-react-best-practices vercel-react-native-skills vercel-react-view-transitions web-design-guidelines"
      ;;
    wecom)
      echo "wecomcli-contact wecomcli-doc wecomcli-meeting wecomcli-msg wecomcli-schedule wecomcli-smartsheet wecomcli-todo"
      ;;
    *)
      echo "Error: unknown group '$1'. Valid groups: docs, diagram, devops, frontend, wecom" >&2
      exit 1
      ;;
  esac
}

list_all_skills() {
  echo "Available skill groups:"
  for g in docs diagram devops frontend wecom; do
    echo "  [$g]"
    for s in $(group_skills "$g"); do
      if [[ -f "${SKILLS_DIR}/${s}/SKILL.md" ]]; then
        echo "    - ${s}"
      fi
    done
  done
  echo ""
  local total
  total="$(find "${SKILLS_DIR}" -mindepth 2 -maxdepth 2 -name 'SKILL.md' | wc -l | tr -d ' ')"
  echo "Total skills in skills/: ${total}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --list)
      LIST_ONLY=1
      shift
      ;;
    --target)
      TARGET="${2:-}"
      shift 2
      ;;
    --scope)
      SCOPE="${2:-}"
      shift 2
      ;;
    --project)
      PROJECT_DIR="${2:-}"
      shift 2
      ;;
    --skill)
      SKILL_SPEC="${2:-}"
      shift 2
      ;;
    --group)
      GROUP_SPEC="${2:-}"
      shift 2
      ;;
    --no-rules)
      NO_RULES=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ "${LIST_ONLY}" -eq 1 ]]; then
  list_all_skills
  exit 0
fi

if [[ -z "${TARGET}" ]]; then
  echo "Error: --target is required (or pass --list)." >&2
  usage >&2
  exit 1
fi

if [[ "${SCOPE}" != "global" && "${SCOPE}" != "project" ]]; then
  echo "Error: --scope must be 'global' or 'project'." >&2
  exit 1
fi

if [[ "${SCOPE}" == "project" ]]; then
  PROJECT_DIR="$(cd "${PROJECT_DIR}" && pwd)"
fi

# Resolve selected skills list
SELECTED_SKILLS=()
if [[ -n "${GROUP_SPEC}" ]]; then
  for s in $(group_skills "${GROUP_SPEC}"); do
    SELECTED_SKILLS+=("${s}")
  done
elif [[ "${SKILL_SPEC}" == "all" ]]; then
  while IFS= read -r dir; do
    SELECTED_SKILLS+=("$(basename "${dir}")")
  done < <(find "${SKILLS_DIR}" -mindepth 1 -maxdepth 1 -type d | sort)
else
  IFS=',' read -r -a raw_items <<< "${SKILL_SPEC}"
  for s in "${raw_items[@]}"; do
    s="$(echo "${s}" | xargs)"
    [[ -n "${s}" ]] && SELECTED_SKILLS+=("${s}")
  done
fi

if [[ "${#SELECTED_SKILLS[@]}" -eq 0 ]]; then
  echo "Error: no skills selected." >&2
  exit 1
fi

HAS_MARXICO=0
HAS_TOKEN_SAVER=0
for s in "${SELECTED_SKILLS[@]}"; do
  if [[ ! -f "${SKILLS_DIR}/${s}/SKILL.md" ]]; then
    echo "Error: skill '${s}' not found under ${SKILLS_DIR}/" >&2
    exit 1
  fi
  if [[ "${s}" == "marxico-markdown" ]]; then
    HAS_MARXICO=1
  fi
  if [[ "${s}" == "token-saver" ]]; then
    HAS_TOKEN_SAVER=1
  fi
done

copy_dir_clean() {
  local src="$1"
  local dst="$2"
  rm -rf "${dst}"
  mkdir -p "$(dirname "${dst}")"
  cp -R "${src}" "${dst}"
  find "${dst}" -type f -name '*.py' -o -name '*.sh' | xargs -r chmod +x 2>/dev/null || true
}

upsert_managed_block() {
  local file="$1"
  local skill_hint="$2"
  mkdir -p "$(dirname "${file}")"

  local tmp_block tmp_out
  tmp_block="$(mktemp)"
  tmp_out="$(mktemp)"

  {
    echo "${MARKER_START}"
    sed "s|skills/marxico-markdown/SKILL.md|${skill_hint}|g" "${RULE_SRC}"
    echo "${MARKER_END}"
  } > "${tmp_block}"

  if [[ ! -f "${file}" ]]; then
    cp "${tmp_block}" "${file}"
  elif grep -Fq "${MARKER_START}" "${file}"; then
    awk -v start="${MARKER_START}" -v end="${MARKER_END}" -v block_file="${tmp_block}" '
      $0 == start {
        while ((getline line < block_file) > 0) print line
        close(block_file)
        in_block = 1
        next
      }
      $0 == end {
        in_block = 0
        next
      }
      !in_block { print }
    ' "${file}" > "${tmp_out}"
    mv "${tmp_out}" "${file}"
  else
    cp "${file}" "${tmp_out}"
    if [[ -s "${tmp_out}" ]]; then
      printf '\n' >> "${tmp_out}"
    fi
    cat "${tmp_block}" >> "${tmp_out}"
    mv "${tmp_out}" "${file}"
  fi

  rm -f "${tmp_block}" "${tmp_out}"
}

remove_managed_block() {
  local file="$1"
  local m_start="${2:-${MARKER_START}}"
  local m_end="${3:-${MARKER_END}}"
  [[ -f "${file}" ]] || return 0
  grep -Fq "${m_start}" "${file}" || return 0

  local tmp_out
  tmp_out="$(mktemp)"
  awk -v start="${m_start}" -v end="${m_end}" '
    $0 == start { in_block = 1; next }
    $0 == end { in_block = 0; next }
    !in_block { print }
  ' "${file}" > "${tmp_out}"

  if [[ -z "$(tr -d '[:space:]' < "${tmp_out}")" ]]; then
    rm -f "${file}" "${tmp_out}"
  else
    mv "${tmp_out}" "${file}"
  fi
}

upsert_token_saver_block() {
  local file="$1"
  [[ -f "${TOKEN_SAVER_RULE_SRC}" ]] || return 0
  mkdir -p "$(dirname "${file}")"

  local tmp_block tmp_out
  tmp_block="$(mktemp)"
  tmp_out="$(mktemp)"

  {
    echo "${TS_MARKER_START}"
    awk 'NR==1 && $0=="---" { in_fm=1; next } in_fm && $0=="---" { in_fm=0; next } !in_fm { print }' "${TOKEN_SAVER_RULE_SRC}"
    echo "${TS_MARKER_END}"
  } > "${tmp_block}"

  if [[ ! -f "${file}" ]]; then
    cp "${tmp_block}" "${file}"
  elif grep -Fq "${TS_MARKER_START}" "${file}"; then
    awk -v start="${TS_MARKER_START}" -v end="${TS_MARKER_END}" -v block_file="${tmp_block}" '
      $0 == start {
        while ((getline line < block_file) > 0) print line
        close(block_file)
        in_block = 1
        next
      }
      $0 == end { in_block = 0; next }
      !in_block { print }
    ' "${file}" > "${tmp_out}"
    mv "${tmp_out}" "${file}"
  else
    cp "${file}" "${tmp_out}"
    if [[ -s "${tmp_out}" ]]; then
      printf '\n' >> "${tmp_out}"
    fi
    cat "${tmp_block}" >> "${tmp_out}"
    mv "${tmp_out}" "${file}"
  fi

  rm -f "${tmp_block}" "${tmp_out}"
}

manage_claude_token_saver_hooks() {
  local settings_file="$1"
  local engine_cmd="$2"
  local mode="$3" # install | uninstall
  command -v python3 >/dev/null 2>&1 || return 0
  mkdir -p "$(dirname "${settings_file}")"
  python3 - "${settings_file}" "${engine_cmd}" "${mode}" <<'PY'
import json, sys
from pathlib import Path

path = Path(sys.argv[1])
cmd = sys.argv[2]
mode = sys.argv[3]
data = {}
if path.is_file():
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

hooks = data.setdefault("hooks", {})
if mode == "uninstall":
    for ev in list(hooks.keys()):
        arr = hooks[ev]
        if isinstance(arr, list):
            hooks[ev] = [
                item for item in arr
                if not any("token-saver/scripts/engine.py" in str(h.get("command", "")) for h in item.get("hooks", []))
            ]
            if not hooks[ev]:
                del hooks[ev]
    if not hooks:
        data.pop("hooks", None)
    if data:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
else:
    def ensure_hook(event, matcher=None):
        arr = hooks.setdefault(event, [])
        for item in arr:
            for h in item.get("hooks", []):
                if h.get("command") == cmd:
                    return
        entry = {"hooks": [{"type": "command", "command": cmd, "timeout": 5}]}
        if matcher is not None:
            entry["matcher"] = matcher
        arr.append(entry)

    ensure_hook("SessionStart")
    ensure_hook("UserPromptSubmit")
    ensure_hook("PreToolUse", "*")
    ensure_hook("PostToolUse", "*")
    ensure_hook("PostToolUseFailure", "*")
    ensure_hook("Stop")
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY
}

install_antigravity() {
  local plugin_name="ai-skills"
  if [[ "${#SELECTED_SKILLS[@]}" -eq 1 && "${SELECTED_SKILLS[0]}" == "marxico-markdown" ]]; then
    plugin_name="marxico-markdown"
  elif [[ "${#SELECTED_SKILLS[@]}" -eq 1 && "${SELECTED_SKILLS[0]}" == "token-saver" ]]; then
    plugin_name="token-saver"
  fi

  local dst
  if [[ "${SCOPE}" == "global" ]]; then
    dst="${HOME}/.gemini/config/plugins/${plugin_name}"
  else
    dst="${PROJECT_DIR}/.agents/plugins/${plugin_name}"
  fi

  if [[ "${UNINSTALL}" -eq 1 ]]; then
    rm -rf "${dst}"
    echo "[antigravity] Removed plugin ${dst}"
    return
  fi

  rm -rf "${dst}"
  mkdir -p "${dst}/assets" "${dst}/skills"
  cp "${SCRIPT_DIR}/README.md" "${dst}/README.md"
  cp "${SCRIPT_DIR}/LICENSE" "${dst}/LICENSE"
  cp "${SCRIPT_DIR}/assets/logo.svg" "${dst}/assets/logo.svg"

  if [[ "${plugin_name}" == "marxico-markdown" ]]; then
    cat > "${dst}/plugin.json" <<'EOF'
{
  "name": "marxico-markdown",
  "displayName": "马克飞象 Markdown",
  "description": "在撰写或编辑任何 Markdown 文档时自动调用马克飞象（maxiang.io / 印象笔记）专属语法规范，内置配套自定义渲染 CSS、ENML 安全行内样式约定与本地 HTML 预览脚本。",
  "version": "1.0.0",
  "logo": "assets/logo.svg",
  "homepage": "https://github.com/mtl-123/ai-skills",
  "suggestedPrompts": [
    "用马克飞象语法整理一份带流程图和时序图的技术文档",
    "把这份 Markdown 转成马克飞象格式并生成本地预览 HTML",
    "调整马克飞象自定义渲染 CSS 并输出可直接粘贴的版本"
  ]
}
EOF
  elif [[ "${plugin_name}" == "token-saver" ]]; then
    cat > "${dst}/plugin.json" <<'EOF'
{
  "name": "token-saver",
  "displayName": "Token-Saver 自动省费与无损交接",
  "description": "模型无关、免代理、零效果损耗的自动省费插件：内置 5 个生命周期 Hook（死循环熔断、短期重复读拦截、大输出防护、KV 缓存骤降监测、高水位自动保鲜交接与新会话条件接力）及跨项目数据调优报告。",
  "version": "1.0.0",
  "logo": "assets/logo.svg",
  "homepage": "https://github.com/mtl-123/ai-skills",
  "suggestedPrompts": [
    "查看当前项目及全机 Token-Saver 省费状态与近 30 天跨项目调优报告",
    "为当前会话生成结构化交接文件 .token-saver/handoff.md"
  ]
}
EOF
  else
    cp "${SCRIPT_DIR}/plugin.json" "${dst}/plugin.json"
  fi

  if [[ "${HAS_MARXICO}" -eq 1 && "${NO_RULES}" -eq 0 ]]; then
    mkdir -p "${dst}/rules"
    cp "${SCRIPT_DIR}/rules/AGENTS.md" "${dst}/rules/AGENTS.md"
  fi

  if [[ "${HAS_TOKEN_SAVER}" -eq 1 ]]; then
    if [[ -f "${TOKEN_SAVER_HOOKS_SRC}" ]]; then
      cp "${TOKEN_SAVER_HOOKS_SRC}" "${dst}/hooks.json"
    fi
    if [[ "${NO_RULES}" -eq 0 && -f "${TOKEN_SAVER_RULE_SRC}" ]]; then
      mkdir -p "${dst}/rules"
      if [[ -f "${dst}/rules/AGENTS.md" ]]; then
        upsert_token_saver_block "${dst}/rules/AGENTS.md"
      else
        cp "${TOKEN_SAVER_RULE_SRC}" "${dst}/rules/AGENTS.md"
      fi
    fi
  fi

  for s in "${SELECTED_SKILLS[@]}"; do
    copy_dir_clean "${SKILLS_DIR}/${s}" "${dst}/skills/${s}"
  done

  echo "[antigravity] Installed plugin '${plugin_name}' (${#SELECTED_SKILLS[@]} skill(s)) to ${dst}"
}

install_skill_set() {
  local label="$1"
  local skills_base="$2"
  local rule_file="$3"
  local skill_hint="$4"

  if [[ "${UNINSTALL}" -eq 1 ]]; then
    for s in "${SELECTED_SKILLS[@]}"; do
      rm -rf "${skills_base}/${s}"
    done
    if [[ "${HAS_MARXICO}" -eq 1 && -n "${rule_file}" ]]; then
      remove_managed_block "${rule_file}" "${MARKER_START}" "${MARKER_END}"
    fi
    if [[ "${HAS_TOKEN_SAVER}" -eq 1 && -n "${rule_file}" ]]; then
      remove_managed_block "${rule_file}" "${TS_MARKER_START}" "${TS_MARKER_END}"
    fi
    echo "[${label}] Removed ${#SELECTED_SKILLS[@]} skill(s) from ${skills_base}"
    return
  fi

  mkdir -p "${skills_base}"
  for s in "${SELECTED_SKILLS[@]}"; do
    copy_dir_clean "${SKILLS_DIR}/${s}" "${skills_base}/${s}"
  done

  local rule_notes=()
  if [[ "${HAS_MARXICO}" -eq 1 && "${NO_RULES}" -eq 0 && -n "${rule_file}" ]]; then
    upsert_managed_block "${rule_file}" "${skill_hint}"
    rule_notes+=("marxico")
  fi
  if [[ "${HAS_TOKEN_SAVER}" -eq 1 && "${NO_RULES}" -eq 0 && -n "${rule_file}" ]]; then
    upsert_token_saver_block "${rule_file}"
    rule_notes+=("token-saver")
  fi

  if [[ "${#rule_notes[@]}" -gt 0 ]]; then
    echo "[${label}] Installed ${#SELECTED_SKILLS[@]} skill(s) to ${skills_base} + rules (${rule_notes[*]}) in ${rule_file}"
  else
    echo "[${label}] Installed ${#SELECTED_SKILLS[@]} skill(s) to ${skills_base}"
  fi
}

install_codex() {
  if [[ "${SCOPE}" == "global" ]]; then
    install_skill_set "codex" "${HOME}/.codex/skills" "${HOME}/.codex/AGENTS.md" "~/.codex/skills/marxico-markdown/SKILL.md"
  else
    install_skill_set "codex" "${PROJECT_DIR}/.agents/skills" "${PROJECT_DIR}/AGENTS.md" ".agents/skills/marxico-markdown/SKILL.md"
  fi
}

install_claude() {
  local settings_file engine_cmd
  if [[ "${SCOPE}" == "global" ]]; then
    install_skill_set "claude" "${HOME}/.claude/skills" "${HOME}/.claude/CLAUDE.md" "~/.claude/skills/marxico-markdown/SKILL.md"
    settings_file="${HOME}/.claude/settings.json"
    engine_cmd="python3 ${HOME}/.claude/skills/token-saver/scripts/engine.py"
  else
    install_skill_set "claude" "${PROJECT_DIR}/.claude/skills" "${PROJECT_DIR}/CLAUDE.md" ".claude/skills/marxico-markdown/SKILL.md"
    settings_file="${PROJECT_DIR}/.claude/settings.json"
    engine_cmd="python3 ./.claude/skills/token-saver/scripts/engine.py"
  fi
  if [[ "${HAS_TOKEN_SAVER}" -eq 1 && "${NO_RULES}" -eq 0 ]]; then
    if [[ "${UNINSTALL}" -eq 1 ]]; then
      manage_claude_token_saver_hooks "${settings_file}" "${engine_cmd}" "uninstall"
    else
      manage_claude_token_saver_hooks "${settings_file}" "${engine_cmd}" "install"
      echo "[claude] Configured Token-Saver lifecycle hooks in ${settings_file}"
    fi
  fi
}

install_cursor() {
  local skills_base rule_dst ts_rule_dst
  if [[ "${SCOPE}" == "global" ]]; then
    skills_base="${HOME}/.cursor/skills"
    rule_dst="${HOME}/.cursor/rules/marxico-markdown.mdc"
    ts_rule_dst="${HOME}/.cursor/rules/token-saver.mdc"
  else
    skills_base="${PROJECT_DIR}/.cursor/skills"
    rule_dst="${PROJECT_DIR}/.cursor/rules/marxico-markdown.mdc"
    ts_rule_dst="${PROJECT_DIR}/.cursor/rules/token-saver.mdc"
  fi

  if [[ "${UNINSTALL}" -eq 1 ]]; then
    for s in "${SELECTED_SKILLS[@]}"; do
      rm -rf "${skills_base}/${s}"
    done
    if [[ "${HAS_MARXICO}" -eq 1 ]]; then
      rm -f "${rule_dst}"
    fi
    if [[ "${HAS_TOKEN_SAVER}" -eq 1 ]]; then
      rm -f "${ts_rule_dst}"
    fi
    echo "[cursor] Removed ${#SELECTED_SKILLS[@]} skill(s) from ${skills_base}"
    return
  fi

  mkdir -p "${skills_base}"
  for s in "${SELECTED_SKILLS[@]}"; do
    copy_dir_clean "${SKILLS_DIR}/${s}" "${skills_base}/${s}"
  done

  if [[ "${HAS_MARXICO}" -eq 1 && "${NO_RULES}" -eq 0 ]]; then
    mkdir -p "$(dirname "${rule_dst}")"
    cp "${CURSOR_RULE_SRC}" "${rule_dst}"
    echo "[cursor] Installed ${#SELECTED_SKILLS[@]} skill(s) to ${skills_base} + alwaysApply rule ${rule_dst}"
  fi
  if [[ "${HAS_TOKEN_SAVER}" -eq 1 && "${NO_RULES}" -eq 0 && -f "${TOKEN_SAVER_CURSOR_RULE_SRC}" ]]; then
    mkdir -p "$(dirname "${ts_rule_dst}")"
    cp "${TOKEN_SAVER_CURSOR_RULE_SRC}" "${ts_rule_dst}"
    echo "[cursor] Installed Token-Saver alwaysApply rule ${ts_rule_dst}"
  fi
  if [[ "${HAS_MARXICO}" -eq 0 && "${HAS_TOKEN_SAVER}" -eq 0 ]] || [[ "${NO_RULES}" -eq 1 ]]; then
    echo "[cursor] Installed ${#SELECTED_SKILLS[@]} skill(s) to ${skills_base}"
  fi
}

install_gemini() {
  if [[ "${SCOPE}" == "global" ]]; then
    install_skill_set "gemini" "${HOME}/.gemini/skills" "${HOME}/.gemini/GEMINI.md" "~/.gemini/skills/marxico-markdown/SKILL.md"
  else
    install_skill_set "gemini" "${PROJECT_DIR}/.gemini/skills" "${PROJECT_DIR}/GEMINI.md" ".gemini/skills/marxico-markdown/SKILL.md"
  fi
}

install_agents() {
  if [[ "${SCOPE}" == "global" ]]; then
    install_skill_set "agents" "${HOME}/.agents/skills" "${HOME}/.agents/AGENTS.md" "~/.agents/skills/marxico-markdown/SKILL.md"
  else
    install_skill_set "agents" "${PROJECT_DIR}/.agents/skills" "${PROJECT_DIR}/AGENTS.md" ".agents/skills/marxico-markdown/SKILL.md"
  fi
}

case "${TARGET}" in
  antigravity) install_antigravity ;;
  codex)       install_codex ;;
  claude)      install_claude ;;
  cursor)      install_cursor ;;
  gemini)      install_gemini ;;
  agents)      install_agents ;;
  all)
    install_antigravity
    install_codex
    install_claude
    install_cursor
    install_gemini
    ;;
  *)
    echo "Error: unsupported target '${TARGET}'." >&2
    usage >&2
    exit 1
    ;;
esac
