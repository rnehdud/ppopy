"""Provider wire bounds shared by separately admitted TEST and public callers."""
from .config_loader import load


def transport_policy():
    p=load('app_provider_http_contract')
    expected={'version':'1.0.0','scope':'fixed_provider_HTTP_transport_no_admission',
        'automatic_retries':0,'allow_redirects':False,'trust_environment_proxies':False,
        'timeout_seconds':3,'maximum_calls':12,'maximum_request_bytes':8192,
        'maximum_key_response_bytes':65536,'maximum_oauth_response_bytes':16384,
        'maximum_unlink_response_bytes':4096,
        'urls':{'apple_keys':'https://appleid.apple.com/auth/keys',
                'google_certificates':'https://www.googleapis.com/oauth2/v1/certs',
                'apple_exchange':'https://appleid.apple.com/auth/token','apple_revoke':'https://appleid.apple.com/auth/revoke',
                'google_exchange':'https://oauth2.googleapis.com/token','google_revoke':'https://oauth2.googleapis.com/revoke',
                'kakao_verify':'https://kapi.kakao.com/v1/user/access_token_info','kakao_unlink':'https://kapi.kakao.com/v1/user/unlink'}}
    if p!=expected or any(type(p.get(key)) is not type(value) for key,value in expected.items()):
        raise ValueError('fixed provider transport contract required')
    return p
