"""Display-only overlap spacing and line jumps shared by the canvas and DXF.

Coordinates and arc angles use DXF's XY, Y-up convention. A jump does not add
or remove any logical circuit connection. Names and connections elsewhere do
not turn a geometric crossing into a junction.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass
import math


JUMP_RADIUS = 1.8
JUMP_CLEARANCE = .85
MIN_RADIUS = .3
LANE_SPACING = 5.
_LEAD = .15
_EPS = 1e-8


@dataclass(frozen=True)
class _Segment:
    number: int
    wire: str
    a: tuple[float, float]
    b: tuple[float, float]
    length: float
    ux: float
    uy: float

    @property
    def bounds(self):
        return min(self.a[0], self.b[0]), min(self.a[1], self.b[1]), max(self.a[0], self.b[0]), max(self.a[1], self.b[1])

    def point(self, distance):
        return self.a[0] + self.ux * distance, self.a[1] + self.uy * distance


class _BoundsIndex:
    """Small dependency-free BVH for arc/segment neighborhood queries."""
    def __init__(self, segments):
        def node(rows):
            if not rows:
                return None
            bounds = (min(row[1][0] for row in rows), min(row[1][1] for row in rows),
                      max(row[1][2] for row in rows), max(row[1][3] for row in rows))
            if len(rows) <= 8:
                return bounds, rows, None, None
            spread_x = max(row[2] for row in rows) - min(row[2] for row in rows)
            spread_y = max(row[3] for row in rows) - min(row[3] for row in rows)
            coordinate = 2 if spread_x >= spread_y else 3
            rows.sort(key=lambda row: (row[coordinate], row[0].number))
            middle = len(rows) // 2
            return bounds, None, node(rows[:middle]), node(rows[middle:])
        rows = []
        for segment in segments:
            bounds = segment.bounds
            rows.append((segment, bounds, (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2))
        self.root = node(rows)

    def query(self, bounds):
        left, bottom, right, top = bounds
        pending = [self.root] if self.root is not None else []
        while pending:
            node_bounds, rows, a, b = pending.pop()
            if node_bounds[2] < left or node_bounds[0] > right or node_bounds[3] < bottom or node_bounds[1] > top:
                continue
            if rows is not None:
                for segment, candidate, _, _ in rows:
                    if candidate[2] >= left and candidate[0] <= right and candidate[3] >= bottom and candidate[1] <= top:
                        yield segment
            else:
                pending.extend((a, b))


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _clean_route(points):
    """Remove zero-length and artificial straight midpoint vertices."""
    result = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError('Circuit line points require two finite coordinates.')
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in point):
            raise ValueError('Circuit line points require two finite coordinates.')
        point = float(point[0]), float(point[1])
        if result and math.dist(result[-1], point) <= _EPS:
            continue
        while len(result) >= 2:
            a = result[-1][0] - result[-2][0], result[-1][1] - result[-2][1]
            b = point[0] - result[-1][0], point[1] - result[-1][1]
            if abs(_cross(a, b)) > _EPS * math.hypot(*a) * math.hypot(*b) or a[0] * b[0] + a[1] * b[1] <= 0:
                break
            result.pop()
        result.append(point)
    return tuple(result)


def _route(points):
    result = _clean_route(points)
    # Route reversal must not change which side of a crossing gets a jump.
    return min(result, tuple(reversed(result)))


def _axis(a, b):
    if abs(a[1] - b[1]) <= _EPS:
        return 0  # Horizontal: position along X, lane coordinate Y.
    if abs(a[0] - b[0]) <= _EPS:
        return 1  # Vertical: position along Y, lane coordinate X.
    return None


def _lane_obstacles(obstacles):
    bounds = obstacles.values() if hasattr(obstacles, 'values') else obstacles
    result = []
    for rectangle in bounds:
        if (not isinstance(rectangle, (tuple, list)) or len(rectangle) != 4 or
                any(type(value) not in (int, float) or not math.isfinite(value) for value in rectangle)):
            raise ValueError('Circuit obstacles require four finite rectangle coordinates.')
        left, bottom, right, top = rectangle
        if left > right or bottom > top:
            raise ValueError('Circuit obstacle rectangle bounds must be ordered.')
        if right - left > _EPS and top - bottom > _EPS:
            result.append(tuple(float(value) for value in rectangle))
    return tuple(sorted(result))


def separate_overlapping_routes(routes, endpoints=None, *, obstacles=()):
    """Give overlapping orthogonal runs distinct display-only parallel lanes.

    Endpoints remain exact. Internal orthogonal bends move to intersections of
    the shifted supporting lines, avoiding a return to the old corner. Horizontal
    lanes go below their original baseline; vertical lanes go to its right.
    With padded obstacle bounds, lanes move away from the nearest relevant
    body edge rather than moving a boundary detour back through that body.
    Candidate lanes respect body interiors, existing parallel runs, and earlier
    lane reservations.
    Original oblique segments stay in place, with their adjacent shifted runs
    reconnecting at the original bend. No circuit records are changed.
    Exact endpoint identities permit genuine branch trunks to share a lane;
    coincident coordinates alone never establish that connection.
    """
    obstacles = _lane_obstacles(obstacles)
    cleaned = {wire: _clean_route(points) for wire, points in routes.items()}
    canonical = {wire: min(points, tuple(reversed(points))) for wire, points in cleaned.items()}
    endpoint_members = defaultdict(set)
    for wire, identities in (endpoints or {}).items():
        for identity in identities:
            if isinstance(identity, list):
                identity = tuple(identity)
            endpoint_members[identity].add(wire)
    grouped = defaultdict(list)
    occupied = [defaultdict(list), defaultdict(list)]
    endpoint_counts = defaultdict(set)
    ports = []
    for wire, points in cleaned.items():
        if points:
            endpoint_counts[points[0]].add(wire)
            endpoint_counts[points[-1]].add(wire)
            ports.extend((wire, point) for point in {points[0], points[-1]})
        for index, (a, b) in enumerate(zip(points, points[1:])):
            axis = _axis(a, b)
            if axis is None:
                continue
            along = axis
            across = 1 - axis
            low, high = sorted((a[along], b[along]))
            baseline = a[across]
            record = (wire, index, low, high, baseline, axis)
            grouped[axis, round(baseline, 8)].append(record)
            occupied[axis][baseline].append((wire, low, high))
    coordinates = [sorted(pool) for pool in occupied]
    offsets = {}
    endpoint_positions = {}
    for key, members in sorted(grouped.items()):
        endpoint_positions[key] = sorted({position for row in members for position in row[2:4]})
        cluster, reach = [], -math.inf
        clusters = []
        for record in sorted(members, key=lambda row: (row[2], row[3], canonical[row[0]], row[0])):
            if cluster and record[2] >= reach - _EPS:
                clusters.append(cluster)
                cluster = []
            cluster.append(record)
            reach = max(reach, record[3]) if len(cluster) > 1 else record[3]
        if cluster:
            clusters.append(cluster)
        for cluster in clusters:
            by_wire = defaultdict(list)
            for record in cluster:
                by_wire[record[0]].append(record)
            if len(by_wire) < 2:
                continue
            axis = key[0]
            # Rightmost/topmost origins take shallow lanes. Earlier origins
            # take deeper lanes so they do not run through later port anchors.
            parents = {wire: wire for wire in by_wire}
            def find(wire):
                while parents[wire] != wire:
                    parents[wire] = parents[parents[wire]]
                    wire = parents[wire]
                return wire
            for connected in endpoint_members.values():
                present = sorted(connected.intersection(by_wire))
                for wire in present[1:]:
                    parents[find(wire)] = find(present[0])
            bundles = defaultdict(set)
            for wire in by_wire:
                bundles[find(wire)].add(wire)
            if len(bundles) == 1:
                continue
            def bundle_key(bundle):
                records = [row for wire in bundle for row in by_wire[wire]]
                return (min(row[2] for row in records), max(row[3] for row in records),
                        tuple(sorted((canonical[wire], wire) for wire in bundle)))
            ordered = sorted(bundles.values(), key=bundle_key, reverse=True)
            # Required shared owner escapes cannot move out of their bodies.
            # Keep one genuine branch trunk in place and move other bundles.
            baseline_bundle = next((bundle for bundle in ordered if len(bundle) > 1), None)
            if baseline_bundle is not None:
                ordered.remove(baseline_bundle)
            baseline = cluster[0][4]
            direction = -1 if axis == 0 else 1
            cluster_low = min(record[2] for record in cluster)
            cluster_high = max(record[3] for record in cluster)
            boundaries = []
            for rect in obstacles:
                if min(cluster_high, rect[axis + 2]) <= max(cluster_low, rect[axis]) + _EPS:
                    continue
                across = 1 - axis
                boundaries.extend(((abs(baseline - rect[across]), rect, -1),
                                   (abs(baseline - rect[across + 2]), rect, 1)))
            if boundaries:
                direction = min(boundaries)[2]
            step = 1
            for bundle in ordered:
                low = min(row[2] for wire in bundle for row in by_wire[wire])
                high = max(row[3] for wire in bundle for row in by_wire[wire])
                while True:
                    lane = baseline + direction * step * LANE_SPACING
                    step += 1
                    margin = LANE_SPACING - _EPS
                    first = bisect_left(coordinates[axis], lane - margin)
                    last = bisect_right(coordinates[axis], lane + margin)
                    conflict = any(other_wire not in bundle and min(high, end) > max(low, start) + _EPS
                                   for coordinate in coordinates[axis][first:last]
                                   for other_wire, start, end in occupied[axis][coordinate])
                    conflict = conflict or any(other_wire not in bundle and abs(point[1 - axis] - lane) < JUMP_CLEARANCE and
                                               low - 1 - _EPS <= point[axis] <= high + 1 + _EPS
                                               for other_wire, point in ports)
                    conflict = conflict or any(rect[1 - axis] + _EPS < lane < rect[3 - axis] - _EPS and
                                               min(high, rect[axis + 2]) > max(low, rect[axis]) + _EPS
                                               for rect in obstacles)
                    if not conflict:
                        break
                if lane not in occupied[axis]:
                    insort(coordinates[axis], lane)
                for wire in bundle:
                    occupied[axis][lane].append((wire, low, high))
                    for record in by_wire[wire]:
                        offsets[wire, record[1]] = lane - record[4]

    def shifted(point, axis, offset):
        return (point[0], point[1] + offset) if axis == 0 else (point[0] + offset, point[1])

    def corner(wire, points, vertex):
        previous = _axis(points[vertex - 1], points[vertex])
        following = _axis(points[vertex], points[vertex + 1])
        if previous is None or following is None or previous == following:
            return None
        a, b = offsets.get((wire, vertex - 1), 0.), offsets.get((wire, vertex), 0.)
        horizontal = a if previous == 0 else b
        vertical = a if previous == 1 else b
        point = points[vertex]
        return point[0] + vertical, point[1] + horizontal

    def fan(wire, point, other, axis, offset):
        length = math.dist(point, other)
        positions = endpoint_positions[axis, round(point[1 - axis], 8)]
        position = point[axis]
        nearby = [abs(value - position) for value in positions if abs(value - position) > _EPS]
        lead = min(1., length * .15, min(nearby, default=length) * .2)
        along = (other[0] - point[0]) / length, (other[1] - point[1]) / length
        if len(endpoint_counts[point]) > 1:
            before = point[0] + along[0] * lead, point[1] + along[1] * lead
            return [point, shifted(before, axis, offset)]
        perpendicular = 1 - axis
        candidates = [lead, lead * .75, lead * .5, lead * .25, 0.,
                      -lead * .25, -lead * .5, -lead * .75, -lead]
        for candidate in candidates:
            before = point[0] + along[0] * candidate, point[1] + along[1] * candidate
            lane_point = shifted(before, axis, offset)
            coordinate = before[axis]
            low, high = sorted((before[perpendicular], lane_point[perpendicular]))
            first = bisect_left(coordinates[perpendicular], coordinate - JUMP_CLEARANCE)
            last = bisect_right(coordinates[perpendicular], coordinate + JUMP_CLEARANCE)
            blocked = any(other_wire != wire and min(high, end) > max(low, start) + _EPS
                          for reserved in coordinates[perpendicular][first:last]
                          for other_wire, start, end in occupied[perpendicular][reserved])
            blocked = blocked or any(other_wire != wire and math.dist(port, point) > _EPS and
                                     abs(port[axis] - coordinate) < JUMP_CLEARANCE and
                                     low - _EPS <= port[perpendicular] <= high + _EPS
                                     for other_wire, port in ports)
            if not blocked:
                if coordinate not in occupied[perpendicular]:
                    insort(coordinates[perpendicular], coordinate)
                occupied[perpendicular][coordinate].append((wire, low, high))
                return [point, before, lane_point]
        # A very crowded fan can escape diagonally without sharing a new long
        # collinear run. Its crossings still use the ordinary jump pass.
        before = point[0] - along[0] * lead, point[1] - along[1] * lead
        return [point, shifted(before, axis, offset)]

    result = {}
    for wire in sorted(cleaned, key=lambda wire: (canonical[wire], wire)):
        points = cleaned[wire]
        if len(points) < 2:
            result[wire] = list(points)
            continue
        routed = []
        for index, (a, b) in enumerate(zip(points, points[1:])):
            axis, offset = _axis(a, b), offsets.get((wire, index), 0.)
            if axis is None:
                piece = [a, b]
            else:
                start = corner(wire, points, index) if index > 0 else None
                end = corner(wire, points, index + 1) if index + 2 < len(points) else None
                if index == 0 and offset:
                    piece = fan(wire, a, b, axis, offset)
                else:
                    piece = [start] if start is not None else [a, shifted(a, axis, offset)]
                if index + 2 == len(points) and offset:
                    piece.extend(reversed(fan(wire, b, a, axis, offset)))
                elif end is not None:
                    piece.append(end)
                else:
                    piece.extend((shifted(b, axis, offset), b))
            routed.extend(piece)
        result[wire] = list(_clean_route(routed))
    return result


def _intersection(a, b):
    if a.wire == b.wire:
        return None
    u, v = (a.ux, a.uy), (b.ux, b.uy)
    denominator = _cross(u, v)
    if abs(denominator) <= _EPS:
        return None  # Parallel and collinear runs have no transverse crossing.
    q = b.a[0] - a.a[0], b.a[1] - a.a[1]
    t, s = _cross(q, v) / denominator, _cross(q, u) / denominator
    if not (_EPS < t < a.length - _EPS and _EPS < s < b.length - _EPS):
        return None  # Ports, bends, and T endpoints are not interior crossings.
    return t, s


def _crossings(segments, index):
    """Use an orthogonal sweep; uncommon oblique bends use box filtering."""
    horizontal, vertical, oblique = [], [], []
    for segment in segments:
        if abs(segment.uy) <= _EPS:
            horizontal.append(segment)
        elif abs(segment.ux) <= _EPS:
            vertical.append(segment)
        else:
            oblique.append(segment)
    events = []
    by_number = {segment.number: segment for segment in segments}
    for segment in horizontal:
        left, _, right, _ = segment.bounds
        events.extend(((left, 0, segment.number), (right, 2, segment.number)))
    for segment in vertical:
        events.append((segment.a[0], 1, segment.number))
    active = []
    for _, kind, number in sorted(events):
        segment = by_number[number]
        entry = segment.a[1], number
        if kind == 0:
            insort(active, entry)
        elif kind == 2:
            position = bisect_left(active, entry)
            if position < len(active) and active[position] == entry:
                active.pop(position)
        else:
            _, low, _, high = segment.bounds
            first = bisect_left(active, (low, -1))
            last = bisect_right(active, (high, math.inf))
            for _, candidate in active[first:last]:
                other = by_number[candidate]
                found = _intersection(other, segment)
                if found is not None:
                    yield other, segment, *found
    # An oblique segment is compared once with potential overlapping segments.
    oblique_ids = {segment.number for segment in oblique}
    for segment in oblique:
        for other in index.query(segment.bounds):
            if other.number == segment.number or (other.number in oblique_ids and other.number < segment.number):
                continue
            found = _intersection(segment, other)
            if found is not None:
                yield segment, other, *found


def _normal(segment):
    nx, ny = -segment.uy, segment.ux
    if ny < -_EPS or (abs(ny) <= _EPS and nx < 0):
        nx, ny = -nx, -ny
    return nx, ny


def _over_rank(segment):
    # Horizontal runs jump over vertical ones; ties are stable across input order.
    return abs(segment.ux), segment.ux, segment.uy, segment.wire, segment.number


def _merge_intervals(intervals):
    merged = []
    for low, high in sorted(intervals):
        if merged and low <= merged[-1][1] + _EPS:
            merged[-1] = merged[-1][0], max(high, merged[-1][1])
        else:
            merged.append((low, high))
    return merged


def _line(segment, low, high):
    a, b = segment.point(low), segment.point(high)
    return {'type': 'line', 'x1': a[0], 'y1': a[1], 'x2': b[0], 'y2': b[1]}


def _under_gap(over, low, high, under, clearance):
    """Locate the underline/semicircle intersection, then leave a real gap."""
    center = over.point((low + high) / 2)
    radius = (high - low) / 2
    nx, ny = _normal(over)
    dx, dy = under.a[0] - center[0], under.a[1] - center[1]
    along = dx * under.ux + dy * under.uy
    perpendicular_squared = max(0., dx * dx + dy * dy - along * along)
    discriminant = radius * radius - perpendicular_squared
    if discriminant < -_EPS:
        return []
    distance = math.sqrt(max(0., discriminant))
    # Clearance is perpendicular to the curved ink, not merely distance
    # along the other line. At a sloped/near-tangent circle intersection a
    # fixed longitudinal gap is too short, especially for merged bridges.
    # Curved selection strokes are flattened by the canvas stroker. Keep a
    # small extra margin off the circle apex, where that approximation and
    # rounded underline caps otherwise close a nominally clear printed gap.
    radial_clearance = clearance + (.2 if perpendicular_squared > _EPS else 0.)
    outer = math.sqrt(max(0., (radius + radial_clearance)**2 - perpendicular_squared))
    inner_squared = max(0., radius - radial_clearance)**2 - perpendicular_squared
    inner = math.sqrt(max(0., inner_squared))
    gaps = []
    for sign in (-1, 1):
        position = -along + sign * distance
        x, y = under.point(position)
        if (x - center[0]) * nx + (y - center[1]) * ny < -_EPS:
            continue  # The other half of the circle is not part of the jump.
        if -_EPS <= position <= under.length + _EPS:
            if inner_squared <= 0:
                low, high = -along - outer, -along + outer
            else:
                low, high = sorted((-along + sign * inner, -along + sign * outer))
            stub = min(_LEAD, position / 2, (under.length - position) / 2)
            gaps.append((max(stub, low), min(under.length - stub, high)))
    return gaps


def _on_arc(arc, point):
    angle = math.degrees(math.atan2(point[1] - arc['cy'], point[0] - arc['cx']))
    offset = (angle - arc['start']) % 360
    if offset > 360 - _EPS:
        offset = 0.
    return offset if offset <= 180 + _EPS else None


def _circle_intersections(a, b):
    dx, dy = b['cx'] - a['cx'], b['cy'] - a['cy']
    distance = math.hypot(dx, dy)
    if distance <= _EPS or distance > a['r'] + b['r'] + _EPS or distance < abs(a['r'] - b['r']) - _EPS:
        return []
    along = (a['r']**2 - b['r']**2 + distance**2) / (2 * distance)
    height = math.sqrt(max(0., a['r']**2 - along**2))
    x, y = a['cx'] + along * dx / distance, a['cy'] + along * dy / distance
    return [(x - height * dy / distance, y + height * dx / distance),
            (x + height * dy / distance, y - height * dx / distance)]


def _trim_arc(arc, cuts):
    cursor = 0.
    result = []
    for low, high in _merge_intervals(cuts):
        low, high = max(0., low), min(180., high)
        if low > cursor + _EPS:
            result.append({**arc, 'start': (arc['start'] + cursor) % 360,
                           'end': (arc['start'] + low) % 360})
        cursor = max(cursor, high)
    if cursor < 180 - _EPS:
        result.append({**arc, 'start': (arc['start'] + cursor) % 360,
                       'end': (arc['start'] + 180) % 360})
    return result


def _arc_pairs(records):
    """Yield only pairs with overlapping circle bounds, using X/Y sweeps."""
    if not records:
        return
    maximum_radius = max(arc['r'] for _, _, _, arc in records)
    events = []
    for index, (_, _, _, arc) in enumerate(records):
        events.extend(((arc['cx'] - arc['r'], 0, index), (arc['cx'] + arc['r'], 1, index)))
    active = []
    for _, kind, index in sorted(events):
        arc = records[index][3]
        entry = arc['cy'], index
        if kind == 1:
            position = bisect_left(active, entry)
            if position < len(active) and active[position] == entry:
                active.pop(position)
            continue
        distance = arc['r'] + maximum_radius
        first = bisect_left(active, (arc['cy'] - distance, -1))
        last = bisect_right(active, (arc['cy'] + distance, math.inf))
        for _, other_index in active[first:last]:
            other = records[other_index][3]
            if abs(arc['cy'] - other['cy']) <= arc['r'] + other['r']:
                yield index, other_index
        insort(active, entry)


def build_line_geometry(routes, groups=None, endpoints=None, *, separate_overlaps=True, obstacles=()):
    """Return detached line/arc primitives for each route, in DXF coordinates.

    Nearby crossings on one run share a larger semicircle instead of overlapping
    humps. Underpasses are actually interrupted where they meet the arc, so the
    same primitives work in monochrome DXF without paint-order-dependent masks.
    A crossing too close to a corner/port for a legible curve uses a small gap
    instead, retaining endpoint stubs where space permits.

    Collinear orthogonal overlaps first get separated into display lanes unless
    the caller already supplied separated routes. Optional group/endpoint data
    does not turn a crossing into a junction. True endpoint intersections and
    self-crossings retain their existing behavior. Orthogonal circuits use a sweep over active horizontal runs;
    custom oblique segments use a bounding-box-filtered pair comparison.
    """
    obstacles = _lane_obstacles(obstacles)
    if separate_overlaps:
        routes = separate_overlapping_routes(routes, endpoints=endpoints, obstacles=obstacles)
    original_ports = {wire: (tuple(points[0]), tuple(points[-1]))
                      for wire, points in routes.items() if len(points) >= 2}
    normalized = {wire: _route(points) for wire, points in routes.items()}
    segments, per_wire = [], defaultdict(list)
    for wire in sorted(normalized):
        for a, b in zip(normalized[wire], normalized[wire][1:]):
            length = math.dist(a, b)
            if not math.isfinite(length):
                raise ValueError('Circuit line segments must have finite lengths.')
            segment = _Segment(len(segments), wire, a, b, length, (b[0] - a[0]) / length, (b[1] - a[1]) / length)
            segments.append(segment)
            per_wire[wire].append(segment)
    index = _BoundsIndex(segments)
    jumps, fallback_gaps = defaultdict(list), defaultdict(list)
    # A real port belonging to a different connection may sit on a body's
    # absent/zero-area fixture or on an automatically routed line. It must
    # remain anchored; interrupt the unrelated through-line instead of
    # drawing a false T junction. Coordinate coincidence alone is not a
    # connection: callers supply the actual component/port identities.
    identities = {wire: tuple(tuple(value) if isinstance(value, list) else value for value in values)
                  for wire, values in (endpoints or {}).items()}
    for wire, values in identities.items():
        if wire not in original_ports or not per_wire[wire]:
            continue
        for point, identity in zip(original_ports[wire], values):
            incident = per_wire[wire][0] if point == normalized[wire][0] else per_wire[wire][-1]
            for through in index.query((point[0] - _EPS, point[1] - _EPS,
                                        point[0] + _EPS, point[1] + _EPS)):
                if through.wire == wire or identity in identities.get(through.wire, ()):
                    continue
                dx, dy = point[0] - through.a[0], point[1] - through.a[1]
                position = dx * through.ux + dy * through.uy
                distance = abs(dx * through.uy - dy * through.ux)
                if distance > _EPS or not _EPS < position < through.length - _EPS:
                    continue
                sine = abs(_cross((incident.ux, incident.uy), (through.ux, through.uy)))
                clearance = JUMP_CLEARANCE / sine if sine > _EPS else JUMP_CLEARANCE
                stub = min(_LEAD, position / 2, (through.length - position) / 2)
                fallback_gaps[through.number].append((max(stub, position - clearance),
                                                      min(through.length - stub, position + clearance)))
    for a, b, t, s in _crossings(segments, index):
        if _over_rank(a) < _over_rank(b):
            a, b, t, s = b, a, s, t
        radius = min(JUMP_RADIUS, t - _LEAD, a.length - t - _LEAD,
                     s - JUMP_CLEARANCE - _LEAD, b.length - s - JUMP_CLEARANCE - _LEAD)
        if radius >= MIN_RADIUS:
            jumps[a.number].append((t - radius, t + radius, b))
        else:
            stub = min(_LEAD, s / 2, (b.length - s) / 2)
            fallback_gaps[b.number].append((max(stub, s - JUMP_CLEARANCE),
                                            min(b.length - stub, s + JUMP_CLEARANCE)))
    arcs = defaultdict(list)
    gaps = defaultdict(list, {number: list(intervals) for number, intervals in fallback_gaps.items()})
    arc_records = []
    for number, entries in jumps.items():
        over = segments[number]
        # Keep each cluster's crossing routes so only actual arc intersections
        # produce gaps; the baseline inside the jump is removed independently.
        clusters = []
        for low, high, under in sorted(entries, key=lambda item: (item[0], item[1], item[2].number)):
            if clusters and low <= clusters[-1][1] + JUMP_CLEARANCE:
                clusters[-1][1] = max(high, clusters[-1][1])
                clusters[-1][2][under.number] = under
            else:
                clusters.append([low, high, {under.number: under}])
        for low, high, underpasses in clusters:
            center, radius = over.point((low + high) / 2), (high - low) / 2
            angle = math.degrees(math.atan2(over.uy, over.ux))
            nx, ny = _normal(over)
            left_normal = (-over.uy, over.ux)
            start = angle if nx * left_normal[0] + ny * left_normal[1] > 0 else angle + 180
            arc = {'type': 'arc', 'cx': center[0], 'cy': center[1], 'r': radius,
                   'start': start % 360, 'end': (start + 180) % 360}
            # A bridge must not curl back into artwork that its baseline
            # already cleared. Keep the straight overpass and interrupt the
            # other route at the crossing when a nearby body blocks a hump.
            if any(center[0] + radius >= left and center[0] - radius <= right
                   and center[1] + radius >= bottom and center[1] - radius <= top
                   for left, bottom, right, top in obstacles):
                for under in underpasses.values():
                    found = _intersection(over, under)
                    if found is not None:
                        _, position = found
                        stub = min(_LEAD, position / 2, (under.length - position) / 2)
                        gaps[under.number].append((max(stub, position - JUMP_CLEARANCE),
                            min(under.length - stub, position + JUMP_CLEARANCE)))
                continue
            arc_records.append((over, low, high, arc))
            gaps[number].append((low, high))
    # A wider jump can reach a nearby parallel/oblique run which did not cross
    # its original baseline. Interrupt all such arc intersections as well.
    for over, low, high, arc in arc_records:
        left, right = arc['cx'] - arc['r'], arc['cx'] + arc['r']
        bottom, top = arc['cy'] - arc['r'], arc['cy'] + arc['r']
        for under in index.query((left, bottom, right, top)):
            if under.wire == over.wire:
                continue
            gaps[under.number].extend(_under_gap(over, low, high, under, JUMP_CLEARANCE))
    # Nearby jumps themselves can intersect. Preserve the higher-ranked arc
    # and leave a gap in the other one; a near-tangent meeting needs a wider
    # angular interruption than a perpendicular crossing.
    arc_cuts = defaultdict(list)
    for arc_index, other_index in _arc_pairs(arc_records):
        over, _, _, arc = arc_records[arc_index]
        other_over, _, _, other_arc = arc_records[other_index]
        if over.wire == other_over.wire:
            continue
        for point in _circle_intersections(arc, other_arc):
            offset, other_offset = _on_arc(arc, point), _on_arc(other_arc, point)
            if offset is None or other_offset is None:
                continue
            if _over_rank(over) < _over_rank(other_over):
                under_index, under_arc, under_offset = arc_index, arc, offset
            else:
                under_index, under_arc, under_offset = other_index, other_arc, other_offset
            ua = (point[0] - arc['cx']) / arc['r'], (point[1] - arc['cy']) / arc['r']
            ub = (point[0] - other_arc['cx']) / other_arc['r'], (point[1] - other_arc['cy']) / other_arc['r']
            sine = abs(_cross(ua, ub))
            half_angle = math.degrees(JUMP_CLEARANCE / (under_arc['r'] * max(.12, sine)))
            arc_cuts[under_index].append((under_offset - half_angle, under_offset + half_angle))
    for index, (over, _, _, arc) in enumerate(arc_records):
        arcs[over.number].extend(_trim_arc(arc, arc_cuts[index]))
    result = {}
    for wire in routes:
        primitives = []
        for segment in per_wire[wire]:
            cursor = 0.
            for low, high in _merge_intervals(gaps[segment.number]):
                if low > cursor + _EPS:
                    primitives.append(_line(segment, cursor, low))
                cursor = max(cursor, high)
            if cursor < segment.length - _EPS:
                primitives.append(_line(segment, cursor, segment.length))
            primitives.extend(arcs[segment.number])
        result[wire] = primitives
    return result
