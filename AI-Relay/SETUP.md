# 계정 확인과 로컬 사용법

2026년 12월 30일에 확인한 개인 구독 기준이다. 변경될 수 있는 한도는 각 계정에 표시되는 수치와 재설정 시각을 우선한다. 고정된 메시지 수를 전제로 작업을 나누지 않는다.

## 두 개의 Claude 로그인

`CHECK-LOCAL.cmd`는 기본 배정, Claude 두 프로필의 로그인과 구독별 잔량을 조회한다. 네트워크가 필요할 수 있다. Gemini는 `agy usage --json`을 사용한다. Claude는 이 PC에서 모델 사용량이 비어 있음을 확인한 Claude Code 2.1.358의 내장 `/usage` 명령만 사용한다. 버전이나 응답을 확인할 수 없으면 해당 잔량을 미확인으로 두고 모델에게 대신 묻지 않는다. `USAGE.cmd`는 로컬에 집계된 최근 7일의 Gemini 관측 토큰만 읽는다. 전체 기간은 `py -3 -I -B team/usage_log.py --days 0`으로 확인한다.

2026년 12월 31일 이 PC에서 [Claude Code 공식 다중 로그인 방식](https://code.claude.com/docs/en/authentication#log-in-with-multiple-accounts)을 적용했다. A는 기존 기본 프로필 `~/.claude`의 Team 계정이다. B는 `~/.claude-2`의 Pro 계정이다. B의 자식 프로세스에서만 `CLAUDE_CONFIG_DIR`을 지정한다. 기존 PowerShell 함수와 개인 설정, 로그인 파일은 변경하지 않는다. 설정 경로를 프롬프트에서 임의로 지정할 수 없다.

프로젝트 폴더에서 `py -3 -I -B team/bridge.py check`를 실행하면 두 계정의 상태와 구분 여부를 확인한다. `check A` 또는 `check B`는 해당 프로필만 검사한다. 로그인 만료 시 `LOGIN-CLAUDE.cmd`를 열어 해당 계정만 다시 인증한다. 이메일과 조직 이름은 기록하지 않는다. 서로 다른 이메일을 확인할 수 없거나 기대한 플랜·폴더와 다르면 양쪽 작업을 시작하지 않는다. 새 계정 구성이 필요하면 먼저 `team/bridge.py`의 `ACCOUNT_DIRS`와 `ACCOUNT_PLANS`, 실행기 표시 문구를 함께 점검한다.

개인 구독과 조직용 계정은 각각 사용이 허가된 본인 로그인만 쓴다. [Claude 구독과 CLI 사용](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)에 따라 공식 CLI가 직접 인증한다. [개인 약관](https://www.anthropic.com/legal/consumer-terms)과 [이용 정책](https://www.anthropic.com/legal/aup), 소속 조직의 자료 처리 규칙을 지킨다. 두 계정의 사용량과 허용 범위는 별개로 관리한다. 한도 도달 시 자동으로 다른 계정에 넘기지 않는다.

`dual`은 양쪽으로 전송이 허용된 공개 자료·가상 예제에만 사용한다. `A`와 `B` 전용 모드에서도 Gemini가 요청을 먼저 받는다. Gemini에 공개할 수 없는 프로젝트라면 이 자동화를 사용하지 않는다. 민감한 자료의 전송 여부를 계정별로 확실하게 고정하려면 실행기의 `--accounts A` 또는 `--accounts B`를 사용한다.

## 자동 분업 실행 환경

2026년 12월 31일 현재 `RUN-TEAM.cmd`의 기본값은 L5 dual이다. `RUN-PANEL.cmd`는 별도 Gemini 검산을 추가해 두 Gemini 요청과 두 Claude 요청이 발생할 수 있다. [분업 지침](ANTIGRAVITY.md)과 [실측 성적표](QUALITY.html)를 먼저 확인한다. L4 작업자의 최대 대기 시간은 600초, L5 작업자의 최대 대기 시간은 1,200초다. 이 PC의 `claude-relay` MCP 대기 설정은 1,380초다. 앱에서 변경이 보이지 않으면 새 로컬 대화에서 확인한다.

실행기와 스킬은 AI-Relay 폴더에 있다. 설치된 개인 스킬과 MCP 경로는 이 PC에 연결되어 있다. 압축본에 로그인·인증 정보와 개인 설정은 포함하지 않는다.

## 어디서 한도를 볼까

| 개인 구독 | 무엇을 확인하나 | 운영에 반영할 점 |
|---|---|---|
| Claude Pro | [Claude 설정의 Usage](https://claude.ai/settings/usage) 또는 Claude Code의 `/status` | [웹·앱과 Claude Code가 5시간 및 주간 한도를 공유](https://support.claude.com/en/articles/11145838-use-claude-code-with-your-pro-max-or-ultra-plan)한다. 같은 계정으로 창을 더 열어도 예산이 늘지 않는다. |
| Google AI Pro | [Gemini 웹](https://gemini.google.com/)의 설정 → 사용량 한도 | [Gemini 앱의 5시간 갱신과 주간 한도](https://support.google.com/gemini/answer/16275805?hl=ko)가 있다. 긴 대화·파일·도구에 따라 소모량이 다르다. 큰 컨텍스트 창은 한 번에 읽는 범위다. 다른 회사 앱으로 대화가 옮겨지지는 않는다. |
| ChatGPT Plus | ChatGPT 설정 → 사용량, Codex의 사용량 화면 | [Plus는 5시간·주간 한도의 영향을 받으며 ChatGPT와 Codex의 한도 공유 여부는 계정에 따라 다를 수 있다.](https://help.openai.com/en/articles/20001516-managing-usage-with-gpt-6-astra-in-chatgpt-and-codex) [모델과 작업별 메시지 추정치](https://developers.openai.com/codex/pricing/)를 고정 보장량으로 보지 않는다. |

[Plus의 공식 웹 기준 가격](https://help.openai.com/ko-kr/articles/6950777-what-is-chatgpt-plus)은 월 US$20이다. [한국 원화 결제](https://help.openai.com/ko-kr/articles/10421635-multicurrency-billing)는 표시 금액이 다를 수 있다. 실제 결제 화면의 세금 포함 금액을 비교표에 넣는다. Pro가 자동으로 만료되는지는 가입 경로의 구독 관리 화면에서 갱신일과 예약된 변경을 확인한다.

[무료 플랜에도 제한적으로 Codex가 포함](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)된다. [무료의 제공 환경과 Plus의 차이](https://developers.openai.com/codex/pricing/)를 확인한다. A 자체는 두 서비스만으로 동작한다. 무료 ChatGPT를 추가로 쓴 기록은 순수 A와 구분한다.

## 추가 비용 없이 시작하기

- 웹에서 [Claude](https://claude.ai/), [Gemini](https://gemini.google.com/), 필요할 때 [ChatGPT](https://chatgpt.com/)에 각각 접속한다. 카드에서 복사한 텍스트만 해당 서비스에 넣는다.
- **Claude Code**는 개인 구독 계정으로 로그인한다. [API 키나 Console 인증 및 초과 사용 설정](https://support.claude.com/en/articles/11145838-use-claude-code-with-your-pro-max-or-ultra-plan)을 확인한다. 특히 `ANTHROPIC_API_KEY`가 설정된 경우 API 과금 경로에 주의한다. 키 값을 프롬프트나 카드에 넣지 않는다.
- **Gemini**는 우선 웹 검토로 충분하다. [기존 Gemini CLI의 개인 구독 Google 로그인 지원은 2026년 6월 18일 종료](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals)됐다. 로컬 파일 작업이 필요하면 [Antigravity 개인 계정 로그인](https://antigravity.google/docs/install/)과 [사용량·크레딧 설정](https://antigravity.google/docs/plans/)을 확인한다. 초과 크레딧을 쓰지 않으려면 앱에서 Enable AI credit overages, CLI에서는 Use AI Credits를 끈다. 앱과 도구별 잔량이 모두 독립적이라고 단정하지 않는다.
- **ChatGPT와 Codex**는 [ChatGPT 로그인과 API 키 인증의 결제 경로](https://developers.openai.com/codex/auth/)가 다르다. Plus에 API 사용 요금은 포함되지 않는다. 추가 결제를 원하지 않으면 [추가 크레딧·자동 충전](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) 상태도 확인한다.
- 명령을 실행하는 로컬 에이전트도 처리에 필요한 데이터가 외부 서비스로 전달될 수 있다. 공유가 제한된 논문 초안·장비 로그·연구 데이터는 기관과 공동연구자의 허용 범위를 따른다. “읽기 전용”이라는 프롬프트는 권한을 강제하지 않는다. 민감하면 안전하게 발췌한 사본만 전달한다. 원자료 자체를 보낼 수 없으면 로컬 계산기로 확인한다.

## Windows에서 선택할 수 있는 두 경로

**웹 경로**　`START.html`을 Edge나 Chrome에서 연다. 새 카드 저장은 내려받기이며 열어 둔 원본을 바꾸지 않는다. 클립보드 접근이 차단되면 미리 보기에서 Ctrl+A, Ctrl+C를 누르거나 TXT 저장으로 전달한다. 복사 전 프롬프트에 남은 식별자와 비공개 정보를 직접 확인한다. 웹 대화는 로컬 경로만 적어 주면 내용을 볼 수 없다.

**파일 경로**　Node.js 20 이상이 있다면 같은 규칙으로 터미널에서 텍스트를 만든다. 설치 패키지와 네트워크가 필요 없다.

```powershell
Set-Location "$HOME\Documents\AI-Relay"
node .\relay.js run .\examples\practice.md
node .\relay.js review .\examples\practice.md .\review-prompt.txt
Get-Content -LiteralPath .\review-prompt.txt -Raw -Encoding UTF8
```

공유 범위를 확인한 뒤 필요하면 다음 한 줄로 복사한다. 이 명령은 현재 클립보드를 교체한다.

```powershell
Get-Content -LiteralPath .\review-prompt.txt -Raw -Encoding UTF8 | Set-Clipboard
```

새 과제를 만들 때는 원하는 경로를 지정한다. 기존 파일은 덮어쓰지 않는다.

```powershell
node .\relay.js new .\TASK-01.md
```

카드를 편집한 뒤 `node .\relay.js 역할 .\TASK-01.md`를 쓴다. 역할은 `plan` 설계, `run` 실행, `review` 독립 검증, `checkpoint` 인계 요청, `resume` 이어서 실행, `judge` 이견 판정이다. 카드의 두 번째 줄 부근에 있는 설정 표시에서 `A` 또는 `B`, `code` 또는 `paper`를 지정한다. 설정은 수신자 추천용이며 자동 전송은 없다.

### 로컬 실행자에게 맡기는 짧은 요청

작업 중인 프로젝트 폴더를 열고, 과제에 필요한 경로만 접근할 수 있게 한다. 아래 예시는 해당 폴더에 `TASK-01.md`를 두었을 때 쓴다. 로컬 메모까지 읽을 수 있는 실행자에게만 사용한다.

> TASK-01.md에서 목표·완료 기준·다음 단계부터 읽어 줘. 이번 작업의 유일한 실행자는 너야. 허용한 범위만 바꾸고 가장 작은 테스트를 실행해. 한 단계가 끝날 때마다 같은 카드의 진행 기록과 다음 한 단계만 갱신해. 실패한 시도와 이유, 변경 파일, 검증 명령과 결과를 남겨. 아직 실행 중인 작업이 있으면 중복으로 시작하지 마. 검토자에게는 최소 변경분과 원자료만 보이도록 검토할 산출물 칸을 정리해.

검토자는 전체 카드에 접근시키지 않고 위 `review` 출력만 별도 대화로 건넨다. 웹에서 종료된 실행자의 일을 넘겨받는다면 카드의 두 칸을 직접 채운다.

이 PC에서는 Claude Code가 기본 명령 경로 밖에 있어 다음처럼 전체 경로로 시작할 수 있다. 명령은 각각 필요할 때 하나씩, 해당 프로젝트 폴더에서 사용한다.

```powershell
& "$HOME\.local\bin\claude.exe"
```

```powershell
codex.cmd login status
codex.cmd
```

이 절은 수동 인계용이다. 별도로 설치한 자동 분업 도구는 [Antigravity 운영 지침](ANTIGRAVITY.md)을 따른다. 자동 분업 중 Gemini와 Claude Code 호출에는 각각의 사용량이 든다.
