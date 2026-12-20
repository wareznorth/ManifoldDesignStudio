# Circuit canvas and editable DXF library

The Circuit and Manifold 3D tabs share one project and Undo/Redo history. Circuit
edits do not rebuild or change the manifold solid. New/Open/Save apply to the
combined project. Existing manifold-only files remain readable. Projects use
an optional versioned circuit document and have a 16 MB file limit.

## Place, connect, and name components

Select a symbol from the left palette, then click the white canvas. Positions
snap to the drawing grid. Escape or Select ends placement. Drag components in
Select mode; use R or Rotate for quarter-turn rotation. Tags such as V1 and P1
are editable and must be unique. Middle-drag pans and the wheel zooms. Fit frames
the drawing. Text fields keep their normal editing behavior.

Connect ports starts wiring. Click near a blue symbol anchor, then near a second
anchor. The nearest port within 12 screen pixels gets an orange ring and a
component/port label. The preview snaps to that exact port; click to connect.
The snap distance stays the same on screen as you zoom. Moving away releases
the snap, and Escape cancels a pending connection. Wires use simple orthogonal
routes. Move a component to update attached wires.
Automatic routes go around component artwork and tags, including rotated
symbols. A connection leaves and enters its own symbol through its port;
unrelated lines bypass the symbol. Moving a component updates these detours.
Drawing-line crossings do not create a connection; wires must end on ports.
Crossing lines automatically show a curved jump and a small clearance in the
underpassing line, so separate lines remain clear in black-and-white drawings.
Very tight crossings use a small clearance gap when a curved jump cannot fit.
The marks update when components move and are retained as real arcs and gaps in
DXF exports. Shared connection ports remain joined without a jump. These are
drawing marks; they do not change circuit connections or line names.
Overlapping horizontal or vertical runs automatically separate into parallel
lanes with short connecting jogs. Each line stays attached to its original ports,
and its name follows the displayed lane. Lane spacing updates when components
move and is retained in DXF exports, so black-and-white drawings show the
individual routes even where they previously covered one another.
Connections sharing the same actual port can share a trunk before branching.
Different ports retain separate routes even when they belong to one component.
Valve-position arrows are symbol artwork, not simulated internal connections.

## Adjust a line route

In Select mode, click a straight line segment. A small square marks the selected
segment. Drag it sideways to reposition that run; its neighboring bends adjust
and its connection ports stay fixed. Horizontal runs move up/down, and vertical
runs move left/right. The preview keeps clear of symbols and updates line jumps.
Release to commit one Undo step, or press Escape to restore the original route.
Repeated adjustments reuse the existing port lead instead of adding smaller
elbows. Short port leads select their adjacent main run. Collapsed corners and
self-crossing loops are cleaned up locally; unrelated manual bends remain.
A position that would put the selected run through a symbol or force extra
detours is blocked. The preview stays at its last clean position, and releasing
there commits that clean result. Invisible changes do not create Undo steps.

With the canvas focused, arrow keys move the selected segment **1 mm**. Hold
**Shift** for **0.1 mm** steps or **Ctrl** for **10 mm**. Arrows in text fields
retain their ordinary editing behavior. Route adjustments save with the project
and are preserved in DXF exports. **Auto route** clears the selected connection's
manual bends and restores automatic routing; that reset is also undoable.

If overlapping symbols leave a port with no clear exit, the app reports the
blocked connection instead of drawing it through a symbol. Move the overlapping
components apart. DXF export waits until every connection has a clear route.

Set individual line names in Port connections, or select a wire and apply its
Line name. A connected group cannot carry conflicting names. Matching line names
group logical circuit intent, including named ports without drawn wires. The
Circuit lines browser highlights a line for inspection. Tags, ports, names, and
linework are retained in the project. Connection list exports logical
connectivity as JSON/CSV, including component IDs, port IDs, and any linked
manifold feature ID.

A port is a component connection, such as P, T, A, or B. A circuit line is the
group of ports and branches sharing a line name, such as PRESSURE or TANK. A
passage is a physical drilled channel in the 3D manifold. Naming a circuit line
does not create or verify a passage.

## Link to the manifold

Select a component, choose a 3D feature, then Apply component. Show linked feature
in 3D opens the Manifold tab and selects that feature. Selecting a linked feature
in 3D also identifies its circuit component. Deleting a cavity leaves its circuit
component in place and clears that association; Undo restores the cavity and link.

This is a manual component association. Logical symbol ports are not yet mapped
to verified working regions of the actual 3D cavity. The app does not currently
check hydraulic connectivity, automatically drill routes, or simulate a circuit.

## Edit or add symbols

The starter set contains fixed pumps and motors, a reservoir, single/double-acting
cylinders, check and flow valves, a relief valve, pressure gauge, filter,
2/2 and 3/2 normally closed valves, a 4/3 closed-center valve, a simplified gas
accumulator, and external pressure/return ports.

New opens a blank vector editor. Select Line, Rectangle, or Circle and click
two points. Text adds a label. Port adds a named connection anchor. Select moves
existing elements; the property fields edit exact coordinates and dimensions.
Delete removes the selection. Set the name, category, and tag prefix, then save.
Edit opens the selected palette symbol. Cancel preserves the saved library.

Library symbols are DXF drawings with JSON metadata for names, categories, ports,
and provenance. The writable copy is `%LOCALAPPDATA%/ManifoldStudio/symbols`.
The application never edits its bundled starter files. Saves replace drawings
and metadata atomically; failed saves preserve the previous definition.

Import symbol DXF reads common 2D line, circle, arc, polyline, filled solid,
text, and block geometry. Curves can be flattened to linework. Millimetres are
used internally and supported source units are converted. Unsupported entity
types are reported. Advanced CAD text styles and alignment are simplified;
review the imported symbol and add its anchors in the editor before use.

Placed components contain independent snapshots. Editing a library definition
affects new instances, while existing circuits retain their original drawing and
ports. Export symbol DXF writes the selected palette drawing. Export DXF above
the canvas exports the assembled circuit as flattened CAD linework and labels;
the combined project JSON remains the source of logical component and circuit line
data. Existing project and JSON export field names remain compatible. The CSV
export heading for the circuit line is now Line name.

## Drawing references

The 16 starter drawings are original application assets based on public
fluid-power symbol conventions, with manufacturer references recorded per symbol:

- [HydraForce Solenoid Training Manual, Appendix B](https://www.hydraforce.com/globalassets/forms/solenoid-training-manual.pdf)
- [Parker Fluid Power Graphic Symbols](https://www.parker.com/parkerimages/schrader/cat/english/VAL5fpgs.pdf)

The simplified symbols are editable diagram assets. Manufacturer chart pages,
vendor DXF files, and a copy of the ISO standard are not bundled.
