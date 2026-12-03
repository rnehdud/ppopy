import {render,screen,within,waitFor,fireEvent} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MirayWorkspace from './MirayWorkspace';
import type {MirayPortfolio} from './mirayPortfolio';
const product={id:'p',name:'합성 보습제',brand:'합성',option:'50mL',evidence_status:'review_required' as const,match_source:'catalog' as const,category:'moisturizer' as const,frequency:'unknown',depletion_status:'not_tracking' as const,source_url:null,provenance_hash:null};
const nav=async(user:ReturnType<typeof userEvent.setup>,name:string)=>user.click(within(await screen.findByRole('navigation',{name:'주요 화면'})).getByRole('button',{name}));
it('keeps historic frequency and both routine orders while editing and restoring the weekly plan',async()=>{
 let portfolio:MirayPortfolio={version:'1.3.0',morning_water_only:false,products:[product],periods:{am:['p'],pm:['p']},weekly_plans:{p:{mode:'unset',am:[],pm:[]}}};
 const save=vi.fn(async(p,revision)=>{portfolio=structuredClone(p);return {revision:revision+1,portfolio:p};});
 const store={read:async()=>({revision:2,portfolio}),save};
 const user=userEvent.setup();const tree=render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'화장품');await user.click(screen.getByRole('button',{name:'합성 보습제 사용 일정'}));
 await user.click(screen.getByRole('radio',{name:'요일 정하기'}));await user.selectOptions(screen.getByLabelText('주간 사용 횟수'),'3');
 expect(screen.getByRole('button',{name:'월요일 저녁'})).toHaveAttribute('aria-pressed','true');
 await user.click(screen.getByRole('button',{name:'사용 일정 저장'}));await waitFor(()=>expect(save).toHaveBeenCalledOnce());
 expect(portfolio.products[0].frequency).toBe('unknown');expect(portfolio.periods.am).toEqual([]);expect(portfolio.periods.pm).toEqual(['p']);
 expect(portfolio.weekly_plans!.p).toEqual({mode:'weekdays',am:[],pm:[1,3,5]});
 tree.unmount();render(<MirayWorkspace settings={null} portfolioStore={store}/>);await nav(user,'루틴');
 await user.click(screen.getByRole('button',{name:'주간 계획'}));fireEvent.change(screen.getByLabelText('계획 날짜'),{target:{value:'2026-11-18'}});
 await user.click(screen.getByRole('tab',{name:'저녁'}));expect(screen.getByRole('list',{name:'저녁 제품 순서'})).toHaveTextContent('합성 보습제');
});
it('shows owned products without inferring unknown plans as daily use and cancels without saving',async()=>{
 const portfolio:MirayPortfolio={version:'1.3.0',morning_water_only:false,products:[product],periods:{am:['p'],pm:['p']},weekly_plans:{p:{mode:'unset',am:[],pm:[]}}};
 const save=vi.fn();const user=userEvent.setup();render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:1,portfolio}),save}}/>);
 await nav(user,'화장품');await user.click(screen.getByRole('button',{name:'합성 보습제 사용 일정'}));await user.click(screen.getByRole('radio',{name:'매일'}));await user.click(screen.getByRole('button',{name:'취소'}));
 expect(save).not.toHaveBeenCalled();await nav(user,'루틴');expect(screen.getByRole('region',{name:'아침 일정 미설정'})).toHaveTextContent('합성 보습제');expect(screen.queryByRole('list',{name:'아침 제품 순서'})).toBeNull();
});
it('records water-only explicitly without deleting the owned cleanser or the evening plan',async()=>{
 const cleanser={...product,name:'합성 세정제',category:'cleanser' as const};
 const portfolio:MirayPortfolio={version:'1.3.0',products:[cleanser],periods:{am:['p'],pm:['p']},morning_water_only:false,weekly_plans:{p:{mode:'daily',am:[1,2,3,4,5,6,7],pm:[1,2,3,4,5,6,7]}}};
 const save=vi.fn(async(p,revision)=>({revision:revision+1,portfolio:p}));const user=userEvent.setup();render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:1,portfolio}),save}}/>);
 await nav(user,'루틴');await user.click(screen.getByRole('checkbox',{name:'아침에는 물로만 세안해요'}));
 expect(screen.queryByRole('list',{name:'아침 제품 순서'})).toBeNull();
 await waitFor(()=>expect(save).toHaveBeenCalledOnce());expect(save.mock.calls[0][0]).toEqual({...portfolio,morning_water_only:true});
 await user.click(screen.getByRole('tab',{name:'저녁'}));expect(screen.getByRole('list',{name:'저녁 제품 순서'})).toHaveTextContent('합성 세정제');
});

it('offers a different evening before saving a newly selected retinol against an existing AHA',async()=>{
 const acid={...product,id:'SHEET-SKINCARE-CRM-0150-503ff0f0be27742a',name:'디오디너리 만델릭 애시드 10% + HA',category:'serum' as const};
 const ret={...product,id:'SHEET-SKINCARE-CRM-0001-f6a12951a91dc2ce',name:'코스알엑스 더 레티놀 0.3 크림'};
 let portfolio:MirayPortfolio={version:'1.3.0',products:[acid,ret],periods:{am:[acid.id],pm:[]},morning_water_only:false,
   weekly_plans:{[acid.id]:{mode:'weekdays',am:[1,4],pm:[]},[ret.id]:{mode:'unset',am:[],pm:[]}}};
 const store={read:async()=>({revision:1,portfolio}),save:vi.fn(async(p,revision)=>{portfolio=structuredClone(p);return {revision:revision+1,portfolio:p};})};
 const user=userEvent.setup();
 const tree=render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'루틴');await user.click(screen.getByRole('tab',{name:'저녁'}));
 await user.click(screen.getByRole('button',{name:'저녁 루틴 수정'}));
 await user.click(screen.getByRole('checkbox',{name:ret.name}));
 await user.click(screen.getByRole('button',{name:'저녁 루틴 저장'}));
 await user.click(await screen.findByRole('radio',{name:'요일 정하기'}));
 for(const day of ['월','목'])await user.click(screen.getByRole('button',{name:day+'요일 저녁'}));
 expect(screen.getByText(/만델릭애씨드.*월, 목/)).toBeVisible();
 await user.click(screen.getByRole('button',{name:/횟수 유지하고 요일 옮기기/}));
 await user.click(screen.getByRole('button',{name:'사용 일정 저장'}));
 await waitFor(()=>expect(portfolio.weekly_plans![ret.id].pm).toEqual([2,5]));
 expect(portfolio.weekly_plans![acid.id].am).toEqual([1,4]);
 tree.unmount();render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'화장품');expect(screen.getByRole('button',{name:ret.name+' 사용 일정'})).toHaveTextContent('주 2회 화, 금 저녁');
});

it('saves cross-category manual order and restores it on home without changing the opposite period',async()=>{
 const rows=[{...product,id:'wash',name:'합성 클렌저',category:'cleanser' as const},
 {...product,id:'serum',name:'합성 에센스',category:'serum' as const},
 {...product,id:'sun',name:'합성 선크림',category:'sunscreen' as const}];
 const all=[1,2,3,4,5,6,7];
 let portfolio:MirayPortfolio={version:'1.3.0',morning_water_only:false,products:rows,
 periods:{am:rows.map(p=>p.id),pm:rows.map(p=>p.id)},
 weekly_plans:Object.fromEntries(rows.map(p=>[p.id,{mode:'daily' as const,am:all,pm:all}]))};
 const save=vi.fn(async(p,revision)=>{portfolio=structuredClone(p);return {revision:revision+1,portfolio:p};});
 const store={read:async()=>({revision:2,portfolio}),save};
 const user=userEvent.setup();const tree=render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'루틴');
 screen.getByRole('button',{name:'합성 에센스 아침 순서 옮기기'}).focus();
 await user.keyboard('{ArrowUp}');
 await waitFor(()=>expect(save).toHaveBeenCalledOnce());
 expect(portfolio.periods.am).toEqual(['serum','wash','sun']);
 expect(portfolio.periods.pm).toEqual(['wash','serum','sun']);
 expect(portfolio.products).toEqual(rows);
 tree.unmount();render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'홈');await user.click(screen.getByRole('tab',{name:'아침'}));
 expect(within(screen.getByRole('list',{name:'사용 순서'})).getAllByRole('listitem').map(li=>li.textContent)).toEqual(['에센스/세럼/앰플합성 에센스','클렌저합성 클렌저','썬케어합성 선크림']);
 await nav(user,'루틴');expect(within(screen.getByRole('list',{name:'아침 제품 순서'})).getAllByRole('listitem')[0]).toHaveTextContent('합성 에센스');
 expect(save).toHaveBeenCalledOnce();
});


it('removes only the selected routine and its days, preserving the owned product and opposite period after reload',async()=>{
 let portfolio:MirayPortfolio={version:'1.3.0',morning_water_only:false,products:[product],periods:{am:['p'],pm:['p']},weekly_plans:{p:{mode:'daily',am:[1,2,3,4,5,6,7],pm:[1,2,3,4,5,6,7]}}};
 const save=vi.fn(async(p,revision)=>{portfolio=structuredClone(p);return {revision:revision+1,portfolio:p};});
 const store={read:async()=>({revision:2,portfolio}),save};const user=userEvent.setup();
 const tree=render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'루틴');await user.click(screen.getByRole('button',{name:'합성 보습제 작업 메뉴'}));await user.click(screen.getByRole('button',{name:'합성 보습제 아침 루틴에서 빼기'}));
 expect(screen.getByRole('button',{name:'취소'})).toHaveFocus();
 await user.keyboard('{Enter}');expect(screen.getByRole('button',{name:'합성 보습제 아침 루틴에서 빼기'})).toHaveFocus();
 expect(save).not.toHaveBeenCalled();
 await user.click(screen.getByRole('button',{name:'합성 보습제 아침 루틴에서 빼기'}));await user.click(screen.getByRole('button',{name:'빼기'}));
 expect(screen.getByRole('heading',{name:'내 루틴'})).toHaveFocus();
 await waitFor(()=>expect(save).toHaveBeenCalledOnce());
 expect(portfolio.periods).toEqual({am:[],pm:['p']});expect(portfolio.weekly_plans!.p.am).toEqual([]);expect(portfolio.weekly_plans!.p.pm).toEqual([1,2,3,4,5,6,7]);expect(portfolio.products).toEqual([product]);
 tree.unmount();render(<MirayWorkspace settings={null} portfolioStore={store}/>);
 await nav(user,'루틴');expect(screen.queryByRole('button',{name:'합성 보습제 아침 루틴에서 빼기'})).toBeNull();
 await user.click(screen.getByRole('tab',{name:'저녁'}));await user.click(screen.getByRole('button',{name:'합성 보습제 작업 메뉴'}));await user.click(screen.getByRole('button',{name:'합성 보습제 저녁 루틴에서 빼기'}));await user.click(screen.getByRole('button',{name:'빼기'}));
 await waitFor(()=>expect(save).toHaveBeenCalledTimes(2));expect(portfolio.periods).toEqual({am:[],pm:[]});expect(portfolio.weekly_plans!.p).toEqual({mode:'unset',am:[],pm:[]});expect(portfolio.products).toEqual([product]);
 await nav(user,'화장품');await user.click(screen.getByRole('button',{name:'합성 보습제 작업 메뉴'}));expect(screen.getByRole('button',{name:'합성 보습제 삭제'})).toBeVisible();
});

it('cancels routine removal when switching periods and ignores the retired confirmation',async()=>{
 const portfolio:MirayPortfolio={version:'1.3.0',morning_water_only:false,products:[product],periods:{am:['p'],pm:['p']},weekly_plans:{p:{mode:'daily',am:[1,2,3,4,5,6,7],pm:[1,2,3,4,5,6,7]}}};
 const save=vi.fn();const user=userEvent.setup();render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:1,portfolio}),save}}/>);
 await nav(user,'루틴');await user.click(screen.getByRole('button',{name:'합성 보습제 작업 메뉴'}));await user.click(screen.getByRole('button',{name:'합성 보습제 아침 루틴에서 빼기'}));const old=screen.getByRole('button',{name:'빼기'});
 await user.click(screen.getByRole('tab',{name:'저녁'}));fireEvent.click(old);expect(save).not.toHaveBeenCalled();expect(screen.queryByRole('button',{name:'빼기'})).toBeNull();expect(screen.queryByRole('button',{name:'합성 보습제 저녁 루틴에서 빼기'})).toBeNull();
});
