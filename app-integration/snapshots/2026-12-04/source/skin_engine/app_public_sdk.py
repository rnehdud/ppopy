"""Fixed SDK transports; request authority stays separate from warm connections."""
from threading import RLock
from .app_public_runtime_context import PublicAppRuntimeContext,require_public_runtime_context

REGION='ap-northeast-2'
_SERVICES={'rds-data':(3,15),'secretsmanager':(3,3),'kms':(3,3),'lambda':(2,3)}


def _validate_client(client, service):
    meta=client.meta;c=meta.config;connect,read=_SERVICES[service]
    if (meta.region_name!=REGION or meta.endpoint_url!=f'https://{service}.{REGION}.amazonaws.com'
            or meta.service_model.service_name!=service or c.region_name!=REGION
            or c.connect_timeout!=connect or c.read_timeout!=read
            or c.retries.get('total_max_attempts')!=1 or c.proxies!={} or c.signature_version!='v4'):
        raise ValueError('exact single-attempt public SDK transport required')


class PublicSDKTransportPool:
    """Process-owned HTTP clients only: no runtime, token, transaction or DB rows.

    boto3 manages execution-role credentials and HTTP connection recovery. An
    SDK failure is never replayed here. Request adapters retain their separate
    quarantine and transaction lifetime even when sharing this transport.
    """
    def __init__(self, *, session_factory=None):
        self._factory=session_factory;self._session=None;self._clients={};self._lock=RLock()

    def acquire(self, service):
        if service not in _SERVICES:raise ValueError('fixed public SDK service required')
        with self._lock:
            if service not in self._clients:
                if self._session is None:
                    if self._factory is None:
                        import boto3
                        self._session=boto3.Session(region_name=REGION)
                    else:self._session=self._factory()
                from botocore.config import Config
                connect,read=_SERVICES[service]
                client=self._session.client(service,region_name=REGION,
                    endpoint_url=f'https://{service}.{REGION}.amazonaws.com',
                    config=Config(region_name=REGION,connect_timeout=connect,read_timeout=read,
                        retries={'total_max_attempts':1},proxies={},signature_version='v4',
                        tcp_keepalive=True,user_agent_extra='SkinAnalysis-public-v1'))
                try:
                    _validate_client(client,service)
                    if service=='kms':
                        from .app_request_timing import attach_kms_timing
                        attach_kms_timing(client)
                except Exception:
                    client.close()
                    raise
                self._clients[service]=client
            client=self._clients[service]
            try:_validate_client(client,service)
            except Exception:
                self._clients.pop(service);client.close()
                raise
            return client

    def close(self):
        """Explicit process/test teardown, never an individual HTTP request."""
        with self._lock:
            clients=tuple(self._clients.values());self._clients.clear();self._session=None
            for client in reversed(clients):client.close()


# Creating the pool does not create a session, resolve credentials or do I/O.
_WARM_TRANSPORTS=PublicSDKTransportPool()


class _FixedPublicSDKClients:
    def _initialize(self,session_factory,transport_pool=None):
        if session_factory is not None and not callable(session_factory):raise TypeError('trusted SDK session factory required')
        self._check()
        self._factory=session_factory;self._session=None;self._clients={};self._closed=False;self._failed=False
        self._transport_pool=transport_pool

    def __repr__(self):return '<PublicSDKClients bounded>'

    def __call__(self,service):
        if self._closed or self._failed:raise PermissionError('public SDK factory ended')
        self._check()
        if service not in self._services:raise ValueError('fixed public SDK service required')
        if service in self._clients:return self._clients[service]
        client=None
        try:
            if self._transport_pool is not None:
                client=self._transport_pool.acquire(service)
                self._check()
                self._clients[service]=client
                return client
            if self._session is None:
                if self._factory is None:
                    import boto3
                    self._session=boto3.Session(region_name=REGION)
                else:self._session=self._factory()
            from botocore.config import Config
            connect,read=_SERVICES[service];endpoint=f'https://{service}.{REGION}.amazonaws.com'
            client=self._session.client(service,region_name=REGION,endpoint_url=endpoint,
                config=Config(region_name=REGION,connect_timeout=connect,read_timeout=read,
                    retries={'total_max_attempts':1},proxies={},signature_version='v4',
                    user_agent_extra='SkinAnalysis-public-v1'))
            self._check()
            _validate_client(client,service)
            if service=="kms":
                from .app_request_timing import attach_kms_timing
                attach_kms_timing(client)
            self._clients[service]=client;return client
        except Exception:
            self._failed=True
            if client is not None and self._transport_pool is None:
                try:client.close()
                except Exception:pass
            raise RuntimeError('public SDK construction unavailable; no retry') from None

    def close(self):
        if self._closed:return
        self._closed=True;failed=False
        for client in (() if self._transport_pool is not None else reversed(tuple(self._clients.values()))):
            try:client.close()
            except Exception:failed=True
        self._clients.clear();self._session=None
        if failed:raise RuntimeError('public SDK local cleanup unconfirmed')


class PublicSDKClients(_FixedPublicSDKClients):
    _services=frozenset(_SERVICES)

    def __init__(self,*,context,session_factory=None,reuse_transport=False,transport_pool=None):
        if type(context) is not PublicAppRuntimeContext:
            raise TypeError('original public context and trusted SDK session factory required')
        if type(reuse_transport) is not bool or (transport_pool is not None and type(transport_pool) is not PublicSDKTransportPool):
            raise TypeError('explicit public transport pool required')
        if session_factory is not None and (reuse_transport or transport_pool is not None):
            raise ValueError('session factory belongs to the transport pool')
        self._context=context
        self._initialize(session_factory,transport_pool if transport_pool is not None else (_WARM_TRANSPORTS if reuse_transport else None))

    def _check(self):require_public_runtime_context(self._context,'member_read')
