"""Manual line routes are detached, validated edits in the existing schema."""
import copy

import pytest

from manifold_studio import circuit, model


def routed_document():
    doc = circuit.CircuitDocument()
    snapshot = {'name': 'Original route model anchor',
                'primitives': [dict(type='line', x1=-1., y1=0., x2=0., y2=0.)],
                'ports': [dict(id='P', name='Connection', x=0., y=0.)]}
    first = doc.add_component('original:route-anchor', 'FIRST', snapshot, -30, 0)
    second = doc.add_component('original:route-anchor', 'SECOND', snapshot, 30, 0)
    wire = doc.connect((first.id, 'P'), (second.id, 'P'), 'PRESSURE')
    return doc, wire.id


def test_route_edit_keeps_ports_names_and_connections_and_roundtrips(tmp_path):
    doc, wire_id = routed_document()
    before, nets = copy.deepcopy(doc.wire(wire_id)), doc.netlist()
    bends = [[-25., 0.], [-25., 5.], [25., 5.], [25., 0.]]
    result = doc.set_wire_bends(wire_id, bends)
    bends[0][0] = 999
    assert result.bends[0] == (-25., 0.)
    assert (result.start, result.end, result.net, result.id) == (before.start, before.end, before.net, before.id)
    assert doc.netlist() == nets
    project = model.Project(name='Original routed project', circuit=doc)
    path = tmp_path / 'routing.manifold.json'
    model.save_project(project, path)
    assert model.load_project(path) == project
    doc.set_wire_bends(wire_id, [])
    assert not doc.wire(wire_id).bends and doc.netlist() == nets


@pytest.mark.parametrize('bends', ['bad', [(0, float('nan'))], [(True, 1)], [(0,)], [(0, 0)] * 129])
def test_invalid_route_cannot_partially_replace_the_old_bends(bends):
    doc, wire_id = routed_document()
    doc.set_wire_bends(wire_id, [(-20, 8), (20, 8)])
    before = copy.deepcopy(doc)
    with pytest.raises(circuit.CircuitError):
        doc.set_wire_bends(wire_id, bends)
    assert doc == before
