"""Opt-in local pointer to the last verified Gemini conversation per workspace.

The caller checks the observed model and the complete turn before commit().
Pointers are checksummed for accidental corruption, not authenticated against
a local editor. Account binding is to the launcher's routes, not login secrets.
"""
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

if __package__:
    from . import guard_files as guard
else:
    import guard_files as guard


_COUNTERS = ("input_tokens", "output_tokens", "total_tokens", "cache_read_tokens", "thinking_tokens")
_UNSAFE = "작업 폴더나 대화 기록 위치가 안전하지 않거나 변경됐습니다."
_BAD = "대화 기록이 손상됐습니다. 새 대화로 시작하세요."
_MISSING = "이 폴더에 재개할 수 있는 대화가 없습니다. --new-thread로 시작하세요."


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hash(data):
    return hashlib.sha256(_encode(data)).hexdigest()


def _binding(folder, plan):
    folder = guard._base(folder)
    info = folder.lstat()
    project = _hash([os.path.normcase(str(folder)), info.st_dev, info.st_ino])
    if not isinstance(plan, dict) or not all(plan.get(k) for k in
                                          ("lead", "accounts", "gemini_model", "gemini_effort")):
        raise ValueError("대화에 연결할 모델과 계정 설정을 확인하세요.")
    try:
        return project, _hash(plan)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("대화에 연결할 설정을 확인하세요.") from None


def _pointer(project):
    parent = guard._base(Path(os.environ.get("LOCALAPPDATA", Path.home()/".local/state")))
    for name in ("AI-Relay", "threads"):
        parent /= name
        parent.mkdir(mode=0o700, exist_ok=True)
        guard._inspect(parent, directory=True)
    return parent / ("thread-" + project + ".json")


def _check_file(path, stream, prior=None):
    guard._base(path.parent)
    info = guard._inspect(path)
    if (info.st_nlink != 1 or not os.path.samestat(info, os.fstat(stream.fileno()))
            or (prior is not None and not os.path.samestat(info, prior))):
        raise ValueError(_UNSAFE)


def _lock(stream):
    # Keep the same inode and hold its lock through the entire launch. Closing
    # the descriptor (including process exit) releases it without stale leases.
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise ValueError("이 폴더에서 대화를 이미 실행 중이거나 잠금을 얻지 못했습니다.") from None


def _valid(value):
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        parsed = uuid.UUID(value)
        return parsed.int != 0 and str(parsed) == value
    except ValueError:
        return False


def _usage(source):
    """Best-effort numeric snapshot. Never retain diagnostic or account fields."""
    if not isinstance(source, dict):
        return None
    counts = {key: source[key] for key in _COUNTERS if key in source}
    if not counts or all(v is None for v in counts.values()):
        return None
    if any(v is not None and (type(v) is not int or v < 0) for v in counts.values()):
        return None
    # Keep optional counters well inside the 2048-byte pointer read limit.
    try:
        return counts if len(_encode(counts)) <= 1024 else None
    except ValueError:
        return None


def _record(binding, conversation, stamp, usage=None):
    item = dict(version=1, project=binding[0], route=binding[1], conversation=conversation, saved=stamp)
    counters = _usage(usage)
    if counters is not None:
        item.update(version=2, usage=counters)
    return _encode(dict(item, checksum=_hash(item)))


def _legacy_match(original, binding, plan):
    """Reconstruct only known prior routes, retaining accounts, roles and panel."""
    if original[0] != binding[0] or plan is None or type(plan.get("level")) is not int:
        return False
    level, label = plan["level"], plan.get("label")
    profile = tuple(plan.get(k) for k in ("claude_effort", "max_output", "timeout"))
    # Four-level release: the Max preset became L5. Never map an L4 Max override to L5.
    if (level, label) == (5, "최우선") and profile == ("max", 64000, 1200):
        return original[1] == _hash(dict(plan, level=4))
    if profile != ("xhigh", 32000, 600) or not 1 <= level <= 5:
        return False
    # The XHigh allowance changed at every level that explicitly selected it.
    prior = dict(plan, max_output=26000)
    if original[1] == _hash(prior):
        return True
    # Only the original four-level XHigh preset also changed its label.
    return ((level, label) == (4, "정밀")
            and original[1] == _hash(dict(prior, label="최우선")))


def _read(raw, binding, plan=None):
    if not raw:
        raise ValueError(_MISSING)
    try:
        data = json.loads(raw)
        original = data["project"], data["route"]
        previous, stamp = data["conversation"], data["saved"]
        version = data["version"]
        allowed = {"version", "project", "route", "conversation", "saved"}
        if version == 2:
            allowed.add("usage")
        data.pop("checksum")
        if (type(version) is not int or version not in (1, 2) or set(data) - allowed
                or type(stamp) is not int or not _valid(previous)
                or raw != _encode(dict(data, checksum=_hash(data)))):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ValueError(_BAD) from None
    if not 0 <= stamp <= int(time.time()):
        raise ValueError("대화 기록 시각이 잘못됐습니다. 시스템 시간과 저장 기록을 확인하세요.")
    if original != binding and not _legacy_match(original, binding, plan):
        raise ValueError("작업 폴더 또는 모델·강도·계정 설정이 이전 대화와 다릅니다. "
                         "기존 L4 Max 대화라면 같은 배정에서 L5로 다시 선택하세요.")
    return previous, _usage(data.get("usage"))


class _Handle:
    def __init__(self, folder, plan, binding, path, stream, conversation, previous_usage):
        self._folder, self._plan, self._binding = folder, plan, binding
        self._path, self._stream, self._previous = path, stream, conversation
        self._attempted = False
        self._committed = None
        self._previous_usage = previous_usage

    @property
    def conversation(self):
        return self._previous

    @property
    def previous_usage(self):
        """Cumulative agy counters from the last verified turn, when available."""
        return self._previous_usage.copy() if self._previous_usage is not None else None

    @property
    def committed(self):
        """The ID saved by this turn only, or None until a successful commit."""
        return self._committed

    def commit(self, conversation: str, usage=None):
        if self._stream.closed or self._attempted:
            raise ValueError("종료했거나 이미 처리한 대화입니다.")
        self._attempted = True
        if not _valid(conversation) or (self._previous and conversation != self._previous):
            raise ValueError("응답의 대화 ID를 확인할 수 없어 재개 기록을 남기지 않았습니다.")
        try:
            _check_file(self._path, self._stream)
            if self._binding != _binding(self._folder, self._plan) or os.fstat(self._stream.fileno()).st_size:
                raise ValueError(_UNSAFE)
        except (guard.Invalid, OSError, RuntimeError):
            raise ValueError(_UNSAFE) from None
        data = _record(self._binding, conversation, int(time.time()), usage)
        try:
            if self._stream.write(data) != len(data):
                raise OSError
            os.fsync(self._stream.fileno())
            self._committed = conversation
        except OSError:
            try:
                self._stream.truncate(0)
            except OSError:
                raise ValueError("대화 기록 저장 중 오류가 발생했습니다. 다음에는 --new-thread로 시작하세요.") from None
            raise ValueError("대화 기록을 저장할 수 없습니다. 새 대화로 시작하세요.") from None

    def close(self):
        self._stream.close()


def begin(folder: Path, plan: dict, mode: str, *, expected=None):
    """Acquire one workspace. Call commit on verified success, close in finally."""
    if mode not in ("fresh", "resume"):
        raise ValueError("대화 모드는 fresh 또는 resume으로 지정하세요.")
    if expected is not None and (mode != "resume" or not _valid(expected)):
        raise ValueError("이어갈 대화 ID가 올바르지 않습니다.")
    stream = None
    try:
        binding = _binding(folder, plan)
        path = _pointer(binding[0])
        try:
            prior = guard._inspect(path)
        except FileNotFoundError:
            if mode == "resume":
                raise ValueError(_MISSING) from None
            prior = None
        stream = path.open("x+b" if prior is None else "r+b", buffering=0)
        _lock(stream)
        _check_file(path, stream, prior)
        previous, usage = _read(stream.read(2048), binding, plan) if mode == "resume" else (None, None)
        if expected is not None and previous != expected:
            raise ValueError("입력을 기다리는 동안 이 폴더의 대화가 바뀌었습니다. 다른 대화를 보호하기 위해 중지합니다.")
        # Invalidate before dispatch: an interrupted turn may already have
        # modified the remote conversation, so never resume it automatically.
        stream.seek(0)
        stream.truncate(0)
        os.fsync(stream.fileno())
        return _Handle(folder, plan, binding, path, stream, previous, usage)
    except BaseException as exc:
        if stream is not None:
            stream.close()
        if isinstance(exc, (guard.Invalid, OSError, RuntimeError)):
            raise ValueError(_UNSAFE) from None
        raise
