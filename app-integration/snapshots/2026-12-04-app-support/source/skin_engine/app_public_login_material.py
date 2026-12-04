"""Version-pinned login material confined to one admitted public request.

No secret discovery, writes or TEST-envelope conversion. Checked-in references
are empty; provisioning and reviewing actual production material is separate.
Python cannot guarantee zeroization of immutable strings or SDK buffers.
"""
import base64
from datetime import datetime, timezone
import hashlib
import json
import re

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .app_public_dispatch import PublicRequestOperation
from .config_loader import load


def _object(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('duplicate material field')
            value[key] = item
        return value
    value = json.loads(raw, object_pairs_hook=unique)
    if type(value) is not dict:
        raise ValueError('material object required')
    return value


def _snapshot():
    binding = load('app_public_secret_binding_review')
    if (set(binding) != {'version', 'scope', 'references'}
            or binding['version'] != '1.0.0-public-secret-binding-review-20261020'
            or binding['scope'] != 'version_pinned_public_login_material_not_provisioning'
            or type(binding['references']) is not dict
            or set(binding['references']) != {'identity', 'apple', 'google', 'google_owner', 'kakao_owner'}):
        raise ValueError('reviewed public material binding required')
    return json.dumps([binding, load('app_login_plan')], sort_keys=True, allow_nan=False)


class PublicLoginMaterial:
    def __init__(self, client, *, operation, clock=lambda: datetime.now(timezone.utc)):
        if type(operation) is not PublicRequestOperation or operation._operation != 'new_login':
            raise TypeError('original public login request required')
        operation.check()
        meta = client.meta
        if (meta.region_name != 'ap-northeast-2' or meta.service_model.service_name != 'secretsmanager'
                or meta.endpoint_url != 'https://secretsmanager.ap-northeast-2.amazonaws.com'
                or meta.config.retries.get('total_max_attempts') != 1
                or meta.config.connect_timeout != 3 or meta.config.read_timeout != 3
                or not callable(clock)):
            raise ValueError('bounded Seoul Secrets Manager client required')
        self._client, self._operation, self._clock = client, operation, clock
        self._snapshot = _snapshot()
        self._failed = False
        self._used = set()

    def __repr__(self):
        return '<PublicLoginMaterial redacted>'

    def __reduce_ex__(self, protocol):
        raise TypeError('private material serialization prohibited')

    def _check(self):
        if self._failed:
            raise PermissionError('public login material unavailable')
        self._operation.check()
        if _snapshot() != self._snapshot:
            raise PermissionError('public login material binding changed')

    def _read(self, purpose):
        self._check()
        if purpose in self._used:
            raise PermissionError('material already read in this request')
        ref = self._reference(purpose)
        fields = {'arn', 'name', 'version_id'} | ({'key_id', 'team_id', 'public_sha256'} if purpose == 'apple' else {'public_sha256'} if purpose in ('google_owner', 'kakao_owner') else set())
        if (type(ref) is not dict or set(ref) != fields
                or any(type(value) is not str for value in ref.values())
                or not ref['name'].startswith('skinanalysis/production/')
                or not re.fullmatch(r'arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:'
                                    + re.escape(ref['name']) + r'-[A-Za-z0-9]{6}', ref['arn'])
                or not re.fullmatch(r'[A-Za-z0-9-]{32,64}', ref['version_id'])):
            raise ValueError('exact production secret reference required')
        self._used.add(purpose)
        response = self._client.get_secret_value(SecretId=ref['arn'], VersionId=ref['version_id'], VersionStage='AWSCURRENT')
        self._check()
        if (type(response) is not dict or response.get('ARN') != ref['arn'] or response.get('Name') != ref['name']
                or response.get('VersionId') != ref['version_id'] or response.get('VersionStages') != ['AWSCURRENT']
                or response.get('ResponseMetadata', {}).get('HTTPStatusCode') != 200
                or 'SecretBinary' in response or type(response.get('SecretString')) is not str
                or not 0 < len(response['SecretString'].encode()) <= 8192):
            raise ValueError('pinned material response required')
        value = _object(response['SecretString'])
        if (value.get('version') != '1.0.0' or value.get('environment') != 'production'
                or value.get('purpose') != 'public_app_' + purpose):
            raise ValueError('production material purpose required')
        return value, ref

    def _reference(self,purpose):
        return load('app_public_secret_binding_review')['references'][purpose]

    def _once(self, purpose, parse):
        try:
            value, ref = self._read(purpose)
            result = parse(value, ref)
            self._check()
            return result
        except Exception:
            self._failed = True
            raise RuntimeError('public login material unavailable') from None

    def identity_keys(self):
        def parse(value, ref):
            names = ('rate_hmac_b64', 'subject_hmac_b64', 'email_hmac_b64')
            if set(value) != {'version', 'environment', 'purpose', *names}:
                raise ValueError('identity keys required')
            keys = tuple(base64.b64decode(value[name], validate=True) for name in names)
            if len(set(keys)) != 3 or any(not 32 <= len(key) <= 64 for key in keys):
                raise ValueError('distinct identity keys required')
            return keys
        return self._once('identity', parse)

    def google_client_secret(self):
        def parse(value, ref):
            if (set(value) != {'version', 'environment', 'purpose', 'client_id', 'client_secret'}
                    or value['client_id'] != load('app_login_plan')['google_login']['server_oauth_client_id']
                    or type(value['client_secret']) is not str
                    or not re.fullmatch(r'[A-Za-z0-9._~-]{16,4096}', value['client_secret'])):
                raise ValueError('bound Google material required')
            return value['client_secret']
        return self._once('google', parse)

    def apple_client_secret(self):
        def parse(value, ref):
            if (set(value) != {'version', 'environment', 'purpose', 'client_id', 'team_id', 'key_id', 'private_key_pkcs8_pem'}
                    or value['client_id'] != load('app_login_plan')['apple_login']['server_client_id']
                    or any(value[name] != ref[name] or not re.fullmatch(r'[A-Z0-9]{10}', value[name]) for name in ('key_id', 'team_id'))
                    or type(value['private_key_pkcs8_pem']) is not str
                    or not value['private_key_pkcs8_pem'].startswith('-----BEGIN PRIVATE KEY-----\n')):
                raise ValueError('bound Apple material required')
            key = serialization.load_pem_private_key(value['private_key_pkcs8_pem'].encode(), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
                raise ValueError('Apple P-256 key required')
            point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            if hashlib.sha256(point).hexdigest() != ref['public_sha256']:
                raise ValueError('Apple public pin mismatch')
            now = self._clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0:
                raise ValueError('trusted UTC signing clock required')
            at = int(now.timestamp())
            claims = {'iss': value['team_id'], 'iat': at, 'exp': at + 300,
                      'aud': 'https://appleid.apple.com', 'sub': value['client_id']}
            encode = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
            message = '.'.join(encode(json.dumps(item, separators=(',', ':')).encode())
                               for item in ({'alg': 'ES256', 'kid': value['key_id']}, claims))
            r, s = utils.decode_dss_signature(key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
            return message + '.' + encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))
        return self._once('apple', parse)


    def google_owner_signing_key(self):
        return self._native_owner_signing_key('google')

    def kakao_owner_signing_key(self):
        return self._native_owner_signing_key('kakao')

    def _native_owner_signing_key(self, provider):
        def parse(value, ref):
            if provider == 'google':
                from .app_public_google_owner import _policy
                p = _policy()
                client_field, client_value = 'client_id', p['client_id']
            else:
                from .app_public_kakao_login import _owner_policy
                p = _owner_policy()
                client_field, client_value = 'app_id', p['app_id']
            if (set(value) != {'version', 'environment', 'purpose', client_field, 'bundle_identifier', 'private_key_pkcs8_pem'}
                    or type(value[client_field]) is not type(client_value) or value[client_field] != client_value
                    or value['bundle_identifier'] != p['algorithm']['bundle_identifier']
                    or ref['public_sha256'] != p['public_key_sha256']
                    or type(value['private_key_pkcs8_pem']) is not str
                    or not value['private_key_pkcs8_pem'].startswith('-----BEGIN PRIVATE KEY-----\n')):
                raise ValueError('pinned public native owner material required')
            key = serialization.load_pem_private_key(value['private_key_pkcs8_pem'].encode(), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
                raise ValueError('native owner P-256 key required')
            point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            if hashlib.sha256(point).hexdigest() != p['public_key_sha256']:
                raise ValueError('native owner public pin mismatch')
            apple = load('app_public_secret_binding_review')['references']['apple']
            if isinstance(apple, dict) and apple.get('public_sha256') == p['public_key_sha256']:
                raise ValueError('provider authentication key cannot sign native ownership')
            return key
        return self._once(provider + '_owner', parse)
