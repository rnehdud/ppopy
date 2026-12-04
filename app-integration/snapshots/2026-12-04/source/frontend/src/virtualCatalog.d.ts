declare module 'virtual:poppy-catalog' {
  type CatalogRow={id:string;name:string;brand:string;category:string|null;option:string;active:boolean;
    origin:'sheet'|'legacy'|'discovered';originalNames:string[];originalOptions:string[];version:string;displayType:string|null;
    standaloneName?:string;standaloneLabel?:{versionLabel:string;text:string;source:string;versionSource:string};
    scheduleRole:{name:string;role:string;ingredient:string;source:string;version:string}|null};
  const records:Readonly<Record<string,CatalogRow>>;
  export default records;
}
declare module 'virtual:poppy-catalog-labels' {
  const records:Readonly<Record<string,{text:string|null;status:'usable'|'shared_label'|'conflict'|'missing'|'unconfirmed';
    publicLabel?:{text:string;marketLabel:string;status:'source_linked_transcription'|'matched_public_label'}}>>;
  export default records;
}
