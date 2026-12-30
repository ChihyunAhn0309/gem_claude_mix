"""Render the local reading guide from the editable Markdown sources."""
from pathlib import Path
import re
from urllib.parse import quote
from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent
md = MarkdownIt("commonmark", {"html": False}).enable("table")
sources = [
    ("SERVER-START.md", "server", "새 서버 설치"),
    ("ANTIGRAVITY.md", "team", "Antigravity 자동 분업"),
    ("README.md", "workflow", "수동 인계와 Plus"),
    ("SETUP.md", "accounts", "계정과 사용량"),
    ("AGENTS.md", "handoff", "에이전트 지침"),
]
head = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>AI Relay · 연구 운영 가이드</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#183733;background:#f5f6f2;font:16px/1.85 "Malgun Gothic",sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main,nav{display:block;width:min(1160px,95%);margin:auto}nav{display:flex;gap:16px;flex-wrap:wrap;align-items:center;padding:20px 6px;border-bottom:1px solid #c7dace}
nav b{font:bold 22px Arial;margin-right:auto}nav a{font-size:14px;font-weight:bold;text-decoration:none}
main{display:grid;grid-template-columns:200px minmax(0,1fr);gap:20px;align-items:start}aside{position:sticky;top:10px;padding:28px 6px}
aside a{display:block;font-size:14px;font-weight:bold;text-decoration:none;padding:7px 0}aside small{display:block;color:#63786f;margin:15px 0 4px}
a{color:#006c59;text-underline-offset:3px}a:hover{text-decoration:underline}
article{min-width:0}section{background:white;border:1px solid #d6dfd9;border-radius:14px;padding:clamp(16px,4vw,46px);margin:22px 0;scroll-margin-top:16px}
h1,h2,h3{letter-spacing:-.8px;line-height:1.48}h1{font-size:clamp(25px,3vw,34px);margin:0 0 18px}
h2{font-size:23px;border-top:1px solid #e2ebe6;padding-top:24px;margin-top:35px}h3{font-size:19px;margin-top:26px}
li{margin:8px 0}ol,ul{padding-left:1.5em}li::marker{color:#006c59;font-weight:bold}
code{font:14px/1.65 Consolas,"Malgun Gothic",monospace;background:#edf4ef;padding:2px 4px;border-radius:4px}
pre{padding:16px;background:#173f36;color:#f3fff9;border-radius:9px;white-space:pre-wrap;word-break:break-all}
pre code{background:none;padding:0}blockquote{background:#ecf6ef;border-left:3px solid #006c59;margin:18px 0;padding:11px 18px}blockquote p{margin:0}
strong{color:#064c3e}table{border-collapse:collapse;width:100%;min-width:560px;font-size:14px}th,td{text-align:left;vertical-align:top;padding:12px;border-bottom:1px solid #dae5de}
th{background:#e7f3eb}tr td:first-child{width:20%;font-weight:bold}.table{overflow:auto}hr{border:0;border-top:1px solid #d6dfd9;margin-top:30px}
@media(max-width:820px){main{display:block}aside{position:static;display:flex;flex-wrap:wrap;column-gap:17px;padding:10px 5px 0}aside small,.aux{display:none}section{margin:12px 0}body{font-size:15px}nav{gap:9px}nav b{font-size:17px}nav a{font-size:13px}}
@media print{body{background:white;font-size:11pt}main{display:block;width:100%}section{border:0;padding:0;break-before:page}aside,nav{display:none}pre{color:black;background:white}tr,blockquote,pre{break-inside:avoid}h1,h2,h3{break-after:avoid}.table{overflow:visible}table{min-width:0}}
</style></head><body>
<nav><b>AI Relay</b><a href="QUALITY.html">모델 실측 성적표 ↗</a><a href="START.html">연구 작업 인계 ↗</a><a href="COMPARE.html">구독 비교표 ↗</a></nav>
<main><aside>"""
parts = [head]
for i, (_, slug, label) in enumerate(sources, 1):
    parts.append(f'<a href="#{slug}">{i:02}　{label}</a>')
parts.append('<small>바로가기</small><a class="aux" href="#profiles">Claude 계정 선택</a>'
             '<a class="aux" href="#savings">Gemini 절감 실측</a>'
             '<a class="aux" href="#levels">작업 강도 L1~L5</a><a class="aux" href="#research">연구 요청 예시</a>'
             '<a class="aux" href="#limits">AI 연구 제한</a><a class="aux" href="#checks">성능·원본 검사</a>'
             '<a class="aux" href="#measurement">사용량 시험</a><a class="aux" href="#trial">구독 결정 방법</a>'
             '<a class="aux" href="#editor">로컬 사용법</a><a class="aux" href="ANTIGRAVITY.md">자동 분업 원문 ↗</a>'
             '</aside><article>')
for filename, slug, _ in sources:
    body = md.render((ROOT / filename).read_text(encoding="utf-8"))
    for name, anchor, _ in sources:
        body = body.replace(f'href="{name}"', f'href="#{anchor}"')
    body = body.replace('href="ANTIGRAVITY.md#'+quote("사용-예")+'"', 'href="#team-example"')
    body = body.replace("<h3>사용 예</h3>", '<h3 id="team-example">사용 예</h3>')
    body = body.replace("<h2>Plus를", '<h2 id="trial">Plus를')
    body = body.replace("<h2>둘 다", '<h2 id="measurement">둘 다')
    body = body.replace("<h2>Gemini 토큰 절감 실측", '<h2 id="savings">Gemini 토큰 절감 실측')
    body = body.replace("<h2>작업 강도</h2>", '<h2 id="levels">작업 강도</h2>')
    body = body.replace("<h2>Claude 계정 선택</h2>", '<h2 id="profiles">Claude 계정 선택</h2>')
    body = body.replace("<h2>연구 요청 예시</h2>", '<h2 id="research">연구 요청 예시</h2>')
    body = body.replace("<h2>연구 분야별", '<h2 id="limits">연구 분야별')
    body = body.replace("<h2>성능 저하와", '<h2 id="checks">성능 저하와')
    body = body.replace("<h2>Windows에서", '<h2 id="editor">Windows에서')
    body = body.replace("<table>", '<div class="table"><table>').replace("</table>", "</table></div>")
    parts.append(f'<section id="{slug}">{body}</section>')
parts.append('</article></main></body></html>\n')
page = '\n'.join(parts)
for href in re.findall(r'href="([^"]+)"', page):
    if href.startswith("#"):
        assert f'id="{href[1:]}"' in page, href
    elif not href.startswith("https://"):
        assert (ROOT / href).is_file(), href
(ROOT / 'GUIDE.html').write_text(page, encoding="utf-8", newline="\n")
print("GUIDE.html - local links checked")
