"""Local assignment policy. Never use a model refusal, account quota or reply as a route signal."""
from pathlib import Path
import re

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


def recommend(task, previous=None, *, study=False):
    """None leaves the choice to the current Gemini turn, without an extra prompt."""
    text=re.sub(r"^/r[1-5](?=\s|$)","",task.strip()).strip()
    selected=OWNER.match(text)
    if selected and not study:
        return "astra" if selected[1].casefold() in ("astra","아스트라") else "opus"
    if previous and CONTINUE.search(text) and not FRESH.search(text):
        return previous
    if FRESH.search(text):
        previous=None
    if (not study and STANDARD_TEST.search(text) and re.search(r"\d",text)
            and not METHOD.search(text)):
        return "opus"
    # "Statistical inference" alone is a statistics question, not an inference server.
    systems=bool(SYSTEMS.search(re.sub(r"(?i)statistical inference", "", text)))
    science=bool(SCIENCE.search(text) or (not study and STANDARD_TEST.search(text) and METHOD.search(text)))
    if systems!=science:
        return "opus" if systems else "astra"
    return None if systems and science else previous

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
    peer=(" For opus use astra_task only when requested or a different method or falsifier adds evidence beyond B."
          if level>=3 else "")
    return ("Only for dual mixed non-panel public/synthetic work allowed on Codex, set primary ("+mode+"). Use normal jobs. "
            "Astra primary replaces A; omit astra_task then."+peer+
            ("" if blind else " State primary and applied efforts from the result."))
