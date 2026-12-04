"""Run shared KB semantics from public files; authenticated adapters require the private host."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
SMOKE = "from skin_engine.kb_preview.engine import PreviewEngine,RUNTIME,LEGACY_KB\nfrom skin_engine.kb_preview.audit import request\nfrom skin_engine.kb_preview.acceptance_reconciliation import run\nengine=PreviewEngine()\nassert engine.kb['metadata']['version']=='0.6.2-draft'\nassert engine.sha==RUNTIME['seed_sha256']\nassert len(engine.cards)==60\nassert PreviewEngine(LEGACY_KB).kb['metadata']['version']=='0.6.0-draft'\nfor seconds in [20,60,180,300]:\n    out=engine.evaluate(request({'dose.contact_time':{'phase':'before_rinsing','seconds':seconds},'product.type':'ordinary_rinse_off_cleanser','product.instructions':'no_special_duration'},['B-C03']))\n    assert out['results'][0]['comparison_status']=='unknown'\n    assert [q['field'] for q in out['questions']]==['method.cleanser_contact_mode']\nr=run();assert r['passed']==r['total']==5\nprint('KB 0.6.2: 60 cards; explicit historical 0.6; time-only changes withheld; current-policy cases 5/5')\n"
if __name__ == '__main__':
    with TemporaryDirectory(prefix='ppopy-final-public-') as directory:
        output=Path(directory)/'source'
        subprocess.run([sys.executable,str(ROOT/'tools/materialize_final_app.py'),'--output',str(output)],check=True)
        result=subprocess.run([sys.executable,'-I','-c',"import sys;sys.path.insert(0,sys.argv[1]);"+SMOKE,str(output)],cwd=directory,capture_output=True,text=True)
        print(result.stdout,end='')
        if result.returncode:
            print(result.stderr,file=sys.stderr,end='')
            raise SystemExit(result.returncode)
