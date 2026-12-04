/** Presentation of existing observations only; never changes answer values. */
export function explicitAnswerLabel(label:string) {
  return label === "올라온 것만 있고 이런 불편은 없어요"
    ? "올라온 것은 있지만 따가움·가려움·붉어짐이나 상처는 없어요" : label;
}

export function RememberedContext({entries}:{entries:string[]}) {
  return <section className="kb-remembered" aria-label="이전 점검에서 이어온 내용">
    <h3>이전 답변을 이어서 사용해요</h3>
    <ul className="kb-context-list">{entries.map((entry,index)=>{
      const match=entry.match(/^이전 확인 \((\d{4}-\d{2}-\d{2})\) · (.+) · (아침|저녁) · (.+) · ([^·]+)$/);
      if(!match)return <li key={index}>{explicitAnswerLabel(entry)}</li>;
      const [,date,product,period,question,answer]=match;
      return <li key={index}>
        <p className="kb-context-meta">{date} 답변 {period}</p>
        <p className="kb-context-product">{product}</p>
        <dl><dt>{question.replace(/^이 회차에서 /,"")}</dt><dd>{explicitAnswerLabel(answer)}</dd></dl>
      </li>;
    })}</ul>
    <p className="kb-context-help">달라진 답은 아래 ‘이전 답변 수정’에서 바꿔 주세요.</p>
  </section>;
}

export function unresolvedSections(entries:readonly string[]) {
  const groups=new Map<string,Map<string,Set<string>>>();
  const other:string[]=[];
  const scopeNote="아직 확인하지 못한 조건이 있어 이번 안내는 확인된 범위에 한정돼요.";
  for(const entry of new Set(entries)) {
    const match=entry.match(/^(.+) · (아침|저녁)의 (.+)(?:은|는) 확인되지 않은 조건이 있어 일부 안내를 보류해요\.$/);
    if(!match) { other.push(entry); continue; }
    const [,product,period,item]=match;
    if(!groups.has(product))groups.set(product,new Map());
    const times=groups.get(product)!;
    if(!times.has(period))times.set(period,new Set());
    times.get(period)!.add(item);
  }
  // Replace the exact repeated scope disclaimer once, retaining all other cautions.
  const scoped=other.includes(scopeNote)||groups.size>0;
  return {groups:[...groups].map(([product,times])=>({product,times:[...times].map(([period,items])=>({period,items:[...items]}))})),other:other.filter(text=>text!==scopeNote),scoped};
}

export function UnresolvedContext({entries}:{entries:string[]}) {
  const {groups,other,scoped}=unresolvedSections(entries);
  return <section className="kb-result-group kb-result-check kb-unresolved">
    <h3>아직 확인하지 못한 점</h3>
    {scoped&&<p className="kb-context-help">아래 항목은 정보가 부족해 사용 방법을 정하지 않았어요.</p>}
    {groups.length>0&&<ul className="kb-context-list">{groups.map(group=><li key={group.product}>
      <p className="kb-context-product">{group.product}</p>
      <dl>{group.times.map(({period,items})=><div key={period}><dt>{period}</dt><dd>{items.join(" / ")}</dd></div>)}</dl>
    </li>)}</ul>}
    {other.map(text=><p key={text}>{text}</p>)}
    {scoped&&<p className="kb-context-help">현재 안내는 확인한 내용까지만 반영했어요.</p>}
  </section>;
}
