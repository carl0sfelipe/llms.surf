#!/bin/bash
# browser-use-setup.sh — install the queue's browser executor (Browser Use) for this user.
#   - a venv in ~/.local/share/llms-surf/browser-use/venv with the browser-use package
#   - the shortcut ~/.local/bin/bu-run (same contract as glm-run / ds-run / go-run)
#   - shortcuts bu-run-glm and bu-run-go for model comparisons
# The browser profile lives in ~/.local/share/llms-surf/browser-use/profile, apart from the
# owner's own browser. Nothing here reads or prints a key.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$HOME/.local/share/llms-surf/browser-use"
mkdir -p "$DATA" "$HOME/.local/bin"
chmod 700 "$DATA"
if [ ! -x "$DATA/venv/bin/python" ]; then
  python3 -m venv "$DATA/venv"
fi
"$DATA/venv/bin/python" -m pip install --quiet --upgrade pip
# Pinned below 1.0 on purpose: 1.0 has the model write Python that runs on this machine
# ("a guard for an aligned model, not a sandbox"), and pages the agent reads can steer that model.
# 0.x picks one browser action per step and runs no model-written code.
"$DATA/venv/bin/python" -m pip install --quiet "browser-use>=0.9,<1.0"

write_shortcut() {  # name, extra env lines
  local f="$HOME/.local/bin/$1"
  {
    echo '#!/bin/bash'
    echo "# $1: browser executor for the queue (see $REPO/bin/browser-use-run.py)"
    printf '%s\n' "${@:2}"
    echo "exec \"$DATA/venv/bin/python\" \"$REPO/bin/browser-use-run.py\" \"\$@\""
  } > "$f"
  chmod 700 "$f"
}
write_shortcut bu-run
write_shortcut bu-run-glm 'export BU_BASE_URL="${BU_BASE_URL:-https://api.z.ai/api/coding/paas/v4}"' \
  'export BU_MODEL="${BU_MODEL:-glm-5.3-flash}"' 'export BU_KEY_ENV="${BU_KEY_ENV:-ZAI_API_KEY}"'
write_shortcut bu-run-go 'export BU_BASE_URL="${BU_BASE_URL:-https://opencode.ai/zen/go/v1}"' \
  'export BU_MODEL="${BU_MODEL:-deepseek-v4.1-flash}"' 'export BU_KEY_ENV="${BU_KEY_ENV:-OPENCODE_GO_API_KEY}"'
"$DATA/venv/bin/python" -c "import browser_use, importlib.metadata as m; print('browser-use', m.version('browser-use'))"
