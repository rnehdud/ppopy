import type { ProductCandidate } from "./productCatalog";
import {canonicalName, canonicalRecord} from "./canonicalCatalog";

export function productNamePresentation(originalName: string) {
  const name=canonicalName(originalName);
  return {name,originalName:name===originalName?null:originalName};
}

export function productPresentation(product: ProductCandidate) {
  const shown = productNamePresentation(product.name);
  const record=product.matchSource === "catalog" ? canonicalRecord(product) : undefined;
  const name=record?.name??shown.name;
  const {originalName} = shown;
  const brand = name.includes(product.brand) ? "" : product.brand;
  const options = product.option.split("·").map(value => value.trim())
    .filter(value => value && !new Set(["크림제", "액제", "로션제", "겔제", "젤제", "밤", "폼"]).has(value))
    .filter(value => !name.toLowerCase().replace(/\s/g, "").includes(value.toLowerCase().replace(/\s/g, "")));
  return {name, subtitle: [brand, ...options].filter(Boolean).join(" "), originalName};
}
