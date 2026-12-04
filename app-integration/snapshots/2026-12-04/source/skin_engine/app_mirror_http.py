"""Explicit mirror composition; no gateway or public runtime activation.

The original member endpoints retain ordinary member authentication. Only the
read-only mirror endpoint injects a scope-bound device-session resolver.
"""
import hashlib
import hmac
import ipaddress
import json

from .app_auth_json import parse_auth_json
from .app_mirror_connection import MirrorConnectionRepository, MirrorError, policy, resolve_mirror_participant
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation, _identity
from .app_public_runtime_context import require_public_runtime_context
from .app_session_route import _response
from .kb_preview.member_http import KbMemberCandidateDispatcher, compose_kb_read_route
from .config_loader import load


def display_projection(response):
    """Only the latest saved routine/result text reaches the shared display.

    The original member reader still verifies ownership, consent, source
    revisions and delivery locks. No history paging, questionnaire, concern,
    account identifier, record reference or raw result is returned here.
    """
    if response.get('statusCode')!=200:
        if response.get('statusCode') in (401,403):return _response(401,{'error':'device_session_required'})
        return _response(503,{'error':'mirror_read_unavailable'})
    value=parse_auth_json(response['body'])
    records=value.get('records') if isinstance(value,dict) else None
    if not isinstance(records,list) or len(records)>1:raise ValueError('Latest saved display required')
    result={'version':policy()['display_response_version'],'status':'empty'}
    if records:
        item=records[0]
        summary=item.get('summary') if isinstance(item,dict) else None
        if summary is None:
            result['status']='summary_unavailable'
        else:
            from datetime import datetime
            if (not isinstance(summary,dict) or set(summary)!={'concern','routine','result'}
                    or any(not isinstance(summary[key],str) or len(summary[key])>400 for key in ('routine','result'))
                    or not isinstance(item.get('collected_at'),str)):
                raise ValueError('Exact saved summary required')
            stamp=datetime.fromisoformat(item['collected_at'].replace('Z','+00:00'))
            if stamp.tzinfo is None:raise ValueError('Saved summary time requires timezone')
            result.update(status='saved',collected_at=item['collected_at'],routine=summary['routine'],result=summary['result'])
    return _response(200,result)


class MirrorCandidateDispatcher(KbMemberCandidateDispatcher):
    @staticmethod
    def _route_contract():
        routes, identity = KbMemberCandidateDispatcher._route_contract()
        p = policy()
        for row in p['routes']:
            key = row['method'],row['path']
            if key in routes:
                raise ValueError('Mirror route collision')
            routes[key] = row['operation']
        return routes,_identity([identity,p])


def _body(event, keys):
    headers=event.get('headers') or {}
    content_types=[v for k,v in headers.items() if k.lower()=='content-type']
    raw=event.get('body')
    if (content_types!=['application/json'] or event.get('isBase64Encoded',False) is not False
            or not isinstance(raw,str) or not 0<len(raw.encode())<=policy()['max_request_bytes']):
        raise MirrorError('invalid_request')
    try:
        value=parse_auth_json(raw)
    except (ValueError,TypeError,RecursionError):
        raise MirrorError('invalid_request') from None
    if not isinstance(value,dict) or set(value)!=set(keys):
        raise MirrorError('invalid_request')
    return value


def _token(event):
    headers=event.get('headers') or {}
    values=[v for k,v in headers.items() if k.lower()=='authorization']
    if len(values)!=1 or not isinstance(values[0],str) or not values[0].startswith('Bearer '):
        raise MirrorError('session_required',401)
    return values[0][7:]


def compose_mirror_routes(*,context,client_factory,bridge,rate_key_loader):
    require_public_runtime_context(context,'member_read')
    if not callable(rate_key_loader):
        raise TypeError('Trusted original login rate-key loader required')
    original_policy=policy()

    def scoped_read():
        def resolver_factory(execute):
            def resolve(token):
                resolved=[resolve_mirror_participant(execute,token,scope=scope) for scope in original_policy['scopes']]
                if len({value.participant_id for value in resolved})!=1:
                    raise PermissionError('Same mirror display owner required')
                return resolved[0]
            return resolve
        return compose_kb_read_route(context=context,client_factory=client_factory,bridge=bridge,
            member_resolver_factory=resolver_factory,
            mirror_display=original_policy['display_response_version']=='poppy-mirror-display-v2')[('POST','/api/v1/app/kb/read')]
    read=scoped_read()

    def handler(row):
        def handle(event,operation):
            if (type(operation) is not PublicRequestOperation or operation._context is not context
                    or operation._operation!=row['operation']):
                raise TypeError('Original mirror request operation required')
            operation.check()
            if policy()!=original_policy or original_policy['runtime_enabled'] is not True:
                return _response(503,{'code':'mirror_not_enabled'})
            if (event.get('rawPath')!=row['path'] or event.get('rawQueryString','')
                    or event.get('queryStringParameters') not in (None,{})):
                return _response(400,{'code':'invalid_request'})
            try:
                suffix=row['path'].rsplit('/',1)[-1]
                if suffix=='read':
                    body=_body(event,{'version','command'})
                    if body!={'version':original_policy['display_response_version'],'command':'display'}:
                        raise MirrorError('mirror_read_only',403)
                    member_event={**event,'body':json.dumps({'version':load('kb_choice_member_candidate')['version'],
                        'command':'latest_summary'})}
                    response=read(member_event,operation)
                    if original_policy['display_response_version']=='poppy-mirror-display-v2':
                        return response
                    return display_projection(response)
                db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
                repository=MirrorConnectionRepository(db)
                if suffix=='authorization':
                    body=_body(event,{'device_name'})
                    address=ipaddress.ip_address(event['requestContext']['http']['sourceIp'])
                    key=rate_key_loader(operation)
                    if type(key) is not bytes or not 32<=len(key)<=64:
                        raise PermissionError('Original source-IP HMAC key required')
                    source=hmac.new(key,b'poppy-mirror-source:'+address.packed,hashlib.sha256).hexdigest()
                    result=repository.start(source_key=source,device_name=body['device_name'])
                elif suffix=='token':
                    result=repository.poll(device_code=_body(event,{'device_code'})['device_code'])
                elif suffix=='approval':
                    body=_body(event,{'user_code','decision'})
                    result=repository.approval(member_token=_token(event),**body)
                elif suffix=='devices' and row['method']=='GET':
                    if event.get('body') not in (None,''):raise MirrorError('invalid_request')
                    result=repository.devices(member_token=_token(event))
                elif suffix=='revoke':
                    result=repository.revoke(member_token=_token(event),**_body(event,{'device_id'}))
                elif suffix=='session':
                    if event.get('body') not in (None,''):raise MirrorError('invalid_request')
                    result=repository.logout(device_token=_token(event))
                else:
                    raise MirrorError('not_found',404)
                operation.check()
                return _response(200,result)
            except MirrorError as exc:
                return _response(exc.status,{'error':exc.code})
        return handle
    return {(row['method'],row['path']):handler(row) for row in original_policy['routes']}
