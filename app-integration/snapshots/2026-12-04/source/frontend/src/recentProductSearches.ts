const key = "poppy.recent-product-searches.v1";
const limit = 10;
export function readRecentSearches(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(value) ? [...new Set(value.filter((v): v is string => typeof v === "string" && !!v.trim() && v.length <= 200).map(v => v.trim()))].slice(0, limit) : [];
  } catch { return []; }
}
export function writeRecentSearches(values: string[]): string[] {
  const next = [...new Set(values.map(v => v.trim()).filter(Boolean))].slice(0, limit);
  try { if(next.length)localStorage.setItem(key, JSON.stringify(next));else localStorage.removeItem(key); } catch { /* Search remains usable without device storage. */ }
  return next;
}
