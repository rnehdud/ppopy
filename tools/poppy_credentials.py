"""OS credential vault only. Never fall back to plaintext token files."""
import hashlib
import json
import sys
from datetime import datetime,timezone


def validate_session_receipt(receipt):
    from tools.poppy_cloud import TOKEN
    if (not isinstance(receipt,dict) or set(receipt)!={'session_token','expires_at'}
            or not isinstance(receipt['session_token'],str) or not TOKEN.fullmatch(receipt['session_token'])):
        raise ValueError('Invalid session receipt')
    SessionVault._expiry(receipt['expires_at'])
    return dict(receipt)


def _backend():
    try:
        if sys.platform=='win32':
            from keyring.backends.Windows import WinVaultKeyring
            return WinVaultKeyring()
        if sys.platform=='darwin':
            from keyring.backends.macOS import Keyring
            return Keyring()
        if sys.platform.startswith('linux'):
            from keyring.backends.SecretService import Keyring
            return Keyring()
    except (ImportError,RuntimeError):
        pass
    raise ValueError('An OS credential vault is required; no plaintext fallback is available.')


class SessionVault:
    def __init__(self,origin,*,backend=None):
        from tools.poppy_cloud import Client
        self.origin=Client(origin,'x'*43).base
        self.backend=backend if backend is not None else _backend()
        self.key=hashlib.sha256(self.origin.encode()).hexdigest()

    def __repr__(self):return '<PoppySessionVault redacted>'

    def _call(self,method,*args):
        try:return getattr(self.backend,method)('poppy-cloud-cli',self.key,*args)
        except Exception:raise ValueError('OS credential vault unavailable; no plaintext fallback') from None

    def save(self,receipt):
        receipt=validate_session_receipt(receipt)
        self._call('set_password',json.dumps({'origin':self.origin,**receipt}))

    @staticmethod
    def _expiry(value):
        if not isinstance(value,str) or not value.endswith('Z'):
            raise ValueError('Invalid session expiry')
        date=datetime.fromisoformat(value[:-1]+'+00:00')
        if date<=datetime.now(timezone.utc):raise ValueError('Session expired; sign in again')

    def load(self):
        from tools.poppy_cloud import parse_json,TOKEN
        value=self._call('get_password')
        if not isinstance(value,str) or len(value)>2048:raise ValueError('Sign in first')
        receipt=parse_json(value)
        if (not isinstance(receipt,dict) or set(receipt)!={'origin','session_token','expires_at'}
                or receipt['origin']!=self.origin or not isinstance(receipt['session_token'],str)
                or not TOKEN.fullmatch(receipt['session_token'])):raise ValueError('Invalid stored session')
        self._expiry(receipt['expires_at'])
        return receipt['session_token']

    def clear(self):
        self._call('delete_password')
