# 뽀피 AFA v5 실행하기

Python 3.10 이상에서 저장소 루트로 이동한 뒤 실행한다. 처음에는 기본 합성 사례를 끝까지 재생해 질문, 선택된 답, 마지막 안내를 확인할 수 있다. 실행에는 Python 표준 라이브러리와 이 저장소의 KB만 필요하다.

```sh
python3 -m tools.afa_preview
```

직접 선택하려면 다음 명령을 사용한다. 화면에 표시된 제품·회차를 보고 **가상 이용자라면 어떻게 답할지** 번호로 선택한다. 중간에 마치면 현재까지의 결과가 나오고, 결과 화면에서 이전 답을 바꾸거나 점검을 이어갈 수 있다.

```sh
python3 -m tools.afa_preview --interactive
```

### 저장하고 다시 열기

아래 첫 명령은 진행 중에 ‘진행 상태를 저장하고 나가기’를 고르거나 결과에서 종료할 때 새 JSON 파일을 만든다. 두 번째 명령은 같은 합성 점검을 다시 연다. 수정한 점검까지 보관하려면 두 번째 명령에 새 이름으로 `--save`를 추가한다. 파일에는 선택한 응답이 평문으로 남으므로 공개 연습에는 합성 응답을 사용한다.

```sh
mkdir -p outputs
python3 -m tools.afa_preview --interactive --save outputs/afa-first.json
python3 -m tools.afa_preview --interactive --resume outputs/afa-first.json
```

### 팀 코드에서 호출하기

`start()`가 반환하는 문서에는 합성 제품과 확인한 사용 회차가 들어 있다. `assess()`는 제시한 질문과 비용을 회차에 기록한다. `edit()`가 반환한 문서를 다음 호출에 전달한다. 같은 질문을 다시 읽거나 기존 답을 고칠 때도 이 회차를 사용한다.

```python
from tools.afa_preview import start, assess, edit

bridge, doc = start()
turn, controls = assess(bridge, doc)
question = turn["question"]
print(question["scope_label"], question["text"], question["choices"])
doc = edit(bridge, doc, question["id"], "unknown")
next_turn, controls = assess(bridge, doc)
print(next_turn["control"], next_turn["question"])
```

`control`이 `STOP`이면 `stop_trigger`에 종료 이유, `decisions`에 확인된 행동, `withheld`에 보류한 안내가 들어간다. `judgment.status`와 `execution_plan`으로 미확인 사항과 실행할 단계를 확인할 수 있다.

[기본 루틴](routine.json)은 저녁 클렌저, 아침 보습제와 선크림을 규칙적으로 쓰는 가상 사례다. 기본 응답으로 12문항을 거치면 마찰을 줄이고 물기를 눌러 닦는 안내가 나오며, 미확인 사항이 남아 점검은 `PARTIAL`로 끝난다. 다른 합성 루틴을 만들려면 이 파일을 복사해 `uses`와 `context`를 수정하고 `--fixture 파일경로`를 지정한다. 세 제품 역할은 `cleanser`, `moisturizer`, `sunscreen`이며 회차는 `morning`, `evening`, `both`로 설정할 수 있다.

### 구현과 검증 범위

- 앱에서 쓰는 [v5 질문 순위·종료 정책](../../skin_engine/dev_afa/v5_policy.py), [실행 계획 구성](../../skin_engine/dev_afa/v5_plan.py), [KB 판단 연결](../../skin_engine/dev_afa/v5_adapter.py), [회원 v12 질문·정정 처리](../../skin_engine/kb_preview/member_afa_clarity_v5.py)와 해당 JSON 정책을 포함한다. 질문 비용·판정 관계·사용 부위·제품 버전을 평가하는 코드를 직접 읽을 수 있다.
- 수업용 입력은 합성 제품과 루틴을 로컬에서 구성한다. 계정 인증, 실제 회원의 과거 이력 수집, 운영 DB 저장 및 아이폰 UI는 앱 저장소에서 관리한다. 수업의 Myopic·PPO 정책 비교 실험은 [별도 실험 기록](https://github.com/rnehdud/ppopy/pull/25)에서 확인할 수 있다.
- 2026년 11월 30일 앱 작업본과 공개 실행본에 같은 기본 사례와 답을 넣었다. 12개 질문의 ID·문구·선택지·답, 종료 이유·판정·행동·계획·질문 비용이 일치했다. 선크림 제거 조건은 별도 합성 검사에서 검증한다.

검사에는 pytest가 필요하다. 저장소 개발 환경에서 다음 명령을 실행한다.

```sh
python3 -m pytest -q tests/test_afa_v5_policy.py tests/test_afa_v5_removal.py tests/test_afa_course_session.py
```
