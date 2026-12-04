"""Opt-in local synthetic evaluation; never imported by the Lambda path."""
import time
import hashlib
import json
from pathlib import Path
from contextlib import contextmanager
from .local_qwen import LocalQwenTransport
from .recommendation_explanations import SYSTEM, ProviderFailure, validate_request
from .app_bridge import canonical


class LocalExplanationProvider(LocalQwenTransport):
    @contextmanager
    def _inference_slot(self, deadline):
        remaining = self.timeout_seconds if deadline is None else deadline-time.monotonic()
        if remaining <= 0 or not self.lock.acquire(timeout=remaining):
            raise TimeoutError('Local inference admission deadline')
        try:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError('Expired local request')
            yield
        finally:
            self.lock.release()

    def _initialize_model(self, **kwargs):
        super().__init__(**kwargs)

    def __init__(self, *, adapter_path=None, adapter_sha256=None, system=None,
                 temperature=0, top_p=1, top_k=0, seed=20261130, contract=None, **kwargs):
        self._initialize_model(**kwargs)
        # Both fixed Qwen model cards declare im_end and endoftext as EOS.
        # Community MLX snapshots omit generation_config and otherwise stop on
        # im_end alone. Do not trim raw text after generation to hide failures.
        self.tokenizer.add_eos_token('<|endoftext|>')
        self.model_identity['eos_token_ids'] = sorted(self.tokenizer.eos_token_ids)
        if system is None:
            from .recommendation_slots import SYSTEM as SLOT_SYSTEM, CONTRACT
            system = SLOT_SYSTEM if contract == CONTRACT else SYSTEM
        self.system, self.temperature, self.top_p, self.top_k, self.seed = system, temperature, top_p, top_k, seed
        self.contract = contract
        self.adapter_audit = None
        if adapter_path:
            import mlx.core as mx
            from mlx.utils import tree_flatten
            from mlx_lm.tuner.utils import load_adapters
            path = Path(adapter_path)
            actual = hashlib.sha256((path/'adapters.safetensors').read_bytes()).hexdigest()
            if not adapter_sha256 or actual != adapter_sha256:
                raise ValueError("Explicit verified adapter hash required")
            config = json.loads((path/'adapter_config.json').read_text())
            if config.get('fine_tune_type') != 'lora':
                raise ValueError("Only audited MLX LoRA accepted")
            self.model.freeze()
            self.model = load_adapters(self.model, str(path))
            mx.eval(self.model.parameters())
            loaded = dict(tree_flatten(self.model.trainable_parameters()))
            weights = mx.load(str(path/'adapters.safetensors'))
            if set(loaded) != set(weights) or any(loaded[k].shape != w.shape or not bool(mx.array_equal(loaded[k], w).item()) for k,w in weights.items()):
                raise ValueError("Incomplete or different adapter application")
            self.adapter_audit = {'sha256':actual,'config':config,'tensor_shapes':{k:list(w.shape) for k,w in weights.items()},
                                  'all_loaded_tensors_exact':True,'conversion':'none; original MLX runtime and quantized base'}
            self.model_identity.update(adapters_loaded=True,adapter_sha256=actual)
        self.model.eval()
        self.identity = {"model": self.model_identity["repository"], "revision": self.model_identity["revision"],
                         "adapter": adapter_sha256, "transport": "local-mlx-explanation-v1"}
        if contract:
            from ..config_loader import load
            from .app_bridge import digest
            self.identity.update(contract=contract,prompt_version=load('recommendation_explanation_content')['prompt_version'],
                                 content_sha256=digest(load('recommendation_explanation_content')),system_sha256=hashlib.sha256(system.encode()).hexdigest())

    def __call__(self, request):
        from .recommendation_slots import Envelope, receipt, CONTRACT
        if isinstance(request, Envelope):
            if self.contract != CONTRACT or request.packet.get('contract') != CONTRACT:
                raise ProviderFailure('Explicit v2 provider required')
            return receipt(request, self.generate_packet(request.packet, deadline=request.deadline))
        if self.contract == CONTRACT:
            raise ProviderFailure('Legacy request not accepted by v2 provider')
        validate_request(request)
        return self.generate_packet(request)

    def generate_packet(self, request, *, deadline=None):
        import mlx.core as mx
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler
        with self._inference_slot(deadline):
            if self.calls >= self.max_calls:
                raise ProviderFailure("Local inference budget exhausted")
            self.calls += 1
            prompt = self.tokenizer.apply_chat_template([{"role": "system", "content": self.system},
                {"role": "user", "content": canonical(request)}], tokenize=True, add_generation_prompt=True, return_dict=False)
            if len(prompt) > self.max_input_tokens:
                raise ProviderFailure("Input token limit")
            start = time.monotonic()
            self.inference_attempts += 1
            mx.random.seed(self.seed)
            mx.reset_peak_memory()
            stream = stream_generate(self.model, self.tokenizer, prompt=prompt,
                max_tokens=self.max_output_tokens, sampler=make_sampler(temp=self.temperature, top_p=self.top_p, top_k=self.top_k))
            chunks, response = [], None
            try:
                for response in stream:
                    chunks.append(response.text)
                    if time.monotonic()-start > self.timeout_seconds or (deadline is not None and time.monotonic() > deadline):
                        raise TimeoutError("Local cooperative generation limit")
                if getattr(response, 'finish_reason', None) == 'length':
                    raise ProviderFailure("Output token limit")
                return ''.join(chunks)
            finally:
                self.last_run = {"prompt_tokens": len(prompt), "generation_tokens": getattr(response, 'generation_tokens', 0),
                    "elapsed_seconds": round(time.monotonic()-start, 4), "peak_mlx_bytes": mx.get_peak_memory(),
                    "finish_reason": getattr(response, 'finish_reason', None), "external_calls": 0,
                    "raw_response": ''.join(chunks)}
                stream.close()
                mx.clear_cache()
