#!/usr/bin/env bash
# Run one factorial execution for a student: every model, or one model.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ZIP="$ROOT/programs/factorial-X.zip"
MODELS_FILE="$ROOT/scripts/slms.txt"
SESSION="FACTORIAL"

usage() {
  cat <<'EOF'
Usage:
  scripts/run-execution.sh --student STUDENT_ID --exec N [--model MODEL]

STUDENT_ID is the identifier you were given, such as up704342.
--exec is the execution number, from 1 to 10. The script stores it as
exec-01 through exec-10.

With no --model, every model in scripts/slms.txt is run in order.
With --model, only that model is run. Use the name from scripts/slms.txt,
for example qwen3.5:9b or nvidia/nemotron-3-ultra-550b-a55b:free.
The directory slug also works, for example qwen3.5-9b.

Each model is stored at:

  programs/<student-id>/exec-NN/factorial-<model>

When that directory does not exist, the script unpacks programs/factorial-X.zip
there and renames factorial-X to factorial-<model>. It then asks the model
about every mutant, exports the test set, executes it in Proteum, and writes
the alive/dead CSV.

A directory that already exists is continued, not replaced. Equivalence
answers already in the JSONL file are skipped. A Proteum session that already
has a test report from this run is not imported again. Delete the model
directory to start that model over. Starting over repeats the model calls.
EOF
}

rel_to_root() {
  local path="$1"
  printf '%s\n' "${path#"$ROOT"/}"
}

program_dir_for() {
  local student="$1"
  local exec_name="$2"
  local model="$3"
  local short="${model##*/}"
  local slug="${short//:/-}"
  printf '%s\n' "$ROOT/programs/${student}/${exec_name}/factorial-${slug}"
}

json_for() {
  local program="$1"
  local provider="$2"
  local model="$3"
  local file_model="${model//\//__}"
  file_model="${file_model//:/-}"
  printf '%s\n' "$program/result/${provider}__${file_model}.jsonl"
}

load_seed_reports() {
  SEED_REPORTS="$(unzip -l "$ZIP" | sed -n 's|.* factorial-X/\(FACTORIAL_[^[:space:]]*\.lst\)$|\1|p')"
  if [[ -z "$SEED_REPORTS" ]]; then
    echo "No FACTORIAL report found in $ZIP" >&2
    return 1
  fi
}

load_catalog() {
  providers=()
  models=()
  reasonings=()
  local line provider model reasoning field
  local -a fields=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%%#*}"
    line="${line//$'\r'/}"
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    [[ -z "$line" ]] && continue
    IFS=',' read -ra fields <<< "$line"
    local -a kept=()
    for field in "${fields[@]}"; do
      field="${field#"${field%%[![:space:]]*}"}"
      field="${field%"${field##*[![:space:]]}"}"
      [[ -z "$field" ]] && continue
      kept+=("$field")
    done
    if [[ ${#kept[@]} -lt 3 ]]; then
      echo "Model list line needs provider, model, and reasoning (true or false): $line" >&2
      return 1
    fi
    reasoning="${kept[${#kept[@]}-1],,}"
    if [[ "$reasoning" != "true" && "$reasoning" != "false" ]]; then
      echo "Reasoning must be true or false: $line" >&2
      return 1
    fi
    unset 'kept[${#kept[@]}-1]'
    provider="${kept[0]}"
    if [[ ${#kept[@]} -ge 3 && "${kept[1]}" == "$provider" ]]; then
      model="${kept[2]}"
    else
      model="${kept[1]}"
    fi
    if [[ -z "$provider" || -z "$model" || "$provider" == "$model" ]]; then
      echo "Model list line needs a provider and a model: $line" >&2
      return 1
    fi
    providers+=("$provider")
    models+=("$model")
    reasonings+=("$reasoning")
  done < "$MODELS_FILE"
  if [[ ${#models[@]} -eq 0 ]]; then
    echo "No models in $MODELS_FILE" >&2
    return 1
  fi
}

select_models() {
  selected_providers=()
  selected_models=()
  selected_reasonings=()
  local index short slug
  if [[ -z "$ONLY_MODEL" ]]; then
    selected_providers=("${providers[@]}")
    selected_models=("${models[@]}")
    selected_reasonings=("${reasonings[@]}")
    return 0
  fi
  for index in "${!models[@]}"; do
    short="${models[$index]##*/}"
    slug="${short//:/-}"
    if [[ "$ONLY_MODEL" == "${models[$index]}" || "$ONLY_MODEL" == "$slug" ]]; then
      selected_providers+=("${providers[$index]}")
      selected_models+=("${models[$index]}")
      selected_reasonings+=("${reasonings[$index]}")
    fi
  done
  if [[ ${#selected_models[@]} -eq 0 ]]; then
    echo "Model not listed in $MODELS_FILE: $ONLY_MODEL" >&2
    printf '  %s\n' "${models[@]}" >&2
    return 1
  fi
  if [[ ${#selected_models[@]} -gt 1 ]]; then
    echo "Model matched more than one line: $ONLY_MODEL" >&2
    return 1
  fi
}

ensure_program() {
  local dest="$1"
  local parent tmp
  if [[ -d "$dest" ]]; then
    if [[ ! -d "$dest/mutants" || ! -f "$dest/FACTORIAL.PTM" ]]; then
      echo "Existing directory is not a factorial session: $dest" >&2
      return 1
    fi
    echo "Continuing existing directory $dest"
    return 0
  fi
  parent="$(dirname "$dest")"
  mkdir -p "$parent"
  tmp="$(mktemp -d "$parent/.unpack.XXXXXX")"
  if ! unzip -q "$ZIP" -d "$tmp"; then
    rm -rf "$tmp"
    echo "Could not unpack $ZIP" >&2
    return 1
  fi
  if [[ ! -d "$tmp/factorial-X" ]]; then
    rm -rf "$tmp"
    echo "$ZIP did not contain factorial-X/" >&2
    return 1
  fi
  mv "$tmp/factorial-X" "$dest"
  rm -rf "$tmp"
  echo "Unpacked factorial-X.zip to $dest"
}

already_executed() {
  local dir="$1"
  local name
  while IFS= read -r name; do
    [[ -z "$name" ]] && continue
    if ! grep -Fxq -- "$name" <<< "$SEED_REPORTS"; then
      return 0
    fi
  done < <(find "$dir" -maxdepth 1 -name 'FACTORIAL_*.lst' -printf '%f\n')
  return 1
}

run_model() {
  local provider="$1"
  local model="$2"
  local reasoning="${3:-false}"
  local program json program_rel json_rel
  program="$(program_dir_for "$STUDENT" "$EXEC_NAME" "$model")"
  json="$(json_for "$program" "$provider" "$model")"
  program_rel="$(rel_to_root "$program")"
  json_rel="$(rel_to_root "$json")"

  echo "=== [$EXEC_NAME] $provider $model reasoning=$reasoning ==="
  ensure_program "$program" || return 1

  echo "=== [$model] ask equivalence ==="
  if [[ "$provider" == "openrouter" ]]; then
    export OPENROUTER_REASONING="$reasoning"
    unset OLLAMA_THINK
  else
    export OLLAMA_THINK="$reasoning"
    unset OPENROUTER_REASONING
  fi
  if ! scripts/container.sh python scripts/02-ask-equivalence.py \
      --mutants-dir "$program_rel/mutants" \
      --session "$SESSION" \
      --provider "$provider" \
      --model "$model" \
      --all < /dev/null; then
    echo "!!! [$model] equivalence failed, skipping the rest of this model" >&2
    return 1
  fi

  echo "=== [$model] export results ==="
  if ! scripts/container.sh python scripts/03-export-results.py \
      --program "$program_rel" \
      --json "$json_rel" \
      --session "$SESSION" \
      --out testset < /dev/null; then
    echo "!!! [$model] export failed" >&2
    return 1
  fi

  if already_executed "$program"; then
    echo "=== [$model] Proteum already executed a test set; not importing again ==="
  elif ! compgen -G "$program/testset/*.tes" > /dev/null; then
    echo "=== [$model] no test cases; skipping Proteum execution ==="
  else
    echo "=== [$model] run test set ==="
    if ! scripts/container.sh python scripts/04-run-testset.py \
        --program "$program_rel" \
        --session "$SESSION" \
        --testset "$program_rel/testset" < /dev/null; then
      echo "!!! [$model] test execution failed" >&2
      return 1
    fi
  fi

  echo "=== [$model] mutant status ==="
  if ! scripts/container.sh python scripts/05-report-mutant-status.py \
      --program "$program_rel" \
      --session "$SESSION" < /dev/null; then
    echo "!!! [$model] status report failed" >&2
    return 1
  fi
}

main() {
  local STUDENT="" EXEC_NAME="" ONLY_MODEL=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --student)
        [[ $# -ge 2 ]] || { echo "--student needs a value" >&2; return 1; }
        STUDENT="$2"
        shift 2
        ;;
      --exec)
        [[ $# -ge 2 ]] || { echo "--exec needs a value" >&2; return 1; }
        EXEC_NAME="$2"
        shift 2
        ;;
      --model)
        [[ $# -ge 2 ]] || { echo "--model needs a value" >&2; return 1; }
        ONLY_MODEL="$2"
        shift 2
        ;;
      --models)
        [[ $# -ge 2 ]] || { echo "--models needs a value" >&2; return 1; }
        MODELS_FILE="$2"
        shift 2
        ;;
      -h|--help)
        usage
        return 0
        ;;
      *)
        echo "Unknown argument: $1" >&2
        usage >&2
        return 1
        ;;
    esac
  done

  if [[ -z "$STUDENT" || -z "$EXEC_NAME" ]]; then
    usage >&2
    return 1
  fi
  if [[ ! "$STUDENT" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    echo "Student id must be letters, digits, dots, underscores, or hyphens: $STUDENT" >&2
    return 1
  fi
  if [[ ! "$EXEC_NAME" =~ ^([1-9]|10)$ ]]; then
    echo "Execution must be a number from 1 to 10: $EXEC_NAME" >&2
    return 1
  fi
  EXEC_NAME="$(printf 'exec-%02d' "$EXEC_NAME")"
  if [[ "$MODELS_FILE" != /* ]]; then
    MODELS_FILE="$ROOT/$MODELS_FILE"
  fi
  if [[ ! -f "$ZIP" ]]; then
    echo "Prepared session not found: $ZIP" >&2
    return 1
  fi
  if [[ ! -f "$MODELS_FILE" ]]; then
    echo "Model list not found: $MODELS_FILE" >&2
    return 1
  fi
  if ! command -v unzip >/dev/null 2>&1; then
    echo "unzip is not installed." >&2
    return 1
  fi

  cd "$ROOT"
  load_seed_reports || return 1
  load_catalog || return 1
  select_models || return 1

  local index
  local -a failed=()
  for index in "${!selected_models[@]}"; do
    if ! run_model "${selected_providers[$index]}" "${selected_models[$index]}" "${selected_reasonings[$index]}"; then
      failed+=("${selected_models[$index]}")
    fi
  done

  if [[ ${#failed[@]} -gt 0 ]]; then
    echo "Failed models: ${failed[*]}" >&2
    return 1
  fi
  echo "Execution $EXEC_NAME finished for $STUDENT."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
