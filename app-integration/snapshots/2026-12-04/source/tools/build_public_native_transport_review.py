"""SDK0 signed-bundle HTTP resource compiler; no registration or network."""
from copy import deepcopy
import hashlib,json,re
from skin_engine.config_loader import load

def prepare(binding):
    fields={'api_id','api_stage','origin','auth_version_arn','server_source_manifest_sha256','binding_receipt_sha256','route_contract_version'}
    routes=load('app_public_auth_routes_review');p=load('app_public_client_transport_review')
    if (type(binding) is not dict or set(binding)!=fields or any(type(v) is not str for v in binding.values())
        or re.fullmatch('[a-z0-9]{10}',binding['api_id']) is None or binding['api_id'] in p['known_TEST_api_ids']
        or binding['api_stage']!='$default' or binding['origin']!='https://'+binding['api_id']+'.execute-api.ap-northeast-2.amazonaws.com'
        or re.fullmatch(r'arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-[a-z0-9-]{1,44}:[1-9][0-9]*',binding['auth_version_arn']) is None
        or any(re.fullmatch('[a-f0-9]{64}',binding[k]) is None for k in ('server_source_manifest_sha256','binding_receipt_sha256'))
        or binding['route_contract_version'] not in (routes['version'],load('kb_choice_member_candidate')['version'])):raise ValueError('exact public native final-candidate binding required')
    if p['automatic_retry'] is not False or p['automatic_poll'] is not False or p['browser_fallback'] is not False:raise ValueError('no automatic replay/fallback required')
    limits={k:deepcopy(p[k]) for k in ('request_deadline_milliseconds','maximum_response_headers','maximum_response_header_bytes','state_read_accept','state_write_accept')}
    parts=[load('app_public_loop_'+part+'_http_review') for part in ('state','worker','frequency')]+[load('app_public_catalog_search_review'),load('app_public_product_lookup_http_review')]
    nav=load('miray_navigation');skin=load('miray_skin_state');out=[]
    for route in routes['routes']:
        req=p['default_maximum_request_bytes'];resp=p['default_maximum_response_bytes']
        for part in parts:
            if any(r['path']==route['path'] for r in part['routes'].values()):req=part['max_request_bytes'];resp=part['max_response_bytes'];break
        else:
            for cfg in (nav['portfolio_http'],nav['saved_candidates_http'],skin['http']):
                if cfg['path']==route['path']:req=cfg['max_request_bytes'];break
        out.append(dict(method=route['method'],path=route['path'],maximum_request_bytes=req,maximum_response_bytes=resp))
    if len(out)!=26 or len({(r['method'],r['path']) for r in out})!=26:raise ValueError('exact complete26 public routes required')
    kb=load('kb_choice_member_candidate')
    if binding['route_contract_version']==kb['version']:
        if kb['production_enabled'] is not False:
            raise ValueError('KB candidate resource only')
        for row in kb['routes']:
            req=kb['max_intake_request_bytes'] if row['operation']=='member_intake' else kb['max_request_bytes']
            out.append(dict(method=row['method'],path=row['path'],maximum_request_bytes=req,maximum_response_bytes=kb['max_response_bytes']))
        from skin_engine.app_product_discovery_route import discovery_policy
        discovery,enabled=discovery_policy()
        if enabled:
            row=discovery['route']
            out.append(dict(method=row['method'],path=row['path'],maximum_request_bytes=discovery['max_request_bytes'],maximum_response_bytes=discovery['max_response_bytes']))
        mirror=load('app_mirror_connection')
        if mirror['runtime_enabled'] is True:
            members={('POST','/api/v1/app/mirror/approval'),('GET','/api/v1/app/mirror/devices'),('POST','/api/v1/app/mirror/revoke')}
            selected=[row for row in mirror['routes'] if (row['method'],row['path']) in members]
            if len(selected)!=3 or {(r['method'],r['path']) for r in selected}!=members or mirror['max_request_bytes']!=2048:
                raise ValueError('Exact mirror member routes required')
            for row in selected:
                out.append(dict(method=row['method'],path=row['path'],maximum_request_bytes=mirror['max_request_bytes'],maximum_response_bytes=p['default_maximum_response_bytes']))
    review=dict(schema_version='1.0.0',scope='public_native_original_http_not_registration',binding=deepcopy(binding),limits=limits,routes=out)
    data=json.dumps(review,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return dict(review=review,review_sha256=hashlib.sha256(data).hexdigest(),review_utf8=data.decode(),SDK_calls=0,
        registered=False,live_binding_verified=False,actual_HTTP_calls=0)
