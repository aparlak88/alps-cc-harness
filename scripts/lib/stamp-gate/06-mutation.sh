# shellcheck shell=bash
# Alps CC Harness - stamp-gate.sh: mutation gate and lessons-suggest subcommands.
# Sourced by scripts/stamp-gate.sh; relies on its globals (SCRIPT_DIR, WORKSPACE).

cmd_mutation() {
  local py_args=(mutation-gate --workspace "$WORKSPACE")

  while [ $# -gt 0 ]; do
    case "$1" in
      --auto-stamp)
        py_args+=(--auto-stamp)
        shift
        ;;
      --reset-rounds)
        py_args+=(--reset-rounds)
        shift
        ;;
      --dry-run)
        py_args+=(--dry-run)
        shift
        ;;
      --full)
        py_args+=(--full)
        shift
        ;;
      --incremental)
        py_args+=(--incremental)
        shift
        ;;
      --threshold)
        [ $# -ge 2 ] || { echo "Error: --threshold requires a number" >&2; exit 1; }
        py_args+=(--threshold "$2")
        shift 2
        ;;
      --threshold=*)
        py_args+=(--threshold "${1#--threshold=}")
        shift
        ;;
      --llm-report)
        [ $# -ge 2 ] || { echo "Error: --llm-report requires a file path" >&2; exit 1; }
        py_args+=(--llm-report "$2")
        shift 2
        ;;
      --llm-report=*)
        py_args+=(--llm-report "${1#--llm-report=}")
        shift
        ;;
      *)
        echo "Error: unknown argument for mutation: $1" >&2
        exit 1
        ;;
    esac
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}

cmd_lessons_suggest() {
  if [ $# -gt 0 ]; then
    echo "Error: unexpected arguments for lessons-suggest: $*" >&2
    exit 1
  fi

  python3 -B "$(harness_core_python)" lessons-suggest --workspace "$WORKSPACE"
}

cmd_retro() {
  local py_args=(retro --workspace "$WORKSPACE")

  while [ $# -gt 0 ]; do
    case "$1" in
      --last)
        [ $# -ge 2 ] || { echo "Error: --last requires a number" >&2; exit 1; }
        py_args+=(--last "$2")
        shift 2
        ;;
      --last=*)
        py_args+=(--last "${1#--last=}")
        shift
        ;;
      --out)
        [ $# -ge 2 ] || { echo "Error: --out requires a file path" >&2; exit 1; }
        py_args+=(--out "$2")
        shift 2
        ;;
      --out=*)
        py_args+=(--out "${1#--out=}")
        shift
        ;;
      *)
        echo "Error: unknown argument for retro: $1" >&2
        exit 1
        ;;
    esac
  done

  python3 -B "$(harness_core_python)" "${py_args[@]}"
}
