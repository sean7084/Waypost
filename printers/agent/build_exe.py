"""Build the local print agent as a single-file Windows exe with PyInstaller.

Usage (from the repo root, on Windows):

    .venv/Scripts/python.exe printers/agent/build_exe.py

Output: runtime/print_agent/waypost-print-agent.exe (git-ignored). The Django
view ``printers:agent_download`` serves that file.
"""
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENT_SCRIPT = Path(__file__).resolve().with_name('waypost_print_agent.py')
ICON_FILE = REPO_ROOT / 'static' / 'images' / 'favicon.ico'
OUTPUT_DIR = REPO_ROOT / 'runtime' / 'print_agent'
EXE_NAME = 'waypost-print-agent'


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print('PyInstaller is not installed. Run: pip install -r requirements-dev.txt', file=sys.stderr)
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, '-m', 'PyInstaller',
        '--onefile',
        '--noconsole',
        '--noconfirm',
        '--clean',
        '--name', EXE_NAME,
        '--icon', str(ICON_FILE),
        '--add-data', f'{ICON_FILE};.',
        '--collect-submodules', 'pystray',
        '--distpath', str(OUTPUT_DIR),
        '--workpath', str(REPO_ROOT / 'runtime' / 'print_agent_build'),
        '--specpath', str(REPO_ROOT / 'runtime' / 'print_agent_build'),
        str(AGENT_SCRIPT),
    ]
    result = subprocess.run(cmd, cwd=str(REPO_ROOT))
    if result.returncode != 0:
        return result.returncode

    built = OUTPUT_DIR / f'{EXE_NAME}.exe'
    if not built.exists():
        print(f'Build finished but {built} was not produced.', file=sys.stderr)
        return 1
    shutil.rmtree(REPO_ROOT / 'runtime' / 'print_agent_build', ignore_errors=True)
    print(f'Built {built} ({built.stat().st_size} bytes)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
