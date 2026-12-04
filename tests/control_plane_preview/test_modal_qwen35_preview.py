"""Verify modal_qwen35_preview.py pins PPO-50 compatible 9B QLoRA/Base versions and routes."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import pytest
import sys

ROOT = Path(__file__).resolve().parents[2]
MODAL_PREVIEW = ROOT / "courses/ai-applications/experiments/cos-agent/deploy/modal_qwen35_preview.py"


@pytest.mark.parametrize('raw',['0','-1','1.01','nan','inf','bad'])
def test_invalid_lora_scale(raw):
    import math
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='parse_lora_scale')
    ns={'math':math}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),str(MODAL_PREVIEW),'exec'),ns)
    with pytest.raises(ValueError): ns['parse_lora_scale'](raw)


def test_scaled_merge_bypasses_full_strength_export_and_separates_receipts(tmp_path,monkeypatch):
    from types import SimpleNamespace
    adapter=tmp_path/'checkpoint-280';adapter.mkdir()
    (adapter/'adapter_config.json').write_text(json.dumps({'base_model_name_or_path':'Qwen/Qwen3.5-9B'}))
    (adapter/'adapter_model.safetensors').write_bytes(b'immutable synthetic adapter')
    original=(adapter/'adapter_model.safetensors').read_bytes()
    monkeypatch.setenv('PPOPY_QWEN35_EPOCH1_CHECKPOINT',str(adapter))
    class Model:
        def __init__(self): self.scaling={'default':2.0}
        def modules(self): return [SimpleNamespace(scaling=0.125), self]
        def merge_and_unload(self,**kw):
            assert kw=={'safe_merge':True}
            return self
        def save_pretrained(self,target,**kw): pass
    models=[]
    def load(*a,**kw):
        m=Model();models.append(m);return m
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(bfloat16='bf16'))
    monkeypatch.setitem(sys.modules,'peft',SimpleNamespace(PeftModel=SimpleNamespace(from_pretrained=load)))
    monkeypatch.setitem(sys.modules,'transformers',SimpleNamespace(
        AutoModelForImageTextToText=SimpleNamespace(from_pretrained=lambda *a,**kw:object()),
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *a,**kw:SimpleNamespace(save_pretrained=lambda p:None))))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='merge_epoch1_checkpoint')
    def path(p):
        if p=='/qlora-outputs/qwen35-9b-v4-subset5000/epoch1_merged_bf16':
            raise AssertionError('Must not inspect full strength export')
        return tmp_path/p.lstrip('/') if str(p).startswith('/hf-cache') else Path(p)
    ns={'Path':path,'json':json,'os':__import__('os'),'MODEL':'Qwen/Qwen3.5-9B',
        'REVISION':'pinned','EPOCH1_ADAPTER_SHA256':'test','hf_cache':SimpleNamespace(commit=lambda:None)}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),str(MODAL_PREVIEW),'exec'),ns)
    targets=[]
    for scale in (0.6,0.7):
        ns['LORA_SCALE']=scale
        target=ns['merge_epoch1_checkpoint']();targets.append(target)
        assert models[-1].scaling['default']==2.0*scale
        assert json.loads((Path(target)/'ppopy_merge_receipt.json').read_text())['lora_scale']==scale
    assert targets[0]!=targets[1]
    assert (adapter/'adapter_model.safetensors').read_bytes()==original


@pytest.mark.parametrize('variant',['base','epoch1'])
def test_split_app_names_are_distinct_and_variant_validated(variant):
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    assignment=next(n for n in tree.body if isinstance(n,ast.Assign)
                    and any(isinstance(t,ast.Name) and t.id=='APP_NAME' for t in n.targets))
    namespace={'SERVING_VARIANT':variant}
    exec(compile(ast.Module(body=[assignment],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    assert namespace['APP_NAME']=='ppopy-qwen35-preview-'+variant


def test_rpc_prompt_preserves_current_context_contract_and_rejects_legacy_kb():
    sys.path.insert(0,str(ROOT/'courses/ai-applications/experiments/cos-agent'))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_build_prompt_messages')
    namespace={}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    payload={'mode':'hold','user_context':{'context_as_of':'2026-12-03T00:30:00+09:00',
               'previous_reports':[{'recorded_at':'2026-12-01T15:30:00Z','value':'gentle'}]}}
    request,messages=namespace['_build_prompt_messages'](payload,daily_mode=False)
    assert request.user_context is not None
    assert json.loads(messages[1]['content'])['user_context']['previous_reports'][0]['days_ago']==1
    for key in ('kb_card_context','afa_plan','kb_judgments'):
        with pytest.raises(ValueError):namespace['_build_prompt_messages']({**payload,key:{}},daily_mode=False)


def test_ppo51_http_server_pins_merged_epoch1_and_thinking_off():
    source=MODAL_PREVIEW.read_text(encoding='utf-8')
    tree=ast.parse(source)
    for required in ('vllm==0.18.0','nvidia/cuda:12.8.1-devel-ubuntu24.04',
                     'flashinfer-cubin==0.6.6','torch==2.10.0','transformers==4.57.6',
                     'checkpoint-280','safe_merge=True',
                     "PPOPY_VLLM_SCALEDOWN_SECONDS', '60'",'min_containers=MIN_CONTAINERS',
                     'TRITON_CACHE_DIR','VLLM_CACHE_ROOT','TORCHINDUCTOR_CACHE_DIR',
                     "'/compile-cache':compile_cache",'resolve_http_model()'):
        assert required in source
    command=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='vllm_command')
    namespace={'json':__import__('json'),'VLLM_SERVED_MODEL':'test-model','MAX_MODEL_LEN':16384}
    exec(compile(ast.Module(body=[command],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    args=namespace['vllm_command']('/merged','test-key')
    assert args[:3]==['vllm','serve','/merged']
    assert args[args.index('--dtype')+1]=='bfloat16'
    assert args[args.index('--max-model-len')+1]=='16384'
    assert __import__('json').loads(args[args.index('--default-chat-template-kwargs')+1])=={'enable_thinking':False}
    assert __import__('json').loads(args[args.index('--override-generation-config')+1])=={'temperature':0.0}


def test_base_http_resolver_never_loads_or_merges_adapter(tmp_path,monkeypatch):
    from types import SimpleNamespace
    revision='c202236235762e1c871ad0ccb60c8ee5ba337b9a'
    snapshot=tmp_path/revision;snapshot.mkdir()
    calls=[]
    monkeypatch.setitem(sys.modules,'huggingface_hub',SimpleNamespace(
        snapshot_download=lambda model,**kw: calls.append((model,kw)) or str(snapshot)))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='resolve_http_model')
    def forbidden(): raise AssertionError('Adapter merge must not run in base mode')
    namespace={'SERVING_VARIANT':'base','MODEL':'Qwen/Qwen3.5-9B','REVISION':revision,
               'Path':Path,'merge_epoch1_checkpoint':forbidden,'hf_cache':SimpleNamespace(commit=lambda:None)}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    assert namespace['resolve_http_model']()==str(snapshot)
    assert calls[0][1]['revision']==revision
    (snapshot/'adapter_config.json').write_text('{}')
    with pytest.raises(ValueError):namespace['resolve_http_model']()


def test_merged_epoch1_command_does_not_use_unsupported_dynamic_lora():
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='vllm_command')
    namespace={'json':json,'VLLM_SERVED_MODEL':'epoch1-checkpoint-280','MAX_MODEL_LEN':16384}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    args=namespace['vllm_command']('/merged-epoch1','test-key')
    assert args[2]=='/merged-epoch1' and args[args.index('--served-model-name')+1]=='epoch1-checkpoint-280'
    assert '--enable-lora' not in args and '--lora-modules' not in args


def test_epoch1_lora_checksum_is_required(tmp_path,monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    subfolder='epoch1_adapter';adapter=tmp_path/subfolder;adapter.mkdir()
    (adapter/'adapter_config.json').write_text(json.dumps({
        'base_model_name_or_path':'Qwen/Qwen3.5-9B','r':16,'lora_alpha':32,'peft_type':'LORA'}))
    (adapter/'adapter_model.safetensors').write_bytes(b'synthetic-test-weights')
    calls=[]
    monkeypatch.setitem(sys.modules,'huggingface_hub',SimpleNamespace(
        snapshot_download=lambda repo,**kw:calls.append(kw) or str(tmp_path)))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='resolve_epoch1_lora')
    namespace={'LORA_SCALE':1.0,'Path':Path,'json':json,'MODEL':'Qwen/Qwen3.5-9B','DEFAULT_ADAPTER_REPO':'synthetic',
        'DEFAULT_ADAPTER_SUBFOLDER':subfolder,'EPOCH1_HF_REVISION':'pinned-revision',
        'EPOCH1_ADAPTER_SHA256':sha256(b'synthetic-test-weights').hexdigest(),
        'hf_cache':SimpleNamespace(commit=lambda:None)}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    assert namespace['resolve_epoch1_lora']()==str(adapter)
    assert calls[0]['revision']=='pinned-revision'
    (adapter/'adapter_model.safetensors').write_bytes(b'wrong-checkpoint')
    with pytest.raises(ValueError):namespace['resolve_epoch1_lora']()


def test_prepared_unsharded_epoch1_export_uses_pinned_receipt(tmp_path):
    identity={'base':'Qwen/Qwen3.5-9B','revision':'base-rev','checkpoint':'checkpoint-280',
              'adapter_sha256':'pinned-adapter-sha','dtype':'bfloat16'}
    (tmp_path/'ppopy_merge_receipt.json').write_text(json.dumps(identity))
    (tmp_path/'config.json').write_text(json.dumps({'model_type':'qwen3_5','dtype':'bfloat16'}))
    for name in ('model.safetensors','tokenizer.json','chat_template.jinja'):
        (tmp_path/name).write_bytes(b'synthetic-test-artifact')
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='merge_epoch1_checkpoint')
    namespace={'LORA_SCALE':1.0,'Path':lambda p:tmp_path if p=='/hf-cache/ppopy-epoch1-bf16' else Path(p),
        'json':json,'MODEL':'Qwen/Qwen3.5-9B','REVISION':'base-rev',
        'EPOCH1_ADAPTER_SHA256':'pinned-adapter-sha'}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    assert namespace['merge_epoch1_checkpoint']()==str(tmp_path)
    (tmp_path/'ppopy_merge_receipt.json').write_text(json.dumps({**identity,'checkpoint':'checkpoint-564'}))
    with pytest.raises(ValueError):namespace['merge_epoch1_checkpoint']()


def test_compile_cache_commits_after_readiness_without_waiting_a_minute(monkeypatch):
    from types import SimpleNamespace
    from contextlib import nullcontext
    import time
    import urllib.request
    polls=iter([None,0]);commits=[];sleeps=[]
    monkeypatch.setattr(urllib.request,'urlopen',lambda *a,**kw:nullcontext(SimpleNamespace(status=200)))
    monkeypatch.setattr(time,'sleep',lambda seconds:sleeps.append(seconds))
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='persist_compile_cache')
    namespace={'compile_cache':SimpleNamespace(commit=lambda:commits.append(True))}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    namespace['persist_compile_cache'](SimpleNamespace(poll=lambda:next(polls)))
    assert commits==[True] and sleeps==[60]


@pytest.mark.parametrize('corruption',[None,'revision','missing_shard','path_escape'])
def test_existing_epoch1_export_is_checked_without_loading_torch(tmp_path,corruption):
    exported=tmp_path/'epoch1_merged_bf16';exported.mkdir()
    (exported/'config.json').write_text(json.dumps({'model_type':'qwen3_5','dtype':'bfloat16'}))
    (tmp_path/'training_summary.json').write_text(json.dumps({'base_model':'Qwen/Qwen3.5-9B',
        'model_revision':'wrong' if corruption=='revision' else 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'}))
    shard='../escape.safetensors' if corruption=='path_escape' else 'model.safetensors'
    (exported/'model.safetensors.index.json').write_text(json.dumps({'weight_map':{'weight':shard}}))
    for filename in ('tokenizer.json','chat_template.jinja','model.safetensors'):
        if filename=='model.safetensors' and corruption=='missing_shard':continue
        (exported/filename).write_bytes(b'synthetic test artifact')
    tree=ast.parse(MODAL_PREVIEW.read_text(encoding='utf-8'))
    resolver=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='merge_epoch1_checkpoint')
    namespace={'LORA_SCALE':1.0,'Path':lambda p:exported if p.startswith('/qlora-outputs/') else Path(p),
               'json':json,'MODEL':'Qwen/Qwen3.5-9B','REVISION':'c202236235762e1c871ad0ccb60c8ee5ba337b9a'}
    exec(compile(ast.Module(body=[resolver],type_ignores=[]),str(MODAL_PREVIEW),'exec'),namespace)
    if corruption:
        with pytest.raises(ValueError):namespace['merge_epoch1_checkpoint']()
    else:assert namespace['merge_epoch1_checkpoint']()==str(exported)


def test_modal_qwen35_preview_pins_ppo50_versions_and_dual_routes():
    source = MODAL_PREVIEW.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"load", "_infer", "generate", "generate_solution", "generate_daily", "health", "main"} <= fn_names

    for required in (
        'REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"',
        "transformers==5.17.0",
        "peft==0.22.0",
        "accelerate==1.16.0",
        "bitsandbytes==0.50.2",
        "flash-linear-attention==0.6.0",
        "triton==3.7.1",
        "enable_thinking=False",
        "disable_adapter()",
        "daily_slm_client=",
    ):
        assert required in source, f"Missing required pin/config: {required}"
