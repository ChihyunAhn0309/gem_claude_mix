#!/usr/bin/env bash
# "source ./install.sh" also exposes the new commands in the calling Bash shell.
_relay_install() {
    local root rc
    root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
    if ! python3 -I -B -c 'import sys;sys.exit(sys.version_info < (3,11))' 2>/dev/null; then
        echo "Python 3.11+ is required. See README.md." >&2
        return 2
    fi
    python3 -I -B "$root/setup.py" --apply --install-cli --login "$@"
    rc=$?
    if [ "$rc" = 0 ] || [ "$rc" = 3 ]; then
        case ":$PATH:" in *:"$HOME/.local/bin":*) ;; *) export PATH="$PATH:$HOME/.local/bin";; esac
        if [ -x "$HOME/.gemini/bin/agy" ]; then
            case ":$PATH:" in *:"$HOME/.gemini/bin":*) ;; *) export PATH="$PATH:$HOME/.gemini/bin";; esac
        fi
    fi
    return "$rc"
}
_relay_install "$@"
