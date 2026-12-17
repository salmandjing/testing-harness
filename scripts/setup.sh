#!/usr/bin/env bash
# Set this folder up: check git and uv, install the Python packages, check the command line
# starts, and say whether voice testing's extra (Node.js 22 or later) is here. Safe to run again.
# It touches nothing outside this folder: no project, no credentials file, no org.
#
#   bash scripts/setup.sh
if [ -z "${BASH_VERSION:-}" ]; then
  echo "setup: run it with bash: bash scripts/setup.sh" >&2
  exit 2
fi
set -u

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      echo "usage: bash scripts/setup.sh"
      echo "Checks git and uv, installs the packages (uv sync), checks the command line starts,"
      echo "and says whether Node.js 22 or later is here for voice testing. Safe to run again."
      exit 0 ;;
    *) echo "usage: bash scripts/setup.sh" >&2; exit 2 ;;
  esac
done

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo" || exit 1

row() { printf '  %-8s %s\n' "$1" "$2"; }
fix() {
  echo >&2
  echo "Something to fix: $1" >&2
  shift
  for line in "$@"; do echo "$line" >&2; done
  echo "Then run this again: bash scripts/setup.sh" >&2
  exit 1
}

system=$(uname -s 2>/dev/null || echo unknown)
case "$system" in
  Darwin|Linux) ;;
  MINGW*|MSYS*|CYGWIN*)
    fix "this is Windows. The tool runs on macOS or Linux; on Windows, use WSL." \
      "Install WSL (in PowerShell: wsl --install), open Ubuntu, and clone the repo there." ;;
  *) fix "this system ($system) is not macOS or Linux, which the tool needs." ;;
esac

[ -f "$repo/pyproject.toml" ] || fix "$repo is not a whole copy of the tool (pyproject.toml is missing)." \
  "Clone it again."

# A folder a cloud drive syncs would copy each org's client secret, the OpenAI key and every test
# call's recording off this machine. The real path, so a Desktop linked into OneDrive counts.
# The same check as src/testing_harness/synced.py, which every command makes.
real=$(pwd -P)
home_real=$(cd "$HOME" 2>/dev/null && pwd -P || echo "$HOME")
drive=""
case "$real/" in
  */Library/CloudStorage/OneDrive*) drive=OneDrive ;;
  */Library/CloudStorage/GoogleDrive*) drive="Google Drive" ;;
  */Library/CloudStorage/Dropbox*) drive=Dropbox ;;
  */Library/CloudStorage/Box*) drive=Box ;;
  */Library/CloudStorage/*/*) drive="a cloud drive" ;;
  */Library/Mobile\ Documents/*/*) drive="iCloud Drive" ;;
  "$home_real"/OneDrive/*|"$home_real"/OneDrive\ -\ *) drive=OneDrive ;;
  "$home_real"/Dropbox/*|"$home_real"/Dropbox\ \(*) drive=Dropbox ;;
  "$home_real"/Google\ Drive/*) drive="Google Drive" ;;
esac
if [ -n "$drive" ]; then
  fix "this folder is in $drive, which copies it off this machine." \
    "The tool keeps each org's client secret, the OpenAI key and every test call's recording here," \
    "and they would go with it. Move the folder somewhere $drive does not sync, such as your" \
    "home folder (for example ~/testing-harness), and run setup there."
fi

echo "Setting up the AVA Testing Harness in $repo"
echo

if ! command -v git >/dev/null 2>&1; then
  row git "missing"
  if [ "$system" = Darwin ]; then
    fix "git is not installed. Install it (Apple's command line tools; a window opens) with:" \
      "  xcode-select --install"
  fi
  fix "git is not installed. Install it with your system's package manager."
fi
row git "$(git --version)"

uv=""
if command -v uv >/dev/null 2>&1; then
  uv=uv
else
  for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    [ -x "$candidate" ] && { uv="$candidate"; break; }
  done
fi
if [ -z "$uv" ]; then
  row uv "missing"
  if [ "$system" = Darwin ] && command -v brew >/dev/null 2>&1; then
    install="brew install uv"
  else
    install="curl -LsSf https://astral.sh/uv/install.sh | sh"
  fi
  fix "uv is not installed. It finds or downloads Python 3.12 or later and installs this folder's packages, for your user only." \
    "Install it with:" "  $install"
fi
row uv "$("$uv" --version 2>/dev/null || echo found)"

log=$(mktemp "${TMPDIR:-/tmp}/th-setup.XXXXXX")
trap 'rm -f "$log"' EXIT
if ! "$uv" sync --locked >"$log" 2>&1; then
  row packages "uv sync failed; its last lines:"
  tail -n 8 "$log" | sed 's/^/    /' >&2
  fix "uv sync could not install the packages." \
    "Check the network (a VPN or proxy can block it). If uv is old, update it (uv self update, or brew upgrade uv)."
fi
row packages "installed (uv sync)"

if ! "$uv" run --locked th --version >"$log" 2>&1; then
  row th "the command line did not start; its last lines:"
  tail -n 8 "$log" | sed 's/^/    /' >&2
  fix "the command line (uv run th) does not start." "If you changed files here, git status shows which."
fi
row th "$(cat "$log")"

# Voice testing only: the Monitor needs nothing more.
node_line="not installed: only voice testing needs it (Node.js 22 or later, from nodejs.org)"
if command -v node >/dev/null 2>&1; then
  node_version=$(node --version 2>/dev/null || echo "")
  node_major=$(printf '%s' "$node_version" | sed -E 's/^v([0-9]+).*/\1/')
  case "$node_major" in
    ''|*[!0-9]*) node_line="found, but its version did not print: voice testing needs 22 or later" ;;
    *) if [ "$node_major" -ge 22 ]; then node_line="$node_version (voice testing can run)"
       else node_line="$node_version is too old for voice testing, which needs 22 or later"; fi ;;
  esac
fi
row Node.js "$node_line"

echo
echo "Ready. No project, credentials file or org was touched."
echo
echo "Next, open Claude Code in this folder and type:  /setup"
echo "Or by hand, as SETUP.md shows:"
echo "  uv run th <ID> start --brand \"<who your callers think they phone>\""
