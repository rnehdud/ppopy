import {cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import MirayExplore from "./MirayExplore";
import type {MirayExploreSearch} from "./mirayExploreSearch";
afterEach(cleanup);
const product={id:"A",name:"크림",brand:"합성",option:"",evidenceStatus:"review_required" as const,matchSource:"catalog" as const};
const search:MirayExploreSearch=async()=>[{id:"A",title:"크림",detail:"합성",source:"catalog",evidenceStatus:"review_required",registrationProduct:product}];
async function select(){
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"크림"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/^크림/}));
}
it("hands the product to the schedule editor on one add action without asking for a routine first",async()=>{
  const register=vi.fn();
  render(<MirayExplore search={search} onRegisterProduct={register}/>);
  await select();
  fireEvent.click(screen.getByRole("button",{name:"내 화장품에 추가"}));
  expect(register).toHaveBeenCalledExactlyOnceWith(product);
  expect(screen.queryByLabelText("사용하는 루틴")).not.toBeInTheDocument();
  expect(screen.queryByText("언제 사용하는 제품인가요?")).not.toBeInTheDocument();
});
it("an existing product cannot be added again",async()=>{
  const register=vi.fn();
  render(<MirayExplore search={search} onRegisterProduct={register} registeredProductIds={["A"]}/>);
  await select();
  expect(screen.getByRole("button",{name:"내 화장품에 추가됨"})).toBeDisabled();
  expect(register).not.toHaveBeenCalled();
});
