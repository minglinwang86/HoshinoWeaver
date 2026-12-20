import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from hoshicore.engine.allsky_render import render, reproject
from hoshicore.engine.service import PathPolicy, ServiceError


@pytest.mark.parametrize("preset", ["allsky", "allsky_stereo"])
def test_horizon_and_seam(preset):
    # Rows encode zenith distance. A periodic channel straddles the back seam.
    y,x = np.indices((180,360))
    source = np.stack([y*100, np.where((x < 3) | (x > 356), 50000, 0), x*100], -1).astype(np.uint16)
    out = reproject(source, preset, 400, 0)
    assert out.shape == (385,400,3)
    assert abs(int(out[192,349,0]) - 8950) < 120
    assert (out[5,199:201,1] == 50000).all()
    assert out[192,200,0] < 100 and out[0,0,0] > 12000
    rolled = reproject(source, preset, 400, 90)
    assert abs(int(rolled[342,200,2]) - int(out[192,350,2])) < 50


def test_cli_and_safety(tmp_path):
    src, dst = tmp_path/"sphere.png", tmp_path/"new.tif"
    assert cv2.imwrite(str(src), np.full((64,128),4097,np.uint16))
    req = dict(source=str(src),output=str(dst),long_edge=128)
    policy = PathPolicy([tmp_path])
    for extra in [dict(roll_deg=float("nan")),dict(preset=[]),dict(long_edge=2),
                  dict(output=str(tmp_path.parent/"outside.tif")),dict(output=str(src))]:
        with pytest.raises(ServiceError):
            render(req | extra, policy)
    result = subprocess.run([sys.executable, str(Path(__file__).parents[2]/"launcher.py"),
                             "allsky","--request","-","--allow-root",str(tmp_path)],
                            text=True,input=json.dumps(req),capture_output=True,check=True)
    assert json.loads(result.stdout)["data"]["height"] == 123
    assert np.all(cv2.imread(str(dst), -1) == 4097)
    with pytest.raises(ServiceError):
        render(req, policy)
    with pytest.raises(ServiceError):
        render(dict(source=str(dst),output=str(tmp_path/"bad.png")),policy)


def test_radial_fold_rejected_without_cutting_wide_fisheye():
    from hoshicore.component.norma.projection import project_vectors, project_fisheye_vectors
    # r=2 or theta=2 collapses onto the optical center if k1=-1/4 is extrapolated.
    rays = np.array([[0.,0.,1.],[1.,0.,1.],[2.,0.,1.],[2.5,0.,1.]])
    out = project_vectors(rays, np.eye(3), np.array([-.25,0.,0.,0.,0.]))
    np.testing.assert_allclose(out[:2,0],[0.,.75])
    assert np.isnan(out[2:]).all()
    theta = np.array([0.,1.,2.,np.pi])
    rays = np.column_stack((np.sin(theta),np.zeros(4),np.cos(theta)))
    out = project_fisheye_vectors(rays,np.eye(3),np.array([-.25,0.,0.,0.]))
    np.testing.assert_allclose(out[:2,0],[0.,.75])
    assert np.isnan(out[2:]).all()
    safe = project_fisheye_vectors(rays,np.eye(3),np.array([-.03,0.,0.,0.]))
    assert np.isfinite(safe[2]).all()
    # Later positive slope must not resurrect the second branch.
    assert np.isnan(project_vectors(np.array([[3.,0.,1.]]),np.eye(3),np.array([-1.,.2,0.,0.,0.]))).all()


def test_placement_mask_scaling_and_validation():
    from hoshicore.engine.meteor_placement import resolve_placement, add_layer
    ref = {"reference_size":[10,5]}
    for bad in [{"offsets":{"bad":[1,1]}},{"offsets":{"m":[0,float("nan")]}},
                {"clip_to_coverage":1},{"reference_size":[10,10]},{"offsets":{"m":[True,0]}}]:
        with pytest.raises(ValueError):
            resolve_placement(ref | bad,(20,10),["m"])
    placement = resolve_placement(ref | {"offsets":{"m":[-1,1]}},(20,10),["m"])
    canvas = np.zeros((10,20,3), np.float32)
    coverage = np.ones((10,20),bool)
    coverage[2,0] = False
    ground = np.zeros_like(coverage)
    ground[2,1] = True
    stats = add_layer(canvas,np.ones((1,5,3),np.float32),(0,0),"m",placement,
                      coverage=coverage,ground=ground)
    assert stats["visible"] == 1 and stats["uncovered"] == 1 and stats["clipped"] == 4
    assert canvas.sum()==3 and canvas[2,2,0] == 1


def test_canvas_layers(tmp_path):
    bg = np.full((100,200),3000,np.uint16)
    layer = np.zeros_like(bg)
    layer[10,20:24] = 65000
    mask = np.zeros_like(bg)
    mask[20,40:42] = 1
    for name, pixels in [("sky",bg),("track",layer),("mask",mask)]:
        assert cv2.imwrite(str(tmp_path/(name+".png")),pixels)
    data = dict(input_space="canvas",source=str(tmp_path/"sky.png"),output=str(tmp_path/"out.png"),
                meteor_layers=[dict(id="M",path=str(tmp_path/"track.png"))],sky_mask=str(tmp_path/"mask.png"),
                placement=dict(reference_size=[100,50],offsets={"M":[10,5]}))
    policy = PathPolicy([tmp_path])
    with pytest.raises(ServiceError):
        render(data | {"sky_mask":str(tmp_path.parent/"wrong.png")},policy)
    stats = render(data,policy)["placements"][0]
    assert stats["bounds"] == [40,20,4,1] and stats["uncovered"]==2
    bg[20,40:42] = 65535
    np.testing.assert_array_equal(cv2.imread(data["output"],-1),bg)


def test_real_remap_does_not_repeat_center_behind_fold():
    from hoshicore.component.norma.types import CameraModel, Intrinsics, Distortion
    from scipy.spatial.transform import Rotation
    lens = Intrinsics(10.,10.,10.,80,80)
    src = CameraModel(lens, distortion=Distortion(k1=-.25))
    dst = CameraModel(lens)
    img = np.full((80,80,3), 123, np.uint8)
    rot = Rotation.from_euler("y",np.arctan(2.)).as_matrix()
    out = dst.project_image_from_camera(src,img,(80,80),rotation_dst_to_src=rot,map_scale=1.)
    assert out[40,40].max()==0
    assert dst.project_image_from_camera(src,img,(80,80))[40,40,0]==123
