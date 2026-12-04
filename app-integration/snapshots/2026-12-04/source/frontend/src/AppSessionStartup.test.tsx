import {StrictMode} from 'react';
import {act,cleanup,fireEvent,render,screen} from '@testing-library/react';
import AppLaunchShell from './AppLaunchShell';
import {APP_SESSION_VAULT_VERSION,type AppSessionCredential,type SessionVault} from './appSessionVault';
import startup from '../../skin_engine/config/app_session_startup.json';
import privacy from '../../skin_engine/config/beta_privacy.json';

const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:'t'.repeat(40),expires_at:'2027-01-01T00:00:00Z'};
const receipt={sensitive_notice_version:privacy.notices.sensitive_information.version};
function memory(){let current:AppSessionCredential|null=credential;return {read:()=>current,vault:{load:async()=>current,save:async(v:AppSessionCredential)=>{current=v;},clear:async()=>{current=null;}} as SessionVault};}
afterEach(()=>{cleanup();vi.useRealTimers();});

it('shares only in-flight verification across effect replay, never a later launch',async()=>{
 const data=memory();let finish!:(v:typeof receipt)=>void;
 const verifier={verify:vi.fn(()=>new Promise<typeof receipt>(r=>{finish=r;}))};
 const view=render(<StrictMode><AppLaunchShell sessionVault={data.vault} sessionVerifier={verifier}/></StrictMode>);
 await act(async()=>{await Promise.resolve();await Promise.resolve();});
 expect(verifier.verify).toHaveBeenCalledOnce();
 await act(async()=>{finish(receipt);});
 expect(screen.queryByRole('status',{name:'뽀피 시작 중'})).not.toBeInTheDocument();
 view.unmount();
 render(<AppLaunchShell sessionVault={data.vault} sessionVerifier={verifier}/>);
 await act(async()=>{await Promise.resolve();await Promise.resolve();});
 expect(verifier.verify).toHaveBeenCalledTimes(2);
 await act(async()=>{finish(receipt);});
});

it('ends a hung check without deleting the session or publishing its late success; retries explicitly',async()=>{
 vi.useFakeTimers();const data=memory();let finish!:(v:typeof receipt)=>void;
 const verifier={verify:vi.fn().mockImplementationOnce(()=>new Promise<typeof receipt>(r=>{finish=r;})).mockResolvedValue(receipt)};
 render(<AppLaunchShell sessionVault={data.vault} sessionVerifier={verifier}/>);
 await act(async()=>{await vi.advanceTimersByTimeAsync(startup.restore_deadline_milliseconds);});
 expect(screen.getByRole('button',{name:'다시 확인'})).toBeInTheDocument();expect(data.read()).toEqual(credential);
 expect(verifier.verify).toHaveBeenCalledOnce();
 await act(async()=>{finish(receipt);});
 expect(screen.getByRole('button',{name:'다시 확인'})).toBeInTheDocument();
 await act(async()=>{fireEvent.click(screen.getByRole('button',{name:'다시 확인'}));});
 expect(verifier.verify).toHaveBeenCalledTimes(2);
 expect(screen.queryByRole('button',{name:'다시 확인'})).not.toBeInTheDocument();
});

it('ends a hung local vault read before any server request',async()=>{
 vi.useFakeTimers();const data=memory();data.vault.load=()=>new Promise(()=>{});const verify=vi.fn();
 render(<AppLaunchShell sessionVault={data.vault} sessionVerifier={{verify}}/>);
 await act(async()=>{await vi.advanceTimersByTimeAsync(startup.restore_deadline_milliseconds);});
 expect(screen.getByRole('button',{name:'다시 확인'})).toBeInTheDocument();expect(verify).not.toHaveBeenCalled();
 expect(data.read()).toEqual(credential);
});

it("completes a slow public GET returning 503 then 200 without a manual tap or early home",async()=>{
 vi.useFakeTimers();
 const {AppAuthenticationError}=await import("./appAuthentication");
 const vault:SessionVault={...memory().vault,authenticationContracts:{plain:"1.0.0-public-session",google:"1.0.0-public-google-session",kakao:"1.0.0-public-kakao-session"}};
 const verify=vi.fn().mockImplementationOnce(()=>new Promise((_,rej)=>setTimeout(()=>rej(new AppAuthenticationError("unavailable",503)),15340)))
   .mockImplementationOnce(()=>new Promise(resolve=>setTimeout(()=>resolve(receipt),4000)));
 render(<AppLaunchShell sessionVault={vault} sessionVerifier={{verify}}/>);
 await act(async()=>{await vi.advanceTimersByTimeAsync(15340);});
 expect(screen.getByRole("status",{name:"뽀피 시작 중"})).toBeVisible();
 expect(verify).toHaveBeenCalledTimes(2);
 await act(async()=>{await vi.advanceTimersByTimeAsync(4000);});
 expect(screen.queryByRole("status",{name:"뽀피 시작 중"})).not.toBeInTheDocument();
 expect(screen.queryByRole("button",{name:"다시 확인"})).not.toBeInTheDocument();
});
