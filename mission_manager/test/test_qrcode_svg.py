"""The server-side QR encoder, checked by OpenCV's decoder."""

import cv2
import numpy as np
import pytest

from mission_manager import qrcode_svg


def decode(m, scale=6):
    n = len(m)
    img = np.full((n + 8, n + 8), 255, np.uint8)
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                img[r + 4, c + 4] = 0
    img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    return cv2.QRCodeDetector().detectAndDecode(img)[0]


@pytest.mark.parametrize('text', ['A', 'TB4:order-261211-2233-001:4829', 'x' * 60,
                                  'Trạm C — 1234', 'y' * 106])
def test_round_trip(text):
    assert decode(qrcode_svg.matrix(text)) == text


def test_versions_grow_with_the_text():
    assert len(qrcode_svg.matrix('A')) == 21
    assert len(qrcode_svg.matrix('y' * 106)) == 41
    with pytest.raises(ValueError):
        qrcode_svg.matrix('z' * 107)


def test_svg():
    s = qrcode_svg.svg('TB4:x:1234', scale=4)
    assert s.startswith('<svg') and 'viewBox="0 0 29 29"' in s and s.count('<path') == 1
