"""Activate only a frozen judge that passed its stored calibration outputs."""
import argparse
import json
from pathlib import Path
import modal
from .judge import CONFIG

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,action='append',required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists():raise ValueError('Preserve prior qualification report')
    controls=[json.loads(line) for line in Path(CONFIG['controls_file']).open()]
    outputs=[r for path in args.results for r in json.loads(path.read_text())['results']]
    result=modal.Function.from_name(CONFIG['app_name'],'qualify').remote(controls,outputs)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
