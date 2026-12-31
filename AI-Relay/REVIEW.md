# AI Relay 연구 운영과 검증

## 수정 후 오프라인 확인

`AI-Relay` 폴더에서 아래 검사를 실행한다. 실제 작업자를 부르지 않는다.

```text
python -B -m unittest discover -s team -q
node --test test.js status-extension/test.js
```

- 같은 대화에서 `/roff` 뒤에 종료한 턴의 이벤트를 재전달해도 작업자가 호출되지 않아야 한다. 새 턴 ID로 같은 질문을 다시 보낼 수 있어야 한다.
- Codex 제외 요청에서 일반 자동 배정으로 Claude A가 주 연구를 완료했다면, `primary` 필드를 생략해도 ‘이어서’에서 주 연구원이 유지된다. 요청별 제외와 장기 비활성화는 별도 설정이다.
- 입력과 문맥을 합쳐도 인증 정보가 평문으로 분류되지 않아야 한다. 격리된 본문은 사용량 기록 유무와 관계없이 반환하지 않는다.
- 독립 코드 블록과 목록·인용 안의 닫힌 코드 블록은 정상 처리한다. 열린 블록은 주 연구와 추가 검산 모두 완료 판정을 보류한다.
- 부분 실패 응답에서는 관측된 총괄 모델을 보고한다. IDE 표시기는 한 요청의 단계와 모델을 같은 파일에서 읽는다.

## 채팅에서 시작하기

`/r3 Codex 제외하고 Claude로만 가상 서빙 실험의 병목을 검토해줘`는 Gemini 총괄 아래 Claude 두 계정을 사용한다. `/r3 Astra 주 담당 공분산이 있는 두 추정량의 최소분산 가중치를 유도해줘`는 Codex 연결이 확인되면 A 자리를 Astra High로 바꾼다. B는 독립적으로 검산한다. 앱에서 Gemini 자체 모델과 강도는 모델 선택기에서 정한다.

| 선택 | Gemini 실행기 기본 | Claude | Astra 주 담당 | Astra 추가 검산 |
|---|---|---|---|---|
| /r1 | Low | Low | Low | 없음 |
| /r2 | Medium | Medium | Medium | 없음 |
| /r3 | High | High | High | Medium |
| /r4 | XHigh | XHigh | XHigh | High |
| /r5 | XHigh | Max | Max | Max |

- 강도만 같은 채팅에 유지한다. 이전에 확인한 담당을 후속 요청의 힌트로 쓴다. 계정 제외는 해당 요청에 적용한다. 계속 Codex를 끄려면 `~/.gemini/config/ai-relay-astra.off` 파일을 두거나 실행기에 `--no-codex`를 준다. 특정 계정만 허용할 때는 `/claude-team L3 A` 또는 `--accounts A`처럼 고정한다. 자연어 필터는 알려진 표현만 인식한다.
- `/roff`는 다음 일반 요청도 차단한다. 명시한 `/claude-team`만 한 번 허용하고 자동 모드는 꺼진 채로 둔다. 다시 켜려면 `/r1`~`/r5`를 선택한다. 앱의 위임에는 현재 대화 훅이 발급한 승인 정보가 필요하다. 새 채팅에서는 명령으로 시작한다. 스킬이나 훅을 갱신한 뒤 앱을 다시 열어 기존 MCP 프로세스도 교체한다.
- 로그인만으로 추가 작업자를 부르지 않는다. 대표 유형별 기본 배정은 [운영 가이드](ANTIGRAVITY.md)에 있다. 같은 수치의 표현만 바꿔서 세 번째 작업자에게 보내지 않는다. 요청하지 않은 보조 검산에는 `astra_optional=true`를 함께 쓴다. 잔량 미확인, Plus 소진, 강도 미지원 등 사전 점검에서 선택 검산을 생략하면 `skipped_astra`에 이유가 남는다. 사용자가 요구한 검산과 주 담당은 임의 생략하지 않는다. 전송 후 실패·거절·불확실한 실행은 재시도하지 않는다.
- 하나의 실행 계획이 한 배치만 허용한다. 대화·입력·인자 해시, 작업 수준 및 배치 식별자가 로컬 기록과 맞아야 한다. 안정적인 턴 ID가 없으면 진행 중인 동일 문구를 중복으로 처리한다. 완료 영수증이 누락된 경우에는 실제 전송 여부를 먼저 확인한다. 앱의 다른 도구나 별도 CLI까지 통제하는 보안 경계는 아니다.
- Gemini만 사용자가 허용한 프로젝트 파일을 다루며 하위 작업자는 전달된 발췌를 읽는다. dual은 모든 참여 서비스에 허용한 공개·합성 자료 전용이다. 프로젝트에서 분리한 실험 공간에서 변경 담당은 한 명만 두고 기준 코드·시험·데이터·환경 버전을 고정한다. 종료 조건과 예산을 먼저 정한다.

## 연구 이어가기

터미널에서 작업 폴더를 지정한다. 예시는 Windows PowerShell이다. Linux에서는 `py -3`을 `python3`로 바꾸고 설치 폴더 경로를 맞춘다.

```powershell
$team = "$HOME/Documents/AI-Relay/team"
py -3 -I -B "$team/launch.py" 3 "가상 실험의 비교 기준을 검토해줘" --workspace . --research-id demo --new-thread --no-codex
py -3 -I -B "$team/research_state.py" recover --workspace . --id demo
```

`--research-id`는 작업 폴더에 결합되는 선택형 로컬 기록이다. 실험명, 목표, 다음 행동은 48자 이내의 영숫자·밑줄·하이픈으로 적는다. 로컬 연구 기록과 원격 채팅은 별개다. 같은 폴더에서 여러 실험을 구분할 수 있지만 원격 대화의 마지막 성공 위치는 폴더 기준으로 한 개다. `--resume-thread`는 이전과 같은 설정 및 남아 있는 원격 대화가 필요하다. 오래된 기록도 시간 제한 없이 검사한다. 다른 창에서 같은 대화가 갱신되면 덮어쓰기를 중단한다.

단계를 바꾸거나 원격 기록을 쓸 수 없으면 먼저 `recover`로 유효한 근거와 미완료 작업을 확인한다. 검증한 사실과 다음 질문만 새 단계의 새 대화로 옮긴다. 과거 답변이나 원본 파일을 자동 전송하지 않는다. 대화 개정과 연구 기록의 개정은 독립적으로 검사한다.

## 결과 판정

실행기는 전달 결과를 `delivery`로 표시한다. `complete`는 응답과 위임 기록을 확인했다는 뜻이다. 연구 기록을 켠 실행은 판정을 `hold`로 남긴다. 일반 질의의 성공은 `not_applicable`이다. 시험을 실행하는 신뢰된 별도 환경에서 판정을 기록한다. 임의의 모델 출력으로 시험 보고서를 작성하지 않는다.

예를 들어 별도 평가기가 아래 형식으로 실제 시험 결과를 내보내면 다음 명령으로 확인한다. 실험마다 새 ID를 사용한다.

**plan.json**

```json
{"research_id":"demo","experiment":"trial-01","goal":"latency","next":"replicate","required_tests":["unit"],"tests":"tests.json","artifacts":["model.py","dataset.csv","requirements.txt"],"measurements":{"baseline":"base.json","candidate":"candidate.json","required_tails":["p99"],"tolerance_pct":0}}
```

**tests.json**

```json
{"experiment":"trial-01","exit_code":0,"tests":{"unit":"pass"}}
```

- 성능 비교가 필요 없는 기능 시험이면 `measurements`를 생략한다. 성능 비교 시 두 파일 모두 `{"cases":[{"id":"small","work":1,"duration_ms":[10,11,9],"correct":true,"completed":3,"wall_ms":30}]}` 형식을 쓴다. 이 세 표본 예시는 p99 필수 조건을 충족하지 못한다.
- p95는 20개, p99는 100개 이상의 개별 관측이 필요하다. 이는 계산을 위한 최소 개수다. 통계적 신뢰도나 유의성을 보증하지 않는다. 배치 시간으로 개별 요청의 꼬리 지연시간을 추론하지 않는다.
- `throughput_gain_pct`는 중앙값 역수의 추정치다. 실제 처리량은 양쪽에 완료 작업량 `completed`와 전체 경과시간 `wall_ms`를 제공해야 한다. 처리량이 필수이면 `measurements`에 `"require_throughput":true`를 지정한다. `observed_throughput`의 감소도 허용오차와 비교한다. 동일한 작업·표본 수, 정답, 중앙값, 측정된 백분위와 명시한 기준을 함께 검사한다.
- 파일의 상대 경로와 해시를 기록한다. 선택 필드 `sha256`에 기준 파일의 경로와 기대 해시를 미리 고정할 수 있다. 변경을 탐지할 파일은 빠짐없이 선언해야 한다. 평가기는 파일 일관성을 검사하며 데이터 출처, 작성자 신원, 실제 측정 여부를 인증하지 않는다.

```powershell
py -3 -I -B "$team/research_state.py" evaluate --workspace . --id demo --manifest plan.json
py -3 -I -B "$team/research_state.py" record --workspace . --id demo --revision 1 --level 3 --delivery complete --manifest plan.json
py -3 -I -B "$team/research_state.py" recover --workspace . --id demo
```

`--revision 1`은 위 실행기 기록이 처음 한 건 저장된 경우다. 실제로는 `recover`가 반환한 현재 개정을 사용한다. 명령 실패, 근거 부족, 확인 불가, 기준 오류, 필수 표본 부족은 `hold`다. 유효한 평가에서 시험 실패 또는 성능 기준 미달은 `reject`, 통과는 `adopt`다. 유효한 과거 결과와 미확인 시도를 나눠 보관하며 마지막 검증 자료가 달라지면 재검증 전까지 보류한다. 기록은 로컬 AI-Relay 상태 폴더의 research 아래에만 남으며 한 연구당 4 MiB까지다. 소스 배포본에는 포함되지 않는다.

## 비교시험 재현

`team/reviewer_study.py`는 인자 없이 실행하면 문제만 출력한다. `--live 새폴더`를 붙이면 합성 초안 6개를 Opus 5.5, Opus 5.6, Astra가 각각 High로 검산한다. 작업자 호출은 최대 18회다. Astra의 일반 L3 보조 강도 Medium과 다르다. 첫 줄의 판정과 수치만 자동 채점한다. 근거의 정확성, 연구 수행 능력, 요금제 한도는 별도로 확인한다.

`team/live_study.py --live 새폴더 --production`은 일반 배정 정책을 사용한다. `--production`을 빼면 이전 비교의 고정 배정 정책을 재현한다. 두 경로 모두 최대 12개 팀 실행을 요청하므로 사용량을 먼저 확인한다. `--score 폴더`에서 policy.txt를 포함한 원본 폴더와 동일한 코드 버전을 사용한다. 문제별 실제 담당과 미완료까지 집계한다. 두 시험 모두 로컬 전용 새 폴더를 저장소 밖에 지정한다.
