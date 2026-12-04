/** OFF injected transport regressions; synthetic credentials, no HTTP/OS claim. */
import {afterEach,expect,it,vi} from "vitest";
import {waitFor} from "@testing-library/react";
import {workspaceFixture,delayedBody,consentStatus} from "../src/__tests__/nativeMemberWorkspaceFixture";
import {restartDeferred as deferred} from "../src/__fixtures__/lookupRestartHarness";

afterEach(()=>vi.restoreAllMocks());
const unauthorized=()=>new Response('{"code":"session_required"}',{status:401});

it.each(["consent","quota","subscription","entry"])("current complete401 from %s retires siblings once without cleanup or retries",async kind=>{
  const f=workspaceFixture(),c=await f.create(),status=await c.journey.consent.read(),j=await c.journey.openJourney(status);
  const read=kind==="consent"?()=>c.journey.consent.read():kind==="quota"?()=>c.quota.read():
    kind==="subscription"?()=>c.subscription.read():()=>j.entry.read();
  f.fetcher.mockResolvedValueOnce(unauthorized());await expect(read()).rejects.toThrow();
  expect(c.isCurrent()).toBe(false);expect(j.isCurrent()).toBe(false);expect(f.f.h.changed).toHaveBeenCalledOnce();
  const n=f.fetcher.mock.calls.length;await expect(c.quota.read()).rejects.toThrow();await expect(c.journey.consent.read()).rejects.toThrow();
  expect(f.fetcher).toHaveBeenCalledTimes(n);expect(f.f.h.vault.clear).not.toHaveBeenCalled();expect(f.f.h.vault.save).not.toHaveBeenCalled();await c.dispose();
});
it("unauthorized withdrawal cannot infer acceptance or clear credentials",async()=>{
  const f=workspaceFixture(),c=await f.create();f.fetcher.mockResolvedValueOnce(unauthorized());
  expect(await c.withdrawAccount()).toEqual({state:"withdrawal_unconfirmed"});expect(c.isCurrent()).toBe(true);
  expect(f.fetcher).toHaveBeenCalledOnce();expect(f.f.h.changed).not.toHaveBeenCalled();expect(f.f.h.vault.clear).not.toHaveBeenCalled();await c.dispose();
});
it("a bodyless complete401 closes the current workspace too",async()=>{
  const f=workspaceFixture(),c=await f.create();f.fetcher.mockResolvedValueOnce(new Response(null,{status:401}));
  await expect(c.journey.consent.read()).rejects.toThrow();expect(c.isCurrent()).toBe(false);expect(f.f.h.changed).toHaveBeenCalledOnce();await c.dispose();
});
it("a held401 body cannot close the account until a bounded current completion",async()=>{
  const f=workspaceFixture(),c=await f.create(),body=delayedBody({code:"session_required"});
  f.fetcher.mockResolvedValueOnce(new Response(body.response.body,{status:401}));
  const p=c.journey.consent.read(),failed=expect(p).rejects.toThrow();await waitFor(()=>expect(f.fetcher).toHaveBeenCalledOnce());
  expect(c.isCurrent()).toBe(true);expect(f.f.h.changed).not.toHaveBeenCalled();body.finish();await failed;
  expect(c.isCurrent()).toBe(false);expect(f.f.h.changed).toHaveBeenCalledOnce();await c.dispose();
});
it.each(["headers","body"])("old consumer401 %s cannot retire a still-current workspace",async kind=>{
  const f=workspaceFixture(),c=await f.create(),controller=new AbortController(),headers=deferred<Response>(),body=delayedBody({code:"session_required"});
  let live=true;f.fetcher.mockImplementationOnce(()=>kind==="headers"?headers.promise:Promise.resolve(new Response(body.response.body,{status:401})));
  const p=c.journey.consent.read({signal:controller.signal,isCurrent:()=>live}),failed=expect(p).rejects.toThrow();
  await waitFor(()=>expect(f.fetcher).toHaveBeenCalledOnce());live=false;controller.abort();await failed;
  if(kind==="headers")headers.resolve(new Response(body.response.body,{status:401}));else body.finish();await c.settled();
  expect(c.isCurrent()).toBe(true);expect(f.f.h.changed).not.toHaveBeenCalled();
  await expect(c.journey.consent.read()).resolves.toEqual(consentStatus());expect(f.fetcher).toHaveBeenCalledTimes(2);await c.dispose();
});
it.each([403,503])("complete %s does not infer that membership or optional consent ended",async status=>{
  const f=workspaceFixture(),c=await f.create();f.fetcher.mockResolvedValueOnce(new Response("{}",{status}));
  await expect(c.journey.consent.read()).rejects.toThrow();expect(c.isCurrent()).toBe(true);expect(f.f.h.changed).not.toHaveBeenCalled();
  await expect(c.journey.consent.read()).resolves.toEqual(consentStatus());expect(f.fetcher).toHaveBeenCalledTimes(2);await c.dispose();
});
it("current401 abandons a sibling held response without publishing its late value",async()=>{
  const f=workspaceFixture(),c=await f.create(),body=delayedBody({state:"unverified"});f.fetcher.mockResolvedValueOnce(body.response);
  const p=c.subscription.read(),failed=expect(p).rejects.toThrow();await waitFor(()=>expect(f.fetcher).toHaveBeenCalledOnce());
  try{
    f.fetcher.mockResolvedValueOnce(unauthorized());await expect(c.journey.consent.read()).rejects.toThrow();
    expect(c.isCurrent()).toBe(false);await failed;
    expect(f.fetcher.mock.calls[0][1]?.signal?.aborted).toBe(true);body.finish();await c.settled();
    expect(f.f.h.changed).toHaveBeenCalledOnce();expect(f.fetcher).toHaveBeenCalledTimes(2);expect(f.f.h.vault.clear).not.toHaveBeenCalled();
  }finally{await c.dispose();}
});
