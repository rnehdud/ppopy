"""Lossless factual wire aliases for the context-v3 SFT contract.

No observation approval, product verification, history invention or AFA decision.
Ambiguous product facts use scoped report state/value, never last-value flattening.
"""
from collections import Counter
from copy import deepcopy
import json


def project_context_payload(payload):
    payload = deepcopy(payload)
    observations = payload['confirmed_observations']
    fields = {key:key.rsplit('|',1)[-1] for key in observations}
    counts = Counter(fields.values())
    aliases = {key:field if counts[field] == 1 else None for key,field in fields.items()}
    payload['confirmed_observations'] = {
        aliases[key]:{**value,'variable_id':fields[key]} for key,value in observations.items()
        if aliases[key] is not None}
    context = payload['user_context']
    context['schema_version'] = 'authenticated-user-context-v3'
    context['selection_only'] = True
    labels = context.pop('_report_labels', {})
    if not isinstance(labels,dict): labels={}
    products = {p.get('row_id'):p for p in payload['product_evidence'] if p.get('row_id')}
    rows = []
    raw_rows=context.get('selected_routine',[])
    for position,raw in enumerate(raw_rows if isinstance(raw_rows,list) else [],1):
        if not isinstance(raw,dict):
            rows.append(raw)
            continue
        row = dict(raw)
        product = products.get(row.get('row_id'),{})
        pid = row.get('product_id') or product.get('product_id')
        version = row.get('product_version') or product.get('version') or 'unknown'
        row.setdefault('product_ref', f'catalog:{pid}@{version}' if pid else None)
        row.setdefault('period',row.get('schedule','unknown'))
        row.setdefault('body_site',row.get('site'))
        row.setdefault('position',row.get('order',position))
        # Identity/timing are already represented by the canonical SFT aliases.
        # Keep original metadata in the session, not twice in the model's prompt.
        row = {key: row[key] for key in (
            'row_id', 'product_ref', 'period', 'body_site', 'position', 'routine_use_id'
        ) if key in row}
        rows.append(row)
    context['selected_routine'] = rows
    by_row = {r.get('row_id'):r for r in rows if isinstance(r,dict)}
    current=context.get('current_reports',[])
    if isinstance(current,list):
        represented={r.get('fact_id') for r in current if isinstance(r,dict) and isinstance(r.get('fact_id'),str)}
        for key,slot in observations.items():
            if aliases[key] is None and key not in represented:
                current.append({'fact_id':key,'field':fields[key],
                    'state':slot['state'],'value':slot.get('value'),'source':slot['source'],
                    'recorded_at':None})
        context['current_reports']=current
    for group,prefix in (('current_reports','C'),('previous_reports','H')):
        reports=[]
        raw_reports=context.get(group,[])
        if not isinstance(raw_reports,list):
            continue
        for index,raw in enumerate(raw_reports,1):
            if not isinstance(raw,dict):
                reports.append(raw)
                continue
            report=dict(raw)
            fact_id=report.get('fact_id')
            scope=report.get('scope')
            if not isinstance(scope,str): scope=None
            if not scope and isinstance(fact_id,str) and '|' in fact_id:
                scope=fact_id.rsplit('|',1)[0]
            if scope:
                report.setdefault('routine_use_id',scope)
                if '~' in scope:
                    row_id,period=scope.rsplit('~',1)
                    report.setdefault('period',period)
                    report.setdefault('product_ref',by_row.get(row_id,{}).get('product_ref'))
            report.setdefault('source_id',f'{prefix}{index}')
            report.setdefault('subject','unspecified')
            report.setdefault('recorded_at',report.get('observed_at'))
            report.setdefault('occurred_at',None)
            key=fact_id if fact_id in observations else report.get('field')
            if group == 'current_reports' and key in observations:
                if aliases[key] is not None:
                    target=aliases[key].replace('~','~0').replace('/','~1')
                    report['observation_ref']='/confirmed_observations/'+target
                    # The pointer carries exactly these values; no evidence is dropped.
                    report.pop('state',None)
                    report.pop('value',None)
                else:
                    # Existing v3 SFT instruction explicitly supports inline reports.
                    report.pop('observation_ref',None)
                    report.update(state=observations[key]['state'],value=observations[key].get('value'))
            if not isinstance(report.get('report'),str):
                choices=labels.get(fact_id,{}) if isinstance(fact_id,str) else {}
                if not isinstance(choices,dict): choices={}
                value=raw.get('value')
                label=choices.get(value) if isinstance(value,str) else None
                report['report']=label if isinstance(label,str) else json.dumps(value,ensure_ascii=False)
            if isinstance(fact_id,str) and key in observations:
                report.pop('fact_id',None)
            if report.get('routine_use_id') == scope:
                report.pop('scope',None)
            reports.append(report)
        context[group]=reports
    context.setdefault('history_selection',{
        'is_complete':False,'omitted_history_does_not_mean_no_history':True,
        'truncated':context.get('truncated')})
    return payload
