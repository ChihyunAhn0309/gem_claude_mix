# AI Relay · Gemini, Claude Code 두 계정과 선택형 Codex

Antigravity에서 Gemini가 연구를 계획하고 결과를 검증합니다. Claude Code 계정 A는 핵심 문제를 풀고, B는 A의 답을 보지 않고 독립적으로 반례와 테스트를 설계합니다.

**[ZIP 다운로드](https://github.com/ChihyunAhn0309/gem_claude_mix/archive/refs/heads/main.zip)** · [서버 설치 안내](AI-Relay/SERVER-START.md) · [연구 운영 가이드](AI-Relay/ANTIGRAVITY.md)

GitHub 로그인 없이 복제하거나 ZIP을 내려받을 수 있습니다. 각 서버에서 설치할 때 Antigravity와 Claude 두 계정에 직접 로그인합니다. 로그인 상태에 따라 아래 역할로 나뉩니다.

| 명령 | 로그인 계정 | 역할 |
|---|---|---|
| `claude` | A · Claude Team | 기본 프로필에서 분석, 구현, 최적화 |
| `claude-2` | B · 개인 Pro, Max 또는 Ultra | 별도 프로필에서 반례와 독립 테스트 |
| `agy` | Antigravity | Gemini가 작업을 배정하고 결과를 검증 |
| `codex` (선택) | ChatGPT Plus 또는 Pro 계열 | GPT-6.3 Astra로 핵심 계산 또는 독립 검산 |

## 실험과 채팅 제어

- 같은 채팅에서 `/r3`로 시작하면 이후에도 L3가 유지됩니다. `/r4`는 XHigh, `/r5`는 Max로 전환합니다. `/roff`로 끄고, 한 번만 위임하려면 `/claude-team L3 A`처럼 계정을 지정합니다. 업데이트한 뒤에는 Antigravity를 다시 여세요.
- 채팅에서 Gemini가 넘긴 모델과 강도를 로컬에서 비교합니다. 권장값보다 낮거나 높으면 작업자 호출 전에 한 줄로 알리도록 합니다. 자동 변경이나 추가 AI 호출은 없습니다. 일반 답변 첫 줄에는 이번에 확인한 참여자를 표시합니다. [IDE 표시기](AI-Relay/status-extension/README.md)는 폴더의 최근 요청 기준입니다. 이전 표시기를 쓴다면 훅과 함께 **1.2.0**으로 업데이트하세요.
- 한 요청에서 Codex를 빼려면 `/r3 Codex 제외하고 Claude로만 검토해줘` 또는 실행기 `--no-codex`를 사용합니다. 자연어 인식에는 한계가 있습니다. 지속적으로 비활성화할 때는 아래 설정 파일을 사용하세요.
- 실행 성공과 연구 결과 채택을 따로 표시합니다. [연구 기록·근거 판정·실험 재현](AI-Relay/REVIEW.md)에서 `--research-id`, 필수 p99와 실제 처리량 검증, 새 대화에서의 복구 방법을 확인하세요.

## 로그인에 따른 자동 배정

일반 설치 명령은 모든 사용자에게 같습니다. 각 요청 시점에 Codex CLI의 로그인 상태를 확인합니다.

- **Codex 미설치 또는 로그아웃** 상태이면 기존 Gemini와 Claude 두 계정으로 실행합니다.
- **Codex에 ChatGPT로 로그인**하면 동일한 명령으로 과제에 따라 GPT-6.3 Astra가 참여할 수 있습니다. [Codex CLI](https://developers.openai.com/codex/cli/) 설치 후 `codex login`을 실행하세요. 브라우저 로그인만으로는 연결되지 않습니다. `codex logout` 이후에는 기존 구성으로 돌아갑니다.
- 설치하면서 Codex 로그인도 진행하려면 Codex CLI를 먼저 설치하고 Windows에서 `.\INSTALL-WINDOWS.cmd --with-codex`, Linux에서 `source ./install.sh --with-codex`를 사용하세요. 이 옵션이 없어도 자동 감지는 동작합니다.
- 지원하는 ChatGPT 구독은 Plus·Pro 계열입니다. Codex 로그인을 유지한 채 Relay에서만 제외하려면 사용자 홈에 `.gemini/config/ai-relay-astra.off`라는 빈 파일을 만드세요. 단일 Claude 계정이나 Carbon 패널로 실행하면 GPT가 참여하지 않습니다.

Codex 로그인 시 `/r3`에서 시스템 구현은 Opus 5.6 High가 담당하고 별도 검산이 필요할 때만 Astra Medium을 호출합니다. 수치가 주어진 표준 통계 검산은 Opus를 우선합니다. 수치 해석과 수학적 유도는 Astra High를 우선하고, 이때 Claude A를 생략합니다. 새 공개 과제 첫머리에 `/r3 Astra 주 담당` 또는 `/r3 Opus 주 담당`을 붙여 직접 선택할 수도 있습니다. 두 경우 모두 Opus 5.5 High가 독립 검토합니다. 모든 참여 서비스에 공유 가능한 공개·가상 문제에만 적용하세요. [단계별 표, 대화 유지 및 비활성화 방법](AI-Relay/ANTIGRAVITY.md#opus와-astra-자동-배정)을 참고하세요.

L4·L5도 Opus 주 담당일 때 별도의 검증 목적이 있거나 사용자가 요청한 경우에만 GPT를 더 호출합니다. B의 독립 검토와 총괄의 반증 검사는 유지합니다. 필수 Astra의 목표 강도를 지원하지 않으면 작업자 호출 전에 중지합니다. 선택으로 표시한 추가 검산은 강도나 잔량이 불확실할 때 생략하고 이유를 남깁니다. [두 구성 비교시험 안내](AI-Relay/ANTIGRAVITY.md#두-구성의-l3-비교시험)에서 오프라인 평가와 별도의 실계정 시험을 확인하세요.

Plus 사용자는 `CHECK-LOCAL.cmd`에서 지원 강도와 제공된 잔량·갱신 시각을 확인할 수 있습니다. 필수 GPT 작업에서 Plus 한도 소진이 확인되면 작업자 호출 전에 멈춥니다. [사용량 관리 방법](AI-Relay/ANTIGRAVITY.md#chatgpt-plus에서-사용량-관리)을 참고하세요.

## 시작하기

[Python 3.11 이상](https://www.python.org/downloads/)과 인터넷 연결이 필요합니다. 복제하려면 Git을 사용하세요. ZIP을 받았다면 압축을 푼 뒤 `setup.py`가 있는 폴더에서 시작합니다. 설치기는 누락된 Claude Code와 Antigravity CLI를 각 회사의 공식 설치 스크립트로 설치합니다.

### Linux · Ubuntu · SSH

```bash
git clone https://github.com/ChihyunAhn0309/gem_claude_mix.git
cd gem_claude_mix
source ./install.sh
```

ZIP을 받았다면 Bash에서 마지막 줄만 실행하세요. `source`를 쓰면 현재 셸에도 명령 경로를 적용합니다. 다른 셸에서는 `bash install.sh`를 실행하고 새 터미널을 여세요. SSH 세션에서는 Antigravity가 로그인 주소를 표시합니다. 필요하면 `bash install.sh --no-browser`를 사용하세요.

### Windows

압축을 푼 뒤 **INSTALL-WINDOWS.cmd**를 더블클릭하거나 PowerShell에서 실행합니다.

```powershell
git clone https://github.com/ChihyunAhn0309/gem_claude_mix.git
Set-Location gem_claude_mix
.\INSTALL-WINDOWS.cmd
```

설치 후 터미널과 실행 중인 Antigravity를 다시 엽니다. VS Code 터미널에서 경로가 갱신되지 않으면 편집기 전체를 다시 시작하세요.

### 111개 파일을 복사한 뒤 등록이 멈춘 경우

이전 버전 310a513에서 빈 `mcp_config.json` 또는 `hooks.json` 때문에 멈췄다면 설정 파일이나 설치 폴더를 지우지 마세요. 같은 사용자로 기존 Git 저장소 폴더에서 `git pull --ff-only` 후 위 설치 명령을 다시 실행하세요. ZIP으로 받았다면 새 ZIP을 별도 폴더에 풀고 그곳에서 실행합니다. Linux Bash는 `source ./install.sh`, Windows PowerShell은 `.\INSTALL-WINDOWS.cmd`입니다.

빈 파일과 UTF-8 BOM·JSON 공백만 있는 파일은 초기 설정으로 처리합니다. 내용이 있는 잘못된 JSON은 덮어쓰지 않습니다. 설치기를 다시 실행하면 310a513·b091d5b의 원본 해시 또는 현재 배포본과 일치하는 파일만 갱신합니다. 다른 파일에 직접 수정한 부분이 있으면 차이를 먼저 확인하세요. `--check`는 설치 상태만 확인합니다.

### 설치와 로그인

- Linux는 `python3`, Bash, curl을 사용합니다. Windows는 `py -3` 또는 `python`을 사용합니다. [Claude Code 설치 조건](https://code.claude.com/docs/en/setup)과 [Antigravity CLI 지원 환경](https://antigravity.google/docs/getting-started/?tab=cli)을 확인하세요. Relay 실행에는 별도 pip 패키지가 필요 없습니다.
- 설치 스크립트를 확인하고 본인이 사용하는 일반 계정으로 실행하세요. 공용 서버에서는 다른 사람과 홈 디렉터리를 공유하지 마세요.
- 설치기는 `~/Documents/AI-Relay`에 확인된 프로그램 파일을 놓고 Antigravity의 사용자 스킬 7개, 로컬 MCP와 대화별 단계 훅, `~/.local/bin/claude-2`(Windows는 `claude-2.cmd`)를 등록합니다. PATH에 없는 경로만 사용자 셸 설정 또는 Windows 사용자 PATH에 추가합니다. 다른 파일과 충돌하면 덮어쓰지 않습니다.
- 로그인 순서는 **Antigravity → Claude A → Claude B**입니다. 이미 확인된 로그인은 건너뜁니다. 브라우저에서 A는 Team 계정, B는 별도의 개인 계정을 선택하세요. 같은 계정이 두 번 선택되면 연결 검사가 실패합니다. 발급된 인증 코드는 해당 CLI 화면에만 입력하세요.
- 완료 표시가 `dual ready distinct True`이면 두 Claude 계정이 분리된 상태입니다. 이 검사는 모델 호출이나 모든 모델의 이용 가능 여부를 보장하지 않습니다.

## 계정을 직접 로그인하거나 사용하기

```bash
claude auth login
claude-2 auth login
agy login
```

기본 CLI를 그대로 실행하려면 `claude` 또는 `claude-2`를 입력하세요. `claude-2`는 해당 프로세스에만 `CLAUDE_CONFIG_DIR=$HOME/.claude-2`를 적용합니다. [Claude 공식 다중 계정 방식](https://code.claude.com/docs/en/authentication)을 따릅니다. 기본 `claude`의 환경과 세션은 그대로 둡니다. 두 계정에 공통 API 키나 전역 `CLAUDE_CONFIG_DIR`을 지정하지 마세요. 기존 셸 별칭이나 함수가 설치한 명령보다 우선할 수 있습니다. Linux에서는 `type -a claude claude-2`, Windows에서는 `Get-Command claude,claude-2 -All`로 경로를 확인하세요.

저장소를 복제하거나 ZIP을 푼 폴더에서 상태를 확인할 수 있습니다. Windows에서는 `python3`를 `py -3`으로 바꿉니다.

```bash
python3 -I -B setup.py --check
```

| 다른 설치 방법 | 명령 |
|---|---|
| 파일 무결성과 경로만 확인 | `python3 -I -B setup.py` |
| 설치된 CLI 사용, 로그인은 직접 | `python3 -I -B setup.py --apply` |
| 빠진 CLI만 자동 설치하고 로그인은 직접 | `python3 -I -B setup.py --apply --install-cli` |
| 이미 Relay가 있는 서버에서 명령만 추가 | `python3 -I -B setup.py --commands-only` |
| PATH와 셸 설정을 그대로 유지 | 설치 명령에 `--no-path` 추가 |

## 연구 시작

Antigravity 앱에서 Gemini 모델을 선택하고 `/r4 이 실험의 가정과 반례를 검증해 줘`처럼 시작합니다. 같은 채팅에서는 이후 일반 질문에도 단계가 유지됩니다. `/r1` Low, `/r2` Medium, `/r3` High, `/r4` XHigh, `/r5` Max로 바꾸고 `/roff`로 해제합니다. 앱의 Gemini 모델은 별도로 선택합니다.

서버 터미널에서 직접 사용하려면 다음 명령을 실행합니다.

```bash
python3 -I -B "$HOME/Documents/AI-Relay/team/launch.py" --menu
```

Windows에서는 `Documents\AI-Relay\RUN-RESEARCH.cmd`를 엽니다. 두 계정을 함께 쓸 때는 양쪽에 공유 가능한 공개·가상 자료만 사용하세요. 단일 계정 모드에서도 해당 서비스로 보낼 수 있는 자료인지 확인합니다. 계정 한도, 서비스 제한, 오류로 인한 다른 프로필 자동 전환은 없습니다.

SSH 서버에 설치해도 로컬 Antigravity가 원격 프로세스와 자동 연결되지는 않습니다. 해당 서버의 CLI를 사용하거나 실제 Antigravity가 실행되는 환경에도 설치하세요. IDE의 최근 단계 표시는 [선택 설치 확장](AI-Relay/status-extension/README.md)을 사용합니다.

[상세 설치·복구 안내](AI-Relay/SERVER-START.md) · [연구 운영 가이드](AI-Relay/ANTIGRAVITY.md) · [유지보수 문서](AI-Relay/AGENTS.md)

### 기술 자료와 개인정보

공유 가능한 경로·URL·코드·로그·수식은 작업자 입력과 답변에 쓸 수 있습니다. `sudo`, GPU 번호, 디스크 용량, `/etc/sudoers.d/` 같은 문구만으로 격리하지 않습니다. 파일 열기·웹 접속·명령 실행 권한은 바뀌지 않습니다.

Relay는 API 키·비밀번호·인증 토큰·이메일·명시적 계정 정보를 패턴으로 검사합니다. URL 안의 토큰이나 로그 속 계정 정보도 검사합니다. 경로에 포함된 이름, 표식이 없는 비밀값 등은 놓칠 수 있습니다. 채팅 입력은 검사 전에 이미 Gemini에 전달될 수 있고, 선택한 외부 서비스에도 기술 자료가 전송될 수 있습니다. 공유하면 안 되는 내용은 입력 전에 제거하세요.

## 공개 저장소에 올리지 말아야 할 파일

자신의 작업을 포크하거나 오류를 보고할 때는 `~/.claude`, `~/.claude-2`, `~/.gemini`, 인증 링크, 토큰, 대화 기록과 연구 데이터를 제외하세요. 문제를 재현할 때는 가상 입력과 비식별 오류 메시지를 사용하세요. 이 저장소에는 예제와 가상 과제의 측정 결과가 포함되어 있습니다.

## 배포 및 오프라인 검사

GitHub 소스의 배포 파일 목록과 SHA-256은 `SHA256SUMS`에 있습니다. 애플리케이션을 수정할 때는 변경된 파일의 해시도 갱신하세요. 개인 설정, 토큰, 인증 디렉터리, 대화 원본과 연구 폴더는 복사하지 않습니다. 설치 디렉터리에 다른 버전이나 직접 편집한 파일이 있으면 먼저 백업하고 차이를 검토하세요.

```bash
python3 -B -m unittest test_setup test_command_paths -q
cd AI-Relay
python3 -B -m unittest test_install_relay -q
python3 -B -m unittest discover -s team -q
```
