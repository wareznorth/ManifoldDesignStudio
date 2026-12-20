# CAD rendering

The Windows viewport uses Open CASCADE's native **AIS / V3d** renderer inside
Qt's OpenGL widget. The same CAD kernel supplies exact modeling and the native
display engine; no additional renderer installation is required.

## Appearance

- Smooth per-fragment surface shading uses CAD surface normals, avoiding the
  flat triangular bands on cylindrical cavity walls.
- Neutral aluminum, camera-relative studio lighting, and restrained CAD boundary
  edges make shoulders and openings easier to inspect. Isolines and smooth seams
  are suppressed.
- Solid and section modes use 4× multisample antialiasing when the GPU supports
  it. Section caps use a warm cut-surface color.
- X-ray uses order-independent transparency: the stock skin is faint while the
  actual internal walls remain visible in cyan.

The display uses a private topology copy with finer triangulation. Editing data,
the exact manifold solid, STEP export, and the existing STL/export mesh remain
independent of display quality. Camera motion updates the projection and never
recreates the shape presentation. Qt continues to draw placement previews,
selection highlights, section previews, the axis indicator, and the SDK pivot.

## Graphics support

The native context bridge currently supports Windows. It prefers OpenGL 4.5,
using Qt's existing context and framebuffer. On an older OpenGL 3.3 driver,
X-ray disables MSAA to avoid an OCCT 7.9 multisampled-transparency shader issue;
solid and section views can still use MSAA. Native rendering failure falls back
to software. Update the graphics driver if native rendering is unavailable.

For troubleshooting, set `MANIFOLD_STUDIO_RENDERER=software` before launch.
`MANIFOLD_STUDIO_RENDERER=opengl` selects the previous renderer for comparison.
These are process environment settings rather than saved project properties.

## Verification

Run `ManifoldDesignStudio.exe --render-benchmark DIRECTORY` to save solid,
X-ray, and section images plus a JSON report. The check verifies that camera
movement reuses the presentation and leaves the design and CAD volume unchanged.
Timing includes synchronous framebuffer readback, so it does not represent a
maximum interactive frame rate.

Camera tests compare Open CASCADE's actual projection with the existing mouse
and SpaceMouse coordinate system, including roll, off-center extents, pan,
zoom, and portrait/landscape resizing. Presentation tests verify that the native
display copy does not alter the source solid or its mesh.

The Qt context integration follows the documented native APIs described by the
[OCCT Qt integration example](https://github.com/gkv311/occt-samples-qt).
Rendering options are documented in the
[OCCT 7.9.3 rendering parameters](https://github.com/Open-Cascade-SAS/OCCT/blob/V7_9_3/src/Graphic3d/Graphic3d_RenderingParams.hxx).
