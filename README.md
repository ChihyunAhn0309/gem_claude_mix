# gem_claude_mix

Antigravity에서 Gemini가 연구를 총괄하고, Claude Code 계정 A와 B가 서로 다른 작업을 맡습니다. 먼저 **이 저장소를 받은 서버에서 한 번 설치**합니다. 이후 어느 작업 폴더에서든 `claude`와 `claude-2`를 사용할 수 있습니다.

| 명령 | 로그인 계정 | 역할 |
|---|---|---|
| `claude` | A · Claude Team | 기본 프로필에서 분석, 구현, 최적화 |
| `claude-2` | B · 개인 Pro, Max 또는 Ultra | 별도 프로필에서 반례와 독립 테스트 |
| `agy` | Antigravity | Gemini가 작업을 배정하고 결과를 검증 |

## 가장 빠른 시작

저장소 접근 권한이 있는 GitHub 계정으로 [ZIP 다운로드](https://github.com/ChihyunAhn0309/gem_claude_mix/archive/refs/heads/main.zip) 후 압축을 풀거나 Git으로 복제합니다. SSH 서버에 GitHub 계정을 연결하기 어렵다면 내 PC에서 ZIP을 받아 서버에 복사해도 됩니다. GitHub 로그인은 저장소 다운로드에만 필요합니다.

**Linux · Ubuntu · SSH, Bash 기준**

```bash
git clone https://github.com/ChihyunAhn0309/gem_claude_mix.git
cd gem_claude_mix
source ./install.sh
```

ZIP을 이미 풀었다면 `install.sh`가 있는 폴더에서 마지막 줄만 실행하세요. Bash에서 `source`를 쓰면 현재 셸에도 명령 경로를 적용합니다. 다른 셸에서는 `bash install.sh`를 실행하고 새 터미널을 여세요. SSH 세션에서는 Antigravity가 브라우저 대신 로그인 주소를 표시합니다. 필요하면 `bash install.sh --no-browser`를 사용하세요.

**Windows · PowerShell 또는 CMD**

압축을 푼 뒤 **INSTALL-WINDOWS.cmd**를 더블클릭하거나 PowerShell에서 실행합니다.

```powershell
git clone https://github.com/ChihyunAhn0309/gem_claude_mix.git
Set-Location gem_claude_mix
.\INSTALL-WINDOWS.cmd
```

설치 후 터미널과 실행 중인 Antigravity를 다시 엽니다. VS Code 터미널에서 경로가 갱신되지 않으면 편집기 전체를 다시 시작하세요.

### 처음 한 번만 확인할 내용

- [Python 3.11 이상](https://www.python.org/downloads/)이 필요합니다. Linux는 `python3`, Windows는 `py -3` 또는 `python`을 사용합니다. Bash와 curl이 필요한 Linux 환경, Git for Windows가 필요한 Windows 환경 등 [Claude Code 설치 조건](https://code.claude.com/docs/en/setup)과 [Antigravity CLI 지원 환경](https://antigravity.google/docs/getting-started/?tab=cli)을 확인하세요. 별도 pip 패키지는 필요 없습니다.
- 기본 설치는 누락된 네이티브 CLI만 두 회사의 공식 설치 스크립트로 설치합니다. 인터넷 연결이 필요합니다. 신뢰하는 개인 사용자 환경에서 실행하세요. sudo나 관리자 계정은 필요 없습니다.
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

설치 폴더의 `setup.py`로도 상태를 확인할 수 있습니다. 아래 예시에서 Windows는 `python3`를 `py -3`으로 바꿉니다.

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

## 배포 및 오프라인 검사

GitHub 소스의 배포 파일 목록과 SHA-256은 `SHA256SUMS`에 있습니다. 애플리케이션을 수정할 때는 변경된 파일의 해시도 갱신하세요. 개인 설정, 토큰, 인증 디렉터리, 대화 원본과 연구 폴더는 복사하지 않습니다. 설치 디렉터리에 다른 버전이나 직접 편집한 파일이 있으면 먼저 백업하고 차이를 검토하세요.

```bash
python3 -B -m unittest test_setup test_command_paths -q
cd AI-Relay
python3 -B -m unittest test_install_relay -q
python3 -B -m unittest discover -s team -q
```
