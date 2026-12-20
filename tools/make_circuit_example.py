"""Build an original, editable circuit/manifold example from our DXF symbols."""
from pathlib import Path
import copy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from manifold_studio import model
from manifold_studio.circuit import CircuitDocument, CircuitEndpoint
from manifold_studio.symbol_library import SymbolLibrary


def build_example():
    library = SymbolLibrary()
    project = model.demo_project()
    project.name = "Original circuit canvas demonstration"
    doc = CircuitDocument(name="Illustrative cylinder circuit")
    components = {}
    for key, symbol_id, tag, x, y, rotation in (
        ("pump", "basic:pump-fixed", "P1", -55, 5, 0),
        ("reservoir", "basic:reservoir", "T1", -55, -85, 0),
        ("filter", "basic:filter", "F1", -55, -40, 90),
        ("relief", "basic:relief-valve", "RV1", -15, -25, 0),
        ("valve", "basic:directional-4-3-closed", "V1", 25, 20, 0),
        ("cylinder", "basic:cylinder-double", "CYL1", 25, 90, 0),
        ("gauge", "basic:pressure-gauge", "G1", -15, 70, 0),
    ):
        entry = library.get(symbol_id)
        snapshot = {name: copy.deepcopy(entry[name]) for name in ("name", "category", "ports", "sources", "authorship")}
        snapshot["primitives"] = library.geometry(symbol_id)
        link = project.bores[0].id if key == "valve" else None
        components[key] = doc.add_component(symbol_id, tag, snapshot, x, y, rotation, link)

    def connect(a, ap, b, bp, net, bends=()):
        doc.connect(CircuitEndpoint(components[a].id, ap), CircuitEndpoint(components[b].id, bp), net, bends)

    connect("pump", "S", "filter", "OUT", "TANK")
    connect("filter", "IN", "reservoir", "T", "TANK")
    connect("pump", "P", "valve", "P", "PRESSURE", [(-35, 20), (-35, 10)])
    connect("pump", "P", "relief", "P", "PRESSURE", [(-35, 20), (-35, -40)])
    connect("pump", "P", "gauge", "P", "PRESSURE", [(-55, 58)])
    connect("relief", "T", "reservoir", "T", "TANK", [(70, -10), (70, -75)])
    connect("valve", "T", "reservoir", "T", "TANK", [(90, 10), (90, -75)])
    connect("valve", "A", "cylinder", "A", "WORK_A", [(4, 30), (4, 78)])
    connect("valve", "B", "cylinder", "B", "WORK_B", [(50, 30), (50, 78)])
    project.circuit = doc
    return project


if __name__ == "__main__":
    path = ROOT / "examples" / "circuit-demo.manifold.json"
    model.save_project(build_example(), path)
    print(path)
