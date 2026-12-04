"""Build the public iOS web bundle with the structured consultation contract."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import subprocess

FLAGS = {'VITE_APP_MODE': 'app_public_candidate', 'VITE_MEMBER_ROUTINE_AFA': '1',
         'VITE_IPHONE_TEST_MODE': 'false', 'VITE_PUBLIC_INGREDIENT_DISCLOSURE': 'true'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frontend', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    frontend, output = args.frontend.resolve(), args.output.resolve()
    if not (frontend / 'src/MemberAgentPanel.tsx').is_file() or output.exists():
        parser.error('A reviewed frontend and a new output directory are required')
    env = {**os.environ, **FLAGS}
    subprocess.run(['npx', 'tsc', '-b'], cwd=frontend, env=env, check=True)
    subprocess.run(['npx', 'vite', 'build', '--outDir', str(output)], cwd=frontend, env=env, check=True)
    html = (output / 'index.html').read_text()
    assets = re.findall(r'src="([^\"]+\.js)"', html)
    js = '\n'.join((output / asset.lstrip('/')).read_text() for asset in assets)
    if 'command:"start_afa"' not in js or 'command:"agent_turn"' not in js:
        raise RuntimeError('Built bundle does not contain the AFA/agent connection')
    evidence = {'flags': FLAGS, 'files': {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
                                       for p in sorted(output.rglob('*')) if p.is_file()}}
    output.with_suffix('.build.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
