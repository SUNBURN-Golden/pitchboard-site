#!/usr/bin/env python3
"""Verify a clean site offline. Only --build-dist replaces the local dist directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from editorial_data import iso_date, kst_today
from scripts.smoke import smoke_test
from staging import promote


def inventory(output):
    files = sorted(p for p in output.rglob('*') if p.is_file())
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(output).as_posix().encode('utf-8') + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return {'files': len(files), 'sha256': digest.hexdigest()}


def verify(today, build_dist=False):
    """Run each gate once and promote the exact tree that passed."""
    date = today.isoformat()
    report = {
        'today_kst': date, 'mode': 'build-dist' if build_dist else 'dry-run',
        'passed': [], 'dist_updated': False,
    }
    summary = ROOT / 'verification-summary.json'
    stage = 'staging'
    with tempfile.TemporaryDirectory(prefix='.pitchboard-verify-', dir=ROOT) as tmp:
        output = Path(tmp) / 'site'
        try:
            commands = [
                ('validate', [sys.executable, 'scripts/validate_data.py', '--as-of', date]),
                ('build', [sys.executable, 'build.py', '--today', date, '--out', str(output)]),
                ('editorial', [sys.executable, 'sitecheck.py', '--out', str(output)]),
                ('python', [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py']),
                ('node', [shutil.which('node') or 'node', '--test', 'tests/']),
            ]
            for stage, command in commands:
                print(f'Running {stage}', flush=True)
                # Run local tools without passing through credentials or startup options.
                subprocess.run(command, cwd=ROOT, env={}, check=True)
                report['passed'].append(stage)

            stage = 'smoke'
            report['smoke'] = smoke_test(output, today)
            report['passed'].append(stage)
            stage = 'inventory'
            report['artifact'] = inventory(output)
            report['passed'].append(stage)
            if build_dist:
                stage = 'promote'
                promote(output, ROOT / 'dist')
                report['dist_updated'] = True
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            report.update(failed=stage, error=str(error))
        pending = Path(tmp) / summary.name
        pending.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        pending.replace(summary)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='verify without replacing dist (default)')
    mode.add_argument('--build-dist', action='store_true', help='replace local dist after successful checks')
    parser.add_argument('--today', type=iso_date, default=kst_today(), metavar='YYYY-MM-DD')
    args = parser.parse_args(argv)
    report = verify(args.today, args.build_dist)
    print('Verification summary written to verification-summary.json')
    if 'failed' in report:
        print(f"Failed {report['failed']}: {report['error']}", file=sys.stderr)
        return 1
    print('Verified and updated dist.' if args.build_dist else 'Dry run passed. dist remains unchanged.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
