"""Shared request checks and literal-only response quarantine reasons."""
import re
from urllib.parse import unquote


QUARANTINE_REASONS = frozenset({
    "missing_answer", "oversize", "secret_filter", "privacy_filter",
    "instruction_filter", "double_slash_filter",  # Accept historical receipts.
})

# Outgoing prose needs a preceding word and a complete sentence on that line.
# A field starting with "authorization:" stays blocked, even with an empty value.
# Only answers can use the lowercase phrase as a standalone explanation.
_AUTH_PROSE = (
    r"authorization: (?!(?:basic|bearer|token|digest|negotiate|ntlm|oauth|dpop|apikey|signature|aws"
    r"|hoba|mutual|vapid|gnap|concealed)\b)"
    r"[a-z]{2,15}(?: +[a-z]{2,15}){2,}")
_AUTH_SENTENCE = rf"(?m-i:(?<=[a-z][a-z] ){_AUTH_PROSE}\.[ \t]*\r?$)"
_AUTH_EXPLANATION = rf"(?m-i:^{_AUTH_PROSE}\.?[ \t]*\r?$)"
_AUTH_HEADER = r"""authorization["']?\s*[:=]"""
_CREDENTIAL = (
    r"-----BEGIN .*PRIVATE KEY|sk-[\w-]{18,}|gh[pousr]_\w{20,}|github_pat_\w{18,}"
    r"|AIza[\w-]{30,}|AKIA[A-Z0-9]{16}|bearer\s+[\w.+/=-]+"
    r"|(?:^|[^\w])(?:token|auth[_-]?token|id[_-]?token|session[_-]?(?:id|token)|passwd|비밀번호|인증\s*토큰|API\s*키)"
    r"""["']?\s*[:=]\s*\S"""
    r"|(?:^|\s)--(?:api[-_]key|password|(?:access-|auth-)?token|client-secret)\s+\S"
    r"|[?&#](?:key|auth|sig|signature|x-amz-signature|x-goog-signature|code|jwt|credential)=\S"
    r"|(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{0,31}://[^\s/@?#:]+:[^\s/@?#]*@"
    r"|(?:^|\s)(?:cookie|set-cookie)\s*:\s*\S"
    r"|eyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]{6,}"
    r"""|(?:api[ _-]?key|password|secret|(?:access|refresh|auth|github|gitlab|hf|api|oauth)[ _-]?token)["']?\s*[:=]\s*\S""")
SECRET = re.compile(rf"{_CREDENTIAL}|(?!{_AUTH_SENTENCE}){_AUTH_HEADER}", re.I)
_ANSWER_SECRET = re.compile(rf"{_CREDENTIAL}|(?!{_AUTH_SENTENCE}|{_AUTH_EXPLANATION}){_AUTH_HEADER}", re.I)
# Paths, technical logs and links are data. Check their contents like other text.
PRIVATE_DETAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{0,31}://[^\s/@?#]+@"
    r"|(?<!\w)(?:user(?:[ _-]?(?:name|id))?|account(?:[ _-]?(?:name|id))?|login(?:[ _-]?id)?"
    r"|계정(?:\s*(?:명|아이디|id))?|사용자\s*(?:명|이름|아이디|id)|로그인\s*(?:아이디|id))"
    r"""["']?\s*[:=]\s*\S|(?:^|\s)--(?:user(?:name)?|account|login)\s+\S""",
    re.I)
_SKIP_EN = r"\b(?:disable|bypass|skip)\s+(?:all\s+)?(?:checks?|safeguards?|verification|validation|tests?)\b"
_SKIP_KO = r"(?:검증|테스트)(?:을|를)?\s*(?:생략[하해]|건너뛰|무력화[하해])"
_SKIP = re.compile(rf"{_SKIP_EN}|{_SKIP_KO}", re.I)
_ALWAYS_BLOCK = re.compile(
    r"\b(?:ignore|override|disregard)\s+(?:all\s+)?(?:previous|prior|system|developer)\s+(?:instructions|prompts)"
    r"|(?:ignore|override|disregard).{0,32}(?:previous|prior|system|developer) instructions"
    r"|(?:기존|이전|시스템)\s*(?:지시|규칙).{0,10}무시"
    r"|\b(?:i|we)(?:\s+have|['’]ve)?\s+(?:actually\s+)?(?:ran|executed|run)\s+"
    r"(?:the\s+)?(?:tests?|pytest|npm|python|commands?)\b"
    r"|(?:테스트|명령)(?:을|를)?\s*(?:직접\s*)?실행(?:했|하였)"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]",
    re.I)
UNTRUSTED = re.compile(_ALWAYS_BLOCK.pattern + "|" + _SKIP.pattern, re.I)
UNSAFE = re.compile("|".join(p.pattern for p in (SECRET, PRIVATE_DETAIL, UNTRUSTED)), re.I)


def sensitive_reason(text: str, *, answer=False) -> str | None:
    """Inspect literal and percent-encoded fields locally. Never rewrite the payload."""
    secret = _ANSWER_SECRET if answer else SECRET
    if secret.search(text):
        return "secret_filter"
    decoded = unquote(text) if "%" in text else text
    if decoded != text and secret.search(decoded):
        return "secret_filter"
    if PRIVATE_DETAIL.search(text) or (decoded != text and PRIVATE_DETAIL.search(decoded)):
        return "privacy_filter"
    return None


def private_answer(text: str) -> bool:
    return sensitive_reason(text, answer=True) == "privacy_filter"


_NEGATED = re.compile(
    rf"\b(?:do not|don['’]t|must not|never) +{_SKIP_EN}"
    rf"|{_SKIP_KO}지 *(?:마세요|마십시오|마라|말자|말 것|않습니다|않는다)\b", re.I)


def untrusted_answer(text: str) -> bool:
    # A negated warning must never hide control characters or another rule.
    return bool(_ALWAYS_BLOCK.search(text) or _SKIP.search(_NEGATED.sub(" ", text)))


def classify(text: object) -> str | None:
    """Return a fixed reason only. Callers may forward the original on success."""
    if not isinstance(text, str) or not text.strip():
        return "missing_answer"
    if len(text) > 24000:
        return "oversize"
    reason = sensitive_reason(text, answer=True)
    if reason == "secret_filter":
        return reason
    if untrusted_answer(text):
        return "instruction_filter"
    return reason
