"""Shared per-request model/effort policy. No credentials or persisted defaults."""
import re

SONNET = "claude-sonnet-5-6"
OPUS = "claude-opus-5-6"
ROLES = ("builder", "optimizer", "tester", "analyst", "critic")
SCOPES = ("dual","A","B")
PRIMARY = frozenset(("builder", "optimizer", "analyst"))
PREVIOUS = "claude-opus-5-5"
DEFAULT_LEVEL = 5
DEFAULT_LEAD = "neon"
DEFAULT_OPUS = "mixed"
# UI label, Gemini Neon, allowed workers, Claude output allowance, deadline, Claude effort
PROFILES = {
    1: ("간단", "low", 1, 5000, 150, "low"),
    2: ("표준", "medium", 2, 10000, 240, "medium"),
    3: ("심층", "high", 2, 20000, 460, "high"),
    4: ("정밀", "xhigh", 2, 32000, 600, "xhigh"),
    5: ("최우선", "xhigh", 2, 64000, 1200, "max"),
}
# The CLI budget includes thinking. Only trim routine High reviews, never Max
# or XHigh. Keep display and reply guidance outside the persisted route hash.
REVIEWER_HIGH_CAP = 16000
PROSE_TARGETS = {
    "primary": (80, 150, 300, 450, 600),
    "review": (60, 100, 180, 250, 350),
}
CLAUDE_EFFORTS=("low","medium","high","xhigh","max")

def worker_max_output(plan: dict, role: str) -> int:
    """Per-request CLI ceiling. Explicit effort overrides keep their own budget."""
    cap = plan["max_output"]
    selection = plan["roles"][role]
    if (plan["accounts"] == "dual" and selection["account"] == "B"
            and plan["level"] >= 3 and selection["effort"] == "high"):
        return min(cap, REVIEWER_HIGH_CAP)
    return cap

def prose_target(plan: dict, role: str) -> int:
    """A soft length target for visible prose, never a quota or truncation bound."""
    return PROSE_TARGETS["primary" if role in PRIMARY else "review"][plan["level"]-1]

def auto_level(task: str) -> int:
    """A conservative local estimate, never the maximum. Inspect only the request."""
    text=task.casefold()
    if re.search(r"연구|가설|반증|실험|재현|문헌|통계|최적화|유의성|오차|표본|신뢰구간|데이터 분석|수치 해석|심층|중요|핵심|철저|빡세|논문|제출|검증|설계|병목|정확도|성능|아키텍처|회귀|커널|타이밍|critical|design|audit|regression|accuracy|fpga|rtl|kernel|benchmark|research|replicat|reproduc|hypothes|experiment|ablation|statistic|confidence interval|optimi[sz]",text):
        return 3
    if re.search(r"간단|가볍|빠르|빨리|오타|띄어쓰기|요약|quick|typo|formatting|brief",text):
        return 1
    return 2

def lead_effort(level,lead):
    """The model picker comparison and CLI must use the same family-specific target."""
    effort=PROFILES[level][1]
    return "high" if lead=="carbon" and effort=="xhigh" else effort


def team_plan(level: int, accounts: str="dual", *, lead=DEFAULT_LEAD, opus=DEFAULT_OPUS,
              claude_effort=None, panel=False) -> dict:
    if type(level) is not int or level not in PROFILES:
        raise ValueError("level must be an integer 1 to 5")
    if accounts not in SCOPES:
        raise ValueError("accounts must be dual, A or B")
    if lead not in ("neon","carbon") or opus not in ("mixed","56","55"):
        raise ValueError("invalid model configuration")
    if claude_effort is not None and claude_effort not in CLAUDE_EFFORTS:
        raise ValueError("invalid Claude effort")
    if type(panel) is not bool or (panel and (accounts!="dual" or level not in (4,5))):
        raise ValueError("a second Gemini requires dual L4 or L5")
    label,effort,limit,cap,seconds,power=PROFILES[level]
    effort=lead_effort(level,lead)
    if claude_effort is not None:
        power=claude_effort
        cap,seconds=next(r[3:5] for r in PROFILES.values() if r[5]==power)
    dual=accounts=="dual"
    roles={}
    for role in ROLES:
        account=("A" if role in PRIMARY else "B") if dual else accounts
        model=PREVIOUS if opus=="55" or (opus=="mixed" and dual and level>=3 and account=="B") else OPUS
        roles[role]={"model":model,"effort":power,"account":account}
    return {"level":level,"label":label,"gemini_model":f"gemini-4-{lead}-{effort}",
            "accounts":accounts,"min_workers":2 if dual and level>=3 else 1,
            "gemini_effort":effort,"max_workers":limit if dual else 1,"max_output":cap,"timeout":seconds,
            "lead":lead,"opus":opus,"claude_effort":power,"panel":panel,
            "peer":("gemini-4-carbon-high" if lead=="neon" else "gemini-4-neon-xhigh") if panel else None,
            "roles":roles}
