# Contributing

Manifold Design Studio is a Windows desktop application. The supported source
environment is 64-bit Python 3.12. Use this repository's root directory for the
commands below.

Original project contributions use GPL-3.0-only, as described in [LICENSE](LICENSE).
Retain existing copyright and third-party license notices.

## Set up a development environment

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe run_studio.py
```

The development requirements include the runtime requirements. The optional
SpaceMouse integration uses a driver already installed by the user; no vendor
SDK, device, AI account, or manufacturer CAD download is needed for the tests.
The [README](README.md) describes supported features and current limitations.

## Validate a change

Run checks from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\audit_library_release.py --path .
.\.venv\Scripts\python.exe tools\audit_symbol_release.py --path .
.\.venv\Scripts\python.exe run_studio.py --smoke-test verification\source --project examples\cross-passage.manifold.json
```

The Qt tests use an offscreen platform and original or synthetic fixtures. The
AI transport tests contact local synthetic servers, and download tests replace
the network transport. No paid provider request is required. CI runs the same
checks on Windows with Python 3.12. Headless checks exercise geometry, software
rendering, and interaction behavior; visually check changes to native CAD
rendering and physical SpaceMouse navigation on a suitable Windows PC.

Use regression tests for behavior that could lose edits, misconnect ports,
change geometry, or break saved projects. Keep an existing project readable
when changing its format. Include a clear reproduction and validation results
in a pull request.

## Source and data boundaries

Keep source contributions within the repository's documented independent
formats. Bundle only assets you authored or can redistribute under compatible
terms, retain their notices, and record provenance for cavity and symbol data.
Manufacturer links and designation references do not grant redistribution
rights to downloaded CAD files.

Keep local CAD downloads in `user-libraries/`. Generated builds, private model
files, credentials, and diagnostic output belong outside the public source or
in ignored local directories such as `verification/`. Review the exact files
in a commit before pushing it. A Git ignore rule does not remove a file already
tracked by Git.

Do not submit vendor installers, catalogs, SDK headers, SDK samples, driver
binaries, decompiled material, personal account data, or API keys. Follow
[THIRD-PARTY.md](THIRD-PARTY.md) when changing dependencies or distribution.

For bug reports, include the application version, Windows version, steps to
reproduce, and expected versus observed behavior. Share a small original
example where possible, and inspect screenshots and project files for private
paths or customer data before attaching them.
