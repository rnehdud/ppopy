# Poppy 질문·대화 교정 개발 모드

기존 제품 목록/루틴/KB/계정별 로컬 저장을 재사용합니다. 운영 경로가 아니며 연구 OFF입니다.
공개 제품과 합성 상태만 입력하세요. 새 LoRA C는 품질 감사에서 채택 보류한 실험 산출물입니다.

## 실행

저장소 루트 `/path/to/SkinAnalysis`에서 첫 터미널:

```sh
/tmp/poppy-qwen-mlx-venv/bin/python -m skin_engine.kb_preview.app_server --dialogue --directory build/qwen-dialogue-correction-20261106/review-code
```

다른 터미널에서:

```sh
cd /path/to/SkinAnalysis/frontend
VITE_APP_MODE=kb_app_development VITE_KB_APP_PREVIEW=true VITE_CARE_API_PROXY_TARGET=http://127.0.0.1:62009 ./node_modules/.bin/vite --host 127.0.0.1 --port 62010 --strictPort
```

접속: http://127.0.0.1:62010/kb-app-development.html

개발 계정 A → 빈 계정이라면 실제 제품 3종 불러오기 → 테스트 화면 보기 → 현재 상태로 루틴 점검.
이미 제품이 있는 계정에서는 기존 목록을 보존합니다. 초안 확인 후 현재 불편감과 고민을 선택합니다. 점검 목적 선택은 제공하지 않습니다.
표시 질문에 짧게 답하거나 선택지를 사용할 수 있고, ‘직전 답변을 말로 수정’은 선택 사항입니다.
‘이 점검 저장’은 사용자가 본 결과를 재생성 없이 저장합니다. 저장 기록을 열고 수정 재개할 수 있습니다.

각 터미널에서 Ctrl+C로 종료합니다. 파일/계정 기록은 지우지 않습니다.
`--dialogue`를 빼면 이전 개발용 질문 인터페이스로 돌아갑니다. 운영 앱은 변경하지 않았습니다.

## 로컬 모델

동일 서버에 `--local-qwen`을 붙이면 기본 Qwen을 사용할 수 있지만, 새 실험의 영속 budget.json 및 동시 작업 잠금을 반드시 사용합니다.
`--qwen-adapter build/qwen-dialogue-correction-20261106/lora-c`는 **채택 보류 후보의 진단용**입니다.
실험 기간/생성 한도 종료 후 서버 시작 또는 추론을 거부합니다. 원장을 삭제하거나 새 이름으로 한도를 초기화하지 마세요.
모델 서버를 켠 채 다른 학습·모델 검사를 실행하면 잠금으로 거부됩니다. 기본 검토 서버는 코드 정책이며 모델 성공으로 집계하지 않습니다.

## 재현 검사

```sh
/tmp/poppy-qwen-mlx-venv/bin/python -m pytest -q tests/test_kb_preview_dialogue.py
/tmp/poppy-qwen-mlx-venv/bin/python -m pytest -q tests/test_kb_preview*.py -k 'not test_acceptance'
/tmp/poppy-qwen-mlx-venv/bin/python -m pytest -q tests/test_kb_preview.py -k test_acceptance
```

마지막 명령은 원본 명세의 기존 불일치 5건을 실패로 출력하며, 기대값을 변경하지 않았습니다.
프런트 검사는 `frontend`에서 다음을 실행합니다.

```sh
./node_modules/.bin/vitest run src/KbDialogue.test.tsx src/KbAppIntegration.test.tsx src/AppKbDevelopment.test.tsx src/MirayWorkspace.test.tsx src/AppLaunchShell.test.tsx
./node_modules/.bin/tsc --project tsconfig.app.json --noEmit
```

실제 실행 명령/모델 원응답/학습 노출/분할/미해결 문제는
`docs/launch_evidence/ledger/P3-A05-qwen-dialogue-correction-20261106/REPORT.md`를 보세요.
`qwen_dialogue_experiment train`은 이미 실행한 단일 후보를 재학습하지 못하게 차단합니다.
평가 이름이 이미 존재하면 덮어쓰거나 재실행하지 않습니다. 기록을 검토하는 데 추가 추론은 필요 없습니다.
