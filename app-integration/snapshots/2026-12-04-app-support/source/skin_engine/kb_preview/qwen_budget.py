"""Persistent, fail-closed local experiment budget; never used by production."""
import json,time,os,fcntl,shutil,subprocess,re
from pathlib import Path
from contextlib import contextmanager

LIMITS=dict(window_seconds=28800,training_seconds=10800,generations=300,updates=256,configurations=2,checkpoints=4,output_bytes=4*1024**3,min_free_bytes=15*1024**3,mlx_bytes=14*1024**3,final_reserve=60)
class Budget:
 def __init__(self,path,output_root,limits=None):
  self.limits=dict(LIMITS if limits is None else limits)
  self.path=Path(path);self.root=Path(output_root);self.path.parent.mkdir(parents=True,exist_ok=True);self.root.mkdir(parents=True,exist_ok=True)
  if not self.path.exists():self._save(dict(started=time.time(),limits=self.limits,generations=0,updates=0,updates_ack=0,training_seconds=0,active_training=None,configurations=[],checkpoints=[],phases={},events=[]))
 def _save(self,s):
  p=self.path.with_suffix('.tmp');p.write_text(json.dumps(s,ensure_ascii=False,indent=2));os.replace(p,self.path)
 @contextmanager
 def state(self):
  with self.path.with_suffix('.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX);s=json.loads(self.path.read_text())
   try:yield s
   finally:self._save(s)
 def check(self,s):
  if s['limits']!=self.limits:raise RuntimeError('Budget limits changed')
  now=time.time()
  if now-s['started']>=self.limits['window_seconds']:raise RuntimeError('Experiment window exhausted')
  training=s['training_seconds']+(now-s['active_training'] if s['active_training'] else 0)
  if training>=self.limits['training_seconds']:raise RuntimeError('Training duration exhausted')
  if shutil.disk_usage(self.root).free<self.limits['min_free_bytes']:raise RuntimeError('Disk free below 15GiB')
  used=sum(p.stat().st_size for p in self.root.rglob('*') if p.is_file())
  evidence=sum(p.stat().st_size for p in self.path.parent.rglob('*') if p.is_file())
  if used+evidence>=self.limits['output_bytes']:raise RuntimeError('Experiment output budget exhausted')
 def charge(self,kind,phase):
  with self.state() as s:
   self.check(s);cap=self.limits[kind]
   if kind=='generations' and phase not in ('holdout','app','permutation'):cap-=self.limits['final_reserve']
   if s[kind]>=cap:raise RuntimeError(kind+' budget exhausted')
   s[kind]+=1;s['events'].append({'at':time.time(),'kind':kind,'phase':phase,'count':s[kind]})
 def ack_update(self):
  with self.state() as s:s['updates_ack']+=1
 def phase(self,name,status,detail=None):
  with self.state() as s:s['phases'][name]={'status':status,'at':time.time(),'detail':detail}
 @contextmanager
 def workload(self):
  with self.path.with_suffix('.model-lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   with self.state() as s:self.check(s)
   yield
 @contextmanager
 def training(self,name):
  with self.state() as s:
   self.check(s)
   if s['active_training']:raise RuntimeError('Unreconciled prior training process')
   if name in s['configurations'] or len(s['configurations'])>=self.limits['configurations']:raise RuntimeError('Training configuration already run or exhausted')
   s['configurations'].append(name);s['active_training']=time.time()
  try:yield
  finally:
   with self.state() as s:s['training_seconds']+=time.time()-s['active_training'];s['active_training']=None
 def checkpoint(self,path):
  with self.state() as s:
   self.check(s)
   if len(s['checkpoints'])>=self.limits['checkpoints'] or str(path) in s['checkpoints']:raise RuntimeError('Checkpoint limit/overwrite')
   s['checkpoints'].append(str(path))

class ResourceMonitor:
 """Observe OS pressure and ongoing paging, not historical swap allocation."""
 def __init__(self):self.previous=None;self.growth=0
 def sample(self):
  pressure=subprocess.check_output(['memory_pressure','-Q'],text=True)
  free=int(re.search(r'free percentage: (\d+)%',pressure).group(1))
  vm=subprocess.check_output(['vm_stat'],text=True)
  outs=int(re.search(r'Swapouts:\s+(\d+)',vm).group(1));page=int(re.search(r'page size of (\d+)',vm).group(1))
  delta=0 if self.previous is None else max(0,outs-self.previous)*page;self.previous=outs
  self.growth=self.growth+1 if delta>64*1024**2 else 0
  row={'at':time.time(),'os_free_percent':free,'swapout_delta_bytes':delta,'sustained_intervals':self.growth,'swap_usage':subprocess.check_output(['sysctl','vm.swapusage'],text=True).strip()}
  if free<10 or self.growth>=3:raise RuntimeError('OS memory pressure or sustained paging: '+json.dumps(row))
  return row
