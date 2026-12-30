"""Install one user-local launcher. Never modify Claude's default profile."""
import os
from pathlib import Path
import shlex
import shutil
import stat
import sys


def _inspect(path, directory=False):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
            or (not directory and st.st_nlink != 1)):
        raise ValueError(f"연결 또는 특수 파일을 변경할 수 없습니다. {path}")
    return st


def _wrapper(claude, folder):
    if os.name == "nt":
        if claude.parent != folder:
            raise ValueError("Windows의 claude.exe는 사용자 .local/bin에 설치하세요.")
        return (b'@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
                b'set "CLAUDE_CONFIG_DIR=%USERPROFILE%\\.claude-2"\r\n'
                b'"%~dp0claude.exe" %*\r\nexit /b %errorlevel%\r\n')
    return ('#!/bin/sh\nexport CLAUDE_CONFIG_DIR="$HOME/.claude-2"\n'
            f'exec {shlex.quote(str(claude))} "$@"\n').encode()


def _posix_path(home, folders):
    missing = [p for p in folders if str(p) not in os.get_exec_path()]
    if not missing:
        return
    shell = Path(os.environ.get("SHELL", "")).name or ("zsh" if sys.platform == "darwin" else "bash")
    profiles = [home / ".profile"]
    if shell == "bash":
        profiles = [home / ".bashrc", next((p for p in (home / ".bash_profile", home / ".bash_login")
                                             if p.exists() or p.is_symlink()), home / ".profile")]
    elif shell == "zsh":
        profiles = [home / ".zprofile", home / ".zshrc"]
    elif shell == "fish":
        profiles = [home / ".config/fish/config.fish"]
    blocks = []
    for folder in missing:
        path = shlex.quote(str(folder))
        if shell == "fish":
            line = f'contains -- {path} $PATH; or set -gx PATH $PATH {path}'
        else:
            line = f'case ":$PATH:" in *:{path}:*) ;; *) export PATH="$PATH":{path} ;; esac'
        blocks.append(f'\n# AI Relay · {folder.name}\n{line}\n'.encode())
    pending = []
    for profile in profiles:
        for parent in profile.relative_to(home).parents:
            _inspect(home / parent, directory=True)
        before = _inspect(profile)
        data = profile.read_bytes() if before else b""
        extra = b"".join(block for block in blocks if block not in data)
        if extra:
            pending.append((profile, before, extra))
    for profile, before, extra in pending:
        profile.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        if before is None:
            flags |= os.O_EXCL | os.O_CREAT
        with os.fdopen(os.open(profile, flags, 0o600), "ab") as f:
            actual = os.fstat(f.fileno())
            if before and (not os.path.samestat(before, actual) or before.st_size != actual.st_size
                           or actual.st_nlink != 1):
                raise ValueError(f"설치 중 변경된 파일입니다. {profile}")
            f.write(extra)


def _windows_path(home, folders):
    import ctypes
    import winreg
    profile = ctypes.create_unicode_buffer(32768)
    if (ctypes.windll.shell32.SHGetFolderPathW(None, 0x28, None, 0, profile)
            or Path(profile.value) != home):
        raise ValueError("현재 Windows 사용자 홈과 설치 경로가 달라 PATH를 변경하지 않았습니다.")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            raw, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            raw, kind = "", winreg.REG_EXPAND_SZ
        if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            raise ValueError("기존 사용자 PATH 형식을 확인하세요.")
        known = {Path(os.path.expandvars(p.strip().strip('"'))) for p in raw.split(";") if p}
        extra = [str(p) for p in folders if p not in known]
        if not extra:
            return
        value = raw + (";" if raw and not raw.endswith(";") else "") + ";".join(extra)
        winreg.SetValueEx(key, "Path", 0, kind, value)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 2, 1500, None)


def install_commands(home: Path, claude: Path, agy: Path | None, *, update_path=True) -> Path:
    """Keep native claude and agy. Add only claude-2 and missing user PATH entries."""
    home, claude = Path(home), Path(claude)
    folder = home / ".local/bin"
    windows = os.name == "nt"
    wrapper = folder / ("claude-2.cmd" if windows else "claude-2")
    files = [(claude, "claude")] + ([(Path(agy), "agy")] if agy is not None else [])
    for binary, name in files:
        if (binary.name != name + (".exe" if windows else "")
                or not binary.is_file() or not os.access(binary, os.X_OK)):
            raise ValueError(f"실행 가능한 {name} 경로를 확인하세요. {binary}")
    folders = list(dict.fromkeys([folder] + [binary.parent for binary, _ in files]))
    for path in folders:
        if (not path.is_absolute() or ".." in path.parts or os.pathsep in str(path)
                or any(ord(c) < 32 for c in str(path))):
            raise ValueError(f"PATH에 등록할 수 없는 경로입니다. {path}")
    for directory in (home, folder.parent, folder):
        if not _inspect(directory, directory=True):
            directory.mkdir(mode=0o700)
    content = _wrapper(claude, folder)
    found = shutil.which("claude-2")
    if found and Path(found) != wrapper:
        raise ValueError(f"기존 claude-2 명령을 먼저 확인하세요. {found}")
    if windows:
        for ext in (".exe", ".com", ".bat", ".ps1"):
            if _inspect(folder / ("claude-2" + ext)):
                raise ValueError(f"이미 설치된 claude-2{ext} 명령이 있습니다.")
    if _inspect(wrapper):
        if wrapper.read_bytes() != content or not os.access(wrapper, os.X_OK):
            raise ValueError(f"기존 명령을 덮어쓰지 않았습니다. {wrapper}")
    else:
        with os.fdopen(os.open(wrapper, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                               getattr(os, "O_BINARY", 0), 0o700), "wb") as out:
            out.write(content)
    if update_path:
        (_windows_path if windows else _posix_path)(home, folders)
    return wrapper
