"""Pure obstacle routing preserves manual intent and never returns blocked ink."""
import copy
import math

import pytest

from manifold_studio import circuit_routing as routing


def assert_safe(points, obstacles, start_owner=None, end_owner=None):
    for index, (a, b) in enumerate(zip(points, points[1:])):
        for owner, rect in obstacles.items():
            if index == 0 and owner == start_owner:
                continue
            if index == len(points) - 2 and owner == end_owner:
                continue
            # Independent closed-interval sampling checks route interiors.
            for step in range(1, 100):
                point = a[0] + (b[0] - a[0]) * step / 100, a[1] + (b[1] - a[1]) * step / 100
                assert not (rect[0] + 1e-7 < point[0] < rect[2] - 1e-7 and
                            rect[1] + 1e-7 < point[1] < rect[3] - 1e-7), (owner, a, b)


@pytest.mark.parametrize('points', [[], [(1, 2)], [(1, 2), (1, 2)], [(-10, 0), (0, 3), (20, 9)]])
def test_empty_short_and_clear_oblique_routes_are_preserved(points):
    expected = []
    for point in points:
        if not expected or point != expected[-1]:
            expected.append(point)
    assert routing.route_around_obstacles(points, {'far': (30, 30, 40, 40)}) == expected


@pytest.mark.parametrize('vertical', [False, True])
def test_crossing_a_component_detours_orthogonally_with_exact_anchors(vertical):
    points = [(-20, 0), (20, 0)]
    if vertical:
        points = [(y, x) for x, y in points]
    obstacles = {'body': (-5, -5, 5, 5)}
    result = routing.route_around_obstacles(points, obstacles)
    assert result[0] == points[0] and result[-1] == points[-1]
    assert len(result) > 2
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(result, result[1:]))
    assert_safe(result, obstacles)


def test_reversal_and_obstacle_order_produce_the_same_display_route():
    points = [(-20, 0), (20, 0)]
    obstacles = {'body': (-5, -5, 5, 5), 'lower': (-15, -6, 15, -4)}
    first = routing.route_around_obstacles(points, obstacles)
    second = routing.route_around_obstacles(list(reversed(points)), dict(reversed(list(obstacles.items()))))
    assert second == list(reversed(first))
    assert_safe(first, obstacles)


def test_later_collision_refinement_considers_bodies_not_on_the_original_line():
    obstacles = {'body': (-5, -5, 5, 5), 'lower': (-15, -6, 15, -4)}
    result = routing.route_around_obstacles([(-20, 0), (20, 0)], obstacles)
    assert_safe(result, obstacles)


def test_clear_manual_waypoints_remain_anchors_when_another_span_is_blocked():
    points = [(-20, 0), (-10, 0), (-10, 10), (20, 10)]
    obstacles = {'body': (-3, 7, 5, 13)}
    result = routing.route_around_obstacles(points, obstacles)
    assert result[:3] == points[:3]
    assert result[-1] == points[-1]
    assert_safe(result, obstacles)


def test_blocked_oblique_span_keeps_its_clear_approaches_and_detours_the_body():
    points = [(-10, -10), (10, 10)]
    obstacles = {'body': (-2, -2, 2, 2)}
    result = routing.route_around_obstacles(points, obstacles)
    assert result[0] == points[0] and result[-1] == points[-1]
    assert (-2, -2) in result and (2, 2) in result
    assert_safe(result, obstacles)


def test_clear_nearest_owner_escape_is_preserved_exactly():
    points = [(0, -4), (0, -10), (15, -10)]
    obstacles = {'own': (-5, -5, 5, 5)}
    assert routing.route_around_obstacles(points, obstacles, start_owner='own') == points


def test_wrong_way_owner_escape_routes_around_its_own_artwork():
    points = [(0, -10), (0, 35)]
    obstacles = {'P_OUT': (-5.5, -12, 5.5, 5.5)}
    result = routing.route_around_obstacles(points, obstacles, start_owner='P_OUT')
    assert result[0] == points[0] and result[-1] == points[-1]
    assert result[1] == (0, -12)
    assert any(abs(x) >= 5.5 for x, y in result[2:-1])
    assert_safe(result, obstacles, start_owner='P_OUT')


def test_port_outside_own_body_still_cannot_run_through_its_body():
    points = [(0, -10), (0, 20)]
    obstacles = {'own': (-5, -5, 5, 5)}
    result = routing.route_around_obstacles(points, obstacles, start_owner='own')
    assert_safe(result, obstacles)


def test_nearest_escape_blocked_by_tag_tries_an_alternative_face():
    points = [(0, -4), (0, -20)]
    obstacles = {'own': (-5, -5, 5, 5), 'own:tag': (-2, -6, 2, -4.5)}
    result = routing.route_around_obstacles(points, obstacles, start_owner='own')
    assert result[1] in ((-5, -4), (5, -4))
    assert_safe(result, obstacles, start_owner='own')


def test_end_owner_also_uses_a_safe_alternative_portal():
    points = [(-20, 20), (0, 20), (0, 4)]
    obstacles = {'own': (-5, -5, 5, 5), 'own:tag': (-2, 4.5, 2, 6)}
    result = routing.route_around_obstacles(points, obstacles, end_owner='own')
    assert result[-1] == (0, 4)
    assert result[-2] in ((-5, 4), (5, 4))
    assert_safe(result, obstacles, end_owner='own')


def test_portal_splice_keeps_an_orthogonal_manual_route_rectilinear():
    points = [(-20, -3), (3, -3), (3, 0)]
    obstacles = {'own': (-5, -5, 5, 5)}
    result = routing.route_around_obstacles(points, obstacles, end_owner='own')
    assert result[0] == points[0] and result[-1] == points[-1]
    assert result[-2] == (5, 0)
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(result, result[1:]))
    assert_safe(result, obstacles, end_owner='own')


@pytest.mark.parametrize('obstacles', [{}, {'body': (-2, -2, 2, 2)}])
def test_orthogonal_mode_plans_clear_and_blocked_diagonal_endpoint_pairs(obstacles):
    points = [(-10, -10), (10, 10)]
    result = routing.route_around_obstacles(points, obstacles, orthogonal=True)
    assert result[0] == points[0] and result[-1] == points[-1]
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(result, result[1:]))
    assert_safe(result, obstacles)
    assert routing.route_around_obstacles(list(reversed(points)), obstacles, orthogonal=True) == list(reversed(result))


def test_automatic_owner_route_uses_portals_without_preserving_diagonal_cut_points():
    obstacles = {'start': (-69, 12, -44.5, 48), 'end': (-18, 11, 34, 37)}
    result = routing.route_around_obstacles([(-54, 45), (5.5, 14)], obstacles,
                                           'start', 'end', orthogonal=True)
    assert result[0] == (-54, 45) and result[-1] == (5.5, 14)
    # Every generated grid coordinate comes from a portal or body boundary;
    # fractional intersections of the discarded diagonal must not be anchors.
    assert all(x in {-69, -54, -44.5, -18, 5.5, 34} and y in {11, 12, 14, 37, 45, 48}
               for x, y in result)
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(result, result[1:]))
    assert_safe(result, obstacles, 'start', 'end')


def test_two_ports_on_the_same_body_route_outside_instead_of_through_it():
    points = [(-4, 0), (4, 0)]
    obstacles = {'same': (-5, -5, 5, 5)}
    result = routing.route_around_obstacles(points, obstacles, 'same', 'same')
    assert result[0] == points[0] and result[-1] == points[-1]
    assert len(result) > 2
    assert_safe(result, obstacles, 'same', 'same')


def test_blocked_waypoint_retains_clear_horizontal_lane_after_orthogonal_bridge():
    points = [(-40, 0), (-35, 0), (-35, 6), (35, 6), (35, 0), (40, 0)]
    obstacles = {'A': (-47, -6, -37, 6), 'B': (37, -6, 47, 6),
                 'A:tag': (-46.5, 5, -31.5, 11.5), 'B:tag': (36.8, 5, 54.8, 11.5)}
    result = routing.route_around_obstacles(points, obstacles, 'A', 'B')
    assert (-31.5, 6) in result and (35, 6) in result
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(result, result[1:]))
    assert_safe(result, obstacles, 'A', 'B')


def test_unowned_port_inside_another_body_fails_without_returning_blocked_ink():
    with pytest.raises(routing.RoutingError, match='port is inside'):
        routing.route_around_obstacles([(0, 0), (20, 0)], {'foreign': (-5, -5, 5, 5)})


@pytest.mark.parametrize('limit,value', [('MAX_GRID_NODES', 4), ('MAX_SEARCH_STATES', 1), ('MAX_ACTIVE_OBSTACLES', 0)])
def test_search_budgets_fail_closed_with_a_clear_error(monkeypatch, limit, value):
    monkeypatch.setattr(routing, limit, value)
    with pytest.raises(routing.RoutingError):
        routing.route_around_obstacles([(-20, 0), (20, 0)], {'body': (-5, -5, 5, 5)})


def test_refinement_budget_fails_closed_when_a_new_detour_is_blocked(monkeypatch):
    monkeypatch.setattr(routing, 'MAX_REFINEMENTS', 1)
    with pytest.raises(routing.RoutingError):
        routing.route_around_obstacles([(-20, 0), (20, 0)], {'body': (-5, -5, 5, 5), 'lower': (-15, -6, 15, -4)})


def test_many_distant_components_do_not_expand_the_local_search_grid(monkeypatch):
    search = routing._search
    counts = []
    def record(start, end, rectangles, budget):
        counts.append(len(rectangles))
        return search(start, end, rectangles, budget)
    monkeypatch.setattr(routing, '_search', record)
    obstacles = {f'far{i}': (1000 + i * 10, 1000, 1005 + i * 10, 1005) for i in range(1000)}
    obstacles['near'] = (-5, -5, 5, 5)
    result = routing.route_around_obstacles([(-20, 0), (20, 0)], obstacles)
    assert counts and max(counts) == 1
    assert_safe(result, {'near': obstacles['near']})


def test_boundary_following_is_safe_and_inputs_remain_detached():
    points = [(-10, -5), (10, -5)]
    obstacles = {'body': [-5, -5, 5, 5], 'empty': [0, 0, 0, 0]}
    before = copy.deepcopy((points, obstacles))
    result = routing.route_around_obstacles(points, obstacles)
    assert result == points and (points, obstacles) == before
    result[0] = (99, 99)
    assert (points, obstacles) == before


def test_generated_detour_does_not_retrace_an_obstacle_exit_anchor():
    obstacles = {'body': (-6.5, -10, 6.5, 5), 'tag': (-5, 5, 12, 7)}
    result = routing.route_around_obstacles([(-35, 0), (35, 0)], obstacles)
    assert_safe(result, obstacles)
    assert result == routing.simplify_route(result)
    # Raw entry/exit anchors must not force a return along a line the safe
    # detour already traversed while bypassing the tag.
    for a, b, c in zip(result, result[1:], result[2:]):
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        assert abs(cross) > 1e-8


@pytest.mark.parametrize('points,expected', [
    ([(-35, 0), (-6.5, 0), (-6.5, 7), (12, 7), (12, 0), (6.5, 0), (35, 0)],
     [(-35, 0), (-6.5, 0), (-6.5, 7), (12, 7), (12, 0), (35, 0)]),
    ([(0, 0), (10, 0), (0, 0), (0, 5)], [(0, 0), (0, 5)]),
    ([(0, 0), (5, 5), (2, 2), (10, 10)], [(0, 0), (10, 10)]),
])
def test_display_simplification_removes_collinear_retraces_without_mutation(points, expected):
    before = copy.deepcopy(points)
    assert routing.simplify_route(points) == expected
    assert points == before
    assert routing.simplify_route(list(reversed(points))) == list(reversed(expected))


@pytest.mark.parametrize('points,obstacles', [
    ([(float('nan'), 0), (1, 1)], {}),
    ([(True, 0), (1, 1)], {}),
    ([(0, 0), (1, 1)], {'bad': (5, -5, -5, 5)}),
    ([(0, 0), (1, 1)], {'bad': (0, 0, float('inf'), 5)}),
])
def test_invalid_geometry_is_reported(points, obstacles):
    with pytest.raises(routing.RoutingError):
        routing.route_around_obstacles(points, obstacles)
