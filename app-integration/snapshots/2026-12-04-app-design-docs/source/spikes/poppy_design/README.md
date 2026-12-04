# 뽀피 독립 화면 시안과 고정 사례

2026-10-09 제작. 실제 앱의 함수·라우팅·정책에 연결하지 않는 정적 HTML/CSS/JS 검토본이다. 합성 사례 결과는 기존 `skin_engine.consumer_api`에서 생성했다.

## 실행

저장소 루트에서:

```sh
python3 -m http.server 5198 --bind 127.0.0.1 --directory spikes/poppy_design
```

[시안·체험](http://127.0.0.1:5198/) · [홈 비교](http://127.0.0.1:5198/?view=compare) · [결과 비교](http://127.0.0.1:5198/?view=compare&screen=result) · [콘텐츠 2편 시안](http://127.0.0.1:5198/posters.html)

서버를 끝내려면 해당 터미널에서 Ctrl+C를 누른다. 호스트는 loopback이며 인터넷에 공개하지 않는다. 각 파일은 외부 CDN·폰트·이미지·API 없이 동작한다. CSP의 `connect-src 'none'`으로 데이터 연결을 막았다.

## 범위

- 두 디자인 방향, 핵심 4화면, 추가 상태 6개.
- 고정 사례 3개: 유지·사용 방식 조정·판단 보류. 사실 근거와 한계를 함께 표시.
- 문진 옵션 체험은 표시 동작만 수행. 답변 저장·분석·추천 계산 없음.
- 브랜드 꽃·제품 선화는 검토용 자체 SVG. 실제 상품 이미지·최종 로고 아님.
- 사례 선택과 화면 조작은 메모리에만 존재. 실제 사용자 입력·계정·연락처·사진·결제·이용 횟수 처리 없음.

## 재생성·검증

```sh
python3 spikes/poppy_design/build_fixtures.py
node --check spikes/poppy_design/app.js
node spikes/poppy_design/verify.mjs
python3 spikes/poppy_design/verify_deliverables.py
```

fixture 생성은 원 입력을 수정하지 않고 `cases.json`·`cases.js`·기준 hash 목록을 갱신한다. 최초 결과와 비교할 경우 갱신 전에 파일을 보존한다. 질문 정본은 `miray_skin_state_questions.json`이며 데모에 필요한 동일 값을 복사해 읽는다. 원 테스트 catalog의 owner 확인 플래그는 합성 스키마 값으로 새 사람 검증의 기록이 아니다.

브라우저 검증에는 기존 `frontend/node_modules`의 Playwright·axe-core와 Chromium을 사용한다. 새 의존성을 설치하거나 frontend 패키지 파일을 수정하지 않았다. 먼저 5198 서버를 실행해야 한다. PNG와 검증 보고서는 `output/poppy_independent/`에 생성한다. 문서 검증기는 링크·정해진 수량·고정 사례 정합성을 확인한다.

## 인계

화면 감사·스타일·적용 목록 (`../../docs/product/poppy_design/audit_and_handoff.md`, 원본 작업 경로 참조), 사업 문안과 데모 대본 (`../../docs/business/poppy_independent/README.md`, 원본 작업 경로 참조)을 함께 읽는다. 실제 적용 시에는 현재 source·config와 다시 대조하고 원 계정·동의·저장·판단 계약을 유지한다. 이 데모의 통과를 실제 회원 서버·기기·출시 검증으로 합산하지 않는다.
