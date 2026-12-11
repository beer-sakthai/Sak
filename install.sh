#!/usr/bin/env bash
# Install Sak and run its setup wizard.
#
#   curl -fsSL https://raw.githubusercontent.com/beer-sakthai/Sak/main/install.sh | bash
#
# Or from a checkout: ./install.sh
#
# Options:      --skip-setup   install only; run `sak setup` yourself later
# Environment:  SAK_INSTALL_DIR  where to clone (default: ~/Sak)
#               SAK_BRANCH       branch to clone (default: main)
#               SAK_REPO_URL     repository to clone (default: the GitHub repo)
#               SAK_UV_INSTALLER_SHA256  expected sha256 of the pinned uv installer (tests only)
set -euo pipefail

REPO_URL="${SAK_REPO_URL:-https://github.com/beer-sakthai/Sak.git}"
BRANCH="${SAK_BRANCH:-main}"
INSTALL_DIR="${SAK_INSTALL_DIR:-$HOME/Sak}"
RUN_SETUP=1
# uv installer pinned to a version and verified by hash before it runs.
UV_VERSION="0.13.14"
UV_INSTALLER_SHA256="${SAK_UV_INSTALLER_SHA256:-ff643032562f2ad4a85b0553e8c00193521b244b8dfbabaa8b10d4a02b8969b7}"

step() { printf '\033[1m==> %s\033[0m\n' "$*"; }
ok() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die() {
    printf '\033[31mError:\033[0m %s\n' "$*" >&2
    exit 1
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | cut -d' ' -f1
    else
        die "sha256sum or shasum is required to verify the uv installer."
    fi
}

install_uv() {
    local tmp
    tmp="$(mktemp)"
    curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" -o "$tmp" || {
        rm -f "$tmp"
        die "could not download the uv installer."
    }
    if [ "$(sha256_of "$tmp")" != "$UV_INSTALLER_SHA256" ]; then
        rm -f "$tmp"
        die "uv installer checksum mismatch; refusing to run it."
    fi
    sh "$tmp"
    rm -f "$tmp"
}

for arg in "$@"; do
    case "$arg" in
    --skip-setup) RUN_SETUP=0 ;;
    -h | --help)
        echo "Usage: install.sh [--skip-setup]"
        echo "Environment: SAK_INSTALL_DIR (default ~/Sak), SAK_BRANCH (default main), SAK_REPO_URL"
        exit 0
        ;;
    *)
        printf 'Error: unknown option %s (try --skip-setup)\n' "$arg" >&2
        exit 2
        ;;
    esac
done

command -v git >/dev/null 2>&1 || die "git is required. Install git, then run this again."

# 1. uv: installs Python and Sak's dependencies.
step "Checking uv"
if ! command -v uv >/dev/null 2>&1; then
    command -v curl >/dev/null 2>&1 || die "curl is required to install uv (https://docs.astral.sh/uv/)."
    echo "  uv not found; installing uv ${UV_VERSION} from https://astral.sh/uv"
    install_uv
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    command -v uv >/dev/null 2>&1 || die "uv was installed but is not on PATH. Open a new shell and run this again."
fi
ok "$(uv --version)"

# 2. Source: this checkout, else a clone in INSTALL_DIR.
step "Getting Sak"
script_dir=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$script_dir" ] && [ -d "$script_dir/personas/sakthai" ]; then
    SRC="$script_dir"
    ok "using this checkout: $SRC"
elif [ -d "$INSTALL_DIR/.git" ]; then
    SRC="$INSTALL_DIR"
    echo "  Updating $SRC"
    git -C "$SRC" pull --ff-only --quiet || warn "could not update $SRC; installing it as it is"
    ok "$SRC"
elif [ -e "$INSTALL_DIR" ]; then
    die "$INSTALL_DIR exists but is not a git clone. Move it, or set SAK_INSTALL_DIR to another path."
else
    git clone --quiet --branch "$BRANCH" "$REPO_URL" "$INSTALL_DIR"
    SRC="$INSTALL_DIR"
    ok "cloned into $SRC"
fi

# 3. The `sak` and `sakthai` commands, linked to the checkout.
step "Installing the sak command"
uv tool install --force --editable "$SRC"
bin_dir="$(uv tool dir --bin)"
SAK="$bin_dir/sak"
case ":$PATH:" in
*":$bin_dir:"*) ok "sak is on your PATH" ;;
*)
    uv tool update-shell >/dev/null 2>&1 || true
    warn "$bin_dir is not on PATH yet. Open a new shell, or run: export PATH=\"$bin_dir:\$PATH\""
    ;;
esac

# 4. Setup wizard. Under `curl | bash` stdin is the script, so read from the terminal.
if [ "$RUN_SETUP" = 1 ]; then
    if { : </dev/tty; } 2>/dev/null; then
        step "Setting up"
        "$SAK" setup </dev/tty || warn "setup did not finish; run: sak setup"
    else
        warn "no terminal available; run: sak setup"
    fi
else
    echo "  Skipped setup. Run: sak setup"
fi

printf '\n\033[1mDone.\033[0m Start chatting: sak\n'
