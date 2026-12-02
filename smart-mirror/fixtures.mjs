// Synthetic display fixtures only. They never seed the backend or claim Calendar login.
export function fixture(status) {
  return {mode:'development_preview',production_enabled:false,requires_approval:true,saved:false,output_only:true,
    user_id:'default',status,date:'2026-12-03',
    expires_at:new Date(Date.now()+3600000).toISOString(),generated_at:new Date().toISOString(),
    weather:{status:'known',temperature_c:4.2,humidity_pct:35,uv_index_max:3.1,temp_delta_c:-4.5,humidity_delta_pct:-18,change_badges:['기온 하강','건조한 공기']},
    schedule_signal:{status:'known',outdoor_window:'afternoon',activity_hint:'outdoor'},
    briefing_message:'어제보다 건조한 아침이에요.\n앱에서 확인한 루틴과 오늘의 참고 안내를 함께 살펴보세요.',
    timeline:[{slot:'morning',time_label:'아침 · 준비',title:'차분하게 하루 시작',summary:'앱에서 확인한 아침 루틴을 살펴보세요.'},{slot:'pre_event',time_label:'오후 · 외출 전',title:'야외 일정이 있어요',summary:'외출 전 앱의 자외선차단 안내를 확인해 주세요.'},{slot:'evening',time_label:'저녁 · 마무리',title:'오늘의 사용 경험 확인',summary:'불편감이 있었다면 앱에서 기록을 확인해 주세요.'}],
    routine:[{name:'합성 세정제',schedule:'evening',order:1},{name:'합성 보습제',schedule:'both',order:2},{name:'합성 자외선차단제',schedule:'morning',order:3}],
    hold_reason:'사용 중 불편감이 보고되어 오늘의 추천을 보류했어요. 앱에서 루틴 안전 확인이 필요해요.',
    evidence_refs:['ref:moisturizing-010'],
  };
}

export function calendarFixture(status) {
  const known = status !== 'empty';
  return {
    mode:'development_preview',
    user_id:'default',
    date:'2026-12-03',
    source:'synthetic_calendar',
    status:known ? 'known' : 'unknown',
    configured:false,
    connected:false,
    events:known ? [
      {title:'합성 예시 · 오전 팀 스탠드업',start:'2026-12-03T09:30:00+09:00',end:'2026-12-03T10:00:00+09:00'},
      {title:'합성 예시 · 한강 러닝',start:'2026-12-03T14:00:00+09:00',end:'2026-12-03T15:00:00+09:00'},
    ] : [],
  };
}
