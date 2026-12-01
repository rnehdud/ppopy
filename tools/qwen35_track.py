"""Import completed local SLM experiments into the existing MLflow recorder."""
import argparse
import json
import sys

from tools.qwen35_experiment import ROOT, AGENT, write, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('names', nargs='+')
    args = parser.parse_args()
    sys.path.insert(0, str(AGENT))
    from beauty_agent.afa.tracking import LocalTracker
    tracker = LocalTracker()
    records = []
    for name in args.names:
        path = ROOT / 'outputs/qwen35' / name
        summary = json.loads((path / 'summary.json').read_text())
        manifest = json.loads((path / 'manifest.json').read_text())
        sources = [path / 'manifest.json', path / 'summary.json']
        metrics = {k: v for k, v in summary.items() if isinstance(v, (float, int)) and not isinstance(v, bool)}
        curves = []
        if (path / 'loss.jsonl').exists():
            sources.append(path / 'loss.jsonl')
            for line in sources[-1].read_text().splitlines():
                r = json.loads(line)
                curves.append((r['step'], {k: r[k] for k in ['loss', 'gradient_norm', 'seconds', 'peak_memory_bytes']}))
        if (path / 'outputs.jsonl').exists():
            sources.append(path / 'outputs.jsonl')
            rows = [json.loads(line) for line in sources[-1].read_text().splitlines()]
            metrics['guardrail_passed_not_semantic_score'] = sum(r['guardrail']['passed'] for r in rows)
            metrics['peak_memory_gb'] = max(r['peak_memory_gb'] for r in rows)
        run_id = tracker.publish('SLM-Qwen35-9B', name, metrics=metrics,
            params={'model': 'mlx-community/Qwen3.5-9B-MLX-4bit',
                    'split': manifest.get('split', 'train'), 'manifest_sha256': sha(path / 'manifest.json')},
            sources=sources, curves=curves, tags={'semantic_review': 'provisional_ai_or_pending',
                'clinical_evaluation': 'false', 'new_generations_during_import': '0'})
        records.append({'name': name, 'run_id': run_id})
    write(ROOT / 'outputs/qwen35/mlflow-import.json', {'tracking_uri': tracker.uri, 'runs': records,
          'new_learning_during_import': False})
    print(json.dumps(records))


if __name__ == '__main__':
    main()
