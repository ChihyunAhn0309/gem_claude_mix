"""Local assignment policy. Never use a model refusal, account quota or reply as a route signal."""
from pathlib import Path
import re
import time

MODEL = "gpt-6.3-astra"
DISABLED = Path.home()/".gemini/config/ai-relay-astra.off"
EFFORTS = ("low","medium","high","xhigh","max")
HELPER = (None,None,"medium","high","max")
# A new domain can change the primary. A narrow follow-up retains the conversation's
# owner even if it asks for a plot, a numerical check or code for an earlier method.
SYSTEMS = re.compile(r"(?i)inference|serving|scheduler|scheduling|kv[ -]?cache|throughput|"
                     r"schedul|kernel|cuda|gpu|latency|메모리|스케줄|지연\s*시간|커널|추론\s*서빙|"
                     r"리팩토링|코드\s*(?:수정|최적화)|refactor|debug|regression test")
SCIENCE = re.compile(r"(?i)numerical (?:analysis|integration|simulation)|monte[ -]?carlo|"
                     r"statistical (?:inference|analysis)|confidence interval|hypothesis test|"
                     r"mathematical (?:proof|derivation)|independent (?:proof|derivation)|"
                     r"수치\s*(?:해석|적분|시뮬레이션)|몬테\s*카를로|통계(?:적)?\s*(?:추론|분석|검정)|"
                     r"신뢰\s*구간|가설\s*검정|(?:수학적?|독립적?|별도)\s*(?:인\s*)?(?:증명|유도)|미분방정식|"
                     r"사전\s*학습|pre[- ]?training|scaling law|스케일링\s*법칙|수리\s*모델링|"
                     r"수학\s*연구|정리(?:를|의)?\s*증명|과학(?:적)?\s*(?:분석|계산)|scientific (?:analysis|computing)")
FRESH = re.compile(r"(?i)^(?:새(?:로운)?\s*(?:연구|주제|문제|과제)|new (?:topic|study|task|research)|주제\s*변경)")
CONTINUE = re.compile(r"(?i)^(?:계속|앞(?:서|의)|이어서|방금|같은|그대로|기존|위의|이전|continue\b|same\b|follow[- ]?up\b)")

def logged_in():
    if __package__:
        from . import codex_peer
    else:
        import codex_peer
    return codex_peer.logged_in()

def enabled():
    """Recheck on the next request even if the stdio bridge stays open across logins."""
    try:
        DISABLED.lstat()
    except FileNotFoundError:
        return logged_in()
    except OSError:
        return False
    return False

def eligible(plan):
    return (plan["accounts"]=="dual" and plan["opus"]=="mixed" and not plan["panel"] and enabled())

# Closed statistical checks with fixed inputs use the existing A+B path.
# Retain the original treatment for the reproducible paired comparison.
STANDARD_TEST = re.compile(
    r"(?i)신뢰\s*구간|가설\s*검정|유의\s*수준|다중\s*(?:검정|비교)|표본\s*분산|"
    r"confidence interval|hypothesis test|p[- ]?value|multiple testing|\b(?:mcnemar|holm|bonferroni|t[- ]?test)\b")
METHOD = re.compile(r"(?i)유도|증명|새로운 방법|방법론|이론적|설계|모델링|몬테\s*카를로|시뮬레이션|보장률|수치\s*(?:적분|해석)|"
                    r"monte[ -]?carlo|simulation|coverage (?:study|probability)|numerical (?:integration|analysis)|\b(?:derive|derivation|proof|methodology|design)\b")
OWNER = re.compile(r"(?i)^(astra|opus|아스트라|오푸스)\s*(?:주\s*(?:담당|연구원)|primary)(?:으로)?(?=\s|$|[.:,])")


_SERVICE = {
    "GPT":r"(?<![a-z])(?:chat\s*gpt|codex|gpt(?:-?6(?:\.3)?)?|astra|코덱스|아스트라|챗지피티)(?![a-z])",
    "claude":r"(?:claude|클로드|오푸스|opus)(?!-2|\s*(?:계정\s*)?[ab](?![a-z]))",
    "A":r"(?:claude|클로드)\s*(?:계정\s*)?a(?![a-z])",
    "B":r"(?:(?:claude|클로드)\s*(?:계정\s*)?b(?![a-z])|claude-2\b)",
}
_BEFORE = r"(?:\b(?:without|avoid|exclude|disable|no|(?:do not|don't|never)\s+(?:use|call|(?:send|delegate|share|route)(?:\s+(?:it|this|data|the task))?\s+(?:to|with)))\s+)"
_AFTER = (r"\s*(?:에게|한테|으로|에겐|에|을|를|로|이|가)?(?:은|는|도)?\s*(?:말고|제외|빼|없이|끄기|꺼|금지|차단|미사용|"
          r"(?:쓰지|사용하지|호출하지|보내지|공유하지|전달하지|전송하지|넘기지|위임하지|참여시키지)\s*(?:마|말|않)|"
          r"(?:사용|호출|위임|전송|참여)\s*(?:안\s*함|금지|제외|불가)|안\s*(?:쓰|써|사용)|off\b|disabled\b)")
_ONLY = r"\s*(?:로|으로)?\s*(?:만(?!큼)|only\b|전용)"


_JOIN = r"\s*(?:,|and\b|or\b|또는|그리고|와|과|랑|및|\+|/)\s*"
_ITEM = "(?:"+"|".join(_SERVICE.values())+")"
_LIST = re.compile("("+_BEFORE+")?("+_ITEM+"(?:"+_JOIN+_ITEM+"){1,3})("+_AFTER+")?",re.I)

def exclusions(task):
    """Local vetoes are additive. Treat ambiguous restrictions conservatively."""
    if not isinstance(task,str):
        return frozenset()
    denied=set()
    def excluded(key):
        name=_SERVICE[key]
        return re.search(_BEFORE+name+"|"+name+_AFTER,task,re.I)
    def only(key):
        name=_SERVICE[key]
        return re.search(r"\bonly\s+"+name+"|"+name+_ONLY,task,re.I)
    for group in _LIST.finditer(task):
        if group[1] or group[3]:
            for name in re.split(_JOIN,group[2],flags=re.I):
                for key,pattern in _SERVICE.items():
                    if re.fullmatch(pattern,name,re.I):
                        denied.update(("A","B") if key=="claude" else (key,))
    if excluded("GPT") or only("claude") or re.search(r"(?i)(?<!\w)--?no-codex\b",task):
        denied.add("GPT")
    if only("GPT") or excluded("claude"):
        denied.update(("A","B"))
    for key in ("A","B"):
        if excluded(key):
            denied.add(key)
        if only(key):
            denied.update(("GPT","A" if key=="B" else "B"))
    if re.search(r"(?i)\bonly\s+gemini\b|(?:gemini|제미나이|제미니)"+_ONLY+r"|\bno delegation\b|(?:외부\s*)?위임\s*(?:금지|없이)",task):
        denied.update(("GPT","A","B"))
    return frozenset(denied)


def required_owner(task):
    text=re.sub(r"^/(?:r[1-5]|claude-team)(?=\s|$)","",task.strip(),flags=re.I).strip()
    match=OWNER.match(text)
    if match:
        return "astra" if match[1].casefold() in ("astra","아스트라") else "opus"
    return None


def validate_scope(task,plan):
    """Reject conflicting launcher requests before any model invocation."""
    denied=exclusions(task)
    required=required_owner(task)
    participants={"A","B"} if plan["accounts"]=="dual" else {plan["accounts"]}
    if required=="astra":
        participants={"GPT","B"} if plan["level"]>=2 else {"GPT"}
    if participants & denied:
        raise ValueError("참여 제외 조건과 계정 구성이 충돌합니다. 허용된 계정 한 개를 명시하세요.")
    if required=="astra" and ("GPT" in denied or not eligible(plan)):
        raise ValueError("필수 Astra 배정을 확인하지 못했습니다. 다른 계정에 전달하지 않습니다.")



def recommend(task, previous=None, *, study=False):
    """None leaves the choice to the current Gemini turn, without an extra prompt."""
    text=re.sub(r"^/r[1-5](?=\s|$)","",task.strip()).strip()
    if not study:
        if "GPT" in exclusions(text):
            return "opus"
        selected=required_owner(text)
        if selected:
            return selected
    if previous and CONTINUE.search(text) and not FRESH.search(text):
        return previous
    if FRESH.search(text):
        previous=None
    # Distinguish "evaluate" from "derive" by the requested work, never by
    # the mere presence of digits. Keep historical study B frozen.
    if not study and STANDARD_TEST.search(text):
        if METHOD.search(text) or re.search(r"(?i)불편성|성립함|보이(?:시오|세요|기)|보여\s*줘|\b(?:show|prove|unbiasedness)\b",text):
            return "astra"
        if not SYSTEMS.search(text) or not SCIENCE.search(text):
            return "opus"
    # "Statistical inference" alone is a statistics question, not an inference server.
    systems=bool(SYSTEMS.search(re.sub(r"(?i)statistical inference", "", text)))
    science=bool(SCIENCE.search(text) or (not study and STANDARD_TEST.search(text) and METHOD.search(text)))
    if systems!=science:
        return "opus" if systems else "astra"
    return None if systems and science else previous

def known_quota(quota):
    if not isinstance(quota,dict) or quota.get("plan") not in ("pro","plus") or quota.get("blocked") is not False:
        return False
    windows=quota.get("windows")
    return bool(isinstance(windows,list) and windows and all(
        isinstance(w,dict) and w.get("minutes") in (300,10080) and type(w.get("used")) in (int,float)
        and 0<=w["used"]<100 and type(w.get("reset")) is int and time.time()<w["reset"] for w in windows))


def target(level,primary):
    if type(level) is not int or not 1<=level<=5 or primary not in ("opus","astra"):
        raise ValueError("invalid primary or level")
    return (EFFORTS if primary=="astra" else HELPER)[level-1]

def choose(level,primary,efforts):
    requested=target(level,primary)
    if not requested or not isinstance(efforts,(list,tuple)):
        return None
    return next((e for e in reversed(EFFORTS[:EFFORTS.index(requested)+1]) if e in efforts),None)

def duplicate_task(left, right):
    """Reject simple restatements without another model call. Preserve distinct methods and conditions."""
    def signature(text):
        text=text.strip().rstrip(".?。？")
        text=re.sub(r"\b(?:arithmetic\s+average|average|(?:arithmetic\s+)?mean)\b", "mean", text,flags=re.I)
        text=re.sub(r"^(?:please\s+)?(?:find|calculate|compute|determine)\s+(?:the\s+)?", "", text,flags=re.I)
        text=re.sub(r"\b(?:the\s+)?(?:two\s+)?(?:values|numbers)\s+", "", text,flags=re.I)
        text=re.sub(r"평균값?(?:을|를)?\s*(?:구해|계산해|구하|계산하)(?:\s?줘|세요|라|시오)?$", "평균", text)
        return " ".join(text.split())
    return signature(left)==signature(right)


def policy_prompt(level,choice=None,*,blind=False):
    mode=choice or "choose opus for systems/implementation, astra for math/scientific analysis"
    peer=(" For opus use astra_task only when requested or a different method or falsifier adds evidence beyond B. Mark only an unsolicited extra astra_optional=true."
          if level>=3 else "")
    return ("Only for dual mixed non-panel public/synthetic work allowed on Codex, set primary ("+mode+"). Use normal jobs. "
            "Astra primary replaces A; omit astra_task then."+peer+
            ("" if blind else " State primary and applied efforts from the result."))
