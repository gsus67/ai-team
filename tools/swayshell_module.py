#!/usr/bin/env python3
"""Build a standalone Swayshell module directory from the repository."""

import argparse
from collections.abc import Sequence
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = frozenset({'tests', '.github', 'artifacts', 'swayshell'})
EXCLUDED_FILES = frozenset({'Panel.qml', 'Makefile'})

QUICKSHELL_IMPORT_RE = re.compile(r'^[ \t]*import[ \t]+Quickshell\b', re.MULTILINE)
UI_IMPORT_RE = re.compile(
    r'^([ \t]*)import[ \t]+qs\.Ui[ \t]+as[ \t]+Ui(?=[ \t]*(?:$|\r|//|;))',
    re.MULTILINE,
)
COMMONS_AS_IMPORT_RE = re.compile(
    r'^([ \t]*)import[ \t]+qs\.Commons[ \t]+as[ \t]+Commons(?=[ \t]*(?:$|\r|//|;))',
    re.MULTILINE,
)
COMMONS_IMPORT_RE = re.compile(
    r'^([ \t]*)import[ \t]+qs\.Commons(?=[ \t]*(?:$|\r|//|;))',
    re.MULTILINE,
)


def rewrite_imports(text: str) -> str:
    if QUICKSHELL_IMPORT_RE.search(text):
        raise ValueError('import Quickshell is not allowed in a Swayshell module')
    rewritten = UI_IMPORT_RE.sub(r'\1import "shim/Ui" as Ui', text)
    rewritten = COMMONS_AS_IMPORT_RE.sub(r'\1import "shim/Commons" as Commons', rewritten)
    rewritten = COMMONS_IMPORT_RE.sub(r'\1import "shim/Commons"', rewritten)
    return rewritten


def _tracked_files(source_root: Path) -> list[Path]:
    git = shutil.which('git') or '/usr/bin/git'
    result = subprocess.run(
        [git, '-C', str(source_root), 'ls-files', '-z'],
        check=True,
        capture_output=True,
    )
    entries = [entry for entry in result.stdout.decode('utf-8').split('\0') if entry]
    return [Path(entry) for entry in entries]


def _is_excluded(relative_path: Path) -> bool:
    if relative_path.parts and relative_path.parts[0] in EXCLUDED_DIRS:
        return True
    return relative_path.as_posix() in EXCLUDED_FILES


def build(source_root: Path, destination: Path) -> list[Path]:
    source_root = Path(source_root)
    destination = Path(destination)
    if destination.exists():
        if not destination.is_dir() or any(destination.iterdir()):
            raise FileExistsError(f'Destination exists and is not empty: {destination}')
    else:
        destination.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    seen: set[Path] = set()

    for rel in _tracked_files(source_root):
        if _is_excluded(rel):
            continue
        src = source_root / rel
        if not src.is_file():
            continue
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if len(rel.parts) == 1 and rel.suffix == '.qml':
            target.write_text(rewrite_imports(src.read_text(encoding='utf-8')), encoding='utf-8')
        else:
            shutil.copy2(src, target)
        written.append(rel)
        seen.add(rel)

    swayshell_dir = source_root / 'swayshell'
    if swayshell_dir.is_dir():
        for src in sorted(swayshell_dir.rglob('*')):
            if not src.is_file():
                continue
            rel = src.relative_to(swayshell_dir)
            if '__pycache__' in rel.parts or rel.suffix == '.pyc':
                continue
            target = destination / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            if rel not in seen:
                written.append(rel)
                seen.add(rel)

    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Package AI Team as a Swayshell module.')
    subparsers = parser.add_subparsers(dest='command', required=True)
    build_parser = subparsers.add_parser('build', help='Build the Swayshell module directory.')
    build_parser.add_argument('--out', type=Path, required=True, help='Destination directory.')
    build_parser.add_argument('--source', type=Path, default=ROOT, help='Source repository root.')
    args = parser.parse_args(argv)

    if args.command == 'build':
        try:
            build(args.source, args.out)
        except (FileExistsError, ValueError, subprocess.CalledProcessError) as error:
            print(error, file=sys.stderr)
            return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
