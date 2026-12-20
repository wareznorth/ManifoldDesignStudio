# Verification

## GitHub source preparation

The public repository uses the application source as its root. A strict export
allowlist excludes the surrounding installer/analysis workspace, private designs,
local manufacturer downloads, credentials, generated builds, and diagnostic data.
The export retains all upstream notices and the full GPL-3.0-only project license.
Source release packaging reuses the same validated file selection. Windows CI and
contribution/upload instructions are included; the hosted workflow has not yet run.

- The full regression run passed 1,249 tests with one Windows symlink-privilege
  skip. A font-dependent label-clearance fixture now targets measured painted
  geometry; production routing behavior was unchanged.
- The final focused GitHub export checks passed 19 tests with one symlink skip,
  including a newer deep-notice-path case. Actual folder and ZIP exports passed
  cavity/symbol provenance gates, content checks, and archive integrity checks.
- Vendor-specific audit strings and fixtures were removed from the public source.
  Structural retired-file/catalog-field checks remain. The focused cavity,
  symbol, and GitHub export checks passed 87 tests with one symlink skip.
- Dependency consistency and CAD/STEP/project smoke checks passed using only
  original bundled examples. The final prepared repository is also checked by
  running the CAD/project smoke command from its own source folder.

Version 0.14.3 adds port snapping when inserting circuit connections. Both clicks choose the nearest eligible anchor within 12 logical viewport pixels, independent of drawing zoom. An orange ring and component/port label identify the target, and the preview ends at the exact port center. Clicks recompute the target, the starting port is excluded, and cancellation clears transient graphics without editing the project.

- Fourteen snap regressions cover the radius at four zoom levels, rotated/live port positions, dense-port selection, off-anchor mouse clicks, exact preview/endpoints, passive markers, stale-hover rejection, Escape/mode/document cancellation, viewport leave, wheel/pan refresh, conflicting line names, and Select mode isolation.
- The snap and existing canvas checks passed 32 tests. Another 96 segment/cleanup/crossing/overlap/branch/obstacle/project/AI checks passed, for 128 checks across the changed interactions and adjacent behavior.
- The actual 0.14.3 portable app accepted both connection clicks 10 pixels off the DCV1.A/CYL1.A dots. The ring, target label, and exact snapped preview were visually checked; Save/readback retained the exact port pair, untouched second connection, and fixed component positions. All five packaged circuit modules match the tested source, and restricted-PATH CAD/STEP/project round trips passed.

The following results describe the previous 0.14.2 release:

Version 0.14.2 prevents staircases from accumulating during segment adjustments. Short terminal leads select their existing parallel main run, and repeated movements reuse the original port elbow. Local cleanup merges collapsed corners and removes retraces/self-crossing loops while preserving unrelated manual bends. The requested surviving run is held at its chosen position; a move into component/tag clearance or one displaced by routing is rejected. Invalid drag positions retain the last clean preview, and releasing commits at most that one clean edit. Changes without a visible effect do not enter history. Unrelated port T contacts retain their port and interrupt only the through-line, preserving monochrome clarity.

- Thirty-two pure route-edit regressions cover repeated endpoint edits, reversal/transposition, old nested jogs, corner collapse, loops, exact ports, detached inputs, preserved manual geometry, and requested-span metadata that excludes unchanged port escapes.
- Nine cleanup regressions use the actual valve/cylinder geometry, repeat endpoint and back-and-forth movements, exercise blocked positions with/without a previous valid preview, and verify exact ports, unaffected other lines, saved bends, round trips, and one real MainWindow Undo step.
- A native-font monochrome preview passed eight endpoint adjustments with a stable six-point route, exact ports, and a saved project round trip; the resulting drawing was visually inspected.
- The final focused routing/editing/canvas/project/AI regression run passed 225 tests. Additional checks cover component/tag blocking, no invisible history entries, and unrelated foreign-port contacts without false junctions.
- The actual 0.14.2 portable app passed two repeated native mouse drags and Save. Readback retained four bends (a six-point route), exact A/B port connections, fixed component positions, and the untouched second line. Its five packaged circuit modules match the tested source bytecode, and restricted-PATH CAD/STEP/project round trips passed.

The following results describe the previous 0.14.1 release:

Version 0.14.1 fixes invisible connections in branched circuits. Exact component/port identities preserve genuine shared trunks during overlap spacing, and automatic routes plan directly between owner-port escapes. A route that reaches its spacing limit no longer suppresses stable independent connections. Routing errors remain visible when returning to Connect ports. Curved crossing gaps also preserve physical stroke clearance through merged jumps.

- Five independent branch regressions reproduce the original seven-connection native layout using the bundled symbols, with named and unnamed connections, exact endpoints, foreign-body clearance, distinct pump pressure/suction ports, and visible cylinder lines while another port is blocked.
- The final focused routing/geometry/canvas/project/AI regression run passed 180 tests. The actual saved seven-connection layout also passed a direct source check with all routes visible and no routing errors.
- The actual 0.14.1 portable app opened a six-connection copy of that layout. Native Connect ports clicks on P1.P and DCV1.P created a visible seventh connection while the existing routes remained visible. The result was saved through the app and read back with the exact port pair. The executable also passed restricted-PATH CAD/STEP/project round trips, and its four circuit modules match the tested source bytecode.

The following results describe the previous 0.14.0 release:

Version 0.14.0 adds component-aware circuit routing and individual segment editing. Automatic connections use bounded Manhattan routing around transformed artwork and component tags, with exact owner-port escapes. Safe manual bends remain editable and persistent. Obstacle-aware overlap lanes, retrace simplification, and a gap fallback for blocked crossing humps keep detours distinct without drawing through symbols. Clicking a straight segment exposes a drag handle; arrows adjust its perpendicular position by 1 mm, Shift by 0.1 mm, or Ctrl by 10 mm. Escape cancels a drag and Auto route resets manual bends. Blocked ports are reported, and incomplete circuit DXF export is rejected before writing.

- The focused geometry/routing/canvas/project/AI regression run passed 171 tests. It covers rotated/foreign/owner bodies, tags, exact endpoints, generated portal joins, reversed routing, occupied detours, bounded searches, monotone simplification, jump clearance, monochrome DXF parity, and existing circuit/AI behavior.
- Fifteen segment checks include actual canvas mouse events, live preview without edits, one commit on release, normal/fine/coarse and vertical keyboard steps, deferred repeated nudges, text focus, Escape/no-op/rejected movement, Auto route reset, and project round trips. A MainWindow integration check proves one history step, Undo/Redo, unchanged CAD, and saved route persistence.
- A native-font monochrome preview of the actual 4/3 valve, external pressure symbol, and return connection was visually inspected. The foreign return line bypasses the pressure symbol and tag, stays distinct from the pressure connection, and contains no generated diagonal shortcuts.
- The frozen 0.14.0 executable passed CAD/STEP/project round trips with PATH restricted to Windows System32. All four packaged circuit modules match the tested source bytecode. Windows was locked during final desktop verification, so a live check of the frozen app's segment controls and a saved copy of the open user layout remain unperformed; the source Qt mouse/key checks and native-font preview passed.

The following results describe the previous 0.13.2 release:

Version 0.13.2 separates overlapping orthogonal circuit runs into parallel display lanes. Five-millimetre spacing, short port fanouts, and shifted internal bends keep each route traceable without changing its exact endpoints, saved bends, line names, or logical connections. Existing parallel runs reserve their space. Line names follow displayed lanes, and adjacent vertical names sit outside the line pair. Crossing jumps apply to the separated routes; the canvas and DXF share the resulting geometry.

- Eight new canvas/export cases passed, covering horizontal/vertical monochrome clearance, independent hit targets, adjacent valve P/T ports, true shared-port branches, live movement, horizontal/vertical label clarity, unchanged connectivity, and DXF readback parity.
- All 31 pure geometry checks passed, including occupied-lane reservations, unrelated endpoint clearance, fan separation from existing perpendicular lines and other fans, short/coincident-port routes, deterministic reversal/order across baseline groups, and the existing crossing/jump cases.
- The focused geometry/canvas/project/AI regression run passed 96 tests, including the eight overlap cases. A native-font monochrome preview of the actual 4/3 valve P/T paths was visually inspected.
- The frozen 0.13.2 executable passed CAD/STEP/project round trips with PATH restricted to Windows System32. The actual portable app opened the overlapping-route fixture; its distinct P/T lanes, labels, and crossing jump were visually checked. A DXF exported through the app was read back with both spaced lanes, a real crossing arc, a monochrome drawing layer, and preserved component/line names.

The following results describe the previous 0.13.1 release:

Version 0.13.1 adds automatic circuit line jumps for monochrome drawing clarity. Curved bridges and real underpass gaps share geometry between the canvas, AI draft preview, and DXF export. Crossings update during component movement, including routes not incident to the moved component. Labels avoid the bridge, and open arcs remain selectable along their stroke. Shared port connections retain their original appearance and connectivity; projects require no format conversion.

- Twenty pure geometry checks passed, covering orthogonal/oblique crossings, artificial midpoint vertices, deterministic reversal/order, endpoint connections, closely spaced/merged jumps, tight-crossing gaps, nearby parallel segments, intersecting arcs, detached output, and spatial-index candidate filtering.
- Seven canvas/export checks passed: equal-black strokes remain separate at crossings, selection/highlighting preserves clearance, labels share clear canvas/DXF anchors, parallel cylinder work-line names remain on opposite sides, live movement recomputes other lines, true shared ports remain joined, and exported DXF uses real ARC entities and interrupted LINE entities without changing the project graph.
- The focused circuit/canvas/project/AI regression run passed 77 tests. A native-font black-and-white preview of the actual display paths was visually inspected.
- The final frozen 0.13.1 executable passed CAD/STEP/project round trips with PATH restricted to Windows System32. Its circuit view was visually checked, and a DXF exported through the native app was read back with three real crossing arcs, a monochrome drawing layer, preserved component/line names, and separated cylinder work-line labels.

The following results describe the previous 0.13.0 release:

Version 0.13.0 adds an optional AI assistant with explicit-send OpenAI Responses and OpenAI-compatible connections, streamed replies, per-user Windows-protected keys, compact design summaries, and reviewed circuit drafts. Applying a valid draft shares the ordinary project validation and Undo history; AI proposals cannot change the 3D solid or run code.

- The full regression run passed 1,020 tests. Final AI-specific checks passed 116 tests, including subsequent context-truncation and UI-lifetime refinements; these counts overlap.
- Transport/settings checks cover both provider protocols with local synthetic HTTP responses, completion/refusal/error handling, request bounds, redirects, cancellation, endpoint key isolation, atomic preferences, and real Windows credential encryption round trips. No live cloud account or paid request was used for these checks.
- Proposal checks exercise known library symbols and ports, circuit-only operations, finite bounds, malformed JSON and unsupported actions, private-path-free context, stale fingerprints, and a five-symbol/seven-connection/four-line circuit draft.
- Assistant UI checks exercise explicit Send/Test, background streaming, context controls, endpoint conversation isolation, remembered credentials, preview-only drafts, single-use/stale apply protection, cancellation and late callbacks, and clean repeated widget shutdown.
- Main-window integration checks prove that preparation is inert, acceptance creates one Undo step, Undo/Redo restores the design, stale/invalid/repeated proposals are rejected, and circuit edits preserve the CAD result and camera.
- The actual portable app passed explicit connection testing, streamed chat with the current design summary, circuit-draft drawing/review, Apply, and Undo against a deterministic loopback HTTP fixture. No authentication was forwarded to the local fixture. The demo returned to its saved clean state, and closing the assistant/preview and main window completed successfully.
- The frozen executable passed CAD/STEP/project round trips with PATH restricted to Windows System32. No live cloud provider account was exercised; users supply their own key or local model server.

The following results describe the previous 0.12.1 release:

Version 0.12.1 updates the Circuit workspace vocabulary to Line name, Port connections, Circuit lines, and Connection list. Tooltips distinguish component ports, logical circuit lines, and physical 3D passages. Status messages, validation messages, and the connection-list export dialog use the same terms. The CSV heading is now Line name; existing project and JSON export keys and connectivity behavior remain compatible.

- All 72 existing circuit core, canvas, and combined-project tests passed after the terminology update. These exercise connection naming, conflict rejection, shared editing, exports, and project round trips.
- The saved pump-and-cylinder demo retained its five components, seven connections, and four circuit lines through load and project round trip. CSV and JSON connection-list exports passed with the new CSV heading and compatible JSON format.
- The frozen 0.12.1 executable passed CAD/STEP/project smoke checks with PATH restricted to Windows System32. The existing demo was opened in the real portable app, and the renamed canvas controls and connection-list export dialog were visually checked.

The following results describe the previous 0.12.0 release:

Version 0.12.0 adds the Circuit workspace and an editable library of sixteen original hydraulic DXF symbols. Circuit ports, wires, tags, named nets, and manual component-to-manifold links are saved with the project and share Undo/Redo history.

- The regression run passed 883 tests. The final circuit/core/UI/library/project/release checks passed 134 tests, including cases added after the regression run began. Existing manifold-only projects remain compatible.
- All sixteen original DXFs were read back and visually reviewed as a gallery. Filled hydraulic triangles, units, port anchors, original authorship, and manufacturer reference provenance are validated by a dedicated symbol release gate. Failed DXF/manifest writes preserve previous library files.
- A real native Qt workflow placed and connected symbols, assigned a named net, linked a component to a cavity, followed that link into native 3D, and exercised shared Undo/Redo. It saved/reloaded the combined project, exported circuit DXF and a CSV net list, and drew/saved a new DXF symbol in the editor. The manifold result object, geometry records, and camera remained unchanged by circuit edits.
- Populated and minimum-size circuit/editor layouts were visually reviewed. The palette wraps long names; the properties panel scrolls. Loaded drawings fit on first display. Native 3D navigation pauses while the Circuit tab is active.
- The frozen executable passed CAD/STEP/project checks and matches all 21 final source modules. With PATH restricted to Windows System32, it opened the combined circuit example, rendered the Circuit canvas, initialized all sixteen user-library DXFs, captured the window, and exited without missing-module or graphics errors.

Circuit net data describes diagram intent. Manual feature associations do not yet map logical ports to verified 3D cavity working regions or automatically check hydraulic connectivity, route drillings, or simulate the circuit.

The following results describe the previous 0.11.1 release:

Version 0.11.1 adds arrow-key movement of the selected cavity while the 3D viewport has keyboard focus. Moves follow screen direction within the cavity's existing face, using 1 mm steps, Shift for 0.1 mm, and Ctrl for 10 mm.

- 145 new keyboard checks passed: 123 projection/direction cases and 22 GUI cases. Coverage includes all faces, camera roll, fine/coarse modifiers, imported STEP frame/source preservation, Undo/Redo, invalid boundaries and CAD failures, focus/gesture guards, and repeat throttling.
- Existing history, mouse-placement, and inspection GUI regression checks passed.
- A real native AIS viewport passed ordinary/fine/coarse arrow moves and Undo/Redo. Selection identity, face, and camera remained unchanged, and exactly three accepted steps produced three history edits. No modal warnings or native graphics errors occurred.
- Invalid moves leave project, CAD, history, and source files intact. Text editors, numeric inputs, and feature-list arrows retain their normal navigation behavior. Nearly edge-on faces request a view rotation in the status bar.
- The frozen executable passed CAD/STEP/project checks and matched all 17 final source modules, including the keyboard movement module. Native startup, whole-window capture, and clean shutdown passed with development paths removed.

The following results describe the previous 0.11.0 release:

Version 0.11.0 replaces the default Windows triangle renderer with Open CASCADE's native AIS / V3d CAD renderer, integrated with Qt's context and framebuffer. It uses smooth surface normals, neutral aluminum and studio lighting, fine display-only meshes, CAD boundaries, MSAA, and order-independent X-ray transparency.

- All 647 regression tests passed. New checks include 38 actual native-camera projection comparisons and 17 CAD-presentation checks. The native display copy leaves the canonical solid, project data, source triangulations, and export mesh unchanged.
- Native Solid, X-ray, and Section screenshots were visually reviewed on the Intel Iris Xe GPU. OpenGL 4.5 and 4× MSAA are active. Readback-inclusive source medians were approximately 17–21 ms; presentation uploads stayed constant throughout orbit and the project and full CAD volume remained unchanged.
- A real Qt mouse workflow passed face selection, movable cavity preview, placement, selection without editing, and dragging an existing cavity. Exactly the placement and move created history states. Native/SDK camera projection agreement was within 1.14e-13 pixels.
- Three real native-window create/render/close/delete cycles passed without WGL errors. Native framebuffer overlays and whole-window screenshot capture were checked.
- The OpenGL 3.3 compatibility path also passed all three display modes without shader or shutdown errors: Solid/Section retain 4× MSAA, while X-ray uses non-MSAA order-independent transparency. Filled internal walls were visually and numerically verified.
- The frozen executable passed CAD/STEP/project checks and native rendering with PATH restricted to Windows System32. Sixteen packaged modules match the final source. The packaged renderer uses AIS, OpenGL 4.5, and 4× MSAA; all three modes retain constant presentation counts during orbit. Packaged whole-window screenshots include placement/selection overlays. Readback-inclusive frozen medians were approximately 16.5–26.3 ms in this scene.

The following results describe the previous 0.10.0 release:

Version 0.10.0 adds Windows SpaceMouse navigation through the official 3Dconnexion SDK 4 Navigation Library. The application publishes its camera pose, orthographic projection, world bounds, selected bore bounds, and exact surface picking to the driver. The earlier raw-axis prototype is removed.

- All 592 regression tests passed against the final source.
- 103 SDK adapter, camera, and controller checks passed, including full camera roll, projection round trips, focus/modal gating, scene changes, pivot overlays, and exact picking through cavity openings. Camera navigation leaves project geometry and history unchanged.
- The installed official `TDxNavLib.dll` opened and activated a real SDK connection, used SpaceMouse frame timing, and closed cleanly. The user subsequently confirmed that navigation felt correct with the connected SpaceMouse Wireless.
- The frozen 0.10.0 executable passed CAD/project and STEP round-trip checks with development paths removed, including a local Sun model. Fourteen frozen modules, including the viewport and both SDK integration modules, match the tested source.
- The portable library audit passed. Vendor SDK source and runtime binaries are excluded; users supply the runtime by installing 3DxWare. The SDK credit is available under **3D mouse… / About 3Dconnexion SDK**.

The following results describe the previous 0.9.1 release:

Version 0.9.1 changes the display name to **Manifold Design Studio**, and uses `ManifoldDesignStudio` for the executable, portable folder, and release archive names. The existing Python package, library format identifier, user-data directory, and saved-settings namespace remain compatible.

- 110 targeted library, UI, download, workflow, and release-gate checks passed after the rename.
- The renamed main window and library were visually checked, including the minimum main-window size.
- Source CAD smoke checks passed with the new application name and updated original-library provenance.
- The frozen `ManifoldDesignStudio.exe` passed CAD/project checks with development paths removed, including the local Sun model. Its application report uses the new name and version 0.9.1; eleven frozen modules match the tested source.
- Previous 0.9.0 library files and projects were loaded successfully without converting their identifiers or geometry.

The following full-suite results are the 0.9.0 library-migration baseline:

Version 0.9.0 uses our version-1 JSON cavity library with two original parametric profiles and two Sun STEP references.

- 489 regression tests passed: 461 integration/rendering/geometry/history/download/UI/release-gate tests plus 28 library-core tests. Logs are retained in the private verification folder.
- Library tests cover finite dimensions and limits, explicit cylindrical/conical segments, units, port/source validation, duplicate IDs, detached provenance snapshots, and atomic-save failure preservation.
- UI tests cover original-profile placement, Sun designation handoff, matching local model selection, entry-frame review handoff, original definition authoring, JSON load/save, invalid-load preservation, and plain-text handling. Styled library/profile/authoring screenshots were visually reviewed.
- The actual frozen executable also passed its CAD/project smoke checks with PATH restricted to Windows system folders, including a fresh Sun T-11A model and an original cross drilling. Eleven frozen application modules match the final tested source bytecode.
- Source CAD smoke checks export and read back STEP, validate the solid and volume, and export STL, drilling schedules, and independent project provenance. The library example uses an original stepped profile including a conical tip.
- Fresh public T-10A and T-11A downloads were opened by Open CASCADE. Both declare inch units; the importer converts them to millimetres and proposes a stock-void frame requiring review. No manufacturer CAD files are included in releases.
- The release gate validates the bundled JSON and its provenance, rejects retired catalog artifacts/converters, detects inappropriate bundled CAD assets, and checks source and binary ZIP contents. Build and package tools run this gate automatically.
- Previous generated builds and release archives were moved outside the application source into a private analysis archive. User projects and local Sun models were preserved.

Sun starter entries identify official sources and model downloads. Detailed port working bands and locating-shoulder calibration are not supplied as validated definitions in this release. Arbitrary user-authored definitions require their own geometric and manufacturing validation.

Run the source tests with .venv/Scripts/python.exe -m pytest -q. The source and frozen executable support --smoke-test DIRECTORY, and the release audit is 	ools/audit_library_release.py --path DIRECTORY_OR_ZIP.
