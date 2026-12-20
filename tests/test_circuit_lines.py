"""Line jumps retain drawing topology in vector and monochrome output."""
import copy
import math

import pytest

from manifold_studio.circuit_lines import build_line_geometry, separate_overlapping_routes, JUMP_CLEARANCE, JUMP_RADIUS, LANE_SPACING


def crossing():
    return {'H': [(-10, 0), (10, 0)], 'V': [(0, -10), (0, 10)]}


def arcs(geometry, wire):
    return [item for item in geometry[wire] if item['type'] == 'arc']


def lines(geometry, wire):
    return [item for item in geometry[wire] if item['type'] == 'line']


def on_arc(arc, x, y):
    if abs(math.hypot(x - arc['cx'], y - arc['cy']) - arc['r']) > 1e-6:
        return False
    angle = math.degrees(math.atan2(y - arc['cy'], x - arc['cx']))
    return (angle - arc['start']) % 360 <= (arc['end'] - arc['start']) % 360 + 1e-6


def assert_no_line_arc_intersections(geometry):
    for a_wire, primitives in geometry.items():
        for arc in (item for item in primitives if item['type'] == 'arc'):
            for b_wire, other in geometry.items():
                if a_wire == b_wire:
                    continue
                for line in (item for item in other if item['type'] == 'line'):
                    x, y = line['x1'] - arc['cx'], line['y1'] - arc['cy']
                    dx, dy = line['x2'] - line['x1'], line['y2'] - line['y1']
                    a, b = dx * dx + dy * dy, 2 * (x * dx + y * dy)
                    c = x * x + y * y - arc['r']**2
                    discriminant = b * b - 4 * a * c
                    if discriminant < 0:
                        continue
                    for t in ((-b - math.sqrt(discriminant)) / (2 * a), (-b + math.sqrt(discriminant)) / (2 * a)):
                        if 0 <= t <= 1:
                            assert not on_arc(arc, line['x1'] + t * dx, line['y1'] + t * dy)


def test_orthogonal_crossing_has_exact_upper_jump_and_clear_underpass():
    geometry = build_line_geometry(crossing())
    arc, = arcs(geometry, 'H')
    assert (arc['cx'], arc['cy'], arc['r'], arc['start'], arc['end']) == pytest.approx((0, 0, JUMP_RADIUS, 0, 180))
    assert len(lines(geometry, 'H')) == len(lines(geometry, 'V')) == 2
    assert lines(geometry, 'V')[0]['y2'] == pytest.approx(JUMP_RADIUS - JUMP_CLEARANCE)
    assert lines(geometry, 'V')[1]['y1'] == pytest.approx(JUMP_RADIUS + JUMP_CLEARANCE)
    assert_no_line_arc_intersections(geometry)


def test_jump_near_component_keeps_clearance_with_a_gap_instead_of_a_hump():
    geometry = build_line_geometry(crossing(), obstacles=[(-2, 1, 2, 4)])
    assert not arcs(geometry, 'H')
    assert len(lines(geometry, 'H')) == 1
    assert len(lines(geometry, 'V')) == 2
    assert lines(geometry, 'V')[0]['y2'] < 0 < lines(geometry, 'V')[1]['y1']


def test_distant_component_does_not_change_a_crossing_jump():
    assert build_line_geometry(crossing(), obstacles=[(20, 20, 30, 30)]) == build_line_geometry(crossing())


@pytest.mark.parametrize('reverse_h,reverse_v,reverse_order', [(True, False, False), (False, True, False), (True, True, True), (False, False, True)])
def test_geometry_is_deterministic_for_route_and_dictionary_order(reverse_h, reverse_v, reverse_order):
    routes = crossing()
    expected = build_line_geometry(routes)
    if reverse_h:
        routes['H'].reverse()
    if reverse_v:
        routes['V'].reverse()
    if reverse_order:
        routes = dict(reversed(list(routes.items())))
    assert build_line_geometry(routes) == expected


def test_artificial_midpoints_and_duplicate_points_do_not_hide_crossings():
    routes = {'H': [(-10, 0), (-10, 0), (0, 0), (0, 0), (10, 0)],
              'V': [(0, -10), (0, 0), (0, 0), (0, 10)]}
    assert build_line_geometry(routes) == build_line_geometry(crossing())


@pytest.mark.parametrize('routes', [
    {'H': [(-10, 0), (0, 0)], 'V': [(0, 0), (0, 10)]},
    {'H': [(-10, 0), (10, 0)], 'V': [(0, 0), (0, 10)]},
])
def test_shared_endpoint_and_t_endpoint_have_no_jump(routes):
    geometry = build_line_geometry(routes)
    assert all(len(primitives) == 1 and primitives[0]['type'] == 'line' for primitives in geometry.values())


def test_foreign_port_t_contact_gaps_only_the_unrelated_through_line():
    # Fixed geometry from the obstacle fixture's intermittent foreign-port
    # contact; exact identities make the result independent of generated UUIDs.
    routes = {'A': [(-35, 0), (-6.5, 0), (-6.5, 12), (35, 12), (35, 0)],
              'B': [(-25, 0), (-25, 17), (45, 17), (45, 0)]}
    endpoints = {'A': (('START_A', 'P'), ('END_A', 'P')),
                 'B': (('START_B', 'P'), ('END_B', 'P'))}
    geometry = build_line_geometry(routes, endpoints=endpoints, separate_overlaps=False)
    baseline = [line for line in lines(geometry, 'A') if line['y1'] == line['y2'] == 0]
    assert len(baseline) == 2
    assert baseline[0]['x2'] <= -25 - JUMP_CLEARANCE
    assert baseline[1]['x1'] >= -25 + JUMP_CLEARANCE
    assert geometry['B'] == build_line_geometry({'B': routes['B']})['B']
    reversed_routes = {wire: list(reversed(points)) for wire, points in reversed(list(routes.items()))}
    reversed_endpoints = {wire: tuple(reversed(values)) for wire, values in endpoints.items()}
    assert build_line_geometry(reversed_routes, endpoints=reversed_endpoints, separate_overlaps=False) == geometry


def test_oblique_foreign_port_contact_has_physical_clearance_along_the_through_line():
    routes = {'H': [(-20, 0), (20, 0)], 'D': [(0, 0), (10, 1)]}
    endpoints = {'H': (('H0', 'P'), ('H1', 'P')), 'D': (('D0', 'P'), ('D1', 'P'))}
    geometry = build_line_geometry(routes, endpoints=endpoints)
    for line in lines(geometry, 'H'):
        for x in (line['x1'], line['x2']):
            assert abs(x) / math.sqrt(101) >= JUMP_CLEARANCE
    assert geometry['D'] == build_line_geometry({'D': routes['D']})['D']


def positive_overlaps(routes):
    found = []
    for wire, points in routes.items():
        for other, other_points in routes.items():
            if wire >= other:
                continue
            for a, b in zip(points, points[1:]):
                for c, d in zip(other_points, other_points[1:]):
                    if abs(a[1] - b[1]) < 1e-7 and abs(c[1] - d[1]) < 1e-7 and abs(a[1] - c[1]) < 1e-7:
                        overlap = min(max(a[0], b[0]), max(c[0], d[0])) - max(min(a[0], b[0]), min(c[0], d[0]))
                    elif abs(a[0] - b[0]) < 1e-7 and abs(c[0] - d[0]) < 1e-7 and abs(a[0] - c[0]) < 1e-7:
                        overlap = min(max(a[1], b[1]), max(c[1], d[1])) - max(min(a[1], b[1]), min(c[1], d[1]))
                    else:
                        continue
                    if overlap > 1e-7:
                        found.append((wire, other, overlap))
    return found


@pytest.mark.parametrize('vertical', [False, True])
def test_partially_overlapping_runs_have_five_mm_lanes_and_exact_ports(vertical):
    routes = {'A': [(-30, 0), (40, 0)], 'B': [(-10, 0), (60, 0)]}
    if vertical:
        routes = {wire: [(y, x) for x, y in points] for wire, points in routes.items()}
    before = copy.deepcopy(routes)
    separated = separate_overlapping_routes(routes)
    assert routes == before and not positive_overlaps(separated)
    for wire in routes:
        assert separated[wire][0] == routes[wire][0] and separated[wire][-1] == routes[wire][-1]
    across = 0 if vertical else 1
    lanes = [point[across] for points in separated.values() for point in points if point[across] != 0]
    assert set(lanes) == ({LANE_SPACING, LANE_SPACING * 2} if vertical else {-LANE_SPACING, -LANE_SPACING * 2})


def test_valve_pressure_and_tank_leave_before_the_next_port_without_corner_uturn():
    routes = {'P': [(-2.5, -10), (38.75, -10), (38.75, -30), (80, -30)],
              'T': [(2.5, -10), (51.25, -10), (51.25, -60), (100, -60)]}
    separated = separate_overlapping_routes(routes)
    assert separated['P'] == [(-2.5, -10), (-1.5, -10), (-1.5, -20), (38.75, -20), (38.75, -30), (80, -30)]
    assert separated['T'] == [(2.5, -10), (3.5, -10), (3.5, -15), (51.25, -15), (51.25, -60), (100, -60)]
    assert not positive_overlaps(separated)
    assert all(point[1] <= -10 for points in separated.values() for point in points)
    # No part of P's short port lead reaches the neighboring T anchor.
    assert separated['P'][1][0] < routes['T'][0][0]


def test_occupied_parallel_line_is_reserved_instead_of_becoming_a_new_overlap():
    routes = {'A': [(0, 0), (50, 0)], 'B': [(10, 0), (60, 0)], 'C': [(0, -5), (60, -5)]}
    separated = separate_overlapping_routes(routes)
    assert separated['C'] == routes['C']
    assert not positive_overlaps(separated)
    assert min(y for x, y in separated['A']) == -15
    assert min(y for x, y in separated['B']) == -10


def test_endpoint_fan_nudges_away_from_an_existing_perpendicular_run():
    routes = {'A': [(0, 0), (20, 0)], 'B': [(5, 0), (25, 0)], 'V': [(19, -20), (19, 20)]}
    separated = separate_overlapping_routes(routes)
    assert not positive_overlaps(separated)
    assert separated['V'] == routes['V']
    assert separated['A'][-1] == routes['A'][-1]
    for a, b in zip(separated['A'], separated['A'][1:]):
        if a[0] == b[0] and min(a[1], b[1]) < 20 and max(a[1], b[1]) > -20:
            assert abs(a[0] - 19) >= JUMP_CLEARANCE
    assert build_line_geometry(routes)


def test_new_lane_does_not_land_on_an_unrelated_port_endpoint():
    routes = {'A': [(0, 0), (20, 0)], 'B': [(5, 0), (25, 0)], 'V': [(10, -20), (10, -10)]}
    separated = separate_overlapping_routes(routes)
    assert min(y for x, y in separated['A']) == -15
    assert separated['V'] == routes['V']
    port = routes['V'][-1]
    for a, b in zip(separated['A'], separated['A'][1:]):
        cross = (b[0] - a[0]) * (port[1] - a[1]) - (b[1] - a[1]) * (port[0] - a[0])
        assert abs(cross) > 1e-8 or not (min(a[0], b[0]) <= port[0] <= max(a[0], b[0]) and
                                              min(a[1], b[1]) <= port[1] <= max(a[1], b[1]))


def test_multiple_baseline_groups_are_independent_of_route_and_dict_order():
    routes = {'A': [(0, 0), (50, 0)], 'B': [(10, 0), (60, 0)],
              'C': [(0, -10), (50, -10)], 'D': [(10, -10), (60, -10)]}
    expected = separate_overlapping_routes(routes)
    changed = {wire: list(reversed(points)) for wire, points in reversed(list(routes.items()))}
    reversed_result = separate_overlapping_routes(changed)
    assert {wire: list(reversed(points)) for wire, points in reversed_result.items()} == expected
    assert build_line_geometry(routes) == build_line_geometry(changed)
    assert not positive_overlaps(expected)


@pytest.mark.parametrize('axis,side', [(0, -1), (0, 1), (1, -1), (1, 1)])
def test_boundary_detour_overlap_lanes_move_outward_from_the_obstacle(axis, side):
    rectangle = (-6.5, -17, 6.5, .5)
    across = 1 - axis
    baseline = rectangle[across if side < 0 else across + 2]
    def point(along):
        return (along, baseline) if axis == 0 else (baseline, along)
    routes = {'A': [point(-35), point(35)], 'B': [point(-25), point(45)]}
    result = separate_overlapping_routes(routes, obstacles={'body': rectangle})
    assert not positive_overlaps(result)
    for wire, points in result.items():
        assert points[0] == routes[wire][0] and points[-1] == routes[wire][-1]
        assert all((point[across] - baseline) * side >= 0 for point in points)
    changed = {wire: list(reversed(points)) for wire, points in reversed(list(routes.items()))}
    assert separate_overlapping_routes(changed, obstacles=[rectangle]) == {
        wire: list(reversed(points)) for wire, points in result.items()}


def test_obstacle_aware_lanes_skip_an_occupied_body_in_the_outward_direction():
    routes = {'A': [(0, -30), (0, 30)], 'B': [(0, -20), (0, 40)]}
    obstacles = [(0, -10, 10, 10), (-6, -5, -4, 5)]
    result = separate_overlapping_routes(routes, obstacles=obstacles)
    assert not positive_overlaps(result)
    assert min(x for x, y in result['A']) == -15
    assert min(x for x, y in result['B']) == -10
    for points in result.values():
        for a, b in zip(points, points[1:]):
            for left, bottom, right, top in obstacles:
                for step in range(1, 100):
                    x, y = a[0] + (b[0] - a[0]) * step / 100, a[1] + (b[1] - a[1]) * step / 100
                    assert not (left < x < right and bottom < y < top)


def test_coincident_endpoints_fan_out_without_creating_shared_leads():
    routes = {str(i): [(0, 0), (50, 0)] for i in range(4)}
    separated = separate_overlapping_routes(routes)
    assert not positive_overlaps(separated)
    for points in separated.values():
        assert points[0] == (0, 0) and points[-1] == (50, 0)
        assert points[1][0] != points[0][0] and points[1][1] != points[0][1]
    assert len({points[1][1] for points in separated.values()}) == 4
    assert build_line_geometry(routes)


def test_shared_port_identity_keeps_a_legitimate_branch_trunk_in_place():
    routes = {'A': [(0, 0), (50, 0)], 'B': [(0, 0), (60, 0)]}
    endpoints = {'A': [('V1', 'P'), ('V2', 'P')], 'B': [('V1', 'P'), ('V3', 'P')]}
    separated = separate_overlapping_routes(routes, endpoints)
    assert separated['A'][0] == separated['B'][0] == (0, 0)
    assert separated['A'][-1] == (50, 0) and separated['B'][-1] == (60, 0)
    assert separated == routes
    assert separate_overlapping_routes(separated, endpoints) == separated


def test_coincident_ports_with_distinct_identities_do_not_become_a_branch():
    routes = {'A': [(0, 0), (50, 0)], 'B': [(0, 0), (60, 0)]}
    endpoints = {'A': [('V1', 'P'), ('V2', 'P')], 'B': [('V3', 'P'), ('V4', 'P')]}
    assert not positive_overlaps(separate_overlapping_routes(routes, endpoints))


def test_shared_branch_trunk_stays_fixed_while_an_unrelated_run_gets_a_lane():
    routes = {'A': [(0, 0), (50, 0)], 'B': [(0, 0), (60, 0)], 'C': [(-10, 0), (70, 0)]}
    endpoints = {'A': [('V1', 'P'), ('V2', 'P')], 'B': [('V1', 'P'), ('V3', 'P')],
                 'C': [('V4', 'P'), ('V5', 'P')]}
    separated = separate_overlapping_routes(routes, endpoints)
    assert separated['A'] == routes['A'] and separated['B'] == routes['B']
    assert all('C' not in pair[:2] for pair in positive_overlaps(separated))
    assert separate_overlapping_routes(separated, endpoints) == separated


def test_short_overlap_retains_ports_and_finite_geometry():
    routes = {'A': [(0, 0), (.2, 0)], 'B': [(.1, 0), (.3, 0)]}
    separated = separate_overlapping_routes(routes)
    assert not positive_overlaps(separated)
    for wire, points in separated.items():
        assert points[0] == routes[wire][0] and points[-1] == routes[wire][-1]
        assert all(math.isfinite(value) for point in points for value in point)


def test_oblique_routes_and_nonoverlapping_collinear_runs_are_unchanged():
    routes = {'D1': [(0, 0), (10, 10)], 'D2': [(5, 5), (15, 15)],
              'H1': [(20, 0), (30, 0)], 'H2': [(30, 0), (40, 0)]}
    assert separate_overlapping_routes(routes) == routes


def test_builder_and_preprocessed_route_contract_produce_identical_vectors():
    routes = {'A': [(-10, 0), (10, 0)], 'B': [(-5, 0), (15, 0)]}
    separated = separate_overlapping_routes(routes)
    assert build_line_geometry(routes) == build_line_geometry(separated, separate_overlaps=False)
    assert build_line_geometry(routes) != build_line_geometry(routes, separate_overlaps=False)


def test_logical_group_elsewhere_does_not_turn_a_crossing_into_a_junction():
    expected = build_line_geometry(crossing())
    assert build_line_geometry(crossing(), groups={'H': 'SAME', 'V': 'SAME'}) == expected


def test_tight_corner_uses_gap_fallback_instead_of_ambiguous_straight_cross():
    geometry = build_line_geometry({'H': [(0, 0), (10, 0)], 'V': [(.2, -10), (.2, 10)]})
    assert not arcs(geometry, 'H')
    assert len(lines(geometry, 'V')) == 2
    assert lines(geometry, 'V')[0]['y2'] < 0 < lines(geometry, 'V')[1]['y1']


def test_tight_port_gap_retains_small_endpoint_stubs():
    geometry = build_line_geometry({'H': [(-10, 0), (10, 0)], 'V': [(0, -.1), (0, 10)]})
    assert len(lines(geometry, 'V')) == 2
    assert lines(geometry, 'V')[0]['y1'] == pytest.approx(-.1)
    assert -.1 < lines(geometry, 'V')[0]['y2'] < 0
    assert lines(geometry, 'V')[-1]['y2'] == 10


def test_close_crossings_share_one_wider_jump_and_separate_underpass_gaps():
    geometry = build_line_geometry({'H': [(-10, 0), (10, 0)],
                                    'V1': [(-.5, -10), (-.5, 10)], 'V2': [(.5, -10), (.5, 10)]})
    arc, = arcs(geometry, 'H')
    assert (arc['cx'], arc['r']) == pytest.approx((0, JUMP_RADIUS + .5))
    for wire in ('V1', 'V2'):
        assert len(lines(geometry, wire)) == 2
    assert_no_line_arc_intersections(geometry)


def test_merged_jump_gap_retains_perpendicular_ink_clearance_on_sloped_arc():
    geometry = build_line_geometry({'H': [(-10, 0), (10, 0)],
                                    'V1': [(-1.5, -10), (-1.5, 10)],
                                    'V2': [(1.5, -10), (1.5, 10)]})
    arc, = arcs(geometry, 'H')
    for wire in ('V1', 'V2'):
        for primitive in lines(geometry, wire):
            for x, y in ((primitive['x1'], primitive['y1']), (primitive['x2'], primitive['y2'])):
                if y >= arc['cy']:
                    assert abs(math.hypot(x - arc['cx'], y - arc['cy']) - arc['r']) >= JUMP_CLEARANCE
    assert_no_line_arc_intersections(geometry)


def test_jump_does_not_introduce_contact_with_a_nearby_parallel_line():
    routes = crossing()
    routes['parallel'] = [(.2, 1), (6, 1)]
    geometry = build_line_geometry(routes)
    assert not arcs(geometry, 'parallel')
    assert len(lines(geometry, 'parallel')) == 2
    assert_no_line_arc_intersections(geometry)


def test_merged_jump_checks_nearby_lines_above_its_original_radius():
    routes = {'H': [(-10, 0), (10, 0)],
              'V1': [(-1.5, -10), (-1.5, 10)], 'V2': [(1.5, -10), (1.5, 10)],
              'parallel': [(.2, 3.2), (1.2, 3.2)]}
    geometry = build_line_geometry(routes)
    assert arcs(geometry, 'H')[0]['r'] > 3
    assert geometry['parallel'] != build_line_geometry({'parallel': routes['parallel']})['parallel']
    assert_no_line_arc_intersections(geometry)


def test_oblique_crossing_has_a_jump_and_no_arc_underline_contact():
    geometry = build_line_geometry({'D': [(-10, -10), (10, 10)], 'V': [(0, -10), (0, 10)]})
    assert len(arcs(geometry, 'D')) == 1
    assert_no_line_arc_intersections(geometry)


def test_neighboring_arcs_are_interrupted_where_their_curves_meet():
    geometry = build_line_geometry({'H0': [(-10, 0), (10, 0)], 'H1': [(-1, 1), (10, 1)],
                                    'V0': [(-2, -10), (-2, 10)], 'V1': [(2, -10), (2, 10)]})
    assert len(arcs(geometry, 'H0')) == 2
    assert len(arcs(geometry, 'H1')) == 1
    # Independently recover the original circle intersections. A point must
    # never remain on both displayed arcs after the interruption.
    distance = math.sqrt(5)
    along = (3.8**2 - 1.8**2 + distance**2) / (2 * distance)
    height = math.sqrt(3.8**2 - along**2)
    for sign in (-1, 1):
        point = ((along * 2 - sign * height) / distance,
                 (along + sign * height * 2) / distance)
        assert not (any(on_arc(arc, *point) for arc in arcs(geometry, 'H0')) and
                    any(on_arc(arc, *point) for arc in arcs(geometry, 'H1')))
    assert_no_line_arc_intersections(geometry)


def test_refresh_is_input_only_and_removes_jump_after_a_route_moves():
    routes = crossing()
    before = copy.deepcopy(routes)
    first = build_line_geometry(routes)
    assert routes == before
    first['H'][0]['x1'] = 999
    assert build_line_geometry(routes)['H'][0]['x1'] == -10
    routes['V'] = [(20, -10), (20, 10)]
    assert not arcs(build_line_geometry(routes), 'H')


def test_empty_and_zero_length_routes_and_invalid_points():
    assert build_line_geometry({}) == {}
    assert build_line_geometry({'empty': [], 'point': [(0, 0), (0, 0)]}) == {'empty': [], 'point': []}
    for value in ((float('nan'), 0), (True, 0), (float('inf'), 0), (1, 2, 3)):
        with pytest.raises(ValueError):
            build_line_geometry({'bad': [(0, 0), value]})


def test_sparse_crossing_grid_queries_neighborhoods_not_all_arc_pairs(monkeypatch):
    from manifold_studio import circuit_lines as module
    counts = {'circle_pairs': 0, 'underline_pairs': 0}
    circles, underline = module._circle_intersections, module._under_gap
    def count_circles(*args):
        counts['circle_pairs'] += 1
        return circles(*args)
    def count_underline(*args):
        counts['underline_pairs'] += 1
        return underline(*args)
    monkeypatch.setattr(module, '_circle_intersections', count_circles)
    monkeypatch.setattr(module, '_under_gap', count_underline)
    n = 20
    routes = {f'H{i}': [(-10, i * 50), (n * 50, i * 50)] for i in range(n)}
    routes.update({f'V{i}': [(i * 50, -10), (i * 50, n * 50)] for i in range(n)})
    geometry = build_line_geometry(routes)
    assert sum(item['type'] == 'arc' for primitives in geometry.values() for item in primitives) == n * n
    assert counts == {'circle_pairs': 0, 'underline_pairs': n * n}
