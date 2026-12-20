"""Bounded display-only orthogonal routing around padded component bodies.

The caller supplies DXF XY, Y-up rectangle bounds. Rectangle boundaries are
usable routing coordinates: their padding supplies the visible ink clearance.
No circuit connection, component, or stored manual bend is mutated here.
"""
from __future__ import annotations

import heapq
import math


MAX_ACTIVE_OBSTACLES = 64
MAX_GRID_NODES = 18_000
MAX_SEARCH_STATES = 20_000
MAX_REFINEMENTS = 6
MAX_ROUTE_POINTS = 2_048
_EPS = 1e-8
_FRAME_MARGIN = 4.
_BEND_COST = 1.
_MAX_COORDINATE = 1_000_000_000.


class RoutingError(ValueError):
    """A route cannot safely be drawn within the bounded routing search."""


def _point(value):
    if (not isinstance(value, (tuple, list)) or len(value) != 2 or
            any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > _MAX_COORDINATE for v in value)):
        raise RoutingError('Circuit routing requires finite XY coordinates.')
    return float(value[0]), float(value[1])


def _points(values):
    if not isinstance(values, (list, tuple)) or len(values) > MAX_ROUTE_POINTS:
        raise RoutingError('The circuit route has too many bend points.')
    result = []
    for value in values:
        point = _point(value)
        if not result or point != result[-1]:
            result.append(point)
    return result


def _rectangles(obstacles):
    if not hasattr(obstacles, 'items'):
        raise RoutingError('Component obstacles must map IDs to rectangle bounds.')
    result = []
    for owner, bounds in obstacles.items():
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
            raise RoutingError('Component obstacles require four rectangle coordinates.')
        a, b = _point(bounds[:2]), _point(bounds[2:])
        if a[0] > b[0] or a[1] > b[1]:
            raise RoutingError('Component rectangle bounds must be ordered.')
        if b[0] - a[0] <= _EPS or b[1] - a[1] <= _EPS:
            continue
        result.append((owner, (a[0], a[1], b[0], b[1])))
    return sorted(result, key=lambda row: (row[1], str(row[0])))


def _inside(point, rectangle):
    return (rectangle[0] + _EPS < point[0] < rectangle[2] - _EPS and
            rectangle[1] + _EPS < point[1] < rectangle[3] - _EPS)


def _hits(a, b, rectangle):
    """Intersect the segment with the open interior of a rectangle."""
    low, high = 0., 1.
    for start, end, minimum, maximum in ((a[0], b[0], rectangle[0], rectangle[2]),
                                         (a[1], b[1], rectangle[1], rectangle[3])):
        delta = end - start
        if abs(delta) <= _EPS:
            if start <= minimum + _EPS or start >= maximum - _EPS:
                return False
        else:
            first, last = sorted(((minimum + _EPS - start) / delta, (maximum - _EPS - start) / delta))
            low, high = max(low, first), min(high, last)
            if high <= low:
                return False
    return high > low and high > 0 and low < 1


def _collisions(a, b, rectangles, ignored=()):
    left, bottom, right, top = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
    return [index for index, (owner, rect) in enumerate(rectangles)
            if owner not in ignored and rect[2] >= left and rect[0] <= right and rect[3] >= bottom and rect[1] <= top
            and _hits(a, b, rect)]


def _already_clear(points, rectangles, start_owner, end_owner):
    def escape_matches(point, toward, owner):
        portal = _portal(point, toward, owner, rectangles)
        dx, dy = toward[0] - point[0], toward[1] - point[1]
        px, py = portal[0] - point[0], portal[1] - point[1]
        return (abs(dx * py - dy * px) <= _EPS * max(1., math.hypot(dx, dy)) and
                -_EPS <= px * dx + py * dy <= dx * dx + dy * dy + _EPS)
    for index, (a, b) in enumerate(zip(points, points[1:])):
        ignored = []
        for owner, rectangle in rectangles:
            if (index == 0 and owner == start_owner and _inside(a, rectangle) and not _inside(b, rectangle)
                    and escape_matches(a, b, owner)):
                ignored.append(owner)
            if (index == len(points) - 2 and owner == end_owner and _inside(b, rectangle) and not _inside(a, rectangle)
                    and escape_matches(b, a, owner)):
                ignored.append(owner)
        if _collisions(a, b, rectangles, ignored):
            return False
    return True


def _portal(point, toward, owner, rectangles):
    own = next((rect for candidate, rect in rectangles if candidate == owner), None)
    if own is None or not _inside(point, own):
        return point
    candidates = [(own[0], point[1]), (own[2], point[1]), (point[0], own[1]), (point[0], own[3])]
    dx, dy = toward[0] - point[0], toward[1] - point[1]
    def priority(candidate):
        length = math.dist(point, candidate)
        alignment = ((candidate[0] - point[0]) * dx + (candidate[1] - point[1]) * dy) / max(length, _EPS)
        return length, -alignment, candidate
    for candidate in sorted(candidates, key=priority):
        if not _collisions(point, candidate, rectangles, (owner,)) and not any(
                other != owner and _inside(candidate, rect) for other, rect in rectangles):
            return candidate
    raise RoutingError('A component port has no clear outward escape. Move the nearby component or label.')


def _compress(points):
    result = []
    for point in points:
        if result and point == result[-1]:
            continue
        while len(result) >= 2:
            a, b = result[-2], result[-1]
            u, v = (b[0] - a[0], b[1] - a[1]), (point[0] - b[0], point[1] - b[1])
            if abs(u[0] * v[1] - u[1] * v[0]) > _EPS:
                break
            result.pop()
        if not result or point != result[-1]:
            result.append(point)
    return result


def simplify_route(points):
    """Remove collinear display bends, including immediate retraced runs.

    Each replacement span is a subset of the two spans it replaces, so it
    cannot introduce an obstacle intersection. Exact endpoint coordinates
    remain unchanged. This helper never edits stored/manual circuit bends.
    """
    return _compress(_points(points))


def _search(start, end, rectangles, budget):
    xs, ys = {start[0], end[0]}, {start[1], end[1]}
    for rect in rectangles:
        xs.update((rect[0], rect[2]))
        ys.update((rect[1], rect[3]))
    xs.update((min(xs) - _FRAME_MARGIN, max(xs) + _FRAME_MARGIN))
    ys.update((min(ys) - _FRAME_MARGIN, max(ys) + _FRAME_MARGIN))
    xs, ys = sorted(xs), sorted(ys)
    if len(xs) * len(ys) > MAX_GRID_NODES:
        raise RoutingError('Automatic routing is too crowded here. Move a symbol or add a clearer manual bend.')
    origin = xs.index(start[0]), ys.index(start[1]), 0
    target = xs.index(end[0]), ys.index(end[1])
    heuristic = lambda i, j: abs(xs[i] - end[0]) + abs(ys[j] - end[1])
    frontier = [(heuristic(*origin[:2]), 0, 0., *origin)]
    costs, previous = {origin: 0.}, {}
    usable = {}
    edges = {}
    while frontier:
        _, bends, cost, i, j, direction = heapq.heappop(frontier)
        state = i, j, direction
        if cost > costs.get(state, math.inf) + _EPS:
            continue
        budget[0] += 1
        if budget[0] > MAX_SEARCH_STATES:
            raise RoutingError('Automatic routing reached its search limit. Move a symbol or add a clearer manual bend.')
        if (i, j) == target:
            points = [(xs[i], ys[j])]
            while state in previous:
                state = previous[state]
                points.append((xs[state[0]], ys[state[1]]))
            return _compress(list(reversed(points)))
        for ni, nj, next_direction in ((i + 1, j, 1), (i, j + 1, 2), (i - 1, j, 1), (i, j - 1, 2)):
            if not (0 <= ni < len(xs) and 0 <= nj < len(ys)):
                continue
            node = ni, nj
            point = xs[ni], ys[nj]
            if node not in usable:
                usable[node] = not any(_inside(point, rect) for rect in rectangles)
            if not usable[node]:
                continue
            edge = tuple(sorted(((i, j), node)))
            if edge not in edges:
                edges[edge] = not any(_hits((xs[i], ys[j]), point, rect) for rect in rectangles)
            if not edges[edge]:
                continue
            turn = bool(direction and direction != next_direction)
            next_cost = cost + abs(xs[ni] - xs[i]) + abs(ys[nj] - ys[j]) + _BEND_COST * turn
            next_state = ni, nj, next_direction
            if next_cost + _EPS < costs.get(next_state, math.inf):
                costs[next_state] = next_cost
                previous[next_state] = state
                heapq.heappush(frontier, (next_cost + heuristic(ni, nj), bends + turn, next_cost, *next_state))
    raise RoutingError('No clear circuit route was found. Move the blocking component or add a manual bend.')


def _detour(start, end, rectangles, budget, force_orthogonal=False):
    active = set(_collisions(start, end, rectangles))
    if not active and (not force_orthogonal or abs(start[0] - end[0]) <= _EPS or abs(start[1] - end[1]) <= _EPS):
        return [start, end]
    for _ in range(MAX_REFINEMENTS):
        if len(active) > MAX_ACTIVE_OBSTACLES:
            raise RoutingError('Too many component bodies block this route. Move symbols or add intermediate bends.')
        selected = [rectangles[index][1] for index in sorted(active)]
        candidate = _search(start, end, selected, budget)
        blockers = set()
        for a, b in zip(candidate, candidate[1:]):
            blockers.update(_collisions(a, b, rectangles))
        if not blockers:
            return candidate
        active.update(blockers)
    raise RoutingError('A clear route needs more space. Move a component or add intermediate bends.')


def _clear_anchors(points, rectangles):
    """Retain clear original spans up to exact obstacle entry/exit boundaries."""
    anchors = []
    for index, (a, b) in enumerate(zip(points, points[1:])):
        positions = {0., 1.}
        for obstacle in _collisions(a, b, rectangles):
            rect = rectangles[obstacle][1]
            low, high = 0., 1.
            for start, end, minimum, maximum in ((a[0], b[0], rect[0], rect[2]),
                                                 (a[1], b[1], rect[1], rect[3])):
                if abs(end - start) > _EPS:
                    first, last = sorted(((minimum - start) / (end - start), (maximum - start) / (end - start)))
                    low, high = max(low, first), min(high, last)
            positions.update((max(0., low), min(1., high)))
        for distance in sorted(positions):
            point = (a[0] + (b[0] - a[0]) * distance, a[1] + (b[1] - a[1]) * distance)
            if any(_inside(point, rect) for _, rect in rectangles):
                continue
            if not anchors or point != anchors[-1][1]:
                anchors.append((index + distance, point))
    return anchors


def route_around_obstacles(points, obstacles, start_owner=None, end_owner=None, *, orthogonal=False):
    """Return a safe display route, preserving clear spans and exact anchors.

    Existing clear bends/oblique spans remain unchanged. Internal bend points
    inside a body are omitted because they cannot be retained in a clear route.
    Owning bodies permit only the initial/final straight port escape. All other
    routing, including later approaches to that same body, avoids its interior.
    Grid size, active obstacles, expansions, and refinement rounds are bounded;
    exhaustion raises RoutingError rather than returning a blocked line.
    ``orthogonal=True`` also replaces explicit oblique spans with Manhattan
    routes, for an automatic route planned from its two endpoint anchors.
    """
    points = _points(points)
    rectangles = _rectangles(obstacles)
    if len(points) < 2 or (not rectangles and not orthogonal):
        return points
    reversed_route = tuple(reversed(points)) < tuple(points)
    if reversed_route:
        points.reverse()
        start_owner, end_owner = end_owner, start_owner
    for point, owner in ((points[0], start_owner), (points[-1], end_owner)):
        if any(candidate != owner and _inside(point, rect) for candidate, rect in rectangles):
            raise RoutingError('A circuit port is inside another component or label. Move the overlapping item.')
    all_orthogonal = all(abs(a[0] - b[0]) <= _EPS or abs(a[1] - b[1]) <= _EPS
                         for a, b in zip(points, points[1:]))
    if (not orthogonal or all_orthogonal) and _already_clear(points, rectangles, start_owner, end_owner):
        return list(reversed(points)) if reversed_route else points
    start = _portal(points[0], points[1], start_owner, rectangles)
    end = _portal(points[-1], points[-2], end_owner, rectangles)
    core = [start, *points[1:-1], end]
    # An automatic endpoint pair has no manual waypoints to retain. Searching
    # directly between the portals avoids artificial entry/exit anchors cut
    # from its original diagonal guess.
    anchors = ([(0., start), (1., end)] if orthogonal and len(points) == 2 else
               _clear_anchors(core, rectangles))
    if not anchors or anchors[0][1] != start or anchors[-1][1] != end:
        raise RoutingError('A component port cannot reach a clear circuit route.')
    routed = [points[0]]
    if start != routed[-1]:
        routed.append(start)
    budget = [0]
    for (position_a, a), (position_b, b) in zip(anchors, anchors[1:]):
        if a != b:
            # Only a surviving subspan of an explicit original diagonal may
            # remain oblique. Owner portals and omitted blocked bends create
            # new joins, which must not introduce diagonal shortcuts.
            segment = min(len(points) - 2, math.floor(position_a + _EPS))
            original_a, original_b = points[segment:segment + 2]
            dx, dy = original_b[0] - original_a[0], original_b[1] - original_a[1]
            def on_original(point):
                px, py = point[0] - original_a[0], point[1] - original_a[1]
                return (abs(dx * py - dy * px) <= _EPS * max(1., math.hypot(dx, dy)) and
                        -_EPS <= px * dx + py * dy <= dx * dx + dy * dy + _EPS)
            explicit_oblique = (abs(dx) > _EPS and abs(dy) > _EPS and
                                position_b <= segment + 1 + _EPS and on_original(a) and on_original(b))
            routed.extend(_detour(a, b, rectangles, budget,
                                  force_orthogonal=orthogonal or not explicit_oblique)[1:])
    if end != points[-1]:
        routed.append(points[-1])
    routed = _compress(routed)
    return list(reversed(routed)) if reversed_route else routed
