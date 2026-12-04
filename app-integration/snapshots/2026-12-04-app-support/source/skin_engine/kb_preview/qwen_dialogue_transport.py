"""Opt-in v3 transport; base and adapter use the same prompt and generation settings."""
from .qwen_action_transport import ActionQwenTransport
from .dialogue import messages,VERSION
class DialogueQwenTransport(ActionQwenTransport):
 def __init__(self,*args,**kwargs):
  super().__init__(*args,**kwargs);self.model_identity['prompt_version']=VERSION
 def prompt_messages(self,packet,seed):return messages(packet,seed)
 def __call__(self,packet):raise ValueError('Use staged dialogue, not legacy answer/action packet')
