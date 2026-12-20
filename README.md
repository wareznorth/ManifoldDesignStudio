# Manifold Design Studio

A standalone Windows desktop application for parametric 3D manifold blocks, library cavities, drilled passages, cylindrical/conical profiles, and CAD export. It uses an independent Open CASCADE geometry engine, a Qt interface, and an original JSON cavity-library format.

The **Circuit** tab adds a separate hydraulic circuit canvas with an editable DXF symbol library, component tags, logical connection ports, named circuit lines, and manual links to 3D manifold features. Save stores both canvases in the same project.

## Development status

Manifold Design Studio is a work in progress, developed extensively with OpenAI Codex through human-directed design, carefully structured prompts, iterative improvements, and hands-on testing. Features and project file formats may change as development continues. Feedback, bug reports, and contributions are welcome.

## Screenshots

**3D manifold design** - Edit block dimensions, cavities, and drilled passages, then export CAD files.

![3D manifold workspace showing a block with a stepped cavity and crossing drilled passages](docs/images/manifold-3d.png)

**Internal passage inspection** - A section through the selected cavity reveals the stepped bore and intersecting passages.

![Section view through a stepped cavity and internal drilled passages](docs/images/manifold-section.jpg)

**Hydraulic circuit design** - Place symbols, connect ports, and name circuit lines on a separate canvas.

![Hydraulic circuit editor with an editable symbol library and a pump, valve, cylinder, and reservoir example](docs/images/circuit-editor.png)

These screenshots show the bundled demonstration projects in version 0.14.3.

## Source repository

Use the clean source export produced by `tools/prepare_github.py` for GitHub.
It contains the application, original examples and symbols, tests, documentation,
third-party notices, and a Windows validation workflow. Local downloads, private
designs, installers, analysis, and build outputs stay outside that export.
See [GitHub upload preparation](docs/github-upload.md) and
[contribution instructions](CONTRIBUTING.md).

Copyright (C) 2026 Manifold Design Studio contributors. Original project code
and project-authored assets are licensed under the **GNU General Public License,
version 3 only (GPL-3.0-only)**. See [LICENSE](LICENSE) for the terms and warranty
disclaimer. Third-party components retain their upstream licenses in
[THIRD-PARTY.md](THIRD-PARTY.md) and `THIRD_PARTY_LICENSES/`.

## Optional AI assistant

Select **AI assistant** beside the workspace tabs or press **Ctrl+Shift+A**. Connect to OpenAI or an OpenAI-compatible service, including a local model server, using your own account and model. Ask about the current design or request circuit changes, review the resulting drawing and change list, then apply them as one undoable edit. Replies stream in the background. Connection setup is optional; the CAD tools work without AI.

You choose whether to include a structured design summary with each request. API keys stay outside project files and can be remembered using Windows user-bound encryption. See [AI assistant setup and workflow](docs/ai-assistant.md).

## Circuit design and DXF symbols

Select **Circuit** beside **Manifold 3D**. Pick a symbol from the palette and click the canvas to place it. **Select** returns to selection and dragging; **R** rotates and **Delete** removes a selection. Use **Connect ports** and click near two blue anchors to add a connection. An orange ring and port label identify the nearest snap target; the preview ends at its exact center, with the same 12-pixel snap distance at every zoom. Edit line names in the selected component's **Port connections** table or the selected connection's **Line name** field; the **Circuit lines** browser highlights named groups.

Use **New** or **Edit** beneath the symbol palette to draw or modify lines, rectangles, circles, text, and connection anchors. The editor saves real DXF files. **Import symbol DXF** adds external linework; use Edit to review its drawing and define ports. **Export symbol DXF** exports a palette symbol. **Export DXF** above the canvas exports the circuit drawing; **Connection list** exports logical connectivity as JSON or CSV.

Separate lines automatically jump over one another at crossings. Curved bridges and underpass gaps stay visible without color and are retained in DXF exports. Shared connection ports remain joined; the drawing marks do not change connectivity.

Overlapping horizontal or vertical runs separate into parallel lanes with short jogs back to their original ports. Line names follow their displayed lanes, and the spacing is preserved in DXF exports for black-and-white drawings.

Routes automatically bypass component artwork and tags. Click a straight segment to drag it sideways or adjust it with the arrow keys: **1 mm**, **Shift** for **0.1 mm**, or **Ctrl** for **10 mm**. Ports stay fixed, routing edits share Undo/Redo and project saving, and **Auto route** restores automatic placement. See [Circuit design](docs/circuit-design.md).

A **port** is a component connection such as P, T, A, or B. A **circuit line** groups ports and branches sharing a line name such as PRESSURE or TANK. A **passage** is an actual drilled channel in the 3D manifold. Project and JSON export field names remain compatible with existing files; the CSV heading is now **Line name**.

The writable symbol library lives under `%LOCALAPPDATA%/ManifoldStudio/symbols`. Sixteen original starter DXFs are copied there on first use. Placed components keep drawing/port snapshots, so editing the library does not silently alter existing circuits. Our original linework references public HydraForce, Parker, and Festo material; vendor drawings are not bundled.

Assign **3D feature** in component properties and select **Apply component** to associate a schematic component with an existing cavity or drilling. **Show linked feature in 3D** selects it in the other canvas. These associations and named circuit lines express circuit intent; automatic routing, simulation, and verification against actual 3D cavity port working regions remain future work. See [Circuit design](docs/circuit-design.md).

Open `examples/circuit-demo.manifold.json` for an original example with seven symbols, nine connections, and four named circuit lines. It demonstrates editing and component links, not a validated production circuit.

## Run the portable app

Run `ManifoldDesignStudio.exe` in the supplied portable folder, or extract the Windows release ZIP and run it inside the extracted `ManifoldDesignStudio` folder. Keep the entire folder together: the executable loads its packaged runtime from `_internal`. No development Python, external CAD host, or database engine needs to be installed to run the portable build.

Release archives use `ManifoldDesignStudio-<version>-Windows-x64.zip` and `ManifoldDesignStudio-<version>-source.zip`.

The application opens an editable example with crossing passages and a stepped cavity.

## Design workflow

1. Set block width, depth, and height, in millimetres, and apply the dimensions.
2. Select **Cavity library** to browse our original profiles and Sun cavity references. Parametric profiles can be placed directly. For a Sun entry, choose **Download and review Sun model**, download or select the local STEP model, review its entry frame, then place it. Use **Custom bore** to define your own feature.
3. Custom features use consecutive axial steps. Enter a start diameter and segment length; **Same Ø** keeps a cylindrical step, another end diameter creates a taper, and end diameter zero creates a conical tip. Segment lengths are not cumulative depths.
4. For cylindrical profiles, enable Through to extend the final step to the opposite face. Earlier segments keep their entered lengths. Tapered profiles retain their specified lengths.
5. Orbit the model by dragging, zoom with the mouse wheel, and use the view presets or Fit control to inspect it.
6. Save a `.manifold.json` project to retain editable features. Export STEP for solid CAD exchange, STL for a triangular surface, or CSV for a bore/stage schedule.

## Use a 3Dconnexion SpaceMouse

Install the Windows **3DxWare** driver, connect the controller, and activate the design window. The app uses the **3Dconnexion SDK 4 Navigation Library** for pan, zoom, orbit, and roll. Select **3D mouse…** in the status bar to enable or disable navigation or choose **Open 3Dconnexion Settings**. Configure speed, axis directions, and navigation preferences in the driver's Manifold Design Studio profile. Navigation is enabled by default and pauses while the application is inactive or an application dialog is open.

The driver supplies the required runtime; no developer SDK installation is needed to use the app. Vendor SDK sources and binaries are not included in releases. See [SpaceMouse setup and scope](docs/spacemouse.md). This integration does not claim 3Dconnexion certification.

## Undo and redo project edits

Use the header **Undo** / **Redo** buttons or **Ctrl+Z** / **Ctrl+Y** (**Ctrl+Shift+Z** also redoes). History covers feature creation, moves, edits, duplication, deletion, suppression, block resizing, and project renaming. A drag creates one history entry when released successfully; previews and rejected cuts do not create entries. Text fields retain their own text undo behavior.

The most recent 50 project states are kept for the current session. History resets when opening or starting another project. Saving keeps history and marks the current state as saved; Undo/Redo updates the unsaved-change indicator accordingly. Undo/Redo rebuilds the requested model, so any enabled external STEP files needed by that state must still be available and unchanged. A failed restoration leaves the current design and history position intact.

## Drill a passage with a preview

Click **Drill passage** above the model. Set the entry face, its two coordinates, the diameter, and blind depth, or enable **Drill through the opposite face**. The outline updates without rebuilding the model. **Pick location on block** lets you click a face, move the preview, and click to choose its location; Escape cancels the location pick.

Choose **Check intersections** to inspect the proposed passage against every enabled feature. The table reports **Overlaps**, **Touch / tolerance**, or **Misses**, with the geometric gap. Touching alone is not an open passage. Correct dimensions as needed, then check again. **Apply passage** validates the exact cut and adds it as an editable feature that can be undone. **Cancel** leaves the project unchanged.

These are geometric checks, not automatic hydraulic routing. Imported STEP shapes do not define hydraulic port identities or working regions. Verify the intended landing zones against the manufacturer drawing. Blind depths use a flat full-diameter end; this tool does not add a drill-point cone. A passage entirely within existing openings is rejected because it removes no additional material.

## Inspect internal passages

The display selector above the model offers **Solid**, **X-ray**, and **Section**.

- **X-ray** shows the actual cavity and passage walls in cyan through a subdued stock outline. Enable **Edges** to include CAD boundary edges. Orbit and zoom normally to inspect intersections.
- **Section** makes a capped cut through the displayed solid. Choose **X**, **Y**, or **Z**, then drag the slider or enter the plane's coordinate in millimetres. A lightweight plane preview follows the slider; release it to compute the exact capped section. **Keep lower side** and **Keep upper side** reverse the retained material. **Center** positions the plane through the selected feature's entry point. Warm-colored section faces retain the actual passage openings.
- **Solid** restores the complete exterior display.

These inspection controls retain camera position and do not change the project, full-volume metrics, saved geometry, or exported CAD. Save and export always use the complete design, including while a section is displayed.

The Windows viewport uses Open CASCADE's native CAD renderer with smooth surface shading, studio lighting, antialiased CAD edges, and 4× MSAA when supported. X-ray uses order-independent transparency to reveal the actual internal walls. Section faces use a warm cut-surface color. Orbit, pan, zoom, and SpaceMouse navigation reuse the native presentation; a separate fine display mesh preserves the editable solid and export mesh. See [Rendering](docs/rendering.md).

The software fallback remains available when native graphics are unavailable. It uses a lightweight image during movement and restores the accurate stationary display after a brief pause.

## Move a cavity or bore

In **Solid** or **X-ray** view, click a cavity opening to select it. Hold the left mouse button and drag the opening to move the cavity across its current face, then release to apply the move. The preview retains the point where you grabbed it and shows the new coordinates. **Escape** restores the original position. Invalid drops also restore the original; the project changes only after a valid exact cut succeeds. A simple click selects without moving.

Drag empty stock to orbit, middle-drag to orbit from anywhere, or right-drag / Shift-drag to pan. Direct mouse selection uses visible entry openings; select features in the list and use **Move** for numeric positioning or changing faces. In Section view, select from the feature list, then use numeric **Move** or focus the view for keyboard nudges.

With the 3D view focused, use **arrow keys** to move the selected cavity on its current face: **1 mm** normally, **Shift + arrow** for **0.1 mm**, or **Ctrl + arrow** for **10 mm**. Arrows follow the direction shown on screen, including after orbiting or rolling the view. Use a face-aligned view preset for axis-aligned coordinate changes. Each accepted step is undoable with **Ctrl+Z**. Invalid moves leave the model unchanged and explain the problem in the status bar. Arrow keys in text fields, dimension inputs, and the feature list retain their normal behavior.

For a new cavity, select it in **Cavity library** or review its source in **Import cavity model** / **Sun library**, then choose **Place with mouse**:

1. Click a block face to choose the placement plane.
2. Move the mouse to position the cutter outline on that face. The bar shows its world coordinates in millimetres. Green indicates a stock fit; red indicates an edge or depth problem.
3. Click again to place it. The app validates and rebuilds the exact cut at this point. If the cut fails, the preview stays available for correction.

Use **Choose another face** or **Backspace** to change the plane. **Escape** or **Cancel** ends placement. While placing, middle-drag orbits, right-drag pans, and the wheel zooms. A Section view temporarily shows the complete block for face selection and returns after placement or cancellation. No CAD rebuild occurs during pointer movement. The fit preview checks stock bounds; the final cut remains authoritative.

**Place at entered coordinates** remains available for numeric placement. STEP models still require review and confirmation of their source entry frame before either workflow.

Select a machining feature and click **Move**. Choose its entry face and edit the two face coordinates. The labels show the world axes for that face. Set a nudge step and use the four direction buttons for small adjustments. Imported STEP cavities also offer rotation about their inward bore axis.

**Apply move** validates and rebuilds the complete design. If the feature does not fit, the dialog keeps the entered values for correction. **Cancel** leaves the original placement unchanged. The move retains the feature's ID, profile, external source fingerprint, and source entry frame; **Edit** remains available for detailed source/profile changes.

Dragging the model orbits the camera. Right-drag or Shift-drag pans, the mouse wheel zooms, and **F** fits the model.

## Coordinates

The origin is the front-left-bottom corner of the block. X follows width, Y follows depth, and Z follows height. Positions use the same positive world axes on opposing faces; they are not mirrored screen coordinates.

| Face | U coordinate | V coordinate | Drilling direction |
| --- | --- | --- | --- |
| TOP | X | Y | -Z |
| BOTTOM | X | Y | +Z |
| FRONT | X | Z | +Y |
| BACK | X | Z | -Y |
| LEFT | Y | Z | +X |
| RIGHT | Y | Z | -X |

## Local STEP cavity models

Use **Import cavity model** to select a local `.step` or `.stp` model. The importer reads the file's units and converts lengths to millimetres. Review the source geometry, entry datum, inward direction, and placement before adding it to the block.

Downloads can contain either a positive cutting solid or a stock block with the cavity already removed. Choose the matching source type. For a stock-with-cavity model, the importer subtracts the supplied solid from an explicit reference box to recover the cutting volume. Importing the entire stock block as a cutting tool would produce the wrong result. Loose construction geometry is excluded; models must contain one valid source solid.

The imported cutting shape retains the surfaces supplied by the STEP file, including radii and reliefs. Placement rotates and translates that geometry onto a block face. It does not infer tolerances, thread details absent from the model, or machining operations.

Project files retain the external model's path, SHA-256 hash, interpretation, datum, and placement. Keep the model available with the saved project. A missing or changed enabled source prevents rebuilding or exporting. Paths are saved relative to the project where possible, so a project and its model can move together.

Put private downloads in `user-libraries/`, which is ignored by Git and excluded from the release archives. Importing a file references the local asset; it does not add that asset to the bundled catalog or grant redistribution rights.

## Download a Sun cavity model

Click **Sun library**, enter a designation such as **T-10A**, and select **Download STEP**. The app requests that specific model from Sun's official URL pattern:

`https://cmsimages.sunhydraulics.com/CavityDownloads/CavityFiles/{designation}.stp`

Downloads run in the background and can be cancelled. A missing model or access denial is reported directly. The panel lists files already present in the chosen local folder; it does not present unverified designations as a complete available catalog.

Use **Choose folder** to select a library location. The default is `%LOCALAPPDATA%\ManifoldStudio\user-libraries\sun`; an existing project library can also be offered. Verified local copies are reused. An existing untracked file is registered only if it exactly matches the official download, and a different local file is never overwritten. The local `download-manifest.json` records the source URL, SHA-256, size, and download time.

The existing local download-folder name is retained after the rename to Manifold Design Studio so saved downloads and project references continue to work.

Select **Open for placement** to inspect a local model. For an unambiguous stock block with one blind cavity, the importer suggests a source entry frame from the actual geometry. Review the highlighted entry plane and inward axis before placing it. Ambiguous models require manual source-type and datum selection. Frame suggestions are computed from the downloaded shape and are never automatically confirmed.

The downloaded CAD files and their manifest stay in the selected user library, outside the application resources and release archives.

## Current scope

The application creates exact solid geometry with cylindrical and conical cuts, validates feature bounds, and requires the result to remain one valid solid. STEP export represents that solid; STL represents its tessellated exterior. The CSV is a geometric drilling schedule with source provenance for library features.

The design workspace uses millimetres. Parametric library definitions use explicit cylindrical/conical segments measured from the entry mouth, with inch dimensions converted using exactly 25.4 mm per inch. Imported STEP cavities preserve the geometry present in the selected model. The importer does not add absent thread details.

Arbitrary-angle drilling, automatic schematic import and circuit-to-manifold routing, automated production drawings, CNC toolpaths, hydraulic simulation, and pressure/fatigue certification remain future work. A valid CAD solid establishes geometry, not pressure suitability or a complete manufacturing process.

The app contains original application source, independently authored synthetic examples, and our JSON library definitions. Manufacturer CAD downloads stay in user-local folders and are excluded from releases. Open-source runtime components retain their upstream licenses; see [third-party components](THIRD-PARTY.md).

## Our cavity library

Definitions live in `manifold_studio/data/library.json`. The versioned format supports stable identifiers, explicit profile segments, optional numbered ports and datums, and source provenance. See [the library format](docs/library-format.md) for authoring details.

The starter library contains original generic profiles plus Sun **T-10A** and **T-11A** references. Sun entries record official source and download URLs. Their actual STEP geometry is downloaded into a user's local library for review. Unverified port depths and shoulder settings are left unspecified rather than inferred from another catalog. These entries are a small starter set, not a complete Sun library.

The library dialog supports searching by designation/manufacturer/category/units and opening or exporting our JSON library files. A placed parametric cavity stores an independent definition snapshot and its source provenance in the project. User project files remain portable alongside any referenced local STEP assets.

## Source development

Use 64-bit Python 3.12 on Windows. From this directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe run_studio.py
```

Run the geometry/data tests and CAD round-trip verification:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe run_studio.py --smoke-test verification\source
```

Open a saved project with `--project path\to\design.manifold.json`. Combine `--project` with `--smoke-test` to verify that project as well: the check rebuilds it, saves and reloads its external references, exports STEP/STL/CSV, and checks the STEP solid and volume after readback. Keep verification output containing private geometry outside public release folders.

Use `--render-benchmark verification\graphics` to measure the native display, save Solid/X-ray/Section screenshots, and check that camera changes do not upload the mesh again. This diagnostic also accepts `--project`. Its timing includes synchronous image readback, so it is conservative compared with ordinary interaction. For software-renderer troubleshooting, set the process environment variable `MANIFOLD_STUDIO_RENDERER=software` before launching.

Rebuild the portable folder with `.\.venv\Scripts\python.exe tools\build.py`. Each build uses a fresh `portable` folder, adding a numeric suffix when a previous build exists; `build/latest-portable.txt` records the latest location. The generated `requirements-lock.txt` records the actual build environment. The CAD export smoke test can also run directly against the packaged executable:

```powershell
$studioFolder = Get-Content .\build\latest-portable.txt
& (Join-Path $studioFolder 'ManifoldDesignStudio.exe') --smoke-test verification\portable
```

## Source map

- `manifold_studio/model.py`: versioned project schema, face coordinates, bounds validation, and atomic project saving.
- `manifold_studio/circuit.py`: portable circuit components, ports, wires, named circuit lines, and connection list persistence.
- `manifold_studio/circuit_widget.py`: separate circuit canvas, symbol palette, wiring, component properties, and manual manifold links.
- `manifold_studio/circuit_lines.py`: shared overlap spacing, curved crossing marks, and underpass clearances for display and DXF export.
- `manifold_studio/circuit_routing.py`: bounded orthogonal routing around symbol bodies and labels, with exact port escapes and retained manual bends.
- `manifold_studio/circuit_route_edit.py`: local segment edits, reusable port leads, corner/loop cleanup, and surviving-run constraints.
- `manifold_studio/ai_widget.py`: optional streaming assistant, connection setup, and reviewed circuit-draft workflow.
- `manifold_studio/ai_connection.py`: provider protocols, request limits, and encrypted per-user credentials.
- `manifold_studio/ai_design.py`: compact design summaries and validated data-only circuit proposals.
- `manifold_studio/symbol_editor.py`: vector drawing and port-anchor editor for DXF symbols.
- `manifold_studio/symbol_library.py`: editable, versioned DXF library import/export and per-user storage.
- `manifold_studio/geometry.py`: exact cuts, meshing, STEP/STL export, and CSV schedule.
- `manifold_studio/library.py`: original JSON library validation, explicit profiles, unit conversion, and source provenance.
- `manifold_studio/library_dialog.py`: library search, profile preview, JSON import/export, and placement controls.
- `manifold_studio/imported_models.py`: local STEP inspection, exact cutting-shape extraction, placement, and source integrity checks.
- `manifold_studio/viewport.py`: orbitable 3D solid display.
- `manifold_studio/keyboard_nudge.py`: fixed-distance, screen-directed movement within the selected feature's face.
- `manifold_studio/cad_viewport.py`: native Open CASCADE rendering within Qt's framebuffer, camera mapping, antialiasing, and context lifecycle.
- `manifold_studio/cad_presentation.py`: display-only fine meshes, CAD face boundaries, materials, lighting, and per-face inspection styling.
- `manifold_studio/gl_viewport.py`: legacy OpenGL diagnostics and context probing.
- `manifold_studio/software_renderer.py`: fast movement preview for the CPU fallback.
- `manifold_studio/spacemouse_sdk.py`: original adapter for the driver-installed 3Dconnexion SDK 4 Navigation Library.
- `manifold_studio/sun_downloads.py`: explicitly requested official STEP downloads and local provenance/cache handling.
- `manifold_studio/sun_library_dialog.py`: background download, cancellation, and local model selection.
- `manifold_studio/cavity_frames.py`: conservative geometric entry-frame suggestions requiring review.
- `manifold_studio/section_view.py`: non-destructive exact sections with capped passage openings.
- `manifold_studio/placement_dialog.py`: quick face/position/rotation edits and numeric nudges.
- `manifold_studio/gui.py`: project, feature, and export interface.
- `manifold_studio/app.py`: desktop entry point and packaged-build verification.
- `tests/`: data validation and geometric regression tests.

Library files can be authored independently using the documented format; no external catalog conversion is part of the build.
