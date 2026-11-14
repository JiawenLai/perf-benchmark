"""Verify the staged shared homepage against its manifest and uv lock file."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tomllib


def check(project):
    settings = tomllib.loads((project / 'pyproject.toml').read_text())
    requirement = next(
        item for item in settings['project']['dependencies'] if item.startswith('benchmark-hub==')
    )
    version = requirement.removeprefix('benchmark-hub==')
    relative = settings['tool']['uv']['sources']['benchmark-hub']['path']
    wheel = project / relative
    manifest = json.loads(wheel.with_name('manifest.json').read_text())
    if manifest['version'] != version or manifest['wheel'] != wheel.name:
        raise ValueError('manifest version or wheel does not match pyproject.toml')
    with wheel.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    if manifest['sha256'] != digest:
        raise ValueError('staged wheel does not match manifest SHA-256')
    lock = tomllib.loads((project / 'uv.lock').read_text())
    package = next(item for item in lock['package'] if item['name'] == 'benchmark-hub')
    if package['version'] != version or package['source'] != {'path': relative}:
        raise ValueError('uv.lock source or version does not match pyproject.toml')
    if package['wheels'] != [{'filename': wheel.name, 'hash': f'sha256:{digest}'}]:
        raise ValueError('staged wheel does not match uv.lock SHA-256; refresh benchmark-hub lock')
    return version, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        version, digest = check(args.project)
    except (OSError, ValueError, KeyError, StopIteration) as error:
        print(f'Invalid benchmark-hub release input: {error}', file=sys.stderr)
        print('Prepare the shared release and lock as described in docs/benchmark-hub.md.',
              file=sys.stderr)
        return 2
    print(f'benchmark-hub {version}: verified SHA-256 {digest}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
