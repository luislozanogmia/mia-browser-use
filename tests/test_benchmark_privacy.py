"""Public benchmark reports must contain measurements, not browser identities."""
import json
import re
from types import SimpleNamespace

import pytest

from benchmarks import changes_reads as bench


def test_committed_reports_are_anonymous():
    def check(value):
        if isinstance(value, dict):
            for key, item in value.items():
                assert not key.endswith('_id')
                assert key not in {'tab_group', 'sha256', 'response_hash', 'before', 'after'}
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)

    for path in bench.OUT.glob('*.json'):
        check(json.loads(path.read_text()))
    for path in [bench.ROOT / 'CHANGES_READS.md', *bench.OUT.parent.glob('*.md'), *bench.OUT.glob('*.json')]:
        assert not re.search(r'/(?:Users|home)/[^/\s]+/|[A-Za-z]:[\\/]Users[\\/]', path.read_text())


def test_live_metrics_exclude_identifiers_and_response_fingerprints(tmp_path, monkeypatch):
    (tmp_path / 'run_mia.py').write_text("NAMES=['sample']\nEXPECTED=['sample']\n")
    attempts = 0

    def run(argv, **kwargs):
        nonlocal attempts
        args = json.loads(argv[-1])
        if argv[2] == 'ghost_tab_list':
            result = {'tabs': [{'id': 938471, 'windowId': 938472, 'active': True}]}
        elif not attempts:
            attempts += 1
            return SimpleNamespace(returncode=1, stderr='private-marker PAGE_LOADING: busy', stdout='')
        elif args['mode'] == 'changes':
            result = {'status': 'reset', 'version': 1, 'baseline_id': 'private-marker',
                      'additions': [{'id': 'private-marker', 'text': 'sample Tuesday 4:43 PM'}]}
        else:
            result = {'content': 'sample Tuesday 4:43 PM private-marker'}
        return SimpleNamespace(returncode=0, stdout=json.dumps({'result': result}))

    monkeypatch.setattr(bench.subprocess, 'run', run)
    monkeypatch.setattr(bench.time, 'sleep', lambda _: None)
    rows, setup = bench.live(SimpleNamespace(encode=str.encode), 938471, tmp_path)
    assert len(rows) == 30 and all(row['correct'] for row in rows)
    assert setup['setup_errors'] == ['PAGE_LOADING']
    assert all('sha256' not in row for row in rows)
    assert not re.search(r'private-marker|93847[12]|[a-f0-9]{64}', json.dumps([rows, setup]))


def test_historical_metrics_exclude_unknown_labels_and_ids():
    prior = {'mia': {'reads': 15, 'tab_id': 938471, 'passed': 'private-marker'},
             'private-marker': {'reads': 1}}
    assert bench.historical_metrics(prior) == {'mia': {'reads': 15}}


def test_failed_command_does_not_echo_browser_details(tmp_path, monkeypatch):
    (tmp_path / 'run_mia.py').write_text("NAMES=[]\nEXPECTED=[]\n")
    failure = SimpleNamespace(returncode=1, stderr='private-marker', stdout='')
    monkeypatch.setattr(bench.subprocess, 'run', lambda *a, **kw: failure)
    with pytest.raises(RuntimeError, match='^BENCHMARK_COMMAND_FAILED$'):
        bench.live(None, 938471, tmp_path)
