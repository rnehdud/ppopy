import {expect, it, vi} from "vitest";
import {catalogMetadata, sheetBrandMatches} from "./memberSheetCatalog";

const {loadLabels} = vi.hoisted(() => ({loadLabels: vi.fn()}));
vi.mock("virtual:poppy-catalog-labels", () => {
  loadLabels();
  throw new Error("Ingredient labels unavailable");
});

it("shows routine categories, choice names and brand results before ingredient labels load", async () => {
  const {byChoice, byId} = catalogMetadata();
  const [candidate] = await sheetBrandMatches("토리든");
  expect(candidate.registrationProduct?.name).toBe(byId.get(candidate.id)?.name);
  const sheet = [...byId.values()].find(row => row.active && row.origin === "sheet" && row.category)!;
  expect(byChoice.get("s" + sheet.version.slice(0, 16))).toBe(sheet.name);
  expect(loadLabels).not.toHaveBeenCalled();
});
