# 출력 전용 스마트 미러

저장소 루트에서 실행합니다. 기존 AFA·Proactive API 계약은 변경하지 않습니다.

```powershell
uv run --project courses/ai-applications/experiments/cos-agent --with tzdata python tools/control_plane_preview.py
```

- 실제 API 화면: <http://127.0.0.1:4188/mirror/>
- 개발용 새로고침/상태 링크: <http://127.0.0.1:4188/mirror/?dev=1>
- **합성** 정상/보류/대기 화면: `?demo=ready`, `?demo=held`, `?demo=empty`. 이 모드에서는 API를 호출하거나 데이터를 저장하지 않습니다.
- Google Calendar 최초 로그인: <http://127.0.0.1:4188/preview/auth/google/login?user_id=default>. 루트의 Git 제외 `.env`에 Google client ID/secret이 필요합니다. 로그인과 권한 동의는 본인이 진행합니다.
- 일일 캐시 생성: 기존 <http://127.0.0.1:4188/?mode=daily> 화면 또는 기존 `POST /proactive/run`. **미러 자체는 생성 API를 호출하지 않습니다.**

기본값은 `userId=default`, 10분 폴링입니다. 변경하려면 `config.example.mjs`를 Git 제외 `config.local.mjs`로 복사합니다. `apiKey`가 있으면 `X-Ppopy-Proactive-Key` 헤더로만 전송합니다. 이 설정은 브라우저가 읽는 로컬 파일이므로 서버 접근자에게 공개됩니다. 개인 인증 대신 사용하거나 공개 서버에 노출하지 마세요. OAuth token은 여기에 넣지 않습니다. API 응답의 사용자 ID와 안전 불변식이 다르면 표시를 차단합니다.

`held`·`empty`·통신 오류·만료 시 이전 브리핑/타임라인/제품 정보를 제거합니다. 실제 계약은 `morning / pre_event / evening`입니다. UI에는 아침·오후·저녁 기본 카드와 별도의 `pre_event` 활동 전 카드를 표시합니다. 활동 전 시각이 오전일 수도 있으므로 임의로 오후로 바꾸지 않습니다. 별도 안내 없는 슬롯에는 새로운 추천을 생성하지 않습니다. 날씨 미상은 미상으로 표시하고, 일정은 허용된 enum만 표시합니다. 이 화면의 연결 표시는 Calendar 개인 인증 완료를 의미하지 않습니다. Calendar 원문·OAuth·SLM debug 필드는 사용하지 않습니다.

## Pi 배포본의 추가 변경

현재 Pi 화면은 기존 MagicMirror 모듈 대신 `/opt/ppopy`의 이 UI를 실행합니다.
하단 도크 레이아웃 및 Google Calendar 위젯이 추가됐으며,
`GET /proactive/mirror/calendar`가 일정 제목·시간을 별도로 제공합니다.
위의 "Calendar 원문 필드를 사용하지 않는다"는 설명은 기존 latest 브리핑
응답에 대한 경계이며, 새 캘린더 위젯은 별도의 제목 표시 기능입니다.
기본 개발 인증은 AWS 본인 계정 인증 완료를 의미하지 않습니다.
실행 서비스·갱신 타이머·키오스크 파일과 한계는 [Pi 실행 구성](../pi-runtime/README.md)에 있습니다.

검증:

```powershell
node --test smart-mirror/model.test.mjs
uv run --project courses/ai-applications/experiments/cos-agent --with tzdata python -m pytest -q tests/proactive
python tools/verify_source_manifest.py
```
