"""Public method/path contract. Does not register API routes or authenticate users.

Every member handler retains its authentication and transaction checks. Trusted
composition supplies all handlers; requests cannot choose a handler or operation.
"""
from collections.abc import Mapping
import json
from .app_auth_json import parse_auth_json
from .app_public_runtime_context import PublicAppRuntimeContext, require_public_runtime_context
from .config_loader import load
_ISSUER=object()


def _identity(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)


def _routes():
    p=load("app_public_auth_routes_review")
    if (p.get("version")!="1.2.0-public-auth-route-contract-20261021"
            or p.get("scope")!="reviewed_auth_member_and_loop_routes_not_gateway_registration"
            or p.get("independent_activation_gate") is not False or type(p.get("routes")) is not list or not p["routes"]):
        raise ValueError("exact public route contract required")
    result={}
    allowed={"new_login","member_intake","history_choice","member_read","member_logout","account_withdrawal"}
    for row in p["routes"]:
        if (type(row) is not dict or set(row)!={"method","path","operation"}
                or row["method"] not in ("GET","POST","PUT","DELETE")
                or not isinstance(row["path"],str) or not row["path"].startswith("/api/v1/app/")
                or any(x in row["path"] for x in ("test","diagnostic","/naver","/email"))
                or row["operation"] not in allowed or (row["method"],row["path"]) in result):
            raise ValueError("distinct reviewed public route required")
        result[(row["method"],row["path"])]=row["operation"]
    return result,_identity(p)


def _response(status,code):
    return {"statusCode":status,"headers":{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store"},
            "body":json.dumps({"code":code},separators=(",",":")),"isBase64Encoded":False}


class PublicRequestOperation:
    """Passed by trusted dispatch to DB/provider adapters, never parsed from JSON."""
    __slots__=("_context","_operation","_active","_uncertain","__weakref__")

    def __init__(self,context,operation,*,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError("operation must be issued by public dispatch")
        require_public_runtime_context(context,operation)
        object.__setattr__(self,"_context",context);object.__setattr__(self,"_operation",operation)
        object.__setattr__(self,"_active",True)
        object.__setattr__(self,"_uncertain",False)

    def __setattr__(self,name,value):
        raise AttributeError("request operation is immutable")

    def check(self):
        if not self._active or self._uncertain:raise PermissionError("public request ended or outcome uncertain")
        require_public_runtime_context(self._context,self._operation)

    def _quarantine(self):
        object.__setattr__(self,"_uncertain",True)

    def _retire(self,*,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError("only dispatch can end a request")
        object.__setattr__(self,"_active",False)

    def __repr__(self):return "<PublicRequestOperation>"


class PublicAuthDispatcher:
    _route_contract=staticmethod(_routes)
    def __init__(self,*,context,routes):
        require_public_runtime_context(context,"member_read")
        expected,identity=self._route_contract()
        if not isinstance(routes,Mapping) or set(routes)!=set(expected) or any(not callable(v) for v in routes.values()):
            raise ValueError("complete public handler composition required")
        self._context=context;self._routes=dict(routes);self._expected=expected;self._identity=identity

    def dispatch(self,event):
        try:
            self._context.check()
            if self._route_contract()[1]!=self._identity:raise PermissionError("public routes changed")
        except Exception:return _response(503,"public_runtime_unavailable")
        if type(event) is not dict:return _response(400,"invalid_request")
        request=event.get("requestContext");http=request.get("http") if type(request)is dict else None
        if type(http)is not dict or type(http.get("method"))is not str or type(event.get("rawPath"))is not str:
            return _response(400,"invalid_request")
        key=(http["method"],event["rawPath"])
        if (key not in self._expected or event.get("rawQueryString","") or event.get("queryStringParameters") not in (None,{})
                or event.get("isBase64Encoded",False) is not False):return _response(404,"not_found")
        operation=self._expected[key]
        if operation=="history_choice":
            body=event.get("body");contract=load("app_history_consent")["http"]
            try:
                if type(body)is not str or not 0<len(body.encode())<=contract["max_request_bytes"]:raise ValueError()
                value=parse_auth_json(body)
                if type(value)is not dict or set(value)!={"choice","notice_version","revision"} or value["choice"] not in ("grant","withdraw"):raise ValueError()
                operation="history_grant" if value["choice"]=="grant" else "sensitive_withdrawal"
            except (ValueError,TypeError,UnicodeError):return _response(400,"invalid_choice")
        try:
            lease=PublicRequestOperation(self._context,operation,_issuer=_ISSUER)
        except Exception:return _response(503,"public_work_paused")
        try:
            # One call only. Authentication, exact payload and final ownership
            # checks remain inside the handler; SDK adapters check lease.check.
            result=self._routes[key](event,lease)
            self._context.check()
            if type(result)is not dict or type(result.get("statusCode"))is not int or type(result.get("body"))is not str:
                raise ValueError("invalid route response")
            return result
        except Exception:return _response(503,"temporarily_unavailable")
        finally:lease._retire(_issuer=_ISSUER)
