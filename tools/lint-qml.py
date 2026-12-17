#!/usr/bin/env python3
"""Lint against the installed native UI without copying it into the plugin."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    default_shell = Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy")) / "shell"
    parser = argparse.ArgumentParser(description="Lint QML files against a shell UI directory.")
    parser.add_argument("--root", type=Path, default=None,
                        help="Directory containing QML files to lint (default: repository root).")
    parser.add_argument("--import-path", type=Path, default=default_shell,
                        help="Shell directory mapped as qs import root (default: $OMARCHY_PATH/shell).")
    args = parser.parse_args(argv)

    root = (args.root or ROOT).resolve()
    shell = args.import_path.resolve()
    qml_files = sorted(root.rglob("*.qml") if args.root is not None and root != ROOT.resolve() else [*root.glob("*.qml"), *root.glob("ui/*.qml")])

    with tempfile.TemporaryDirectory(prefix="ai-team-qml-imports-") as directory:
        (Path(directory) / "qs").symlink_to(shell, target_is_directory=True)
        result = subprocess.run(["/usr/lib/qt6/bin/qmllint", "-I", directory, "--json", "-",
                                 *[str(p) for p in qml_files]],
                                capture_output=True, text=True)
        try:
            report = json.loads(result.stdout)
        except ValueError:
            print(result.stderr or result.stdout, file=sys.stderr)
            return 1
        failed = result.returncode != 0
        for file in report["files"]:
            print(Path(file["filename"]).name + (": OK" if file["success"] else ": FAILED"))
            failed = failed or not file["success"]
            for warning in file["warnings"]:
                print(f'{warning["line"]}: {warning["type"]}: {warning["message"]}')
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
