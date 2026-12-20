# Third-party components

Manifold Design Studio uses these upstream projects. The portable folder includes their library binaries and collected notices under `THIRD_PARTY_LICENSES`. Dependencies retain their respective licenses.

The original project code and project-authored assets use GPL-3.0-only; see
[LICENSE](LICENSE). That project license does not replace the upstream notices
below or grant rights to downloaded manufacturer CAD, vendor drivers, or SDKs.

| Component | Purpose | Upstream |
| --- | --- | --- |
| Python | Application runtime | https://www.python.org/ |
| Open CASCADE Technology / OCP | Exact solid modeling, native CAD rendering, and STEP exchange | https://dev.opencascade.org/ and https://github.com/CadQuery/OCP |
| PySide6 / Qt | Desktop interface | https://www.qt.io/qt-for-python |
| NumPy | Viewport calculations | https://numpy.org/ |
| ezdxf | DXF symbol library and circuit interchange | https://ezdxf.readthedocs.io/ |
| VTK | OCP binary dependency | https://vtk.org/ |
| PyInstaller | Portable application packaging | https://pyinstaller.org/ |

The application uses dynamic library files shipped beside its executable. Keep the complete portable folder together.

## Optional 3Dconnexion driver integration

SpaceMouse navigation uses the 3Dconnexion SDK 4 Navigation Library through an original application adapter. The user-installed Windows 3DxWare driver supplies the proprietary runtime. Vendor SDK headers, samples, driver files, and runtime binaries are excluded from the source and portable release archives. The installed 3Dconnexion software retains its own license terms. This application does not claim 3Dconnexion certification.

SDK credit, also displayed under **3D mouse… / About 3Dconnexion SDK**:

> 3D input device development tools and related technology are provided under license from 3Dconnexion. © 3Dconnexion 1992 - 2021. All rights reserved.

See the [3Dconnexion Software Developer Program](https://3dconnexion.com/us/software-developer-program/) for developer information and the [SpaceMouse setup guide](docs/spacemouse.md) for user instructions.

## Cavity references

The bundled cavity library uses an original, versioned JSON format. Generic parametric profiles are independently authored examples. Sun entries contain factual identifiers and links to Sun's public cavity resources, with source provenance recorded per entry. Manufacturer CAD files are downloaded into a user's local library and are excluded from source and binary releases. Public download availability is not represented as a grant to redistribute those CAD files. Sun Hydraulics retains its marks and the rights in its published materials.

Build references:

- OCP package and version: https://pypi.org/project/cadquery-ocp/7.9.3.1/
- Qt deployment: https://doc.qt.io/qtforpython-6/deployment/deployment-pyinstaller.html
- PyInstaller deployment: https://pyinstaller.org/en/stable/operating-mode.html
