# AI Relay 새 서버 시작 안내

## Opus와 Astra 자동 배정

Gemini는 총괄과 최종 검증을 계속 담당합니다. 요청 시작 시 Codex CLI에서 ChatGPT 로그인이 확인되면 주 연구원은 요청 주제와 같은 대화의 이전 배정을 바탕으로 결정합니다. 시스템 구현과 GPU 최적화, 수치가 주어진 표준 통계 검산에는 Opus 5.6을 우선합니다. 수치 해석·수학적 유도·일반 통계 분석은 GPT-6.3 Astra를 우선합니다. 조건이 겹치거나 주제가 분명하지 않으면 이전 선택을 참고하거나 Gemini가 현재 대화에서 결정합니다. 모델 선택을 위한 추가 호출은 없습니다.

| 단계 | Gemini 실행기 | Opus 주 담당 | 이때 Astra 검산 | Astra 주 담당 | 독립 검토 B |
|---|---|---|---|---|---|
| /r1 | Low | Low | 생략 | Low | 생략 |
| /r2 | Medium | Medium | 생략 | Medium | 필요시 Medium |
| /r3 | High | High | 필요시 Medium | High | High |
| /r4 | XHigh | XHigh | 필요시 High | XHigh | XHigh |
| /r5 | XHigh | Max | 필요시 Max | Max | Max |

Astra가 주 담당이면 Claude A는 호출하지 않습니다. L3 이상에서 B는 Opus 5.5로 별도의 반례나 독립 시험을 담당합니다. B는 다른 작업자의 답이나 보충 자료를 받지 않습니다. 앱의 L1은 간단한 작업을 직접 처리할 수 있습니다. Opus 주 담당 L3~5에서 추가 GPT 검산은 요청했거나 별도의 근거를 얻을 때 사용합니다. Astra 목표 강도 미지원 시 자동 하향 없이 해당 배치를 중지합니다.

### 새 서버에서 시작하기

1. Windows PowerShell에서 `.\INSTALL-WINDOWS.cmd`, Linux Bash에서 `source ./install.sh`를 실행하세요. Antigravity와 Claude 계정 두 개를 연결합니다. Codex CLI가 없거나 ChatGPT로 로그인하지 않은 경우에는 기존 Gemini와 두 Claude 계정 구성이 그대로 작동합니다.
2. GPT를 포함하려면 [Codex CLI](https://developers.openai.com/codex/cli/)를 설치한 뒤 해당 서버의 같은 사용자로 `codex login`을 실행하고 ChatGPT 계정을 선택하세요. 브라우저에서 ChatGPT에 로그인하는 것만으로는 적용되지 않습니다. 필요한 경우 Antigravity를 다시 열어 CLI 경로를 반영하세요. 설치 후에는 별도 설정 없이 다음 요청부터 인식하고, `codex logout` 후에는 기존 구성으로 돌아갑니다.
3. 설치 시점에 Codex 로그인까지 요청하려면 이미 Codex CLI를 설치한 뒤 같은 설치 명령에 `--with-codex`를 붙입니다. 이 옵션을 명시하면 연결이 확인되어야 설치 검사가 완료됩니다. `py -3 -I -B setup.py --check --with-codex`는 연결 검사만 합니다. Linux에서는 `py -3`을 `python3`로 바꿉니다.
4. 이 버전은 Codex CLI 0.180.0의 로컬 App Server에서 시험했습니다. ChatGPT Plus와 Pro 계열의 구독 인증 및 모델 지원을 확인하며 OpenAI API 키로 대체하지 않습니다. 계정이 연결된 뒤의 한도·권한·모델 오류는 자동 재전송 사유가 아닙니다.
5. 다른 작업에서는 Codex 로그인을 유지하되 이 기능을 끄려면 사용자 홈에 `.gemini/config/ai-relay-astra.off`라는 빈 파일을 두세요. 파일 이름을 바꾸면 다음 요청부터 자동 감지를 재개합니다.

[단계별 명령 사용 예](ANTIGRAVITY.md#사용-예)를 참고하세요.

GitHub 또는 새 설치 묶음을 내려받았다면 상위 폴더에서 Windows는 INSTALL-WINDOWS.cmd, Linux·SSH는 bash install.sh를 실행한다. 공식 CLI가 없으면 설치한 후 로그인 화면을 순서대로 연다. 수동 로그인은 claude auth login, claude-2 auth login, agy login으로 진행한다. 아래 ZIP 내부 설치 안내는 수동 등록용이다.

이 파일은 서버용 ZIP의 시작 안내다. 개인 계정으로 쓸 수 있는 신뢰하는 전용 사용자 환경에서 진행한다. 이 ZIP은 CLI와 로그인 정보를 포함하지 않는다. 연구 자료와 프로그램은 분리해서 보관한다.

## 이미 설정된 PC에서 바로 사용

Windows 탐색기에서 `RUN-RESEARCH.cmd`를 더블클릭한다. 편집기에서 열리면 PowerShell에서 아래 줄을 실행한다.

```powershell
& "$HOME\Documents\AI-Relay\RUN-RESEARCH.cmd"
```

1. 첫 질문은 실행 방식이다. 1은 새 연구, 2는 이어가기, 3은 제공한 지문만 푸는 독립 문제다. 4로 상태만 확인하거나 5로 Gemini 실행기 사용량과 Claude 역할별 출력 기록을 볼 수도 있다.
2. 다음 질문은 강도다. 새 연구는 Enter로 L5를 선택하거나 1~5를 입력한다. 대화 재개에서 Enter와 auto는 이전 단계를 유지한다. `auto`는 첫 요청으로 L1~L3만 판단한다. 같은 대화에서 강도와 계정은 유지한다.
3. `dual`은 두 계정 모두에 공유 가능한 공개·가상 과제 전용이다. A나 B를 고르면 해당 계정 한 명만 참여한다. Gemini에도 공유할 수 있는 자료만 입력한다.
4. 1과 2에서는 해당 연구의 작업 폴더를 지정한다. 3에서는 폴더를 묻지 않는다. `작업 >`에서 목표·자료·검증 기준을 한 줄로 입력하면 실행한다. 지침 파일이나 인증 정보를 따로 붙여 넣을 필요가 없다.
5. 한 번에 보고된 결과에서 요청 모델과 작업자별 `ok`를 확인하고, 결론이 실제로 어떤 근거와 시험을 통과했는지 따로 본다. 같은 질문의 후속 분석은 이어서 입력하고, 빈 줄로 종료한다. 같은 장치·폴더·배정이라면 메뉴 2에서 기간 제한 없이 마지막 성공 대화를 이어간다. 재개 기록과 Gemini 원본 대화가 남아 있어야 한다. 기존 L4 Max에는 5, 기존 L4 XHigh에는 4를 선택한다. 로그인이나 연구가 바뀌면 메뉴 1을 선택한다.

### 첫 실행 예제

메뉴 3 → 수준 4 → dual을 선택한 다음 아래 한 줄을 입력한다. 실제 호출이 발생한다.

```text
공개 가상 실험이다. 요청 40개가 동시에 시작해 30개가 2초에 성공하고 10개가 5초에 실패했다. 전체 구간의 성공 처리량이 15건/초라는 주장을 독립 계산과 반례로 검토하고 실패율과 두 작업자의 검증 근거를 알려줘.
```

정답은 30 ÷ 5 = 6건/초, 실패율 10 ÷ 40 = 25%다. 실제 논문이나 코드, 웹 검색, 실험 실행이 필요하면 메뉴 1을 사용한다.

앱의 Gemini 채팅에서는 먼저 모델 선택기에서 Gemini 모델을 직접 고른다. 이어서 `/r3`처럼 원하는 단축 명령을 입력하고 그 뒤에 요청을 붙인다. 단축 명령은 Claude의 작업 강도를 지정하며 Gemini 모델을 자동으로 바꾸지 않는다. 명령이 있는 메시지부터 그 채팅의 다음 일반 요청에도 단계가 유지된다. `/roff`로 해제한다. Gemini가 보낸 강도가 단계와 맞지 않으면 작업자 호출 전에 부족 또는 과다를 알리도록 한다. 강도를 바꿀 때는 채팅의 모델 선택기를 쓴다. 일반 답변 첫 줄에서 단계와 참여자를 확인한다. 앱에서는 실행기 전용 사용량 기록과 재개 제어가 자동 적용되지 않는다.

| 단계 | 앱에서 직접 선택 | 단축 명령 | Claude 작업 강도 |
|---|---|---|---|
| L1 | Neon Low | `/r1` | `low` |
| L2 | Neon Medium | `/r2` | `medium` |
| L3 | Neon High | `/r3` | `high` |
| L4 | Neon XHigh | `/r4` | `xhigh` |
| L5 | Neon XHigh | `/r5` | `max` |

### 실행기 단계별 배정

| 단계 | Gemini Neon | Claude A | Claude B | dual 위임 |
|---|---|---|---|---|
| L5 기본 | XHigh | Opus 5.6 Max | Opus 5.5 Max | 두 명 |
| L4 | XHigh | Opus 5.6 XHigh | Opus 5.5 XHigh | 두 명 |
| L3 | High | Opus 5.6 High | Opus 5.5 High | 두 명 |
| L2 | Medium | Opus 5.6 Medium | Opus 5.6 Medium | 한두 명 |
| L1 | Low | Opus 5.6 Low | Opus 5.6 Low | 위임 시 한 명 |

Neon XHigh를 유지하면서 두 Claude를 XHigh로 쓰려면 4를 고른다. 단독 A·B에서는 기본 모델이 Opus 5.6이다. L4·L5 dual의 추가 검산은 `--panel`을 명시해야 Carbon High 요청이 한 번 더 발생한다.

## 새 서버에 설치하기

표준 위치에 설치해야 보호 검사 명령이 정확한 스크립트를 찾는다. 새 서버의 개인 홈 아래 `Documents`에 ZIP을 풀어 `Documents/AI-Relay/install_relay.py`가 생기게 한다. 같은 이름의 기존 프로젝트나 설정에 덮어쓰지 않는다. 별도의 연구 프로젝트는 다른 폴더에 둔다.

- **준비물**은 Python 3.11 이상, [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=cli), [Claude Code 네이티브 CLI](https://code.claude.com/docs/en/setup)다. Windows에서는 `py -3`, Ubuntu에서는 `python3`가 이 버전이어야 한다. 실행에는 추가 pip 패키지가 필요 없다. Python 3.10인 경우 설치된 3.11 이상 실행 파일을 모든 명령에 일관되게 사용한다.
- 설치 도우미가 인식하는 Windows 실행 경로는 `~/.local/bin/claude.exe`와 `~/.gemini/bin/agy.exe` 또는 `%LOCALAPPDATA%/agy/bin/agy.exe`이다. Linux에서는 `~/.local/bin`, `/usr/local/bin`, `/usr/bin`을 확인하며 agy는 `~/.gemini/bin`도 확인한다. 여러 설치본이 있다면 첫 점검이 출력한 CLI 경로와 로그인할 CLI가 일치하는지 확인한다.
- 실제 서비스는 이 PC의 agy 1.6.6, Claude Code 2.1.358과 지정된 계정에서 확인했다. 새 서버에서 `agy models`로 모델 접근을 확인한다. Claude CLI 버전이 달라지면 자동 잔량 조회를 생략할 수 있다. 조직 정책으로 구독이나 연구 작업이 제한되면 그 사유를 확인하고 중단한다.

### Windows PowerShell

```powershell
Set-Location "$HOME\Documents\AI-Relay"
py -3 --version
agy --version
claude --version
py -3 -I -B install_relay.py
py -3 -I -B install_relay.py --apply
agy login
agy login --status
agy models
py -3 -I -B team/bridge.py login A
py -3 -I -B team/bridge.py login B
py -3 -I -B team/bridge.py check
py -3 -I -B team/launch.py 4 "연결 전 배정" --preview
.\RUN-RESEARCH.cmd
```

### Ubuntu 또는 Linux SSH

```bash
cd "$HOME/Documents/AI-Relay"
python3 --version
agy --version
claude --version
python3 -I -B install_relay.py
python3 -I -B install_relay.py --apply
agy login --no-browser
agy login --status
agy models
python3 -I -B team/bridge.py login A
python3 -I -B team/bridge.py login B
python3 -I -B team/bridge.py check
python3 -I -B team/launch.py 4 "연결 전 배정" --preview
python3 -I -B team/launch.py --menu
```

각 로그인은 해당 서비스가 표시한 공식 화면에서 직접 마친다. 인증 파일, 개인 키, 쿠키 또는 인증 코드를 채팅이나 압축 파일에 넣지 않는다. SSH가 제한된 환경에서는 브라우저 인증과 필요한 서비스 접근이 가능한지 확인한다. AGY에 이미 로그인한 경우 `agy login --status`로 먼저 확인한다. CLI 설치 경로가 PATH에 없다면 도우미가 표시한 절대 경로로 호출한다.

### 추론과 응답 길이

기본 dual에서 A와 B 각각의 요청 상한은 L1 5,000 / 5,000, L2 10,000 / 10,000, L3 20,000 / 16,000, L4 32,000 / 32,000, L5 64,000 / 64,000토큰이다. L1은 최대 한 명이다. 설명은 간결하게 쓰되 필요한 근거와 검증 범위를 먼저 지킨다. 실제 상한은 실행 전 미리보기에서 확인한다. 상한을 초과했다고 보고된 정상 종료 답변은 경고와 함께 유지한다. 실제로 중단된 응답은 검증 완료로 처리하지 않는다.

### 등록 결과와 검증

- `--apply`는 사용자 `~/.gemini/config/hooks.json`에 로컬 훅 `ai-relay-chat-level`도 등록한다. 훅은 입력을 로컬에서 처리한다. 단계와 담당, 위임 배치와 턴 표식, 대화·폴더·입력·인자의 해시를 로컬에 둔다. 등록을 마치면 앱을 다시 열고 `/r3`로 시작한다. 실행기의 `--no-codex`와 `--research-id` 사용법은 [연구 운영과 검증](REVIEW.md)을 참고한다. 기존 훅과 충돌하면 중단한다. Antigravity의 전역 훅과 개인 스킬이 활성화된 환경에서 사용한다.
- VS Code 및 Antigravity IDE의 추가 표시는 `status-extension/ai-relay-indicator-1.2.0.vsix`로 설치한다. 신뢰하는 로컬 작업 폴더의 최근 Relay 단계와 요청 당시의 Gemini 강도가 표시된다. 기존 표시기도 새 훅과 함께 1.2.0으로 업데이트한다. 다른 채팅에 저장된 단계는 바뀌지 않는다. 자세한 사용법은 `status-extension/README.md`를 본다.

- `install_relay.py`는 적용 전 확인이다. `--apply`는 사용자 [개인 스킬](https://antigravity.google/docs/skills/) `/claude-team`, `/r1`~`/r5`, `/roff`와 [로컬 MCP](https://antigravity.google/docs/mcp/) `~/.gemini/config/mcp_config.json`의 `mcpServers.claude-relay`를 등록한다. 새 서버의 Python과 `team/bridge.py` 절대 경로, 대기 1,380초를 쓴다. 변경되지 않은 이전 배포본의 공식 스킬은 갱신한다. 동일한 등록은 재사용하고 충돌하거나 잘못된 설정이면 중지한다. 다른 MCP 항목은 유지한다. 파일 등록 후 이미 열려 있는 Antigravity는 새로 시작한다.
- A는 Team, B는 개인 Pro로 로그인한다. [Claude의 로그인 프로필](https://code.claude.com/docs/en/authentication)을 `~/.claude`와 `~/.claude-2`로 구분한다. `check`에서 `ready`와 `distinct: true`를 확인한다. `--preview`는 배정 표시까지만 수행한다. 로그인·미리보기만으로 MCP 호출까지 검증되지는 않는다.
- 모델을 사용하지 않는 설치 점검은 `python3 -B -m unittest test_install_relay -q`와 `python3 -B -m unittest discover -s team -q`다. Windows에서는 `python3`를 `py -3`으로 바꾼다. 실제 연결까지 시험하려면 위의 첫 실행 예제를 한 번 사용한다. 모델 사용량이 차감된다.
- 다른 서버의 문맥은 원래 작업 폴더의 소스, 데이터 버전, 실행 환경과 공유가 허용된 `.ai-relay/STATE.md`를 별도로 준비하고 새 연구로 시작한다. 실행기의 재개 ID와 인증 디렉터리를 복제하지 않는다. Linux에서는 실행 기록을 기본 `~/.local/state/AI-Relay`에 저장한다.
- Windows와 WSL Ubuntu에서 오프라인 설치·배정·자동화 검사를 수행했다. 원격 서버의 실제 로그인과 모델 호출, GPU 작업 환경은 별도 확인이 필요하다. `GUIDE.html` 첫 장에서 이 설치 절차를 볼 수 있다. 이후 장의 사용량과 실측 성적표는 이전 환경의 기록이다. 개인 프로젝트 예제와 원본 파일은 제외했다.
