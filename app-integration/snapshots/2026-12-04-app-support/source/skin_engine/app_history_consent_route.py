"""Separate explicit history choice, with synthetic and closed TEST adapters.

No sensitive payload/decryption. A prepared TEST adapter requires the exact
trusted publication attestation; draft config or a client assertion cannot open it.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import re

from .app_history_postgres import HistoryConsentChanged, HistoryNoticeUnavailable
from .app_history_notice import history_consent_test_enabled, history_notice_test_enabled
from .app_participant_context import require_server_participant_context
from .config_loader import load


def _response(status, value):
    return {"statusCode":status, "headers":{"Content-Type":"application/json; charset=utf-8",
            "Cache-Control":"no-store"}, "body":json.dumps(value,separators=(",",":")),
            "isBase64Encoded":False}


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key]=value
    return result


class _SessionRequired(PermissionError):
    """The final bearer no longer identifies the original participant."""


class _AppHistoryConsentRoute:
    def __init__(self, *, verify_session, verify_sensitive_consent, lifecycle,
                 now=lambda:datetime.now(timezone.utc)):
        self.verify_session=verify_session; self.verify_sensitive_consent=verify_sensitive_consent
        self.lifecycle=lifecycle; self.now=now

    def available(self):
        raise NotImplementedError

    def grant_allowed(self):
        return True

    def new_grant_allowed(self):
        return True

    def projection(self, value):
        return value

    def handle(self,event):
        try:
            config=deepcopy(load("app_history_consent"))
            contract=json.dumps(config,sort_keys=True,separators=(",",":"),allow_nan=False)
        except Exception:
            return _response(503,{"code":"temporarily_unavailable"})
        http=config["http"]
        if not self.available():
            return _response(503,{"code":"route_not_deployed"})
        if not isinstance(event,dict): return _response(400,{"code":"invalid_request"})
        context=event.get("requestContext"); request=context.get("http") if isinstance(context,dict) else None
        method=request.get("method") if isinstance(request,dict) else None
        if (method not in (http["read_method"],http["choice_method"]) or event.get("rawPath")!=http["path"]
                or event.get("rawQueryString","") or event.get("queryStringParameters") not in (None,{})):
            return _response(404,{"code":"not_found"})
        if event.get("isBase64Encoded",False) is not False: return _response(400,{"code":"invalid_request"})
        headers=event.get("headers")
        authorizations=[v for k,v in headers.items() if str(k).lower()=="authorization"] if isinstance(headers,dict) else []
        prefix=http["authorization_scheme"]+" "
        token=authorizations[0][len(prefix):] if len(authorizations)==1 and isinstance(authorizations[0],str) and authorizations[0].startswith(prefix) else ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,200}",token): return _response(401,{"code":"session_required"})
        body=event.get("body")
        choice=None
        if method==http["read_method"]:
            if body not in (None,""): return _response(400,{"code":"invalid_request"})
        else:
            try:
                content_types=[v for k,v in headers.items() if str(k).lower()=="content-type"]
                if (len(content_types)!=1 or content_types[0]!="application/json"
                        or not isinstance(body,str) or len(body.encode())>http["max_request_bytes"]):
                    raise ValueError("invalid body")
                choice=json.loads(body,object_pairs_hook=_unique_object)
                if (not isinstance(choice,dict) or set(choice)!={"choice","notice_version","revision"}
                        or choice["choice"] not in ("grant","withdraw")
                        or choice["notice_version"]!=config["notice"]["version"]
                        or not isinstance(choice["revision"],str) or not re.fullmatch(r"[0-9a-f]{64}",choice["revision"])):
                    raise ValueError("invalid choice")
            except (TypeError,ValueError): return _response(400,{"code":"invalid_choice"})
        if choice and choice["choice"]=="grant" and not self.grant_allowed():
            return _response(503,{"code":"history_notice_not_published"})
        if choice and choice["choice"]=="grant" and not self.new_grant_allowed():
            return _response(503,{"code":"member_intake_paused"})
        try:
            participant=require_server_participant_context(self.verify_session(token))
        except (ValueError,PermissionError): return _response(401,{"code":"session_required"})
        except Exception: return _response(503,{"code":"temporarily_unavailable"})
        try:
            def require_contract():
                current_contract=json.dumps(load("app_history_consent"),sort_keys=True,
                    separators=(",",":"),allow_nan=False)
                if (current_contract!=contract or not self.available()
                        or self.lifecycle.history_notice_version!=config["notice"]["version"]):
                    raise RuntimeError("current exact history contract required")

            require_contract()
            if choice:
                if choice["choice"]=="grant":
                    self.lifecycle.grant_for_participant(participant=participant,
                        sensitive_consent=self.verify_sensitive_consent(participant),
                        accepted_notice_version=choice["notice_version"],expected_revision=choice["revision"],
                        verify_notice_authority=lambda:self.available() and self.grant_allowed() and self.new_grant_allowed())
                else:
                    # Withdrawal never requires renewing sensitive processing consent.
                    self.lifecycle.end_for_participant(participant=participant,
                        reason="sensitive_consent_withdrawal",occurred_at=self.now(),expected_revision=choice["revision"])
            current=require_server_participant_context(self.verify_session(token))
            if current.participant_id!=participant.participant_id: return _response(401,{"code":"session_required"})
            guard_calls=0
            def before_projection():
                nonlocal guard_calls
                guard_calls+=1
                if guard_calls!=1: raise RuntimeError("one final projection guard required")
                require_contract()
                try:
                    final=require_server_participant_context(self.verify_session(token))
                    if final.participant_id!=participant.participant_id:
                        raise _SessionRequired("current participant required")
                except (ValueError,PermissionError) as error:
                    raise _SessionRequired("current participant required") from error
                require_contract()

            value=self.lifecycle.read_for_participant(participant=current,before_projection=before_projection)
            if guard_calls!=1: raise RuntimeError("one final projection guard required")
            require_contract()
            if (not isinstance(value,dict) or set(value)!={"state","notice_version","revision"}
                    or value["state"] not in config["states"] or value["notice_version"]!=config["notice"]["version"]
                    or not isinstance(value["revision"],str) or not re.fullmatch(r"[0-9a-f]{64}",value["revision"])):
                raise RuntimeError("invalid consent projection")
        except _SessionRequired: return _response(401,{"code":"session_required"})
        except HistoryNoticeUnavailable: return _response(503,{"code":"history_notice_not_published"})
        except HistoryConsentChanged: return _response(409,{"code":"consent_changed"})
        except (ValueError,PermissionError): return _response(403,{"code":"consent_or_member_required"})
        except Exception: return _response(503,{"code":"temporarily_unavailable"})
        return _response(200,self.projection(value))


class AppHistoryConsentReviewRoute(_AppHistoryConsentRoute):
    def __init__(self, *, deployment_context, **kwargs):
        config=load("app_history_consent")
        if (deployment_context!="synthetic_test" or config["runtime_enabled"] is not False
                or config["notice"]["published"] is not False
                or kwargs["lifecycle"].history_notice_version!=config["notice"]["version"]):
            raise ValueError("synthetic review with exact draft notice required")
        super().__init__(**kwargs)

    def available(self):
        config=load("app_history_consent")
        return config["runtime_enabled"] is False and config["notice"]["published"] is False


class AppHistoryConsentTestRoute(_AppHistoryConsentRoute):
    def __init__(self, *, deployment_context, environment, **kwargs):
        if (deployment_context!="aws_test"
                or kwargs["lifecycle"].history_notice_version!=load("app_history_consent")["notice"]["version"]):
            raise ValueError("exact TEST history notice binding required")
        self.environment=environment
        from .app_current_request_pause_review import pause_policy_identity
        self._pause_policy_identity=pause_policy_identity()
        super().__init__(**kwargs)

    def available(self):
        return (self.lifecycle.history_notice_version==load("app_history_consent")["notice"]["version"]
                and history_consent_test_enabled(self.environment))

    def grant_allowed(self):
        return history_notice_test_enabled(self.environment)

    def new_grant_allowed(self):
        from .app_current_request_pause_review import new_history_grants_paused
        return not new_history_grants_paused(self.environment,expected_policy=self._pause_policy_identity)

    def projection(self, value):
        if value["state"]=="consented" and not self.grant_allowed():
            return {**value,"state":"review_required"}
        return value
