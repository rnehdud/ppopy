"""One explicitly verified alternative, local experimental loading only."""
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider


class AlternativeProvider(LocalExplanationProvider):
    def __init__(self, *, manifest, **kwargs):
        self.alternative=json.loads(Path(manifest).read_text())
        if kwargs.get('adapter_path'):raise ValueError('No cross-base adapters')
        super().__init__(**kwargs)

    def _initialize_model(self, *, max_calls, max_output_tokens, timeout_seconds, max_input_tokens=12288):
        if not 0<max_calls<=100 or not 128<=max_output_tokens<=1200 or not 0<timeout_seconds<=120:
            raise ValueError('Invalid experimental budget')
        a=self.alternative;self.path=Path(a['path'])
        if a['repository']!='mlx-community/Qwen2.5-7B-Instruct-4bit':raise ValueError('Only reviewed alternative')
        for name,expected in a['file_sha256'].items():
            h=hashlib.sha256()
            with (self.path/name).open('rb') as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
            if h.hexdigest()!=expected:raise ValueError('Alternative artifact mismatch')
        cfg=json.loads((self.path/'config.json').read_text())
        if cfg['model_type']!='qwen2' or cfg['quantization']['bits']!=4:raise ValueError('Unexpected alternative architecture')
        os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
        import mlx.core as mx
        from mlx_lm import load
        mx.set_memory_limit(12*1024**3);mx.set_cache_limit(1024**3)
        started=time.monotonic()
        self.model,self.tokenizer=load(str(self.path),tokenizer_config={'local_files_only':True,'trust_remote_code':False})
        mx.eval(self.model.parameters());self.load_seconds=time.monotonic()-started
        self.model_identity={k:a[k] for k in ('repository','revision')}
        self.model_identity.update(weights_sha256=a['file_sha256']['model.safetensors'],quantization_bits=4,adapters_loaded=False)
        self.max_calls=max_calls;self.max_input_tokens=max_input_tokens;self.max_output_tokens=max_output_tokens
        self.timeout_seconds=timeout_seconds;self.calls=0;self.inference_attempts=0;self.network_attempts=0
        self.lock=threading.Lock();self.last_run=None
