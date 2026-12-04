"""Public context binding for the shared explicit consent transaction protocol."""
from .app_history_consent_route import _AppHistoryConsentRoute
from .app_public_runtime_context import require_public_runtime_context
from .config_loader import load


class AppPublicHistoryConsentRoute(_AppHistoryConsentRoute):
    def __init__(self,*,context,**kwargs):
        require_public_runtime_context(context,"member_read")
        if kwargs["lifecycle"].history_notice_version!=load("app_history_consent")["notice"]["version"]:
            raise ValueError("exact public history notice required")
        self.context=context
        super().__init__(**kwargs)

    def available(self):
        try:
            require_public_runtime_context(self.context,"member_read")
            return self.lifecycle.history_notice_version==load("app_history_consent")["notice"]["version"]
        except Exception:return False

    def grant_allowed(self):
        return self.available()

    def new_grant_allowed(self):
        try:require_public_runtime_context(self.context,"history_grant");return True
        except Exception:return False
