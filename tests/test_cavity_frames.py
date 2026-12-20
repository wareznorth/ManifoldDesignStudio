"""Generic geometric inference; no downloaded cavity dimensions or names."""
import math

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Pnt,gp_Dir,gp_Ax2

from manifold_studio.cavity_frames import suggest_stock_cavity_frame
from manifold_studio.imported_models import ImportedModelInfo,shape_bounds
from manifold_studio.geometry import shape_volume


def info_for(shape):
    return ImportedModelInfo("original-generic.step","0"*64,shape,shape_bounds(shape),shape_volume(shape),["MM"],1)


def cut(stock,*tools):
    for tool in tools:
        stock=BRepAlgoAPI_Cut(stock,tool).Shape()
    return stock


@pytest.mark.parametrize("axis",[0,1,2])
@pytest.mark.parametrize("side",[0,1])
def test_off_center_blind_bore_frames_for_all_six_faces(axis,side):
    minimum=(-12,8,-3);dimensions=(44,36,32)
    stock=BRepPrimAPI_MakeBox(gp_Pnt(*minimum),*dimensions).Shape()
    origin=[minimum[i]+dimensions[i]*fraction for i,fraction in enumerate((.31,.67,.43))]
    origin[axis]=minimum[axis]+dimensions[axis]*side
    inward=tuple((1 if side==0 else -1) if i==axis else 0 for i in range(3))
    tool=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*origin),gp_Dir(*inward)),2,8).Shape()
    source=cut(stock,tool);info=info_for(source);original_volume=shape_volume(source)
    suggestion=suggest_stock_cavity_frame(info)
    assert suggestion is not None
    assert suggestion.origin==pytest.approx(origin,abs=1e-7)
    assert suggestion.axis==inward
    assert suggestion.u==((0,1,0) if axis==0 else (1,0,0))
    assert sum(a*b for a,b in zip(suggestion.axis,suggestion.u))==0
    assert suggestion.source_origin==suggestion.origin
    assert suggestion.source_axis==suggestion.axis
    assert suggestion.source_u==suggestion.u
    assert suggestion.source_kind=="cavity_block"
    assert suggestion.reference_box==pytest.approx(info.bounds_mm)
    assert suggestion.requires_review and 0<suggestion.confidence<1
    assert "Review" in suggestion.summary
    assert shape_volume(source)==pytest.approx(original_volume,rel=1e-12)


def test_positive_cutter_and_uncut_stock_are_not_inferred_as_cavities():
    positive=BRepPrimAPI_MakeCylinder(3,12).Shape()
    assert suggest_stock_cavity_frame(info_for(positive)) is None
    assert suggest_stock_cavity_frame(info_for(BRepPrimAPI_MakeBox(20,20,20).Shape())) is None


def test_through_bore_and_two_outer_mouth_planes_are_ambiguous():
    stock=BRepPrimAPI_MakeBox(40,30,20).Shape()
    through=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20,15,0),gp_Dir(0,0,1)),2,20).Shape()
    assert suggest_stock_cavity_frame(info_for(cut(stock,through))) is None
    top=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20,15,20),gp_Dir(0,0,-1)),2,10).Shape()
    front=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20,0,15),gp_Dir(0,1,0)),2,18).Shape()
    assert suggest_stock_cavity_frame(info_for(cut(stock,top,front))) is None


def test_separate_mouths_on_same_plane_reject_even_when_centroid_enters_larger_one():
    stock=BRepPrimAPI_MakeBox(40,30,20).Shape()
    big=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(12,15,20),gp_Dir(0,0,-1)),5,10).Shape()
    small=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(28,15,20),gp_Dir(0,0,-1)),1,10).Shape()
    connection=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(12,15,12),gp_Dir(1,0,0)),.8,16).Shape()
    # The void is connected below the stock face; its two surface openings are
    # not one mouth. The weighted centroid lies within the large opening.
    assert suggest_stock_cavity_frame(info_for(cut(stock,big,small,connection))) is None


def test_internal_void_and_edge_notch_have_no_unique_blind_mouth():
    stock=BRepPrimAPI_MakeBox(40,30,20).Shape()
    internal=BRepPrimAPI_MakeSphere(gp_Pnt(20,15,10),2).Shape()
    assert suggest_stock_cavity_frame(info_for(cut(stock,internal))) is None
    notch=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0,15,20),gp_Dir(0,0,-1)),3,8).Shape()
    assert suggest_stock_cavity_frame(info_for(cut(stock,notch))) is None


def test_stale_or_outside_reference_bounds_and_wrong_input_return_none():
    stock=BRepPrimAPI_MakeBox(40,30,20).Shape()
    tool=BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(14,15,20),gp_Dir(0,0,-1)),2,8).Shape()
    info=info_for(cut(stock,tool));info.bounds_mm=(0,0,0,40.5,30,20)
    assert suggest_stock_cavity_frame(info) is None
    assert suggest_stock_cavity_frame(None) is None
