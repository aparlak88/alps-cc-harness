# shellcheck shell=bash
# Alps CC Harness - hooks/common.sh: state directories, git tree hashing, glossary and walkthrough validation.
# Sourced by scripts/hooks/common.sh; relies on _HARNESS_PLUGIN_ROOT / _COMMON_SH_DIR.

# Atomically write JSON string content to $state_dir/$filename via a hidden temp file.
atomic_write_json() {
  local state_dir="$1"
  local filename="$2"
  local content="$3"
  local tmp_file
  tmp_file="$(mktemp "$state_dir/.${filename}.tmp.XXXXXX")"
  if ! printf '%s\n' "$content" > "$tmp_file"; then
    rm -f "$tmp_file"
    return 1
  fi
  mv -f "$tmp_file" "$state_dir/$filename"
}

# Return 0 if the plugin is enabled for project $1 (an explicit settings.local.json value wins over settings.json),
# 1 if explicitly disabled, 2 if unset.
_harness_plugin_enabled_in() {
  local settings state
  for settings in "$1/.claude/settings.local.json" "$1/.claude/settings.json"; do
    [ -f "$settings" ] || continue
    state="$(jq -r '.enabledPlugins | if type == "object" and has("alps-cc-harness@alps-cc-harness") then (.["alps-cc-harness@alps-cc-harness"] == true | tostring) else "unset" end' "$settings" 2>/dev/null || true)"
    case "$state" in
      true) return 0 ;;
      false) return 1 ;;
    esac
  done
  return 2
}

# Print the absolute git common dir of $1, or nothing outside git.
_harness_git_common_dir() {
  local dir="" common_dir=""
  dir="$(unset CDPATH && cd -P -- "$1" 2>/dev/null && pwd -P)" || return 0
  common_dir="$(git -C "$dir" rev-parse --git-common-dir 2>/dev/null)" || return 0
  case "$common_dir" in
    /*) ;;
    *) common_dir="$dir/$common_dir" ;;
  esac
  (unset CDPATH && cd -P -- "$common_dir" 2>/dev/null && pwd -P) || true
}

# Print the session project root: $CLAUDE_PROJECT_DIR (or its main worktree when only that enables the plugin),
# else the main worktree root of $1.
harness_project_root() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  local common_dir top="" rc=0
  if [ -n "${CLAUDE_PROJECT_DIR:-}" ]; then
    # A linked-worktree session lacks the main worktree's (often gitignored) settings that enable the plugin.
    _harness_plugin_enabled_in "$CLAUDE_PROJECT_DIR" || rc=$?
    if [ "$rc" -eq 2 ]; then
      common_dir="$(_harness_git_common_dir "$CLAUDE_PROJECT_DIR")"
      if [ "${common_dir##*/}" = ".git" ] && _harness_plugin_enabled_in "${common_dir%/.git}"; then
        printf '%s\n' "${common_dir%/.git}"
        return 0
      fi
    fi
    printf '%s\n' "$CLAUDE_PROJECT_DIR"
    return 0
  fi
  common_dir="$(_harness_git_common_dir "$workspace")"
  if [ "${common_dir##*/}" = ".git" ]; then
    printf '%s\n' "${common_dir%/.git}"
  elif top="$(git -C "$workspace" rev-parse --show-toplevel 2>/dev/null)" && [ -n "$top" ]; then
    printf '%s\n' "$top"
  else
    printf '%s\n' "$workspace"
  fi
}

# Return 1 when the session project enables the plugin and $1 lies under it or shares its git common dir, 0 otherwise.
harness_is_ignored() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  local root real_ws real_root root_common
  root="$(harness_project_root "$workspace")"
  _harness_plugin_enabled_in "$root" || return 0
  real_ws="$(unset CDPATH && cd -P -- "$workspace" 2>/dev/null && pwd -P)" || return 0
  real_root="$(unset CDPATH && cd -P -- "$root" 2>/dev/null && pwd -P)" || return 0
  case "$real_ws/" in
    "$real_root"/*) return 1 ;;
  esac
  root_common="$(_harness_git_common_dir "$real_root")"
  [ -n "$root_common" ] && [ "$root_common" = "$(_harness_git_common_dir "$real_ws")" ] && return 1
  return 0
}

# Return active symbolic branch name (including unborn branches), or "HEAD" when detached.
harness_branch_name() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  local branch=""
  if branch="$(git -C "$workspace" symbolic-ref --quiet --short HEAD 2>/dev/null)" && [ -n "$branch" ]; then
    printf '%s\n' "$branch"
  else
    printf 'HEAD\n'
  fi
}

# Convert a branch or worktree name into the canonical filesystem-safe slug.
_harness_slugify() {
  local raw="${1:-}"
  local slug
  slug="$(printf '%s' "$raw" | LC_ALL=C sed -E 's/[^A-Za-z0-9]+/-/g; s/^-+//; s/-+$//')"
  if [ -z "$slug" ]; then
    slug="default"
  fi
  printf '%s\n' "$slug"
}

# Return filesystem-safe branch slug (<branch-with-hyphens>, detached-wt-<name>, or detached-<7-char-sha>).
harness_branch_slug() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  local branch=""
  if branch="$(git -C "$workspace" symbolic-ref --quiet --short HEAD 2>/dev/null)" && [ -n "$branch" ]; then
    _harness_slugify "$branch"
    return 0
  fi

  local git_dirs="" raw_gd="" raw_cd=""
  if git_dirs="$(git -C "$workspace" rev-parse --git-dir --git-common-dir 2>/dev/null)" && [ -n "$git_dirs" ]; then
    {
      IFS= read -r raw_gd || true
      IFS= read -r raw_cd || true
    } <<EOF
$git_dirs
EOF
    if [ -n "$raw_gd" ] && [ -n "$raw_cd" ]; then
      local gd_abs cd_abs real_gd="" real_cd=""
      case "$raw_gd" in
        /*) gd_abs="$raw_gd" ;;
        *) gd_abs="$workspace/$raw_gd" ;;
      esac
      case "$raw_cd" in
        /*) cd_abs="$raw_cd" ;;
        *) cd_abs="$workspace/$raw_cd" ;;
      esac
      real_gd="$(unset CDPATH && cd -P -- "$gd_abs" 2>/dev/null && pwd -P || true)"
      real_cd="$(unset CDPATH && cd -P -- "$cd_abs" 2>/dev/null && pwd -P || true)"
      if [ -n "$real_gd" ] && [ -n "$real_cd" ] && [ "$real_gd" != "$real_cd" ]; then
        local wt_parent wt_name
        wt_parent="$(basename "$(dirname "$real_gd")")"
        wt_name="$(basename "$real_gd")"
        if [ "$wt_parent" = "worktrees" ] && [ -n "$wt_name" ]; then
          printf 'detached-wt-%s\n' "$(_harness_slugify "$wt_name")"
          return 0
        fi
      fi
    fi
  fi

  local short_sha=""
  if short_sha="$(git -C "$workspace" rev-parse --short=7 HEAD 2>/dev/null)" && [ -n "$short_sha" ]; then
    printf 'detached-%s\n' "$short_sha"
  else
    printf 'detached-unknown\n'
  fi
}

# Ensure $workspace/.harness/state/<slug> exists, idempotently exclude .harness/ in git, and print state dir path.
harness_state_dir() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  local slug
  slug="$(harness_branch_slug "$workspace")"
  local state_dir="$workspace/.harness/state/$slug"

  mkdir -p "$state_dir"

  if git -C "$workspace" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    local exclude_rel=""
    exclude_rel="$(git -C "$workspace" rev-parse --git-path info/exclude 2>/dev/null || true)"
    if [ -n "$exclude_rel" ]; then
      local exclude_file
      if [[ "$exclude_rel" == /* ]]; then
        exclude_file="$exclude_rel"
      else
        exclude_file="$workspace/$exclude_rel"
      fi
      mkdir -p "$(dirname "$exclude_file")"
      [ -f "$exclude_file" ] || : > "$exclude_file"
      if ! grep -Fqx '.harness/' "$exclude_file" 2>/dev/null; then
        if [ -s "$exclude_file" ] && [ -n "$(tail -c 1 "$exclude_file")" ]; then
          printf '\n' >> "$exclude_file"
        fi
        printf '.harness/\n' >> "$exclude_file"
      fi
    fi
  fi

  printf '%s\n' "$state_dir"
}

# Compute deterministic git tree SHA excluding docs/walkthroughs/* and docs/parking-lot.md ("UNBORN" if no HEAD).
harness_code_tree_sha() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  if ! git -C "$workspace" rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
    printf 'UNBORN\n'
    return 0
  fi

  local tab=$'\t'
  git -C "$workspace" -c core.quotePath=true ls-tree -r HEAD \
    | { grep -Ev "${tab}docs/(walkthroughs/|parking-lot\\.md\$)" || true; } \
    | git -C "$workspace" hash-object --stdin
}

# Compute deterministic git tree SHA over runtime/enforcement surfaces excluding tests/* and docs ("UNBORN" if no HEAD).
harness_security_tree_sha() {
  local workspace="${1:-${WORKSPACE_ROOT:-$PWD}}"
  if ! git -C "$workspace" rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
    printf 'UNBORN\n'
    return 0
  fi

  local tab=$'\t'
  git -C "$workspace" -c core.quotePath=true ls-tree -r HEAD \
    | { grep -Ev "${tab}(tests/|docs/(superpowers|walkthroughs|canon)/|docs/parking-lot\\.md\$|README\\.md\$)" || true; } \
    | git -C "$workspace" hash-object --stdin
}

# Verify markdown content string ends with a non-empty Technical Glossary / Teknik Terimler Sözlüğü H2 section,
# ignoring headings and lines inside fenced code blocks.
harness_has_glossary_section() {
  local text="${1:-}"
  [ -n "$text" ] || return 1

  printf '%s\n' "$text" | jq -Rse '
    split("\n")
    | map(sub("\r$"; ""))
    | reduce .[] as $line (
        {
          in_fence: false,
          fence_len: 0,
          has_h2: false,
          last_h2_is_glossary: false,
          seen_sep: false,
          data_after_sep: false,
          has_bullet_or_row: false
        };
        if .in_fence then
          if ($line | test("^[ \t]*`{3,}[ \t]*$")) and (($line | match("^[ \t]*(`{3,})[ \t]*$").captures[0].length) >= .fence_len) then
            .in_fence = false | .fence_len = 0
          else
            .
          end
        elif ($line | test("^[ \t]*`{3,}")) then
          .in_fence = true | .fence_len = ($line | match("^[ \t]*(`{3,})").captures[0].length)
        elif ($line | test("^## ")) then
          .has_h2 = true
          | .seen_sep = false
          | .data_after_sep = false
          | .has_bullet_or_row = false
          | .last_h2_is_glossary = ($line | test("^## ([0-9]+\\. )?(Teknik Terimler Sözlüğü|Technical Glossary)[[:space:]]*$"))
        elif .last_h2_is_glossary then
          if ($line | test("^\\|[[:space:]:|-]+\\|[[:space:]]*$")) then
            .seen_sep = true
          elif .seen_sep then
            if ($line | test("^\\|")) and (($line | test("^\\|[[:space:]]*$")) | not) then
              .data_after_sep = true
            else
              .
            end
          else
            if ($line | test("^[[:space:]]*[-*][[:space:]]+\\*\\*[^*]+\\*\\*")) or ($line | test("^\\|[^-]")) then
              .has_bullet_or_row = true
            else
              .
            end
          end
        else
          .
        end
      )
    | .has_h2 and .last_h2_is_glossary and (if .seen_sep then .data_after_sep else .has_bullet_or_row end)
  ' >/dev/null 2>&1
}

# Validate a PR/merge walkthrough markdown string against:
#   1. >= 2 ```mermaid diagrams
#   2. No unedited template placeholders
#   3. Mandatory '## Dosya Bazlı Değişiklik Analizi' (or '## File-by-File Change Analysis') H2 section
#   4. 100% coverage of all changed/created/deleted files in $2 (excluding docs/walkthroughs/* and docs/parking-lot.md)
#   5. Non-shallow per-file 'Ne Değişti/Üretildi/Silindi' (What) and 'Neden Değişti/Üretildi/Silindi' (Why) explanations
# Prints an actionable English error reason on stdout and returns 1 on failure; returns 0 on success.
harness_validate_walkthrough() {
  local wt_text="${1:-}"
  local diff_files_raw="${2:-}"

  if [ -z "$wt_text" ]; then
    printf 'walkthrough file in docs/walkthroughs/*.md is empty.\n'
    return 1
  fi

  WT_TEXT="$wt_text" DIFF_FILES_RAW="$diff_files_raw" python3 -B "$(harness_core_python)" validate-walkthrough
}
