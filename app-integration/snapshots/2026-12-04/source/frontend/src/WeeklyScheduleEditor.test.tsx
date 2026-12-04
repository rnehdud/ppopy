import {render,screen,fireEvent} from '@testing-library/react';
import {it,expect,vi} from 'vitest';
import WeeklyScheduleEditor from './WeeklyScheduleEditor';
it('builds editable Monday Wednesday Friday evenings and cancel discards local changes',()=>{
 const save=vi.fn(),cancel=vi.fn();render(<WeeklyScheduleEditor productName="긴 이름의 보습 크림" onSave={save} onCancel={cancel}/>);
 fireEvent.click(screen.getByLabelText('요일 정하기'));
 fireEvent.change(screen.getByLabelText('주간 사용 횟수'),{target:{value:'3'}});
 expect(screen.getByRole('button',{name:'월요일 저녁'})).toHaveAttribute('aria-pressed','true');
 expect(screen.getByRole('button',{name:'화요일 저녁'})).toHaveAttribute('aria-pressed','false');
 fireEvent.click(screen.getByRole('button',{name:'사용 일정 저장'}));
 expect(save).toHaveBeenCalledWith({mode:'weekdays',am:[],pm:[1,3,5]});
 fireEvent.click(screen.getByRole('button',{name:'수요일 저녁'}));
 fireEvent.click(screen.getByRole('button',{name:'취소'}));
 expect(cancel).toHaveBeenCalledOnce();expect(save).toHaveBeenCalledTimes(1);
});
it('explicit time change moves the selected days and keeps event count honest',()=>{
 const save=vi.fn();render(<WeeklyScheduleEditor productName="세럼" value={{mode:'weekdays',am:[],pm:[1,3,5]}} onSave={save} onCancel={()=>{}}/>);
 fireEvent.click(screen.getByRole('radio',{name:'아침'}));
 expect(screen.getByRole('button',{name:'월요일 아침'})).toHaveAttribute('aria-pressed','true');
 expect(screen.getByRole('button',{name:'월요일 저녁'})).toHaveAttribute('aria-pressed','false');
 fireEvent.click(screen.getByRole('button',{name:'사용 일정 저장'}));
 expect(save).toHaveBeenCalledWith({mode:'weekdays',am:[1,3,5],pm:[]});
});
it('lets a user separate overlapping days before saving',()=>{
 const save=vi.fn();
 render(<WeeklyScheduleEditor productName="레티놀" value={{mode:'weekdays',am:[],pm:[1,4]}} companions={[{id:'bha',name:'각질관리 제품',role:'BHA',ingredient:'살리실릭애씨드',days:[1,4]}]} onSave={save} onCancel={()=>{}}/>);
 expect(screen.getByText('각질관리 제품 · BHA (살리실릭애씨드) · 월·목요일')).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:/횟수 유지하고 요일 옮기기/}));
 expect(save).not.toHaveBeenCalled();
 expect(screen.getByRole('button',{name:'화요일 저녁'})).toHaveAttribute('aria-pressed','true');
 fireEvent.click(screen.getByRole('button',{name:'사용 일정 저장'}));
 expect(save).toHaveBeenCalledWith({mode:'weekdays',am:[],pm:[2,5]});
});
