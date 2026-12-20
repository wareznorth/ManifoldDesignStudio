"""Local route edits reuse port jogs and remove collapsed corners safely."""
import copy
import math

import pytest

from manifold_studio.circuit_route_edit import (
    edit_wire_segment, editable_run_index, normalize_route, shifted_wire_segment,
)


def assert_clean(points, start, end):
    assert points[0] == start and points[-1] == end
    for a,b in zip(points,points[1:]):
        assert math.dist(a,b) > 1e-8
        assert abs(a[0]-b[0]) < 1e-8 or abs(a[1]-b[1]) < 1e-8
    for a,b,c in zip(points,points[1:],points[2:]):
        u=b[0]-a[0],b[1]-a[1];v=c[0]-b[0],c[1]-b[1]
        assert abs(u[0]*v[1]-u[1]*v[0]) > 1e-8
    for i,(a,b) in enumerate(zip(points,points[1:])):
        for j,(c,d) in enumerate(zip(points,points[1:])):
            if j <= i+1:
                continue
            if a[1]==b[1] and c[0]==d[0]:
                assert not min(a[0],b[0])<=c[0]<=max(a[0],b[0]) or not min(c[1],d[1])<=a[1]<=max(c[1],d[1])
            if a[0]==b[0] and c[1]==d[1]:
                assert not min(a[1],b[1])<=c[1]<=max(a[1],b[1]) or not min(c[0],d[0])<=a[0]<=max(c[0],d[0])


@pytest.mark.parametrize('points,index,dx,dy,expected', [
    ([(0,0),(10,0)],0,7,2,[(0,0),(2.5,0),(2.5,2),(7.5,2),(7.5,0),(10,0)]),
    ([(0,0),(0,10)],0,2,7,[(0,0),(0,2.5),(2,2.5),(2,7.5),(0,7.5),(0,10)]),
    ([(0,0),(10,0),(10,10),(20,10)],1,3,8,[(0,0),(13,0),(13,10),(20,10)]),
    ([(0,0),(10,0),(10,10)],0,0,-2,[(0,0),(2.5,0),(2.5,-2),(10,-2),(10,10)]),
    ([(0,0),(0,10),(10,10)],1,0,2,[(0,0),(0,12),(7.5,12),(7.5,10),(10,10)]),
])
def test_first_drag_keeps_port_clearance_and_exact_endpoints(points,index,dx,dy,expected):
    before=copy.deepcopy(points)
    result=edit_wire_segment(points,index,dx,dy)
    assert result.points==expected and points==before
    assert_clean(result.points,points[0],points[-1])
    assert shifted_wire_segment(points,index,dx,dy)==expected


@pytest.mark.parametrize('reverse,vertical',[(False,False),(True,False),(False,True),(True,True)])
def test_repeatedly_grabbing_short_port_lead_reuses_one_main_run(reverse,vertical):
    points=[(0.,0.),(80.,0.)]
    if vertical:
        points=[(y,x) for x,y in points]
    if reverse:
        points.reverse()
    start,end=points[0],points[-1]
    amount=0.
    for _ in range(30):
        result=edit_wire_segment(points,0,1 if vertical else 0,0 if vertical else 1)
        points=result.points;amount+=1
        a,b=points[result.segment_index:result.segment_index+2]
        assert a[0 if vertical else 1]==pytest.approx(amount)
        assert b[0 if vertical else 1]==pytest.approx(amount)
        assert len(points)==6
        assert_clean(points,start,end)
    assert points[1][1 if vertical else 0]==pytest.approx(start[1 if vertical else 0]+(-5 if reverse else 5))


def test_repeatedly_grabbing_last_port_lead_does_not_grow_a_staircase():
    points=[(0.,0.),(80.,0.)]
    for n in range(1,21):
        result=edit_wire_segment(points,len(points)-2,0,-1)
        points=result.points
        assert len(points)==6
        assert points[result.segment_index][1]==-n
        assert_clean(points,(0.,0.),(80.,0.))


def test_old_near_port_staircase_is_flattened_only_for_its_main_run():
    points=[(0,0),(1.25,0),(1.25,1),(5,1),(5,3),(75,3),(75,0),(80,0)]
    assert editable_run_index(points,0)==4
    assert editable_run_index(points,2)==4
    result=edit_wire_segment(points,0,0,1)
    assert result.points==[(0,0),(5,0),(5,4),(75,4),(75,0),(80,0)]
    assert result.segment_index==2
    assert_clean(result.points,points[0],points[-1])


def test_realistic_long_endpoint_run_inserts_one_lead_then_stays_stable():
    points=[(-2.5,10),(-2.5,33),(22.5,33),(22.5,70)]
    first=edit_wire_segment(points,0,2,0)
    assert len(first.points)==6
    points=first.points
    for _ in range(12):
        result=edit_wire_segment(points,0,1,0)
        points=result.points
        assert len(points)==6
        assert_clean(points,(-2.5,10),(22.5,70))


def test_return_to_original_alignment_locks_only_the_moved_span():
    points=[(5.5,34),(5.5,57),(6,57),(6,60)]
    moved=edit_wire_segment(points,0,-1,0)
    assert moved.span==((4.5,39),(4.5,57))
    restored=edit_wire_segment(moved.points,moved.segment_index,1,0)
    assert restored.points==points and restored.segment_index==0
    assert restored.span==((5.5,39),(5.5,57))
    reverse=edit_wire_segment(list(reversed(moved.points)),len(moved.points)-2-moved.segment_index,1,0)
    assert reverse.span==((5.5,57),(5.5,39))


@pytest.mark.parametrize('amount',[-10,-15,10,20])
def test_crossing_neighbor_coordinates_collapses_corners_without_foldbacks(amount):
    points=[(0,0),(10,0),(10,10),(20,10),(20,20),(40,20)]
    result=edit_wire_segment(points,2,0,amount)
    assert len(result.points)<=len(points)
    a,b=result.points[result.segment_index:result.segment_index+2]
    assert a[1]==b[1]==10+amount
    assert_clean(result.points,points[0],points[-1])


def test_moved_run_loop_is_clipped_at_the_existing_route_intersection():
    points=[(0,0),(30,0),(30,30),(10,30),(10,10),(20,10),(20,20)]
    result=edit_wire_segment(points,2,0,-25)
    assert result.points[result.segment_index][1]==5
    assert_clean(result.points,points[0],points[-1])


def test_move_that_erases_the_entire_selected_run_is_rejected():
    points=[(0,0),(20,0),(20,20),(0,20),(0,10),(10,10)]
    before=copy.deepcopy(points)
    with pytest.raises(ValueError,match='collapses'):
        edit_wire_segment(points,2,0,-20)
    assert points==before


def test_unrelated_intentional_bends_remain_in_place():
    points=[(0,0),(12,0),(12,20),(30,20),(30,40),(50,40),(50,60),(80,60)]
    result=edit_wire_segment(points,3,2,0)
    assert result.points[:3]==points[:3]
    assert result.points[-3:]==points[-3:]
    assert_clean(result.points,points[0],points[-1])


def test_route_reversal_produces_the_same_edited_geometry():
    points=[(0,0),(1,0),(1,1),(5,1),(5,3),(75,3),(75,0),(80,0)]
    forward=edit_wire_segment(points,0,0,2)
    backward=edit_wire_segment(list(reversed(points)),len(points)-2,0,2)
    assert list(reversed(backward.points))==forward.points
    assert backward.segment_index==len(forward.points)-2-forward.segment_index


@pytest.mark.parametrize('points,expected',[
    ([(0,0),(10,0),(5,0),(5,10)],[(0,0),(5,0),(5,10)]),
    ([(0,0),(10,0),(10,10),(0,10),(0,0),(20,0)],[(0,0),(20,0)]),
    ([(0,0),(0,0),(10,0),(10,0),(20,0)],[(0,0),(20,0)]),
])
def test_cleanup_erases_retraces_closed_loops_and_zero_length_vertices(points,expected):
    assert normalize_route(points)==expected


def test_parallel_noop_is_detached_and_does_not_rewrite_manual_geometry():
    points=[(0,0),(5,0),(5,3),(75,3),(75,0),(80,0)]
    result=edit_wire_segment(points,0,4,0)
    assert result.points==points and result.segment_index==2
    result.points[0]=(99,99)
    assert points[0]==(0,0)


@pytest.mark.parametrize('points,index,dx,dy',[
    ([],0,0,1), ([(0,0),(0,0)],0,0,1),
    ([(0,0),(10,10)],0,0,1), ([(0,0),(10,0)],2,0,1),
    ([(0,0),(10,0)],0,0,float('nan')),
    ([(0,0),(float('inf'),0)],0,0,1),
    ([(False,0),(10,0)],0,0,1),
])
def test_invalid_geometry_or_movement_is_rejected(points,index,dx,dy):
    with pytest.raises(ValueError):
        edit_wire_segment(points,index,dx,dy)
