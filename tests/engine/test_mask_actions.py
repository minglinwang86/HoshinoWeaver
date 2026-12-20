import numpy as np
import pytest
from hoshicore.engine.mask_actions import edit_pixels
from hoshicore.engine.ai_protocol import ServiceError

stroke = dict(op='paint', value=True, points=[[2.5, 3.5], [1090.5, 3.5]], diameter=1)


def test_paint_history():
    source = np.zeros((8, 1100), bool)
    m, s = edit_pixels(source, [stroke, {"op":"undo"}, {"op":"redo"}, {"op":"invert"}])
    assert not source.any()
    assert m[:3].all() and m[4:].all() and not m[3, 2:1091].any()
    assert s['changed_pixels'] == m.sum() and s['undo'] == 2


@pytest.mark.parametrize('bad', [dict(op='redo'), dict(op='undo'), dict(stroke, value=1),
                                 dict(stroke, points=[[1100, 0]]), dict(stroke, diameter=float("nan"))])
def test_bad_action(bad):
    with pytest.raises(ServiceError):
        edit_pixels(np.zeros((8, 1100), bool), [bad])
