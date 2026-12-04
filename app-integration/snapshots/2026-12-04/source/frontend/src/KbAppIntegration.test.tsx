import {render,screen,within,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MirayWorkspace from './MirayWorkspace';
import KbOnboarding from './KbOnboarding';
const p={version:'1.2.0' as const,products:[{id:'p1',name:'실제 크림',brand:'',option:'',evidence_status:'review_required' as const,match_source:'catalog' as const,frequency:'7',depletion_status:'not_tracking' as const,source_url:null,provenance_hash:null}],periods:{am:['p1'],pm:[]}};
const input={rows:[],context:{},revision:1};
const catalog={products:[]};
afterEach(()=>vi.unstubAllEnvs());
it('routes existing routine entry to KB only with the development flag and port',async()=>{
 vi.stubEnv('VITE_KB_APP_PREVIEW','true');const user=userEvent.setup();
 const request=vi.fn(async(route:string)=>route==='onboarding/draft'?input:[]);
 const legacy=vi.fn();
 render(<MirayWorkspace settings={null} sensitiveConsentVerified historyStorageConsented memberCareClient={{searchProducts:async()=>[],analyze:legacy}} portfolioStore={{read:async()=>({revision:1,portfolio:p}),save:vi.fn()}} kbAppPort={{request,loadCatalog:async()=>catalog}}/>);
 await screen.findByRole('region',{name:'내 화장품과 루틴',busy:false});
 await user.click(within(screen.getByRole('navigation',{name:'주요 화면'})).getByRole('button',{name:'루틴'}));
 await user.click(screen.getByRole('button',{name:'루틴 점검하기'}));
 expect(await screen.findByRole('heading',{name:'평소 루틴부터 확인해요'})).toBeInTheDocument();
 expect(request).toHaveBeenCalledWith('onboarding/draft',{});expect(legacy).not.toHaveBeenCalled();
 await user.click(screen.getByRole('button',{name:'내 루틴으로'}));
 expect(screen.queryByRole('heading',{name:'평소 루틴부터 확인해요'})).not.toBeInTheDocument();
});
it('default off does not call the KB port',async()=>{
 vi.stubEnv('VITE_KB_APP_PREVIEW','false');const request=vi.fn();
 render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:1,portfolio:p}),save:vi.fn()}} kbAppPort={{request,loadCatalog:vi.fn()}}/>);
 await screen.findByRole('region',{name:'내 화장품과 루틴',busy:false});
 expect(screen.queryByRole('button',{name:'루틴 점검하기'})).not.toBeInTheDocument();expect(request).not.toHaveBeenCalled();
});
it('does not substitute a legacy result when the KB adapter fails',async()=>{
 const request=vi.fn(async()=>{throw Error('KB unavailable')});
 render(<KbOnboarding integration={{request,loadCatalog:async()=>catalog,onClose:vi.fn()}}/>);
 await waitFor(()=>expect(screen.getByRole('status')).toHaveTextContent('KB unavailable'));
 expect(screen.queryByText(/6성분 점수/)).not.toBeInTheDocument();
});

it("opens the authenticated choice review through the existing home without a preview or a legacy analysis",async()=>{
 vi.stubEnv("VITE_KB_APP_PREVIEW","false");
 const client=vi.fn(async(_route:string,payload:Record<string,unknown>)=>payload.command==="active"?{records:[]}:{
   portfolio_revision:1,portfolio_fingerprint:"b".repeat(64),catalog_sha256:"c".repeat(64),morning_water_only:false,
   rows:[{id:"r1",product_id:"p1",temporary_name:"실제 크림",stage_label:"보습",schedule:"morning",site:"face",frequency:"regular",order:1}]});
 const view=render(<MirayWorkspace settings={null} sensitiveConsentVerified historyStorageConsented memberKbClient={client}
   portfolioStore={{read:async()=>({revision:1,portfolio:p}),save:vi.fn()}}/>);
 await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
 await userEvent.click(screen.getByRole("button",{name:"루틴 점검하기"}));
 expect(await screen.findByRole("heading",{name:"현재 루틴 확인"})).toBeInTheDocument();
 expect(await screen.findByText("실제 크림")).toBeInTheDocument();
 expect(client.mock.calls.map(args=>args[1].command)).toEqual(["draft","active"]);
 view.unmount();
});
