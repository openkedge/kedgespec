#!/usr/bin/env bash
# Ready-to-run E5b Hard-Frontier (S7-S10) Execution Package for Another Machine
# Usage:
#   ./eval/run_e5b_package.sh --dry-run                 # Validate S7-S10 fixtures locally (0 LLM calls)
#   ./eval/run_e5b_package.sh --sglang                  # Run Qwen/Qwen3-8B via local SGLang (:30000)
#   ./eval/run_e5b_package.sh --codex                   # Run GPT-5.6 via codex-cli
#   ./eval/run_e5b_package.sh --claude                  # Run claude-fable-5 via claude-cli
#   ./eval/run_e5b_package.sh --all                     # Run all 3 model families + render e5b_table.tex
#   ./eval/run_e5b_package.sh --render                  # Validate existing results/e5b_*.json -> e5b_table.tex
#
# Recommended Python: Python 3.13.9 venv created from eval/requirements.lock
# (override via PYTHON_BIN=/path/to/python3.13)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_DIR="${SCRIPT_DIR}/results"
GEN_DIR="${SCRIPT_DIR}/generated"
SEEDS=(101 202 303 404 505)

if [[ -n "${PYTHON_BIN:-}" ]]; then
  PY="${PYTHON_BIN}"
elif [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PY="${REPO_ROOT}/.venv/bin/python"
elif [[ -x "${REPO_ROOT}/build/e5-venv/bin/python" ]]; then
  PY="${REPO_ROOT}/build/e5-venv/bin/python"
else
  PY="$(command -v python3)"
fi

echo "Using Python: ${PY} ($("${PY}" --version))"
mkdir -p "${OUT_DIR}" "${GEN_DIR}"

run_dry() {
  "${PY}" "${SCRIPT_DIR}/run_e5_llm_pilot.py" \
    --backend dry-run \
    --suite frontier-hard \
    --seeds 101 \
    --output /tmp/e5b_dry_run.json
  "${PY}" "${SCRIPT_DIR}/process_results.py" \
    --e5-inputs /tmp/e5b_dry_run.json \
    --e5-validate-only
  rm -f /tmp/e5b_dry_run.json
  echo "E5b dry-run and schema validation PASSED."
}

run_sglang() {
  "${PY}" "${SCRIPT_DIR}/run_e5_llm_pilot.py" \
    --backend openai-compat \
    --base-url "${SGLANG_URL:-http://127.0.0.1:30000/v1}" \
    --model "${SGLANG_MODEL:-Qwen/Qwen3-8B}" \
    --extra-body '{"chat_template_kwargs": {"enable_thinking": false}}' \
    --suite frontier-hard \
    --seeds "${SEEDS[@]}" \
    --temperature 0.2 \
    --output "${OUT_DIR}/e5b_sglang_qwen3_8b.json"
}

run_codex() {
  "${PY}" "${SCRIPT_DIR}/run_e5_llm_pilot.py" \
    --backend codex-cli \
    --suite frontier-hard \
    --seeds "${SEEDS[@]}" \
    --output "${OUT_DIR}/e5b_codex_cli.json"
}

run_claude() {
  "${PY}" "${SCRIPT_DIR}/run_e5_llm_pilot.py" \
    --backend claude-cli \
    --suite frontier-hard \
    --seeds "${SEEDS[@]}" \
    --output "${OUT_DIR}/e5b_claude_cli.json"
}

render_table() {
  "${PY}" "${SCRIPT_DIR}/process_results.py" \
    --e5-inputs \
      "${OUT_DIR}/e5b_sglang_qwen3_8b.json" \
      "${OUT_DIR}/e5b_codex_cli.json" \
      "${OUT_DIR}/e5b_claude_cli.json" \
    --e5-model-labels \
      e5b_codex_cli.json=GPT-5.6 \
      e5b_claude_cli.json=claude-fable-5 \
    --e5-table-label tab:e5b-results \
    --e5-suite-title "Experiment E5b — Exploratory Hard-Frontier Suite S7--S10" \
    --e5-tex-out "${GEN_DIR}/e5b_table.tex"
  echo "Generated ${GEN_DIR}/e5b_table.tex"
}

case "${1:---dry-run}" in
  --dry-run) run_dry ;;
  --sglang)  run_sglang ;;
  --codex)   run_codex ;;
  --claude)  run_claude ;;
  --all)     run_sglang; run_codex; run_claude; render_table ;;
  --render)  render_table ;;
  *)
    echo "Usage: $0 [--dry-run|--sglang|--codex|--claude|--all|--render]" >&2
    exit 2
    ;;
esac
