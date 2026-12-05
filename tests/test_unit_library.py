import numpy as np
import pytest
from PIL import Image, ImageDraw

from scripts.unit_library import render


def test_common_registration_retains_motion_and_mirror_origin():
    # The same body was framed at two camera scales.
    a = Image.new("RGBA", (48, 48))
    b = Image.new("RGBA", (48, 48))
    ImageDraw.Draw(a).rectangle((12, 14, 19, 29), fill="red")
    ImageDraw.Draw(b).rectangle((8, 4, 23, 35), fill="red")

    def opaque(image):
        return np.asarray(image)[:, :, 3] > 127

    p = (32, 50)
    first = render(a, (64, 64), p, (16, 30), 1)
    second = render(b, (64, 64), p, (16, 36), 0.5)
    np.testing.assert_array_equal(opaque(first), opaque(second))
    np.testing.assert_array_equal(
        opaque(first), opaque(first.transpose(Image.Transpose.FLIP_LEFT_RIGHT))
    )
    fallen = Image.new("RGBA", a.size)
    ImageDraw.Draw(fallen).rectangle((16, 22, 31, 29), fill="red")
    out = render(fallen, (64, 64), p, (16, 30), 1)
    assert out.getbbox() == (32, 42, 48, 50)


def test_registration_rejects_cropped_action():
    source = Image.new("RGBA", (8, 8), "red")
    with pytest.raises(ValueError, match="画布截断"):
        render(source, (8, 8), (4, 4), (3, 3), 1)
