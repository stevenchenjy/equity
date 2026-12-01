"""Read the registered earnings-survival v1 ledger with its original offline validator."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

COMMIT = '27cf18aecb887901b6ba6e31bc3929f26d28a364'
IMPLEMENTATION = '35f21251722176aefc5a88920df768e5ae0df7cbe423eb722934fa8502510b7d'
POLICY = 'a7ba3172f89a1da3a0f752282399f3cd0af50df88d205aebca147da330e41fe4'
SCRIPTS = Path('09_scripts/equity_research')
POLICIES = ['01_policies/earnings_survival.json', '01_policies/swing_runtime_v3.json',
            '01_policies/equity_display_names.json']


def _extract_reader(snapshot):
    # Only tracked files of the reviewed, full Git object ID can become executable.
    archive = subprocess.check_output(
        ['git', '--no-replace-objects', 'archive', COMMIT, f':(glob){SCRIPTS}/*.py', *POLICIES],
        cwd=Path(__file__).resolve().parents[2], stderr=subprocess.DEVNULL, timeout=30)
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        for member in bundle.getmembers():
            path = Path(member.name)
            if member.isdir():
                continue
            if not member.isfile() or not (member.name in POLICIES or
                                            (path.parent == SCRIPTS and path.suffix == '.py')):
                raise ValueError('survival_historical_snapshot_invalid')
            destination = snapshot / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(bundle.extractfile(member).read())


def _verify_copy(snapshot, root, checked_at):
    # Executed in an isolated process. All study imports resolve inside the pinned snapshot.
    sys.path.insert(0, str(snapshot / SCRIPTS))
    import earnings_survival as engine

    implementation, dependencies = engine._implementation(snapshot)
    if implementation != IMPLEMENTATION or hashlib.sha256((snapshot / engine.POLICY).read_bytes()).hexdigest() != POLICY:
        raise ValueError('survival_historical_snapshot_identity_changed')
    ledger = engine.OUTPUT / 'ledger.jsonl'
    before = engine._file(root, ledger)
    rows = [json.loads(line) for line in before.splitlines()]
    if (not rows or rows[0].get('implementation_dependencies') != dependencies
            or rows[0].get('implementation_sha256') != IMPLEMENTATION or rows[0].get('policy_sha256') != POLICY):
        raise ValueError('survival_historical_registration_mismatch')
    inputs = {h for row in rows for h in row.get('input_hashes', [])}
    (snapshot / engine.OUTPUT / 'inputs').mkdir(parents=True)
    (snapshot / ledger).write_bytes(before)
    for digest in inputs:
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('survival_retained_input_changed')
        path = engine.OUTPUT / 'inputs' / digest
        (snapshot / path).write_bytes(engine._file(root, path))
    validated = engine._load(snapshot, engine._aware(checked_at))
    if before != engine._file(root, ledger):
        raise ValueError('survival_ledger_changed_during_verification')
    return {'status': 'verified', 'version': engine.VERSION, 'git_commit': COMMIT,
            'implementation_sha256': implementation, 'policy_sha256': POLICY,
            'ledger_sha256': hashlib.sha256(before).hexdigest(), 'records': len(validated),
            'retained_inputs': len(inputs), 'checked_at': checked_at, **engine.AUTHORITY}


def verify(root, current):
    try:
        with tempfile.TemporaryDirectory(prefix='equity-historical-earnings-') as temp:
            snapshot = Path(temp)
            _extract_reader(snapshot)
            process = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                                      str(snapshot), str(Path(root).resolve()), current.isoformat()],
                                     text=True, capture_output=True, timeout=120, check=True)
            return json.loads(process.stdout)
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError):
        return {'status': 'unverified', 'reason': 'survival_historical_reader_unavailable'}


if __name__ == '__main__':
    try:
        result = _verify_copy(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        reason = str(exc)
        # Only fixed reason codes are suitable for a public diagnostic.
        if not re.fullmatch(r'survival_[a-z0-9_]+', reason):
            reason = 'survival_historical_evidence_unavailable'
        result = {'status': 'unverified', 'reason': reason}
    print(json.dumps(result, sort_keys=True))
