"""Pure local edits of circuit routes, without accumulating endpoint jogs."""
from __future__ import annotations

from dataclasses import dataclass
import math


_EPS = 1e-8
PORT_LEAD = 5.


@dataclass(frozen=True)
class SegmentEdit:
    points: list[tuple[float, float]]
    segment_index: int
    span: tuple[tuple[float, float], tuple[float, float]]


def _points(points):
    result = []
    for point in points:
        if (not isinstance(point, (tuple, list)) or len(point) != 2
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in point)):
            raise ValueError('Line points require two finite coordinates.')
        result.append((float(point[0]), float(point[1])))
    return result


def _axis(a, b):
    if abs(a[1] - b[1]) <= _EPS and abs(a[0] - b[0]) > _EPS:
        return 0
    if abs(a[0] - b[0]) <= _EPS and abs(a[1] - b[1]) > _EPS:
        return 1
    return None


def _selected(points, index):
    if type(index) is not int or not 0 <= index < len(points) - 1:
        raise ValueError('Choose a line segment first.')
    if _axis(points[index], points[index + 1]) is None:
        raise ValueError('Choose a horizontal or vertical line segment.')


def _terminal_main(points, lead):
    """Find the parallel span after a short lead and any old nested jogs."""
    if len(points) < 2:
        return 0
    axis = _axis(points[0], points[1])
    if axis is None:
        return 0
    direction = 1. if points[1][axis] > points[0][axis] else -1.
    index = 0
    while index + 3 < len(points):
        a, b, c, d = points[index:index + 4]
        if (_axis(a, b) != axis or _axis(b, c) != 1 - axis or _axis(c, d) != axis
                or math.dist(a, b) > lead + _EPS):
            break
        distance = direction * (c[axis] - points[0][axis])
        if not -_EPS <= distance <= lead + _EPS:
            break
        if direction * (d[axis] - c[axis]) <= _EPS:
            break
        index += 2
    return index


def editable_run_index(points, index, *, port_lead=PORT_LEAD):
    """Map an endpoint clearance lead to its existing parallel editable run.

    Translating a lead fixed to a port would require adding another elbow.
    Reuse the following parallel run instead; callers can highlight that run
    before a drag begins. Ordinary interior runs keep their existing index.
    """
    points = _points(points)
    _selected(points, index)
    if type(port_lead) not in (int, float) or not math.isfinite(port_lead) or port_lead <= 0:
        raise ValueError('Port clearance must be positive and finite.')
    axis = _axis(points[index], points[index + 1])
    first = _terminal_main(points, port_lead)
    if index <= first and index % 2 == 0 and _axis(points[0], points[1]) == axis:
        return first
    last = len(points) - 2 - _terminal_main(list(reversed(points)), port_lead)
    if index >= last and (len(points) - 2 - index) % 2 == 0 and _axis(points[-2], points[-1]) == axis:
        return last
    return index


def _compact(points):
    result = []
    for point in points:
        if result and math.dist(result[-1], point) <= _EPS:
            continue
        while len(result) >= 2:
            a, b = result[-2:]
            u = b[0] - a[0], b[1] - a[1]
            v = point[0] - b[0], point[1] - b[1]
            if abs(u[0] * v[1] - u[1] * v[0]) > _EPS * max(1., math.hypot(*u) * math.hypot(*v)):
                break
            # Both a straight midpoint and an out-and-back tip are redundant.
            result.pop()
            if math.dist(result[-1], point) <= _EPS:
                break
        if not result or math.dist(result[-1], point) > _EPS:
            result.append(point)
    return result


def _intersection(a, b, c, d):
    u, v = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    cross = u[0] * v[1] - u[1] * v[0]
    q = c[0] - a[0], c[1] - a[1]
    if abs(cross) <= _EPS:
        if abs(q[0] * u[1] - q[1] * u[0]) > _EPS:
            return None
        denominator = v[0] * v[0] + v[1] * v[1]
        if denominator <= _EPS * _EPS:
            return None
        low, high = sorted((((a[0] - c[0]) * v[0] + (a[1] - c[1]) * v[1]) / denominator,
                            ((b[0] - c[0]) * v[0] + (b[1] - c[1]) * v[1]) / denominator))
        low, high = max(0., low), min(1., high)
        if low > high + _EPS:
            return None
        return c[0] + low * v[0], c[1] + low * v[1]
    t = (q[0] * v[1] - q[1] * v[0]) / cross
    s = (q[0] * u[1] - q[1] * u[0]) / cross
    if -_EPS <= t <= 1 + _EPS and -_EPS <= s <= 1 + _EPS:
        t = max(0., min(1., t))
        return a[0] + t * u[0], a[1] + t * u[1]
    return None


def normalize_route(points):
    """Erase degenerate corners, retraces, and self-crossing loops.

    The exact first and last coordinates remain attached to their ports.
    Nonintersecting intentional bends are retained. This function has no
    obstacle knowledge; callers must validate new shortcuts against symbols.
    """
    result = _compact(_points(points))
    while len(result) > 3:
        removed = False
        for later in range(2, len(result) - 1):
            for earlier in range(later - 1):
                intersection = _intersection(*result[earlier:earlier + 2], *result[later:later + 2])
                if intersection is None:
                    continue
                result = _compact([*result[:earlier + 1], intersection, *result[later + 1:]])
                removed = True
                break
            if removed:
                break
        if not removed:
            break
    return result


def edit_wire_segment(points, index, dx, dy, *, port_lead=PORT_LEAD):
    """Return a local Manhattan edit and the surviving moved run's index.

    Port leads are inserted only once. Subsequent edits of those leads reuse
    their parallel main run; old nested terminal jogs are flattened locally.
    If a move crosses adjacent corners, collapsed loops are removed. A move
    that erases the entire selected span is rejected instead of producing a
    foldback or a successful edit with no visible target.
    """
    points = _points(points)
    index = editable_run_index(points, index, port_lead=port_lead)
    a, b = points[index:index + 2]
    axis = _axis(a, b)
    if type(dx) not in (int, float) or type(dy) not in (int, float) or not math.isfinite(dx) or not math.isfinite(dy):
        raise ValueError('Line movement requires finite coordinates.')
    amount = float(dy if axis == 0 else dx)
    if abs(amount) <= _EPS:
        return SegmentEdit(list(points), index, (a, b))
    across = 1 - axis
    moved_a, moved_b = list(a), list(b)
    moved_a[across] += amount; moved_b[across] += amount
    first = _terminal_main(points, port_lead)
    last = len(points) - 2 - _terminal_main(list(reversed(points)), port_lead)
    length = math.dist(a, b)
    lead = min(float(port_lead), length / 4.)
    direction = 1. if b[axis] > a[axis] else -1.

    if index == 0:
        lead_a = list(a); lead_a[axis] += direction * lead
        moved_a[axis] = lead_a[axis]
        prefix = [points[0], tuple(lead_a)]
    elif index == first and first > 0:
        lead_a = list(points[0]); lead_a[axis] = moved_a[axis]
        prefix = [points[0], tuple(lead_a)]
    else:
        prefix = points[:index]
    if index == len(points) - 2:
        lead_b = list(b); lead_b[axis] -= direction * lead
        moved_b[axis] = lead_b[axis]
        suffix = [tuple(lead_b), points[-1]]
    elif index == last and last < len(points) - 2:
        lead_b = list(points[-1]); lead_b[axis] = moved_b[axis]
        suffix = [tuple(lead_b), points[-1]]
    else:
        suffix = points[index + 2:]
    moved_a, moved_b = tuple(moved_a), tuple(moved_b)
    result = normalize_route([*prefix, moved_a, moved_b, *suffix])
    requested_low, requested_high = sorted((moved_a[axis], moved_b[axis]))
    target = moved_a[across]
    choices = []
    for candidate, (c, d) in enumerate(zip(result, result[1:])):
        if _axis(c, d) != axis or abs(c[across] - target) > _EPS:
            continue
        overlap = min(max(c[axis], d[axis]), requested_high) - max(min(c[axis], d[axis]), requested_low)
        if overlap > _EPS:
            choices.append((-overlap, abs((c[axis] + d[axis]) / 2 - (requested_low + requested_high) / 2), candidate))
    if not choices:
        raise ValueError('This movement collapses the selected line segment. Choose a smaller adjustment.')
    survivor = min(choices)[2]
    c, d = result[survivor:survivor + 2]
    low = max(min(c[axis], d[axis]), requested_low)
    high = min(max(c[axis], d[axis]), requested_high)
    span_a, span_b = list(c), list(d)
    span_a[axis], span_b[axis] = (low, high) if c[axis] < d[axis] else (high, low)
    # Cleanup may merge an unchanged port escape into the moved run. Lock only
    # its requested part, not the fixed escape that happens to be collinear.
    return SegmentEdit(result, survivor, (tuple(span_a), tuple(span_b)))


def shifted_wire_segment(points, index, dx, dy, *, port_lead=PORT_LEAD):
    """Compatibility wrapper returning only the edited points."""
    return edit_wire_segment(points, index, dx, dy, port_lead=port_lead).points
