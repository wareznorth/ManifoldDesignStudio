"""Build a portable Windows app using only this source tree's inputs."""

import argparse
from pathlib import Path
import shutil
import ssl
import subprocess
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--skip-tests", action="store_true")
parser.add_argument("--output", type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
from audit_library_release import audit_directory
from audit_symbol_release import audit_directory as audit_symbols

audit_directory(root)
audit_symbols(root)
runtime_ssl_data = []
# Some managed Python runtimes load adjacent trust-policy data when creating
# an SSLContext. Keep that runtime policy intact in a frozen application.
runtime_ca_file = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
if runtime_ca_file.is_file():
    runtime_ssl_data = ["--add-data", f"{runtime_ca_file};."]
output = args.output.resolve() if args.output else root / "portable"
if root not in output.resolve().parents:
    raise SystemExit("Build output must stay inside this source workspace")
# Keep every build in a fresh directory so previous builds stay untouched.
if (output / "ManifoldDesignStudio").exists():
    base = output
    number = 2
    while (output / "ManifoldDesignStudio").exists():
        output = base.with_name(base.name + f"-{number}")
        number += 1


def run(*arguments):
    subprocess.run([sys.executable, *arguments], cwd=root, check=True)


if not args.skip_tests:
    run("-m", "pytest", "-q")
run("tools/make_icon.py")
run("tools/collect_notices.py")
freeze = subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True, cwd=root)
(root / "requirements-lock.txt").write_text(freeze, encoding="utf-8")
run(
    "-m", "PyInstaller", "--onedir", "--windowed", "--noupx",
    "--distpath", str(output),
    "--workpath", str(root / "build" / output.name),
    "--name", "ManifoldDesignStudio", "--icon", "manifold_studio/assets/app.ico",
    "--additional-hooks-dir", "tools/pyinstaller-hooks",
    "--add-data", "manifold_studio/assets;manifold_studio/assets",
    "--add-data", "manifold_studio/data;manifold_studio/data",
    "--add-data", "manifold_studio/symbols;manifold_studio/symbols",
    *runtime_ssl_data,
    "--exclude-module", "matplotlib", "--exclude-module", "vtkmodules",
    "--exclude-module", "tkinter", "--exclude-module", "pytest",
    "--exclude-module", "IPython", "run_studio.py",
)
destination = (output / "ManifoldDesignStudio").resolve()
if root not in destination.parents:
    raise RuntimeError("Build destination must stay inside the source workspace")
for filename in ("README.md", "THIRD-PARTY.md", "requirements-lock.txt"):
    shutil.copy2(root / filename, destination / filename)
for filename in ("LICENSE", "LICENSE.md", "COPYING", "CONTRIBUTING.md"):
    if (root / filename).is_file():
        shutil.copy2(root / filename, destination / filename)
if (root / "VERIFICATION.md").is_file():
    shutil.copy2(root / "VERIFICATION.md", destination / "VERIFICATION.md")
for dirname in ("THIRD_PARTY_LICENSES", "examples", "docs"):
    shutil.copytree(root / dirname, destination / dirname, dirs_exist_ok=True)
(root / "build" / "latest-portable.txt").write_text(str(destination), encoding="utf-8")
print(f"Portable application: {destination / 'ManifoldDesignStudio.exe'}")
