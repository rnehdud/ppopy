import {act,fireEvent,render,screen,waitFor} from "@testing-library/react";
import {describe,expect,it,vi} from "vitest";
import MemberAgentPanel from "./MemberAgentPanel";

const row={row_id:"r1",product_id:"one",name:"합성 보습 제품",schedule:"evening",frequency:"7",paused:false};
const completed={status:"agent_result",step:0,response:{status:"completed",message:"### 핵심 안내\n현재 답변을 확인해 주세요.\n\n### 근거 및 이유\n확인한 자료예요.\n\n### 확인이 필요한 한계\n효과를 보장하지 않아요.",questions:[]},proposal:{routine:[row]}};

describe("authenticated agent panel",()=>{
  it("renders adjacent headings, keeps safety limits visible and collapses only the answer recap",async()=>{
    const message="### 추가 설명\n### 핵심 안내\n문지르는 힘을 줄여 보세요.\n### 근거 및 이유\n확인한 근거예요 [ref:moisturizing-033]. [ID: ref:moisturizing-032]\n### 확인이 필요한 한계\n불편이 계속되면 사용을 멈추고 확인해 주세요.\n### 확인한 답변\n합성 답변 내용";
    const client=vi.fn().mockResolvedValue({...completed,response:{status:"held",message,questions:[]}});
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={vi.fn()}/>);
    expect(await screen.findByRole("heading",{name:"핵심 안내"})).toBeVisible();
    expect(screen.getByText("불편이 계속되면 사용을 멈추고 확인해 주세요.")).toBeVisible();
    expect(screen.queryByText(/ref:moisturizing/)).toBeNull();
    expect(screen.queryByRole("heading",{name:"추가 설명"})).toBeNull();
    expect(screen.getByText("확인한 답변 보기").closest("details")).not.toHaveAttribute("open");
    expect(screen.queryByText("루틴 변경 선택")).toBeNull();
    expect(message).toContain("[ref:moisturizing-033]");
  });
  it("starts a newly completed review through AWS and reopens saved guidance without regeneration",async()=>{
    const client=vi.fn().mockResolvedValueOnce({status:"not_started",step:-1}).mockResolvedValueOnce(completed);
    const view=render(<MemberAgentPanel client={client} operationRef="review-one" autoStart onRoutineSaved={vi.fn()}/>);
    await screen.findByRole("heading",{name:"핵심 안내"});
    expect(client.mock.calls[1][0]).toBe("intake");
    expect(client.mock.calls[1][1]).toEqual({command:"agent_turn",operation_ref:"review-one",expected_step:-1,selection:null});
    view.unmount();
    const restored=vi.fn().mockResolvedValue(completed);
    render(<MemberAgentPanel client={restored} operationRef="review-one" autoStart onRoutineSaved={vi.fn()}/>);
    await screen.findByRole("heading",{name:"핵심 안내"});
    expect(restored).toHaveBeenCalledTimes(1);
  });
  it("hides all routine changes and daily actions on held output even with poisoned proposal",async()=>{
    const client=vi.fn().mockResolvedValue({...completed,response:{status:"held",message:"안전 확인이 필요해요.",questions:[]}});
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={vi.fn()}/>);
    expect(await screen.findByText("안전 확인이 필요해요.")).toBeVisible();
    expect(screen.queryByText("루틴 변경 선택")).toBeNull();
    expect(screen.queryByRole("button",{name:"오늘의 루틴 안내"})).toBeNull();
    expect(screen.queryByRole("button",{name:"승인하고 저장"})).toBeNull();
  });
  it("blocks routine changes on a Daily hold even when the Solution completed",async()=>{
    const client=vi.fn().mockResolvedValue({...completed,daily:{recommendation:{status:"held",message:"제품 사용 확인이 필요해요.",questions:[]},timeline:[]}});
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={vi.fn()}/>);
    expect(await screen.findByText("제품 사용 확인이 필요해요.")).toBeVisible();
    expect(screen.queryByText("루틴 변경 선택")).toBeNull();
    expect(screen.queryByRole("button",{name:"승인하고 저장"})).toBeNull();
  });
  it("saves only the active scoped Daily answer and keeps approval blocked until generation",async()=>{
    const check={status:"awaiting_user",message:"추가 확인",questions:[{id:"r1~morning|context.product_discomfort",text:"합성 제품을 쓸 때 따갑거나 아픈가요?",turn_index:2,choices:[{id:"ordinary",label:"아니요"}]}]};
    const client=vi.fn().mockResolvedValueOnce({...completed,step:2,daily_check:check}).mockResolvedValueOnce({...completed,step:3,daily_check:{status:"ready",message:"추가 답변 저장",questions:[]}});
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={vi.fn()}/>);
    fireEvent.click(await screen.findByRole("button",{name:"아니요"}));
    await screen.findByText("추가 답변 저장");
    expect(client.mock.calls[1][1]).toEqual({command:"agent_daily_answer",operation_ref:"review-one",expected_step:2,selection:{question_id:check.questions[0].id,turn_index:2,choice_id:"ordinary"}});
    expect(screen.queryByText("루틴 변경 선택")).toBeNull();
    expect(screen.getByRole("button",{name:"오늘의 루틴 안내"})).toBeVisible();
  });
  it("requires server diff and separate approval then reloads the routine",async()=>{
    const payload={schema:"ppopy-preview-routine-patch-v1",explicit_user_approval:true,changes:[]};
    const client=vi.fn().mockResolvedValueOnce(completed)
      .mockResolvedValueOnce({status:"proposal",routine_diff:[{row_id:"r1",action:"pause",before:row,after:{...row,paused:true}}],aws_handoff_payload:payload})
      .mockResolvedValueOnce({status:"routine_updated",saved:true,revision:2}).mockResolvedValueOnce({});
    const saved=vi.fn();
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={saved}/>);
    expect(await screen.findByRole("heading",{name:"핵심 안내"})).toBeVisible();
    fireEvent.click(screen.getByText("루틴 변경 선택"));
    fireEvent.change(screen.getByLabelText("변경"),{target:{value:"pause"}});
    fireEvent.click(screen.getByRole("button",{name:"변경 전후 확인"}));
    const button=await screen.findByRole("button",{name:"승인하고 저장"});
    expect(button).toBeDisabled();expect(client).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("checkbox"));fireEvent.click(button);
    await waitFor(()=>expect(saved).toHaveBeenCalledOnce());
    expect(client.mock.calls[2][1]).toEqual({command:"agent_approve",operation_ref:"review-one",aws_handoff_payload:payload});
    expect(client.mock.calls[3][1]).toEqual({command:"draft"});
  });
  it("sends only the active question choice through the member API",async()=>{
    const client=vi.fn().mockResolvedValueOnce({status:"agent_result",step:2,response:{status:"awaiting_user",message:"",questions:[{id:"question",text:"사용한 뒤 불편했나요?",turn_index:4,choices:[{id:"ordinary",label:"아니오"}]}]}}).mockResolvedValueOnce(completed);
    render(<MemberAgentPanel client={client} operationRef="review-one" onRoutineSaved={vi.fn()}/>);
    fireEvent.click(await screen.findByRole("button",{name:"아니오"}));
    await screen.findByRole("heading",{name:"핵심 안내"});
    expect(client.mock.calls[1][1]).toEqual({command:"agent_turn",operation_ref:"review-one",expected_step:2,selection:{question_id:"question",turn_index:4,choice_id:"ordinary"}});
  });
  it("restores a pending job and polls without a second intake",async()=>{
    vi.useFakeTimers();
    try{
      const pending={status:"agent_pending",step:-1,result:{status:"not_started",step:-1},retryable:false};
      const client=vi.fn().mockResolvedValueOnce(pending).mockResolvedValueOnce(completed);
      render(<MemberAgentPanel client={client} operationRef="review-one" autoStart onRoutineSaved={vi.fn()}/>);
      await act(async()=>{});
      expect(screen.getByText(/맞춤 안내를 준비 중/)).toBeVisible();
      expect(client).toHaveBeenCalledTimes(1);
      await act(async()=>{await vi.advanceTimersByTimeAsync(5000);});
      expect(screen.getByRole("heading",{name:"핵심 안내"})).toBeVisible();
      expect(client.mock.calls.every(c=>c[0]==="read")).toBe(true);
    }finally{vi.useRealTimers();}
  });
  it("only retries failed jobs after an explicit button press",async()=>{
    const client=vi.fn().mockResolvedValueOnce({status:"agent_failed",step:-1,result:{status:"not_started",step:-1},retryable:true}).mockResolvedValueOnce(completed);
    render(<MemberAgentPanel client={client} operationRef="review-one" autoStart onRoutineSaved={vi.fn()}/>);
    const button=await screen.findByRole("button",{name:"안내 준비 다시 시도"});
    expect(client).toHaveBeenCalledTimes(1);
    fireEvent.click(button);
    await screen.findByRole("heading",{name:"핵심 안내"});
    expect(client.mock.calls[1][1]).toEqual({command:"agent_retry",operation_ref:"review-one",expected_step:-1});
  });
  it("drops delayed old-account results on client change",async()=>{
    let resolve!:(v:unknown)=>void;
    const old=vi.fn(()=>new Promise(r=>{resolve=r;}));
    const fresh=vi.fn().mockResolvedValue({status:"agent_result",step:0,response:{status:"held",message:"새 계정의 확인",questions:[]}});
    const view=render(<MemberAgentPanel client={old} operationRef="old" onRoutineSaved={vi.fn()}/>);
    view.rerender(<MemberAgentPanel client={fresh} operationRef="new" onRoutineSaved={vi.fn()}/>);
    await screen.findByText("새 계정의 확인");
    await act(async()=>{resolve(completed);});
    expect(screen.queryByText("현재 답변을 확인해 주세요.")).toBeNull();
  });
});
