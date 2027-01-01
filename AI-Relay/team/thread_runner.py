"""Run a verified Gemini conversation one explicitly requested turn at a time."""
from contextlib import closing
import os

if __package__:
    from . import bridge, continuity, local_ops
else:
    import bridge
    import continuity
    import local_ops


def _next():
    try:
        return input("같은 대화에서 다음 작업 (Enter로 종료) > ").strip()
    except EOFError:
        return ""


def run(args, plan, folder, interactive, launch_fn):
    """The caller already handled preview and local controls for the first task."""
    mode = args.thread
    task = (args.task or "").strip()
    expected = None
    expected_revision = None
    try:
        while task:
            if bridge.sensitive_reason(task):
                print("인증 정보나 이메일·계정 정보로 보이는 문자열이 있어 중지했습니다. 민감한 값을 제거하세요.")
                return 2
            if expected is not None:
                local = local_ops.route(task, dict(plan,no_codex=True) if getattr(args,"no_codex",False) else plan)
                if local is not None:
                    if local:
                        return local
                    task = _next()
                    continue

            if not folder.is_dir():
                print("기존 작업 폴더를 지정하세요.")
                return 2
            original = folder.stat()
            try:
                handle = continuity.begin(folder, plan, mode, expected=expected,
                                          expected_revision=expected_revision)
            except ValueError as exc:
                print(str(exc))
                return 2
            with closing(handle):
                target = folder.resolve(strict=True)
                if not os.path.samestat(original, target.stat()):
                    print("작업 폴더가 바뀌어 대화를 중지했습니다.")
                    return 2
                research = {"research_id": args.research_id} if getattr(args, "research_id", None) is not None else {}
                code = launch_fn(task, plan, target, args.protect, thread=handle, **research)
                if code:
                    return code
                if not handle.committed or not handle.committed_revision:
                    print("성공한 대화 기록을 확인하지 못했습니다. 재개를 중지합니다.")
                    return 3
                expected = handle.committed
                expected_revision = handle.committed_revision

            if not interactive:
                return 0
            # The workspace is unlocked during input. The next begin checks
            # both the conversation and its last verified turn under lock.
            mode = "resume"
            task = _next()
        return 0
    except KeyboardInterrupt:
        print("\n대화를 중단했습니다.")
        return 130
    except (EOFError, OSError, RuntimeError, ValueError):
        print("작업 폴더 또는 대화 기록을 확인할 수 없어 중지했습니다.")
        return 2
