import {afterEach,expect,it,vi} from "vitest";
import {cleanup,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import MirayWorkspace from "./MirayWorkspace";
import {entryPort,entryRef,entryView} from "./__tests__/closedLoopEntryFixture";
import {makeEpisode,port} from "./__tests__/closedLoopFixture";
import {createFixtureCareApiClient} from "./careApi";
afterEach(()=>{cleanup();vi.restoreAllMocks();});
it.each(["matches","different"] as const)("%s: completed initial entry opens only its exact actual-use episode",async target=>{
 const e=entryPort("completed"),s=port();s.read=vi.fn(async()=>({...makeEpisode(),decision_ref:entryRef(target==="matches"?"c":"a")}));
 render(<MirayWorkspace settings={<p>settings</p>} sensitiveConsentVerified historyStorageConsented closedLoopEntryReviewStore={e} closedLoopReviewStore={s}/>);const user=userEvent.setup();await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));await user.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));
 if(target==="matches")expect(await screen.findByLabelText("현재 실제 사용 빈도")).toBeInTheDocument();else{expect(await screen.findByRole("alert")).toBeInTheDocument();expect(screen.queryByLabelText("현재 실제 사용 빈도")).not.toBeInTheDocument();}
 expect(e.submit).not.toHaveBeenCalled();expect(s.confirmActual).not.toHaveBeenCalled();expect(s.saveFollowup).not.toHaveBeenCalled();
});
it("an explicit existing-episode admission action remains available without inventing a completed-entry ref",async()=>{
 const e=entryPort("blocked");e.read=vi.fn(async()=>({...entryView("blocked"),reason:"existing_episode"}));const s=port();render(<MirayWorkspace settings={<p>settings</p>} sensitiveConsentVerified historyStorageConsented closedLoopEntryReviewStore={e} closedLoopReviewStore={s}/>);const user=userEvent.setup();await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));await user.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));expect(await screen.findByLabelText("현재 실제 사용 빈도")).toBeInTheDocument();expect(e.submit).not.toHaveBeenCalled();expect(s.confirmActual).not.toHaveBeenCalled();
});
it("reopening the retained product draft after a routine edit keeps that explicit newer frequency",async()=>{
 const user=userEvent.setup(),client=createFixtureCareApiClient();render(<MirayWorkspace settings={<p>settings</p>} memberCareClient={client}/>);
 const nav=(name:string)=>user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name}));await nav("화장품");await user.click(screen.getByRole("button",{name:"화장품 추가"}));await user.type(screen.getByLabelText("제품명 검색"),"크림");await user.click(screen.getByRole("button",{name:"검색"}));await user.click(await screen.findByRole("button",{name:"이 제품 등록"}));await user.click(screen.getByRole("button",{name:"제품 등록 완료"}));await user.selectOptions(screen.getByLabelText("장벽 보습 크림"),"7");await user.click(screen.getByRole("button",{name:"사용 빈도 저장"}));await nav("화장품");await user.click(screen.getByRole("button",{name:"화장품 관리"}));await user.click(screen.getByLabelText("사용 정보 보기"));await user.click(screen.getByRole("button",{name:"장벽 보습 크림 최근 7일 사용 빈도"}));await user.click(screen.getByRole("radio",{name:"주 3일"}));await user.click(screen.getByRole("button",{name:"새 화장품 추가"}));await user.click(screen.getByRole("button",{name:"제품 등록 완료"}));expect(screen.getByLabelText("장벽 보습 크림")).toHaveValue("3");
});
