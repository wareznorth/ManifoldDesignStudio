"""Keep upstream license notices next to the portable application."""

from importlib import metadata
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parents[1]
destination = root / "THIRD_PARTY_LICENSES"
destination.mkdir(exist_ok=True)
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.is_file():
    (destination / "Python").mkdir(exist_ok=True)
    shutil.copy2(python_license, destination / "Python" / "LICENSE.txt")
rows = []
for distribution in sorted(metadata.distributions(), key=lambda item: item.metadata["Name"].lower()):
    name = distribution.metadata["Name"]
    version = distribution.version
    rows.append(f"- {name} {version}")
    for file in distribution.files or []:
        normalized = str(file).replace("\\", "/")
        filename = Path(normalized).name.lower()
        if ("license" in filename or filename.startswith("copying") or filename == "notice") and "../" not in normalized:
            source = Path(distribution.locate_file(file))
            if source.is_file():
                output = destination / name / normalized
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, output)
(destination / "DEPENDENCIES.md").write_text(
    "# Dependency versions\n\nThese notices were collected from the build environment. "
    "Build tools listed here are not necessarily included in the desktop runtime.\n\n"
    + "\n".join(rows) + "\n",
    encoding="utf-8",
)
