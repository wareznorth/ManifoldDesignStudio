"""Generate original editable DXF hydraulic teaching symbols.

Reference conventions were reviewed in manufacturer-hosted material. This
script creates original linework; it does not trace or redistribute charts,
manufacturer CAD files, or the text of a symbol standard.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from manifold_studio.symbol_library import LIBRARY_FORMAT, LIBRARY_VERSION, _atomic_bytes, write_dxf

HYDRAFORCE = {
    "title": "HydraForce Solenoid Training Manual, Appendix B: Hydraulic Symbols",
    "url": "https://www.hydraforce.com/globalassets/forms/solenoid-training-manual.pdf",
}
PARKER = {
    "title": "Parker Catalog 0700P: Fluid Power Graphic Symbols",
    "url": "https://www.parker.com/content/dam/Parker-com/Literature/Literature-Files/pneumatic/Literature/FRL/0700P/0700P_Engineering_Data.pdf",
}
FESTO = {
    "title": "Festo Didactic Fluid Power Product Guide: Hydraulic Symbol Teaching Materials",
    "url": "https://media.festo.com/media/156206_documentation.pdf",
}


def line(x1, y1, x2, y2, **style):
    return dict(type="line", x1=x1, y1=y1, x2=x2, y2=y2, **style)


def poly(points, closed=False, fill=False, **style):
    return dict(type="polyline", points=[list(point) for point in points], closed=closed, fill=fill, **style)


def circle(x, y, radius):
    return dict(type="circle", cx=x, cy=y, r=radius)


def arc(x, y, radius, start, end):
    return dict(type="arc", cx=x, cy=y, r=radius, start=start, end=end)


def text(x, y, value, height=2.5):
    return dict(type="text", x=x, y=y, text=value, height=height, rotation=0.)


def rectangle(left, bottom, right, top):
    return poly([(left, bottom), (right, bottom), (right, top), (left, top)], True)


def arrow(x1, y1, x2, y2, head=1.7):
    dx, dy = x2-x1, y2-y1
    length = math.hypot(dx, dy)
    ux, uy = dx/length, dy/length
    bx, by = x2-head*ux, y2-head*uy
    return [line(x1, y1, bx, by), poly([(x2, y2), (bx-.45*head*uy, by+.45*head*ux),
                                     (bx+.45*head*uy, by-.45*head*ux)], True, True)]


def spring(x1, y, length=8, amplitude=1.4):
    points = [(x1, y)]
    for index in range(1, 8):
        points.append((x1+length*index/8, y+(amplitude if index % 2 else -amplitude)))
    points.append((x1+length, y))
    return poly(points)


def port(identifier, x, y):
    return dict(id=identifier, name=identifier, x=x, y=y)


def shut(x, y, horizontal=True):
    return line(x-1.3, y, x+1.3, y) if horizontal else line(x, y-1.3, x, y+1.3)


def actuator_spring(left, right):
    return [rectangle(left-6, -3, left-1, 3), line(left-6, -3, left-1, 3),
            line(left-1, 0, left, 0), spring(right, 0)]


def definitions():
    result = []
    def add(identifier, name, category, primitives, ports, prefix, description="", sources=None):
        result.append(dict(id="basic:"+identifier, name=name, category=category,
                           dxf="basic-"+identifier+".dxf", primitives=primitives, ports=ports,
                           reference_prefix=prefix, description=description,
                           sources=sources or [HYDRAFORCE, PARKER], authorship="original"))

    add("pump-fixed", "Fixed-displacement hydraulic pump", "Pumps and motors",
        [circle(0, 0, 6.5), line(0, 6.5, 0, 15), line(0, -6.5, 0, -15),
         line(-6.5, 0, -12, 0), line(-6.5, -1.2, -12, -1.2),
         poly([(-2, 1), (2, 1), (0, 5)], True, True)],
        [port("S", 0, -15), port("P", 0, 15)], "P",
        "Single-direction fixed-displacement liquid pump. Filled triangle points outward; shaft is mechanical.")
    add("motor-fixed", "Fixed-displacement hydraulic motor", "Pumps and motors",
        [circle(0, 0, 6.5), line(0, 6.5, 0, 15), line(0, -6.5, 0, -15),
         line(6.5, 0, 12, 0), line(6.5, -1.2, 12, -1.2),
         poly([(-2, 5), (2, 5), (0, 1)], True, True)],
        [port("A", 0, 15), port("B", 0, -15)], "M",
        "Single-direction fixed-displacement liquid motor. Filled triangle points inward.")
    add("reservoir", "Open hydraulic reservoir", "Supply and storage",
        [poly([(-6, 2), (-6, -5), (6, -5), (6, 2)]), line(-5, -2, 5, -2), line(0, 10, 0, -3)],
        [port("T", 0, 10)], "T", "Open reservoir with a submerged return connection.")

    cylinder = [poly([(-10, -5), (-10, 5), (8, 5), (8, 1)]),
                poly([(-10, -5), (8, -5), (8, -1)]), line(1, -5, 1, 5),
                line(1, 1, 18, 1), line(1, -1, 18, -1), line(18, -1, 18, 1),
                line(-7, -5, -7, -12)]
    add("cylinder-double", "Double-acting single-rod cylinder", "Actuators",
        cylinder+[line(5, -5, 5, -12)], [port("A", -7, -12), port("B", 5, -12)], "CYL",
        "Cap-end and rod-end fluid connections; rod extension is mechanical.")
    add("cylinder-single", "Single-acting spring-return cylinder", "Actuators",
        cylinder+[spring(1.5, 0, 5.5, 2)], [port("A", -7, -12)], "CYL",
        "One hydraulic connection with a mechanical return spring.")
    add("check-valve", "Check valve", "Flow controls",
        [line(-15, 0, -4, 0), poly([(-4, -3), (0, 0), (-4, 3)]), circle(2, 0, 2), line(4, 0, 15, 0)],
        [port("IN", -15, 0), port("OUT", 15, 0)], "CV",
        "Simplified ball/seat non-return valve; free flow is from IN to OUT.")
    add("flow-control", "Adjustable flow restrictor", "Flow controls",
        [line(-15, 0, 15, 0), arc(-4, 0, 3.4, -60, 60), arc(4, 0, 3.4, 120, 240)]
        +arrow(-5, -6, 5, 6), [port("A", -15, 0), port("B", 15, 0)], "FCV",
        "Adjustable two-port restriction; no pressure compensation or bypass check is implied.")
    add("relief-valve", "Adjustable pressure relief valve", "Pressure controls",
        [rectangle(-4, -4, 4, 4), line(0, -15, 0, -4), line(0, 4, 0, 15),
         spring(4, 0), poly([(0, -9), (-8, -9), (-8, 0), (-4, 0)], dashed=True)]
        +arrow(0, -3, 0, 3, 1.4)+arrow(7, -4, 11, 4, 1.3),
        [port("P", 0, -15), port("T", 0, 15)], "RV",
        "Simplified direct-acting adjustable relief function with inlet pressure pilot and spring setting.")
    add("pressure-gauge", "Pressure gauge", "Measurement",
        [circle(0, 2, 5), line(0, -3, 0, -12), line(-2.5, -.5, 2.5, 4.5), arc(0, 2, 3.8, 45, 135)],
        [port("P", 0, -12)], "PG", "Single fluid-pressure measuring connection.")
    add("filter", "Hydraulic filter", "Conditioning",
        [poly([(-6, 0), (0, 6), (6, 0), (0, -6)], True), line(-15, 0, -6, 0), line(6, 0, 15, 0),
         line(0, -5, 0, 5, dashed=True)], [port("IN", -15, 0), port("OUT", 15, 0)], "F",
        "Basic in-line fluid filter; no bypass or clogging indicator is implied.")

    closed = [rectangle(-15, -5, 15, 5), line(-5, -5, -5, 5), line(5, -5, 5, 5)]
    closed += [line(-2.5, 10, -2.5, 3), shut(-2.5, 3), line(2.5, 10, 2.5, 3), shut(2.5, 3),
               line(-2.5, -10, -2.5, -3), shut(-2.5, -3), line(2.5, -10, 2.5, -3), shut(2.5, -3)]
    closed += arrow(-12.5, -3.5, -12.5, 3.5, 1.3)+arrow(-7.5, 3.5, -7.5, -3.5, 1.3)
    closed += arrow(7.5, -3.5, 12.5, 3.5, 1.3)+arrow(7.5, 3.5, 12.5, -3.5, 1.3)
    closed += [spring(-23, 0), spring(15, 0)]
    add("directional-4-3-closed", "4/3 directional valve - closed center", "Directional valves", closed,
        [port("A", -2.5, 10), port("B", 2.5, 10), port("P", -2.5, -10), port("T", 2.5, -10)],
        "DCV", "Three positions, four ports, blocked center, spring centered. Actuation method is intentionally unspecified.")

    three = [rectangle(-10, -5, 10, 5), line(0, -5, 0, 5), line(5, 10, 5, 5),
             line(2.5, -10, 2.5, -3), shut(2.5, -3), line(7.5, -10, 7.5, -5),
             line(5, 5, 5, 1), line(-2.5, -5, -2.5, -3), shut(-2.5, -3)]
    three += arrow(5, 1, 7.5, -5, 1.3)+arrow(-7.5, -5, -5, 5, 1.3)+actuator_spring(-10, 10)
    add("directional-3-2-nc", "3/2 directional valve - normally closed", "Directional valves", three,
        [port("A", 5, 10), port("P", 2.5, -10), port("T", 7.5, -10)], "DCV",
        "Two-position solenoid/spring valve. Normal position blocks P and connects A to T; actuated position connects P to A.")
    two = [rectangle(-10, -5, 10, 5), line(0, -5, 0, 5),
           line(5, 10, 5, 3), shut(5, 3), line(5, -10, 5, -3), shut(5, -3)]
    two += arrow(-5, -5, -5, 5, 1.5)+actuator_spring(-10, 10)
    add("directional-2-2-nc", "2/2 directional valve - normally closed", "Directional valves", two,
        [port("A", 5, 10), port("P", 5, -10)], "DCV",
        "Two-position solenoid/spring shut-off valve. Normal position is blocked; actuated position opens P to A.")
    add("accumulator", "Gas accumulator - simplified", "Supply and storage",
        [arc(0, 4, 4, 0, 180), arc(0, -4, 4, 180, 360), line(-4, -4, -4, 4),
         line(4, -4, 4, 4), line(-4, 1, 4, 1), line(0, -8, 0, -15), text(-2.2, 3, "N2", 2.3)],
        [port("P", 0, -15)], "ACC",
        "Illustrative gas/liquid accumulator with separator. Select a specific accumulator type for production documentation.",
        [HYDRAFORCE, FESTO])
    for identifier, name, letter in (("external-pressure", "External pressure port", "P"),
                                     ("external-return", "External return port", "T")):
        add(identifier, name, "Connections", [circle(0, 0, 3.5), text(-1.1, -1.3, letter, 3), line(0, -3.5, 0, -10)],
            [port(letter, 0, -10)], "PORT",
            "Named external circuit connection marker, not a pressure source or a simulation element.")
    return result


def main(destination=None):
    import json
    destination = Path(destination) if destination is not None else ROOT / "manifold_studio/symbols"
    destination.mkdir(parents=True, exist_ok=True)
    entries = definitions()
    for entry in entries:
        write_dxf(destination / entry["dxf"], entry.pop("primitives"))
    document = dict(format=LIBRARY_FORMAT, version=LIBRARY_VERSION, name="Original hydraulic starter symbols",
                    description="Original editable linework based on public fluid-power conventions; not a certified symbol standard.",
                    entries=entries)
    _atomic_bytes(destination / "symbols.json", (json.dumps(document, indent=2, ensure_ascii=False)+"\n").encode("utf-8"))
    print(f"Generated {len(entries)} original DXF hydraulic symbols in {destination}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
