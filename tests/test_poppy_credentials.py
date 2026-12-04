import json
import pytest
from tools.poppy_credentials import SessionVault

class Vault:
    def __init__(self):self.values={}
    def set_password(self,service,key,value):self.values[(service,key)]=value
    def get_password(self,service,key):return self.values.get((service,key))
    def delete_password(self,service,key):del self.values[(service,key)]

def test_origin_binding_expiry_and_confirmed_local_clear():
    backend=Vault();a=SessionVault('https://api.example.test',backend=backend)
    receipt={'session_token':'t'*43,'expires_at':'2099-01-01T00:00:00Z'}
    a.save(receipt);assert a.load()==receipt['session_token']
    with pytest.raises(ValueError):SessionVault('https://other.example.test',backend=backend).load()
    with pytest.raises(ValueError):a.save({**receipt,'expires_at':'2000-01-01T00:00:00Z'})
    backend.values[('poppy-cloud-cli',a.key)]=json.dumps({'origin':'https://other.example.test',**receipt})
    with pytest.raises(ValueError):a.load()
    a.clear();assert backend.values=={}

def test_vault_error_does_not_echo_secret_or_fall_back_to_file(tmp_path):
    class Broken(Vault):
        def get_password(self,*args):raise RuntimeError('secret-token')
    with pytest.raises(ValueError) as error:SessionVault('https://api.example.test',backend=Broken()).load()
    assert 'secret-token' not in str(error.value)
    assert list(tmp_path.iterdir())==[]
