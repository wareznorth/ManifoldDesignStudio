"""Preserve the wheel's DLL directories for the OCP extension loader."""

from pathlib import Path
from PyInstaller.utils.hooks import get_package_paths

package_base, package_directory = get_package_paths("OCP")
hiddenimports = ["OCP.OCP"]
binaries = []
datas = []
for directory_name in ("cadquery_ocp.libs", "vtk.libs"):
    directory = Path(package_base) / directory_name
    if not directory.is_dir():
        raise RuntimeError(f"OCP's required DLL directory is missing: {directory}")
    for item in directory.iterdir():
        if item.suffix.lower() == ".dll":
            binaries.append((str(item), directory_name))
        elif item.is_file():
            datas.append((str(item), directory_name))
