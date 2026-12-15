"""Sonda real: ¿este Node importa un .ts sin opciones? (type stripping: 22.18+/23.6+)."""
import functools
import shutil
import subprocess
import tempfile
from pathlib import Path


@functools.cache
def node_imports_typescript():
    node = shutil.which('node')
    if not node:
        return False
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / 'probe.ts'
        probe.write_text('export default (value: number): number => value;\n')
        try:
            result = subprocess.run([node, '--input-type=module', '-e', 'await import(process.argv[1])', probe.as_uri()],
                                    capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return False
    return result.returncode == 0


NEEDS_NODE_TYPESCRIPT = 'Requiere Node con soporte de TypeScript (22.18 o superior) para importar la extensión Pi .ts'
