"""Zip the tested portable folder and its original application source."""

from pathlib import Path
import hashlib
import json
import runpy
import zipfile

from audit_library_release import audit_archive, audit_directory
from audit_symbol_release import audit_archive as audit_symbol_archive, audit_directory as audit_symbol_directory
from prepare_github import collect_source_files

root = Path(__file__).resolve().parents[1]
source_files = collect_source_files(root)
version = runpy.run_path(str(root / "manifold_studio" / "__init__.py"))["__version__"]
release = root / "release"
release.mkdir(exist_ok=True)
distribution = Path((root / "build" / "latest-portable.txt").read_text(encoding="utf-8"))
if root not in distribution.resolve().parents:
    raise SystemExit("Portable application must be inside the source workspace")
if not (distribution / "ManifoldDesignStudio.exe").is_file():
    raise SystemExit("Build and verify the portable application first")
library_audits = {"source": audit_directory(root), "portable": audit_directory(distribution), "archives": []}
symbol_audits = {"source": audit_symbol_directory(root), "portable": audit_symbol_directory(distribution), "archives": []}
archives = []
portable = release / f"ManifoldDesignStudio-{version}-Windows-x64.zip"
with zipfile.ZipFile(portable, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
    for file in sorted(distribution.rglob("*")):
        if file.is_file():
            archive.write(file, Path("ManifoldDesignStudio") / file.relative_to(distribution))
archives.append(portable)
source = release / f"ManifoldDesignStudio-{version}-source.zip"
with zipfile.ZipFile(source, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
    for file in source_files:
        archive.write(file, Path("ManifoldDesignStudio-source") / file.relative_to(root))
archives.append(source)
report = []
for file in archives:
    library_audits["archives"].append(audit_archive(file))
    symbol_audits["archives"].append(audit_symbol_archive(file))
    with file.open("rb") as stream:
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    with zipfile.ZipFile(file) as archive:
        bad_entry = archive.testzip()
        if bad_entry:
            raise RuntimeError(f"Archive integrity check failed: {bad_entry}")
    report.append({"file": file.name, "size_bytes": file.stat().st_size, "sha256": sha256})
(release / "checksums.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
(release / "library-audit.json").write_text(json.dumps(library_audits, indent=2), encoding="utf-8")
(release / "symbol-audit.json").write_text(json.dumps(symbol_audits, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
