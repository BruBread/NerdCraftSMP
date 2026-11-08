"""Build dist/NerdCraftInstaller.exe with PyInstaller inside installer/.venv."""
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
PY = VENV / "Scripts" / "python.exe"

if not PY.exists():
    venv.create(VENV, with_pip=True)
subprocess.check_call([str(PY), "-m", "pip", "install", "--quiet", "pyinstaller"])
subprocess.check_call([
    str(PY), "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
    "--name", "NerdCraftInstaller",
    "--hidden-import", "core", "--hidden-import", "launchers",
    "--distpath", str(HERE / "dist"), "--workpath", str(HERE / "build"), "--specpath", str(HERE / "build"),
    str(HERE / "installer.py"),
], cwd=HERE)
print("Built", HERE / "dist" / "NerdCraftInstaller.exe")
