#!/usr/bin/env bash
# PostToolUse hook: checks the client/ file Claude just edited and reports problems back (exit code 2).
set -uo pipefail

client="${CLAUDE_PROJECT_DIR:-$(pwd)}/client"
file=$(jq -r '.tool_input.file_path // empty' 2>/dev/null)
case "$file" in
  "$client"/*) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0
file=${file#"$client"/}
case "$file" in node_modules/*|dist/*|src/shared/api/generated/*) exit 0 ;; esac

cd "$client" || exit 0
command -v pnpm >/dev/null 2>&1 || eval "$(mise env -s bash 2>/dev/null)"
command -v pnpm >/dev/null 2>&1 || exit 0

output=""
run() { local result; if ! result=$("$@" 2>&1); then output+="\$ $*"$'\n'"$result"$'\n'; fi; }

case "$file" in
  *.ts|*.tsx|*.mjs)
    run pnpm exec prettier --check "$file"
    run pnpm exec eslint --max-warnings 0 --no-warn-ignored "$file"
    ;;
  *.module.css)
    run pnpm exec prettier --check "$file"
    run pnpm exec stylelint "$file"
    pnpm css:types >/dev/null 2>&1
    ;;
  *.css)
    run pnpm exec prettier --check "$file"
    run pnpm exec stylelint "$file"
    ;;
  *.json|*.md|*.yml|*.yaml|*.html)
    run pnpm exec prettier --check --ignore-unknown "$file"
    ;;
esac

if [ -n "$output" ]; then
  printf 'Checks failed for %s. Fix the problems (run `pnpm fmt` for formatting):\n%s' "$file" "$output" >&2
  exit 2
fi
exit 0
