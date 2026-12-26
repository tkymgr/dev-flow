#!/bin/sh
# Standalone entry point. No checkout, Python or Git required.
set -eu
die() { echo "dev-flow: $*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
case "$*" in
  '') mixed=yes ;;
  --codex-only) mixed=no ;;
  *) die 'Usage: sh bootstrap.sh [--codex-only]' ;;
esac

export CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
target="$CODEX_HOME/skills/dev-flow"
if [ -e "$target" ] || [ -L "$target" ]; then
    [ -f "$target/scripts/install_global.py" ] && grep -qx 'name: dev-flow' "$target/SKILL.md" ||
        die "Existing destination left unchanged: $target"
fi
os=$(uname -s)
echo "Platform: $os $(uname -m)"
case "$os" in
  Darwin)
    for prefix in /opt/homebrew /usr/local; do
        if [ -x "$prefix/bin/brew" ]; then PATH="$prefix/bin:$PATH"; break; fi
    done ;;
  Linux) ;;
  *) die "Unsupported platform: $os" ;;
esac
export PATH="$PATH:$HOME/.local/bin"

find_python() {
    for py in python3 python3.15 python3.14 python3.13 python3.12 python3.11 python; do
        if has "$py" && "$py" -I -c 'import sys; sys.exit(sys.version_info < (3,11))' 2>/dev/null; then
            return 0
        fi
    done
    return 1
}
admin() {
    if [ "$(id -u)" = 0 ]; then "$@"
    elif has sudo; then sudo -n "$@" || die "Check package manager output and sudo authorization, then retry."
    else die 'Administrator access required for system packages.'
    fi
}
install_packages() {
    [ "$#" -gt 0 ] || return 0
    echo "Installing: $*"
    if [ "$os" = Darwin ]; then
        if ! has brew; then
            installer=$(mktemp)
            trap 'rm -f "$installer"' EXIT
            curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$installer"
            NONINTERACTIVE=1 /bin/bash "$installer" ||
                die 'Homebrew needs administrator approval or Apple Command Line Tools. Complete setup and retry.'
            PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
        fi
        brew install "$@"
    elif has apt-get; then
        admin apt-get update
        admin apt-get install -y --no-install-recommends "$@" ca-certificates
    elif has dnf; then
        admin dnf install -y "$@" ca-certificates
    else
        die "No supported package manager. Missing: $*"
    fi
    hash -r
}

set --
if ! find_python; then
    if [ "$os" = Darwin ]; then set -- "$@" python; else set -- "$@" python3; fi
fi
if ! git --version >/dev/null 2>&1; then set -- "$@" git; fi
if ! has gh; then set -- "$@" gh; fi
need_ai=no
if ! has codex || { [ "$mixed" = yes ] && ! has claude; }; then need_ai=yes; fi
if [ "$need_ai" = yes ] && ! has npm; then
    if [ "$os" = Darwin ]; then set -- "$@" node; else set -- "$@" nodejs npm; fi
fi
install_packages "$@"
find_python || die 'Python 3.11+ unavailable from system packages. Install a supported interpreter and retry.'
"$py" --version
git --version
gh --version
if [ "$need_ai" = yes ]; then
    node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 18 ? 1 : 0)' ||
        die 'Node.js 18+ required for the AI CLIs.'
    set --
    if ! has codex; then set -- "$@" @openai/codex; fi
    if [ "$mixed" = yes ] && ! has claude; then set -- "$@" @anthropic-ai/claude-code; fi
    if [ "$#" -gt 0 ]; then
        npm install --global --prefix "$HOME/.local" "$@"
        echo "For subsequent sessions include $HOME/.local/bin on PATH."
    fi
fi
mkdir -p "$CODEX_HOME"
codex --version
if [ "$mixed" = yes ]; then claude --version; fi

helper="$CODEX_HOME/skills/.system/skill-installer/scripts/install-skill-from-github.py"
if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    if [ -f "$helper" ]; then
        "$py" -B "$helper" --repo tkymgr/dev-flow --path . --name dev-flow
    else
        git clone --depth 1 https://github.com/tkymgr/dev-flow.git "$target"
    fi
fi
"$py" -B "$target/scripts/install_global.py" --check
if [ "$mixed" = no ]; then echo "Use start --models \"$target/templates/models-codex.toml\""; fi
