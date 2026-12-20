# Prepare the GitHub repository

Use the clean source export as the repository root. Its top level contains
`README.md`, `manifold_studio/`, `tests/`, `tools/`, and `.github/`.

## Create the clean export

From the application source directory, run:

```powershell
.\.venv\Scripts\python.exe tools\prepare_github.py
```

The tool creates a fresh source folder, a ZIP of that folder, and audit/hash
reports under the ignored `release/github/` directory. It copies an explicit
set of application files, checks the resulting folder and archive, and leaves
existing exports untouched. Extract the ZIP before creating a repository;
uploading a ZIP as a repository file does not unpack its source.
On Windows, a short extraction location such as `C:\src\ManifoldDesignStudio`
helps avoid path-length limits in older tools.

The surrounding development workspace contains private reference material,
installers, diagnostic output, local downloads, and personal projects. Those
are outside this export. The source export includes the original synthetic
example designs and the 16 original starter symbol drawings. Manufacturer
STEP downloads and user libraries stay local.

## Validate before publishing

Use [CONTRIBUTING.md](../CONTRIBUTING.md) to install dependencies and run the
tests, cavity/symbol audits, and CAD round-trip smoke check. The Windows workflow
in `.github/workflows/validate.yml` runs these checks after a push or pull
request. The first hosted CI result is available only after the repository
exists; local checks do not establish that a hosted run passed.

Review the export's file manifest and the final Git diff. The ignore rules
protect common private files, but do not remove files that are already tracked.
The clean export has no previous Git history.

## Licensing

The original project is licensed under **GNU GPL version 3 only
(GPL-3.0-only)**. The complete license is in [LICENSE](../LICENSE); keep it with
source distributions. Dependencies keep their upstream licenses and notices in
[THIRD-PARTY.md](../THIRD-PARTY.md) and `THIRD_PARTY_LICENSES/`. GitHub describes
repository license files in its [licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository).

Manufacturer resource links are references, rather than permission to republish
downloaded geometry. Vendor installers, catalog databases, and SDK files are not
part of this source repository.

## Upload the source

Create an empty GitHub repository, then use Git or GitHub Desktop with the
exported source folder. With Git installed, run these commands from that folder,
substituting the actual repository URL:

```powershell
git init -b main
git config core.longpaths true
git add .
git status --short
git diff --cached --stat
git commit -m "Initial Manifold Design Studio source"
git remote add origin https://github.com/YOUR-ACCOUNT/ManifoldDesignStudio.git
git push -u origin main
```

Use the account's configured Git credentials. Do not put a token in a command,
repository URL, source file, or project. GitHub's
[upload instructions](https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository)
also cover browser uploads; larger source trees are easier to transfer with Git
or GitHub Desktop.

## Publish a Windows download

Keep portable executables and their runtime folders out of Git history. Attach
the tested `ManifoldDesignStudio-<version>-Windows-x64.zip` and checksums to a
GitHub Release instead. Keep the complete extracted portable folder together.
The build and packaging commands are documented in the README.

GitHub documents the distinction between source files and large release
downloads in [large-file guidance](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github).
Before distributing a rebuilt binary, retain the matching source, dependency
versions, upstream notices, and the license/source information required by its
dependencies. Source-only publication and binary distribution are separate
release steps.
