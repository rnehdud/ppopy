import records from 'virtual:poppy-catalog';
export {records as catalogRecords};

const names=new Map<string,string>();
const conflicting=new Set<string>();
for(const record of Object.values(records))for(const original of record.originalNames){
  if(names.has(original)&&names.get(original)!==record.name)conflicting.add(original);
  else names.set(original,record.name);
}
for(const name of conflicting)names.delete(name);

/** Exact historical label lookup only: no regex, inferred SKU or per-render merge. */
export function canonicalName(original:string){return names.get(original)??original;}

export function canonicalRecord(product:{id:string;name:string;brand:string;option?:string}){
  const row=records[product.id];
  return row&&row.brand===product.brand&&(row.name===product.name||row.originalNames.includes(product.name))
    &&(product.option===undefined||row.originalOptions.includes(product.option))?row:undefined;
}
