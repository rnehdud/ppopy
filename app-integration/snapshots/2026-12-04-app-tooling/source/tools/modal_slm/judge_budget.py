"""Local reservation ledger within the authorized overall US$30 budget."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import math
from pathlib import Path
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
CONFIG=json.loads((HERE/'judge_config.json').read_text())
PATH=ROOT/'docs/launch_evidence/ledger/P3-A05-modal-judge-20261203/call-budget.json'

def policy_settings(policy_path=None):
    if policy_path is None:
        return PATH,CONFIG['total_judge_reservation_usd'],CONFIG['max_gpu_calls'],CONFIG['cpu_cache_reservation_usd'],None
    source=Path(policy_path);raw=source.read_bytes();policy=json.loads(raw)
    if policy.get('schema')!='ppopy-evaluation-budget-v1':raise ValueError('Unknown budget policy')
    amounts=[policy[k] for k in ('historical_upper_usd','phase_ceiling_usd','other_reserved_usd','unsettled_reserve_usd')]
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in amounts):raise ValueError('Invalid budget amount')
    prior=policy['observed_prior_usage_usd']
    if type(prior) not in (int,float) or not math.isfinite(prior) or prior<0:raise ValueError('Invalid observed usage')
    if policy['total_cap_usd']!=30 or sum(amounts)>30:raise ValueError('Overall research budget exceeds $30')
    if policy['unsettled_reserve_usd']<6 or policy['historical_upper_usd']<policy['observed_prior_usage_usd']:raise ValueError('Historical spend or unsettled margin omitted')
    if not 0<policy['max_gpu_calls']<=10 or not 0<=policy['cpu_reserve_usd']<policy['phase_ceiling_usd']:raise ValueError('Invalid phase limits')
    if policy['per_gpu_call_usd']!=CONFIG['per_gpu_call_reservation_usd']:raise ValueError('Per-call reservation cannot be reduced')
    target=ROOT/policy['ledger_path']
    if not target.resolve().is_relative_to(ROOT/'docs/launch_evidence/ledger'):raise ValueError('Budget ledger must be retained in evidence')
    return target,policy['phase_ceiling_usd'],policy['max_gpu_calls'],policy['cpu_reserve_usd'],sha256(raw).hexdigest()


@contextmanager
def locked(policy_path=None):
    path,ceiling,limit,cpu,pin=policy_settings(policy_path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix('.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads(path.read_text()) if path.exists() else {'ceiling_usd':ceiling,'cpu_cache_reserved_usd':cpu,'calls':[]}
        if pin:
            if state.get('policy_sha256',pin)!=pin or state['ceiling_usd']!=ceiling:raise ValueError('Budget policy changed; preserve the original phase ledger')
            state['policy_sha256']=pin
        yield state
        temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(state,indent=2)+'\n');temporary.replace(path)

def reserve(job_id, input_sha256, *, policy_path=None):
    _,_,limit,_,_=policy_settings(policy_path)
    with locked(policy_path) as state:
        # Completed calls retain their maximum reservation until billing settles.
        if len(state['calls'])>=limit:raise RuntimeError('Judge GPU call limit reached')
        amount=CONFIG['per_gpu_call_reservation_usd']
        if sum(c['reserved_usd'] for c in state['calls'])+state['cpu_cache_reserved_usd']+amount>state['ceiling_usd']:
            raise RuntimeError('Judge budget exhausted')
        ordinal=len(state['calls'])+1
        state['calls'].append({'ordinal':ordinal,'job_id':job_id,'input_sha256':input_sha256,'reserved_usd':amount,
                               'status':'reserved','created_unix':time.time()})
        return ordinal

def finish(ordinal,status,result=None, *, policy_path=None):
    with locked(policy_path) as state:
        entry=next(c for c in state['calls'] if c['ordinal']==ordinal)
        entry.update(status=status,finished_unix=time.time())
        if result and result.get('elapsed_seconds') is not None:
            ceiling=(result['elapsed_seconds']+CONFIG['startup_timeout_seconds']+CONFIG['completion_cost_margin_seconds'])*CONFIG['resource_usd_per_second_upper']
            entry['original_reservation_usd']=entry['reserved_usd']
            entry['reserved_usd']=min(entry['reserved_usd'],round(ceiling,6))
            entry['reservation_basis']='Measured function duration plus full startup limit and 60 second margin; not settled billing'
