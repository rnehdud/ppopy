import {act, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {CapacitorHttp} from "@capacitor/core";
import MemberSlmCompanion from "./MemberSlmCompanion";

vi.mock("@capacitor/core", () => ({CapacitorHttp:{post:vi.fn()}}));
const operation = "sha256:" + "4".repeat(64);
const history = {records:[{operation_ref:operation, collected_at:"2026-12-02T00:00:00Z"}]};
beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.useRealTimers());

it("publishes a signed local result through the authenticated member client", async () => {
  const packet = {mode:"hold"};
  const result = {operation_ref:operation, text:"저장한 점검 해설"};
  const client = vi.fn().mockResolvedValueOnce(history)
    .mockResolvedValueOnce({status:"completed", request:packet})
    .mockResolvedValueOnce({status:"explanation_saved"});
  vi.mocked(CapacitorHttp.post).mockResolvedValue({
    status:200, headers:{}, url:"http://127.0.0.1:4193/review",
    data:{status:"generated", result, signature:"test-signature"},
  });
  render(<MemberSlmCompanion client={client}/>);
  fireEvent.click(screen.getByRole("button", {name:"최근 점검 확인"}));
  expect(await screen.findByText(/해설을 저장했어요/)).toBeVisible();
  expect(vi.mocked(CapacitorHttp.post).mock.calls[0][0].data).toEqual({operation_ref:operation, request:packet});
  expect(client.mock.calls[2][1]).toEqual({command:"save_slm_result", operation_ref:operation, result, signature:"test-signature"});
});

it("skips inference and writes when a review already has an explanation", async () => {
  const client = vi.fn().mockResolvedValueOnce(history).mockResolvedValueOnce({status:"explanation_saved"});
  render(<MemberSlmCompanion client={client}/>);
  fireEvent.click(screen.getByRole("button", {name:"최근 점검 확인"}));
  expect(await screen.findByText(/이미 해설을 저장한 점검/)).toBeVisible();
  expect(CapacitorHttp.post).not.toHaveBeenCalled();
  expect(client).toHaveBeenCalledTimes(2);
});

it("retries a failed poll, skips an unchanged review, and stops polling when deselected", async () => {
  vi.useFakeTimers();
  const nextOperation = "sha256:" + "5".repeat(64);
  const next = {records:[{...history.records[0], operation_ref:nextOperation}]};
  const client = vi.fn()
    .mockRejectedValueOnce(new Error("connection interrupted"))
    .mockResolvedValueOnce(history).mockResolvedValueOnce({status:"explanation_saved"})
    .mockResolvedValueOnce(history)
    .mockResolvedValueOnce(next).mockResolvedValueOnce({status:"completed", request:{mode:"hold"}})
    .mockResolvedValueOnce({status:"explanation_saved"});
  vi.mocked(CapacitorHttp.post).mockResolvedValue({
    status:200, headers:{}, url:"http://127.0.0.1:4193/review",
    data:{status:"generated", result:{operation_ref:nextOperation}, signature:"test-signature"},
  });
  render(<MemberSlmCompanion client={client}/>);
  const check = screen.getByRole("checkbox");
  await act(async () => {fireEvent.click(check);});
  expect(client).toHaveBeenCalledTimes(1);
  await act(async () => {await vi.advanceTimersByTimeAsync(299_999);});
  expect(client).toHaveBeenCalledTimes(1);
  await act(async () => {await vi.advanceTimersByTimeAsync(1);});
  expect(client).toHaveBeenCalledTimes(3);
  await act(async () => {await vi.advanceTimersByTimeAsync(300_000);});
  expect(client).toHaveBeenCalledTimes(4);
  expect(CapacitorHttp.post).not.toHaveBeenCalled();
  await act(async () => {await vi.advanceTimersByTimeAsync(300_000);});
  expect(CapacitorHttp.post).toHaveBeenCalledTimes(1);
  expect(client.mock.calls[6][1]).toMatchObject({command:"save_slm_result", operation_ref:nextOperation});
  await act(async () => {fireEvent.click(check); await vi.advanceTimersByTimeAsync(600_000);});
  expect(client).toHaveBeenCalledTimes(7);
});
