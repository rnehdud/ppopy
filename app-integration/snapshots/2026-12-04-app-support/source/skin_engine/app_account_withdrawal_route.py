"""Unregistered local HTTP seam; acceptance is not a physical deletion receipt."""
import re

from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
from .app_participant_context import require_server_participant_context
from .app_session_route import _response
from .config_loader import load


class AppAccountWithdrawalRoute:
    def __init__(self, *, verify_session, repository: PostgresAppAccountWithdrawalRepository, after_commit=None):
        if after_commit is not None and not callable(after_commit):
            raise ValueError("postcommit wakeup must be callable")
        self.verify_session=verify_session
        self.repository=repository
        self.after_commit=after_commit

    def _policy(self):return load("app_account_withdrawal")

    def _route_available(self,policy):
        return policy["runtime_enabled"] is False and policy["public_enabled"] is False

    def handle(self,event):
        policy=self._policy()
        if not self._route_available(policy):
            return _response(503,{"code":"route_not_deployed"})
        if not isinstance(event,dict): return _response(400,{"code":"invalid_request"})
        context=event.get("requestContext")
        http=context.get("http") if isinstance(context,dict) else None
        method=http.get("method") if isinstance(http,dict) else None
        route=policy["http"]
        if method!=route["method"] or event.get("rawPath")!=route["path"] or event.get("rawQueryString",""):
            return _response(404,{"code":"not_found"})
        if event.get("body") not in (None,"") or event.get("isBase64Encoded",False) is not False:
            return _response(400,{"code":"invalid_request"})
        headers=event.get("headers")
        values=[value for key,value in headers.items() if str(key).lower()=="authorization"] if isinstance(headers,dict) else []
        prefix=route["authorization_scheme"]+" "
        token=values[0][len(prefix):] if len(values)==1 and isinstance(values[0],str) and values[0].startswith(prefix) else ""
        if re.fullmatch(r"[A-Za-z0-9_-]{32,200}",token) is None:
            return _response(401,{"code":"session_required"})
        try:
            participant=require_server_participant_context(self.verify_session(token))
            result=self.repository.request_withdrawal(participant=participant)
            if (not isinstance(result,dict) or set(result)!={"account_closed","history_deletion_scheduled"}
                    or result["account_closed"] is not True or type(result["history_deletion_scheduled"]) is not bool):
                raise RuntimeError("withdrawal acceptance unavailable")
        except (PermissionError,ValueError):
            return _response(401,{"code":"session_required"})
        except Exception:
            return _response(503,{"code":"temporarily_unavailable"})
        # Do not reauthenticate after closure: its success deliberately ends
        # account access. Nothing here certifies other zones or backup purge.
        response=_response(202,{"schema_version":policy["version"],**result,"deletion_completed":False})
        # The repository has acknowledged COMMIT. Queuing is best effort and
        # must neither revoke that acceptance nor claim provider completion.
        if self.after_commit is not None:
            try:self.after_commit()
            except Exception:pass
        return response
