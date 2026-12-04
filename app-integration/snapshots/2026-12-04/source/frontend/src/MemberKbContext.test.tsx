import {render,screen} from '@testing-library/react';
import {RememberedContext,UnresolvedContext,unresolvedSections,explicitAnswerLabel} from './MemberKbContext';
it('separates dated product answers and preserves unknown and skipped states',()=>{
 render(<RememberedContext entries={[
 '이전 확인 (2026-11-29) · 라운드랩 1025 독도 로션 400ml · 저녁 · 이 회차에서 보습제를 언제 바르나요? · 잘 모르겠어요',
 '이전 확인 (2026-11-29) · 라운드랩 1025 독도 로션 400ml · 아침 · 이 회차에서 보습제를 언제 바르나요? · 지금은 건너뛸게요',
 '이전 형식의 답변 · 그대로 보존',
 ]}/>);
 expect(screen.getByText('2026-11-29 답변 저녁')).toBeVisible();
 expect(screen.getByText('잘 모르겠어요').tagName).toBe('DD');
 expect(screen.getByText('지금은 건너뛸게요')).toBeVisible();
 expect(screen.getByText('이전 형식의 답변 · 그대로 보존')).toBeVisible();
});
it('groups only recognized missing conditions and keeps separate safety cautions',()=>{
 const entries=['아침','저녁'].flatMap(time=>['보습감과 사용량','세안 후 보습 시점'].map(item=>
 `라운드랩 1025 독도 로션 400ml · ${time}의 ${item}은 확인되지 않은 조건이 있어 일부 안내를 보류해요.`));
 entries.push(entries[0],'아직 확인하지 못한 조건이 있어 이번 안내는 확인된 범위에 한정돼요.','현재 안전 조건이 확인되지 않아 일반적인 사용 방법 변경을 보류해요.');
 const result=unresolvedSections(entries);
 expect(result.groups).toHaveLength(1);
 expect(result.groups[0].times).toEqual(['아침','저녁'].map(period=>({period,items:['보습감과 사용량','세안 후 보습 시점']})));
 render(<UnresolvedContext entries={entries}/>);
 expect(screen.getAllByText('라운드랩 1025 독도 로션 400ml')).toHaveLength(1);
 expect(screen.getByText('현재 안전 조건이 확인되지 않아 일반적인 사용 방법 변경을 보류해요.')).toBeVisible();
 expect(screen.getByText('현재 안내는 확인한 내용까지만 반영했어요.')).toBeVisible();
});
it('makes the ambiguous choice explicit without altering unrelated labels',()=>{
 expect(explicitAnswerLabel('올라온 것만 있고 이런 불편은 없어요')).toBe('올라온 것은 있지만 따가움·가려움·붉어짐이나 상처는 없어요');
 expect(explicitAnswerLabel('잘 모르겠어요')).toBe('잘 모르겠어요');
});
