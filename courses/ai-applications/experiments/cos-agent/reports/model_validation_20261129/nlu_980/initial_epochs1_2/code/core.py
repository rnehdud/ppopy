"""검증된 NF4 로딩·Qwen template·assistant-only loss 함수예요."""
import contextlib,hashlib,json,os
from pathlib import Path
import torch

def sha256(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
    os.replace(tmp,path)

def read_jsonl(path):
    raw=Path(path).read_bytes()
    assert not raw.startswith(b'\xef\xbb\xbf') and b'\r' not in raw,'UTF-8(BOM 없음), LF 파일이 필요해요.'
    return [json.loads(l) for l in raw.decode('utf-8').splitlines() if l.strip()]

def encode(row,tokenizer,max_length):
    # Qwen 네이티브 template에 generation 블록이 없어도 정확한 prefix 경계로 마스킹해요.
    ids=tokenizer.apply_chat_template(row['messages'],tokenize=True,add_generation_prompt=False,return_dict=True)['input_ids']
    prefix=tokenizer.apply_chat_template(row['messages'][:-1],tokenize=True,add_generation_prompt=True,return_dict=True)['input_ids']
    assert ids[:len(prefix)]==prefix,(row['id'],'chat prefix 불일치')
    assert len(prefix)<len(ids)<=max_length,(row['id'],len(ids),'잘라 학습하지 않아요.')
    labels=[-100]*len(prefix)+ids[len(prefix):]
    return {'id':row['id'],'input_ids':ids,'labels':labels,'prefix_length':len(prefix),
            'assistant_tokens':len(ids)-len(prefix)}

def prepare_rows(train,val,tokenizer,cfg,out):
    encoded={r['id']:encode(r,tokenizer,cfg['max_seq_length']) for r in train+val}
    longest=max((encoded[r['id']] for r in train),key=lambda x:len(x['input_ids']))
    write_json(Path(out)/'mask_sample.json',{**longest,
        'supervised_text':tokenizer.decode([v for v in longest['labels'] if v!=-100]),
        'all_prompt_labels_minus_100':all(v==-100 for v in longest['labels'][:longest['prefix_length']])})
    receipt={'train_rows':len(train),'val_rows':len(val),'train_ids':[r['id'] for r in train],
        'val_ids':[r['id'] for r in val],'max_tokens':max(len(v['input_ids']) for v in encoded.values()),
        'truncated_rows':0,'overlapping_groups':0,'overlapping_families':0}
    write_json(Path(out)/'tokenization_and_split.json',receipt)
    print(json.dumps({'mask_row':longest['id'],'masked_prompt_tokens':longest['prefix_length'],
        'assistant_targets':longest['assistant_tokens'],'max_tokens':receipt['max_tokens']}),flush=True)
    return encoded

def choose_dtype(setting='auto'):
    # T4/P100처럼 native BF16이 없는 GPU에서는 FP16 + GradScaler를 사용해요.
    native_bf16=torch.cuda.get_device_capability(0)[0]>=8 and torch.cuda.is_bf16_supported()
    if setting=='bf16':assert native_bf16,'이 GPU는 native BF16을 지원하지 않아요.'
    return torch.bfloat16 if setting=='bf16' or (setting=='auto' and native_bf16) else torch.float16

def load_model(source,cfg,dtype,cache_dir=None,adapter=None):
    from transformers import AutoModelForCausalLM,BitsAndBytesConfig
    from peft import LoraConfig,get_peft_model,prepare_model_for_kbit_training,PeftModel
    local=__import__('pathlib').Path(source).is_dir()
    model=AutoModelForCausalLM.from_pretrained(source,revision=None if local else cfg['model_revision'],
        cache_dir=cache_dir,local_files_only=local,device_map={'':int(os.environ.get('LOCAL_RANK','0'))},dtype=dtype,
        attn_implementation='sdpa',quantization_config=BitsAndBytesConfig(load_in_4bit=True,
        bnb_4bit_quant_type='nf4',bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=dtype))
    model=prepare_model_for_kbit_training(model,use_gradient_checkpointing=True,
        gradient_checkpointing_kwargs={'use_reentrant':False})
    if adapter:model=PeftModel.from_pretrained(model,str(adapter),is_trainable=True)
    else:model=get_peft_model(model,LoraConfig(r=cfg['lora_r'],lora_alpha=cfg['lora_alpha'],
        lora_dropout=cfg['lora_dropout'],target_modules=cfg['target_modules'],bias='none',task_type='CAUSAL_LM'))
    base=model.get_base_model()
    # PEFT의 FP32 준비 후 큰 frozen embedding/head만 compute dtype으로 되돌려 메모리를 절약해요.
    base.model.embed_tokens.to(dtype);base.lm_head.to(dtype);model.config.use_cache=False
    assert all('lora_' in n for n,p in model.named_parameters() if p.requires_grad)
    return model

def autocast(device,dtype):
    return torch.autocast('cuda',dtype=dtype) if device.type=='cuda' else contextlib.nullcontext()

def tensors(item,device):
    ids=torch.tensor([item['input_ids']],device=device)
    return ids,torch.tensor([item['labels']],device=device),torch.ones_like(ids)

def selected_loss(hidden,labels,head,expected_tokens=None):
    # prompt 위치의 거대한 vocab logits만 생략해요. 표준 CE(ignore_index=-100)와 loss/gradient가 같아요.
    targets=labels[:,1:];valid=targets.ne(-100)
    if expected_tokens is None:assert valid.any()
    logits=head(hidden[:,:-1][valid])
    return torch.nn.functional.cross_entropy(logits.float(),targets[valid]),expected_tokens if expected_tokens is not None else int(valid.sum())

def masked_loss(model,item,device):
    # 검증된 입력 tensor를 재사용해 매 epoch의 반복 CPU→GPU 복사·할당을 줄여요.
    ids,labels,attention=item['_cuda_inputs'] if '_cuda_inputs' in item else tensors(item,device)
    base=model.get_base_model()
    hidden=base.model(input_ids=ids,attention_mask=attention,use_cache=False,return_dict=True).last_hidden_state
    return selected_loss(hidden,labels,base.lm_head,item.get('assistant_tokens'))

def memory(device):
    return {'allocated_mib':torch.cuda.max_memory_allocated()/2**20,
            'reserved_mib':torch.cuda.max_memory_reserved()/2**20} if device.type=='cuda' else None
