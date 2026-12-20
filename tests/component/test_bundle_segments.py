"""Cross-boundary recovery in fixed-camera Stage B, with real reprojection."""
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from hoshicore.component.norma import bundle
from hoshicore.component.norma.types import CameraModel, Intrinsics, Distortion


def scene(indices, links):
    camera = CameraModel(Intrinsics(14., 36., 24., 1200, 800), Distortion())
    sky = camera.unproject(np.random.default_rng(44).uniform([300, 200], [900, 600], (35, 2)))
    poses = {i: Rotation.from_euler('y', .15 * (i - min(indices)), degrees=True).as_matrix()
             for i in indices}
    pixels = {i: camera.project(sky @ pose.T) for i, pose in poses.items()}
    edges = [bundle._BundleEdge(i, j, pixels[i], pixels[j], poses[j] @ poses[i].T)
             for i, j in links]
    return camera, poses, edges


@pytest.mark.parametrize("bridge", [(436, 452), (465, 445), (432, 469)])
def test_cross_segment_path_and_fixed_anchors(bridge):
    indices = range(432, 470)
    links = [(i, i + 1) for i in range(432, 469) if i != 449] + [bridge]
    camera, truth, edges = scene(indices, links)
    anchors = {i: truth[i] for i in (432, 438, 463, 469)}
    solved, kept = bundle._solve_rotations_hierarchical(edges, set(indices), anchors, camera, 150)
    assert solved.keys() == set(indices) == bundle._connected_component(kept, 438)
    assert len(kept) == len(set(map(id, kept))) == len(edges)
    for i, pose in solved.items():
        np.testing.assert_allclose(pose, truth[i], atol=1e-8)
    for i in anchors:
        np.testing.assert_array_equal(solved[i], anchors[i])


def test_no_bridge_does_not_invent_alignment():
    camera, truth, edges = scene(range(4), [(0, 1), (2, 3)])
    with pytest.raises(bundle.BundleAdjustmentError, match="no reliable path"):
        bundle._solve_rotations_hierarchical(edges, set(truth), {i: truth[i] for i in (0, 3)}, camera, 20)


def test_overlapping_repairs_do_not_double_count_observations():
    links = [(0, 1), (1, 4), (4, 5), (5, 2), (2, 3), (3, 6)]
    camera, truth, edges = scene(range(7), links)
    anchors = {i: truth[i] for i in (0, 3, 6)}
    solved, kept = bundle._solve_rotations_hierarchical(edges, set(truth), anchors, camera, 100)
    assert bundle._connected_component(kept, 0) == solved.keys() == truth.keys()
    assert len(kept) == len(set(map(id, kept))) == len(edges)


def test_long_detour_is_bounded(monkeypatch):
    indices = [438, 463, *range(470, 750)]
    path = [438, *range(470, 750), 463]
    camera, truth, edges = scene(indices, zip(path, path[1:]))
    original = bundle._solve_rotations_only
    sizes = []

    def solve(edges, fixed, component, *args):
        sizes.append(len(component) - len(fixed))
        return original(edges, fixed, component, *args)

    monkeypatch.setattr(bundle, "_solve_rotations_only", solve)
    solved, kept = bundle._solve_rotations_hierarchical(
        edges, set(indices), {i: truth[i] for i in (438, 463)}, camera, 100)
    assert len(sizes) >= 3 and max(sizes) <= 96
    assert solved.keys() == truth.keys() == bundle._connected_component(kept, 438)
    for i in solved:
        np.testing.assert_allclose(solved[i], truth[i], atol=1e-8)

