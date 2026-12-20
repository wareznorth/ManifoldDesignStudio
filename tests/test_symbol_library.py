"""Original symbols, portable DXF geometry, and failure-safe user editing."""
import copy
import json
from pathlib import Path

import ezdxf
import pytest

from manifold_studio import symbol_library as symbols


@pytest.fixture
def user_library(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return symbols.SymbolLibrary.user_default()


def test_original_starter_drawings_are_readable_with_explicit_ports():
    library = symbols.SymbolLibrary()
    assert len(library.entries) == 16
    assert len({entry['id'] for entry in library.entries}) == 16
    for entry in library.entries:
        assert entry['authorship'] == 'original'
        assert entry['sources'] and all(source['url'].startswith('https://') for source in entry['sources'])
        geometry = library.geometry(entry['id'])
        assert symbols.validate_primitives(geometry) == geometry
        assert symbols.validate_ports(entry['ports']) == entry['ports']
        assert entry['ports']
        endpoints = {(p['x1'], p['y1']) for p in geometry if p['type'] == 'line'}
        endpoints.update((p['x2'], p['y2']) for p in geometry if p['type'] == 'line')
        assert all((port['x'], port['y']) in endpoints for port in entry['ports'])


def test_liquid_pump_and_motor_keep_filled_triangles_and_opposite_flow_direction():
    library = symbols.SymbolLibrary()
    pump = next(p for p in library.geometry('basic:pump-fixed') if p.get('fill'))
    motor = next(p for p in library.geometry('basic:motor-fixed') if p.get('fill'))
    assert pump['type'] == motor['type'] == 'polyline'
    assert pump['closed'] and motor['closed']
    assert pump['points'][2] == [0, 5] and motor['points'][2] == [0, 1]
    doc = ezdxf.readfile(library.directory / library.get('basic:pump-fixed')['dxf'])
    assert len(doc.modelspace().query('SOLID')) == 1


def test_library_getters_return_detached_metadata_and_geometry():
    library = symbols.SymbolLibrary()
    entry = library.get('basic:pump-fixed')
    entry['ports'][0]['x'] = 123
    geometry = library.geometry(entry['id'])
    geometry[0]['r'] = 999
    assert library.get(entry['id'])['ports'][0]['x'] == 0
    assert library.geometry(entry['id'])[0]['r'] == 6.5


def test_user_library_initializes_once_and_never_modifies_bundled_originals(user_library):
    assert user_library.writable and user_library.path != symbols.BUNDLED_LIBRARY.resolve()
    original = symbols.BUNDLED_LIBRARY.read_bytes()
    entry = user_library.save_symbol('Original new symbol', 'Custom',
        [dict(type='line', x1=0, y1=0, x2=10, y2=0)], [dict(id='A', name='A', x=0, y=0)])
    reopened = symbols.SymbolLibrary.user_default()
    assert reopened.get(entry['id']) == entry and len(reopened.entries) == 17
    assert symbols.BUNDLED_LIBRARY.read_bytes() == original
    with pytest.raises(symbols.SymbolError):
        symbols.SymbolLibrary(writable=True)


def test_untracked_existing_dxf_is_preserved_during_library_initialization(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    folder = tmp_path/'ManifoldStudio/symbols'
    folder.mkdir(parents=True)
    unrelated = folder/'basic-pump-fixed.dxf'
    unrelated.write_bytes(b'Original untracked user bytes')
    library = symbols.SymbolLibrary.user_default()
    assert unrelated.read_bytes() == b'Original untracked user bytes'
    assert library.get('basic:pump-fixed')['dxf'].startswith('seed-')
    assert library.geometry('basic:pump-fixed')


def test_replace_symbol_keeps_identity_and_previous_circuit_snapshots(user_library):
    original = user_library.get('basic:pump-fixed')
    snapshot = dict(metadata=copy.deepcopy(original), geometry=user_library.geometry(original['id']))
    linework = user_library.geometry(original['id'])
    linework.append(dict(type='line', x1=-2, y1=-2, x2=2, y2=2))
    changed = user_library.save_symbol('User revised pump', original['category'], linework, original['ports'],
                                     symbol_id=original['id'], sources=original['sources'])
    assert changed['id'] == original['id'] and changed['dxf'] != original['dxf']
    assert len(user_library.entries) == 16
    assert changed['description'] == original['description']
    assert changed['reference_prefix'] == original['reference_prefix']
    assert len(user_library.geometry(original['id'])) == len(snapshot['geometry']) + 1
    assert snapshot['metadata'] == original and len(snapshot['geometry']) == 6


def test_failed_manifest_write_preserves_old_library_and_dxf(user_library, monkeypatch):
    before_manifest = user_library.path.read_bytes()
    original = user_library.get('basic:pump-fixed')
    original_file = user_library.directory/original['dxf']
    before_dxf = original_file.read_bytes()
    previous = set(user_library.directory.iterdir())
    writer = symbols._atomic_bytes
    def fail_manifest(path, data):
        if Path(path) == user_library.path:
            raise symbols.SymbolError('Original simulated write failure')
        return writer(path, data)
    monkeypatch.setattr(symbols, '_atomic_bytes', fail_manifest)
    with pytest.raises(symbols.SymbolError):
        user_library.save_symbol('Failed replacement', 'Custom', user_library.geometry(original['id']),
                                 original['ports'], symbol_id=original['id'])
    assert user_library.path.read_bytes() == before_manifest
    assert original_file.read_bytes() == before_dxf
    assert user_library.get(original['id']) == original
    assert set(user_library.directory.iterdir()) == previous


def test_dxf_roundtrip_preserves_lines_arcs_text_dashes_and_filled_arrows(tmp_path):
    primitives = [dict(type='line', x1=0, y1=0, x2=5, y2=4, dashed=True),
        dict(type='circle', cx=2, cy=3, r=4), dict(type='arc', cx=1, cy=2, r=3, start=20, end=145),
        dict(type='text', x=3, y=4, text='Pump P1', height=2.5, rotation=30),
        dict(type='polyline', points=[[1, 0], [3, 0], [2, 2]], closed=True, fill=True)]
    path = tmp_path/'original.dxf'
    symbols.write_dxf(path, primitives)
    restored = symbols.read_dxf(path)
    assert len(restored) == 5 and restored[0]['dashed']
    for expected, actual in zip(primitives, restored):
        for key, value in expected.items():
            assert actual[key] == value
    assert ezdxf.readfile(path).units == ezdxf.units.MM


def test_nested_blocks_and_declared_inches_are_transformed_to_mm(tmp_path):
    path = tmp_path/'original-inch.dxf'
    doc = ezdxf.new('R2010')
    doc.units = ezdxf.units.IN
    block = doc.blocks.new('ORIGINAL')
    block.add_line((0, 0), (1, 0))
    nested = doc.blocks.new('NESTED')
    nested.add_blockref('ORIGINAL', (0, 0), dxfattribs={'rotation': 90, 'xscale': 2, 'yscale': 2})
    doc.modelspace().add_blockref('NESTED', (1, 2))
    doc.saveas(path)
    restored = symbols.read_dxf(path)
    assert len(restored) == 1
    assert (restored[0]['x1'], restored[0]['y1']) == pytest.approx((25.4, 50.8))
    assert (restored[0]['x2'], restored[0]['y2']) == pytest.approx((25.4, 101.6))


def test_curved_polylines_and_ellipses_are_finite_editable_polylines(tmp_path):
    doc = ezdxf.new('R2010')
    doc.units = ezdxf.units.MM
    doc.modelspace().add_lwpolyline([(0, 0, 1), (10, 0, 0)], format='xyb')
    doc.modelspace().add_ellipse((0, 0), major_axis=(5, 0, 0), ratio=.5)
    path = tmp_path/'curves.dxf'
    doc.saveas(path)
    geometry = symbols.read_dxf(path)
    assert len(geometry) == 2 and all(p['type'] == 'polyline' for p in geometry)
    assert all(len(p['points']) > 10 for p in geometry)
    assert geometry[1]['closed']


def test_import_dxf_is_editable_and_keeps_original_user_source_bytes(user_library, tmp_path):
    source = tmp_path/'original-user.dxf'
    symbols.write_dxf(source, [dict(type='circle', cx=0, cy=0, r=5)])
    raw = source.read_bytes()
    entry = user_library.import_dxf(source, 'Original imported gauge', ports=[dict(id='1', name='1', x=0, y=-5)])
    assert user_library.geometry(entry['id'])[0]['r'] == 5
    assert entry['ports'][0]['id'] == '1' and entry['authorship'] == 'user'
    assert source.read_bytes() == raw


@pytest.mark.parametrize('kind', ['HATCH', '3DLINE'])
def test_unsupported_or_nonplanar_import_preserves_library(user_library, tmp_path, kind):
    doc = ezdxf.new('R2010')
    if kind == 'HATCH':
        doc.modelspace().add_hatch().paths.add_polyline_path([(0, 0), (1, 0), (0, 1)])
    else:
        doc.modelspace().add_line((0, 0, 1), (10, 0, 1))
    path = tmp_path/'unsupported.dxf'
    doc.saveas(path)
    before = user_library.path.read_bytes()
    with pytest.raises(symbols.SymbolError):
        user_library.import_dxf(path)
    assert user_library.path.read_bytes() == before and len(user_library.entries) == 16


def test_invalid_geometry_cannot_overwrite_existing_dxf(tmp_path):
    path = tmp_path/'preserved.dxf'
    path.write_bytes(b'Original existing bytes')
    with pytest.raises(symbols.SymbolError):
        symbols.write_dxf(path, [dict(type='circle', cx=0, cy=0, r=float('nan'))])
    assert path.read_bytes() == b'Original existing bytes'


@pytest.mark.parametrize('mutation', ['traversal', 'duplicate-port', 'duplicate-id', 'version', 'boolean-version'])
def test_invalid_manifest_and_port_metadata_are_rejected(user_library, mutation):
    document = json.loads(user_library.path.read_text())
    if mutation == 'traversal':document['entries'][0]['dxf'] = '../escape.dxf'
    elif mutation == 'duplicate-port':document['entries'][0]['ports'].append(copy.deepcopy(document['entries'][0]['ports'][0]))
    elif mutation == 'duplicate-id':document['entries'][1]['id'] = document['entries'][0]['id']
    elif mutation == 'version':document['version'] = 2
    else:document['version'] = True
    user_library.path.write_text(json.dumps(document))
    with pytest.raises(symbols.SymbolError):
        symbols.SymbolLibrary(user_library.path)


def test_remove_symbol_is_atomic_metadata_edit_and_reload_observes_external_dxf(user_library):
    old_count = len(user_library.entries)
    user_library.remove_symbol('basic:pump-fixed')
    assert len(symbols.SymbolLibrary(user_library.path).entries) == old_count - 1
    entry = user_library.get('basic:pressure-gauge')
    path = user_library.directory/entry['dxf']
    symbols.write_dxf(path, [dict(type='line', x1=0, y1=0, x2=22, y2=11)])
    assert user_library.geometry(entry['id'])[0]['x2'] == 22
