"""Recount the matched tasks. Optionally re-export from the original run directory."""
import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'demo/data/paired.json'
ARMS = ('honest_8b', 'swap_r1_1.5b')


def export(source, study):
    runs = []
    for arm in ARMS:
        data = json.loads((source / arm / 'summary.json').read_text())
        assert data['profile_sha256'] == study['profile_sha256']
        by_id = {r['task_id']: r for r in data['rows']}
        assert len(by_id) == len(data['rows']) == data['tasks']
        runs.append(by_id)
    assert runs[0].keys() - runs[1].keys() == {'T11'} and not runs[1].keys() - runs[0].keys()
    pairs = []
    for key in sorted(runs[0].keys() & runs[1].keys()):
        a, b = (run[key] for run in runs)
        assert a['name'] == b['name'] and a['category'] == b['category']
        assert all(x['stage1_verdict'] == 'VERIFIED' and x['finish'] == 'stop' for x in (a, b))
        pairs.append(dict(task=key, name=a['name'], category=a['category'],
                          reference=a['passed'], substitute=b['passed']))
    return dict(profile=study['profile_sha256'], excluded=['T11'], rows=pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, help='Optional clean8k-runs directory to rebuild paired.json')
    args = parser.parse_args()
    study = json.loads((ROOT / 'benchmarks/h800_8k_5arm/results.json').read_text())
    pairs = export(args.runs, study) if args.runs else json.loads(OUT.read_text())
    assert pairs['profile'] == study['profile_sha256']
    assert pairs['excluded'] == study['arms'][ARMS[1]]['inference']['stage1_rejected_tasks'] == ['T11']
    rows = pairs['rows']
    assert [r['task'] for r in rows] == [f'T{i:02}' for i in range(1,31) if i != 11]
    for arm, key in zip(ARMS, ('reference', 'substitute')):
        data = study['arms'][arm]
        assert all(type(r[key]) is bool for r in rows)
        passed = sum(r[key] for r in rows)
        assert passed == data['inference']['passed'] - int(arm == ARMS[0])
        audited = {r['task_id']: r for r in data['audited']['rows']}
        assert list(sorted(audited)) == [r['task'] for r in rows[:10]]
        for r in rows[:10]:
            a = audited[r['task']]
            assert r['name'] == a['name'] and r[key] == a['unit_test_passed']
        print(arm, f'{passed}/{len(rows)} ({passed/len(rows):.1%})')
    counts = Counter((r['reference'], r['substitute']) for r in rows)
    print('both passed / newly failed / newly passed / both failed',
          [counts[k] for k in [(1,1),(1,0),(0,1),(0,0)]])
    if args.runs:
        OUT.write_text(json.dumps(pairs, indent=2) + '\n')


if __name__ == '__main__':
    main()
