# Sourced by lefthook (`rc` in the root lefthook.yml) before every hook command.
# Git hooks run without the interactive shell setup and from the repository root, so put the tools
# pinned in client/mise.toml (node, pnpm, actionlint, hadolint, gitleaks) first on PATH. Do not
# test for them with `command -v`: a mise shim passes it and then fails for want of a version.
if command -v mise >/dev/null 2>&1; then
  eval "$(mise env --cd "$(git rev-parse --show-toplevel)/client" --shell bash)"
fi
