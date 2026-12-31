"""Shared request checks and literal-only response quarantine reasons."""
import re


QUARANTINE_REASONS = frozenset({
    "missing_answer", "oversize", "secret_filter", "privacy_filter",
    "double_slash_filter", "instruction_filter",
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
    r"|AIza[\w-]{30,}|AKIA[A-Z0-9]{16}|bearer\s+[\w.+/=-]{8,}"
    r"""|(?:api[_-]?key|password|secret|(?:access|refresh)[_-]?token)["']?\s*[:=]\s*\S""")
SECRET = re.compile(rf"{_CREDENTIAL}|(?!{_AUTH_SENTENCE}){_AUTH_HEADER}", re.I)
_ANSWER_SECRET = re.compile(rf"{_CREDENTIAL}|(?!{_AUTH_SENTENCE}|{_AUTH_EXPLANATION}){_AUTH_HEADER}", re.I)
PRIVATE_DETAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|[a-z]:[\\/]|\\\\|file://|https?://|~[\\/]"
    r"|/(?:home|users|mnt|var|tmp|root|etc|opt|srv|proc|private|run|usr|volumes)/"
    r"""|(?:^|[\s('"\x60])\.{1,2}[\\/]|(?:\.ssh|\.aws|\.gnupg|\.config)[\\/]"""
    r"|%(?:USERPROFILE|LOCALAPPDATA|APPDATA)%|\$HOME\b"
    r"|(?<![\w.-])[\w.-]+[\\/][\w.-]+\.(?:py|csv|txt|xlsx|pdf|sv|vhd|json|ipynb|md)\b",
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


# Mask only the specific ambiguous punctuation in a screening copy. Keep
# checking the rest of each formula for paths, email and unmatched separators.
_MATH = re.compile(
    r"\\begin\{(aligned|align\*?|array|cases|[bpvBV]?matrix|gathered|split|"
    r"equation\*?|eqnarray\*?|gather\*?|tabular)\}.{1,4096}?\\end\{\1\}"
    r"|\$\$.{1,4096}?\$\$|\\\[.{1,4096}?\\\]"
    r"|(?P<inline>(?<![\\$])\$(?!\$)[^$\n]{1,4096}\$|\\\(.{1,4096}?\\\))", re.S)
_ROW_BREAK = re.compile(
    r"(?<!\\)\\\\(?![^\s\\]+\\(?!end\{|\]))"
    r"(?=(?:\[[+-]?\d{1,3}(?:\.\d+)?(?:pt|mm|em|ex)\])?[ \t]*"
    r"(?:\r?\n|[&=+\-]|(?:[a-zA-Z]\d*|\d+(?:\.\d+)?)(?:[_^]\d+)?[ \t]*[&=]))")
_POWER = r"(?:\^(?:\w|\{\w+\}))?"
_FUNCTION = re.compile(
    r"(?<![\w\\])([a-zA-Z]):(?=\\(?:mathbb\{[A-Z]\}|Omega)" + _POWER +
    r"\s*\\(?:to|rightarrow)\s*\\mathbb\{[A-Z]\}" + _POWER +
    r"[,.;:]?(?:[\s$]|\\(?:end\{|\]|\)|\\)))")


def _screen_math(match):
    formula = _FUNCTION.sub(r"\1 ", match.group())
    return formula if match["inline"] else _ROW_BREAK.sub("\n", formula)


def _private_reason(text):
    if "\\\\" in text or ":\\" in text:
        text = _MATH.sub(_screen_math, text)
    match = PRIVATE_DETAIL.search(text)
    if match:
        return "double_slash_filter" if match.group() == "\\\\" else "privacy_filter"
    return None


def private_answer(text: str) -> bool:
    return _private_reason(text) is not None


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
    if _ANSWER_SECRET.search(text):
        return "secret_filter"
    if untrusted_answer(text):
        return "instruction_filter"
    return _private_reason(text)
