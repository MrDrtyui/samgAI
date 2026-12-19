"""Validate periodic socket observation with local processes, without connecting."""
import json
import hashlib
from pathlib import Path
import tempfile
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/observe.py'


def observe(task, *, isolate=False):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)/'result.json'
        cmd = [sys.executable, '-I', '-B', str(SCRIPT), '--out', str(out)]
        if isolate:
            cmd.append('--isolate')
        result = subprocess.run(cmd + ['--', sys.executable, '-I', '-B', '-c', task],
                                cwd=tmp, timeout=25, capture_output=True)
        data = json.loads(out.read_bytes())
        if result.returncode == 2 and isolate and not data['test_started']:
            assert data['network_deny'] == 'BLOCKED'
            return data
        if result.returncode not in (0, 1) or data.get('returncode') != 0 or not data['samples']:
            raise RuntimeError('observer failed')
        return data


def main():
    negative = observe("import subprocess; subprocess.run(['/bin/sleep', '3'], check=True)")
    positive = observe("import socket,time; s=socket.socket(); time.sleep(3); s.close()")
    probe = observe("import time; time.sleep(1)", isolate=True)
    assert negative['max_processes'] >= 2
    assert not negative['positive_samples'] and positive['positive_samples'] > 0
    assert not any(s.get('incomplete_samples') or s.get('unavailable') for s in (positive,negative))
    data = dict(method_sha256=hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
                scope="Prebuild. Local sleep child, unconnected socket and separate isolation preflight.",
                negative=negative, positive=positive, sandbox_probe=probe)
    dest = ROOT / 'evidence/network-control-028.json'
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(data, indent=2)+'\n')
    print(negative['samples'], positive['samples'], positive['positive_samples'],probe['network_deny'])


if __name__ == '__main__':
    main()
