import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import type {Plugin} from 'vite';

/** Build-time projections of ONE source; no second editable frontend catalog. */
export function canonicalCatalogPlugin():Plugin {
  const source=fileURLToPath(new URL('../skin_engine/config/product_catalog.json',import.meta.url));
  const ids=['virtual:poppy-catalog','virtual:poppy-catalog-labels'];
  return {
    name:'canonical-product-catalog',
    resolveId(id){if(ids.includes(id))return '\0'+id;},
    load(id){
      if(!ids.some(name=>'\0'+name===id))return;
      this.addWatchFile(source);
      const catalog=JSON.parse(readFileSync(source,'utf8'));
      if(catalog.schema!=='poppy-product-catalog/1')throw new Error('Canonical catalog required');
      const labels=id.endsWith('-labels');
      const records:Record<string,Record<string,unknown>>=Object.fromEntries(Object.entries(catalog.records).map(([pid,value])=>{
        const row=value as {name:string|null;unresolved_label:string;brand:string;category:string;option:string;
          active:boolean;origin:string;original_names:string[];original_options:string[];display_type:string|null;schedule_role:unknown;
          standalone_name?:string;standalone_label?:unknown;
          product:{version:string;formula_status?:string;ingredient_disclosure?:{text:string}|null};
          history:{sheet_observation?:{status:string;text:string|null}}};
        return [pid,labels?{text:row.history.sheet_observation?.text??row.product.ingredient_disclosure?.text??null,
          status:row.history.sheet_observation?.status??'unconfirmed'}:
          {id:pid,name:row.name??row.unresolved_label,brand:row.brand,category:row.category,option:row.option,
            active:row.active,origin:row.origin,originalNames:row.original_names,originalOptions:row.original_options,version:row.product.version,
            displayType:row.display_type,scheduleRole:row.schedule_role,standaloneName:row.standalone_name,standaloneLabel:row.standalone_label}];
      }));
      if(labels)for(const [pid,label] of Object.entries(catalog.external_labels)){
        records[pid]={...(records[pid]??{text:null,status:'unconfirmed'}),publicLabel:label};
      }
      return 'export default '+JSON.stringify(records)+';';
    },
  };
}
