"""Opt-in v2 local transport; shared by experiment and existing development app."""
import json,time,hashlib
from pathlib import Path
from .local_qwen import LocalQwenTransport
from .qwen_actions import messages,resolve,VERSION
from .app_bridge import digest

class ActionQwenTransport(LocalQwenTransport):
 def __init__(self,model_path=None,*,adapter_path=None,budget=None,phase='app',candidate_seed=0,max_calls=32):
  super().__init__(model_path,max_calls=max_calls)
  self.budget=budget;self.phase=phase;self.candidate_seed=candidate_seed
  if adapter_path:
   from mlx_lm.tuner.utils import load_adapters
   import mlx.core as mx
   self.model=load_adapters(self.model,str(adapter_path));mx.eval(self.model.parameters())
  self.model.eval();self.model_identity.update(prompt_version=VERSION,adapters_loaded=bool(adapter_path),adapter_path=str(adapter_path) if adapter_path else None,adapter_sha256=hashlib.sha256((Path(adapter_path)/'adapters.safetensors').read_bytes()).hexdigest() if adapter_path else None)
 def prompt_messages(self,packet,seed):return messages(packet,seed)
 def generate_choice(self,packet,seed=None):
  if packet.get('data_kind') not in ('synthetic','local_review'):raise ValueError('Local review data only')
  with self.lock:
   if not self.budget and self.calls>=self.max_calls:raise ValueError('Local inference budget exhausted')
   seed=self.candidate_seed if seed is None else seed
   prompt=self.tokenizer.apply_chat_template(self.prompt_messages(packet,seed),tokenize=True,add_generation_prompt=True)
   if len(prompt)>self.max_input_tokens:raise ValueError('Context overflow; no truncation')
   if self.budget:self.budget.charge('generations',self.phase)
   self.calls+=1;self.inference_attempts+=1
   import mlx.core as mx
   from mlx_lm import stream_generate
   from mlx_lm.sample_utils import make_sampler
   mx.reset_peak_memory();start=time.monotonic();chunks=[];response=None
   self.last_run={'prompt_version':self.model_identity['prompt_version'],'packet_hash':digest(packet),'candidate_seed':seed,'prompt_tokens':len(prompt),'status':'started','external_calls':0}
   stream=stream_generate(self.model,self.tokenizer,prompt=prompt,max_tokens=256,sampler=make_sampler(temp=0))
   try:
    for response in stream:
     chunks.append(response.text)
     if time.monotonic()-start>90:raise TimeoutError('Generation timeout')
    self.last_run.update(status='generated',raw_response=''.join(chunks),elapsed_seconds=time.monotonic()-start,peak_mlx_bytes=mx.get_peak_memory(),generation_tokens=getattr(response,'generation_tokens',0),finish_reason=getattr(response,'finish_reason',None))
    if getattr(response,'finish_reason',None)=='length':raise ValueError('Output truncated')
    return json.loads(''.join(chunks))
   except Exception as e:
    self.last_run.update(status='failed',raw_response=''.join(chunks),error=type(e).__name__,elapsed_seconds=time.monotonic()-start,peak_mlx_bytes=mx.get_peak_memory());raise
   finally:stream.close();mx.clear_cache()
 def __call__(self,packet):return resolve(packet,self.generate_choice(packet),self.candidate_seed)
