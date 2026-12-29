"""The filter functions give the values of the original scripts."""

import numpy as np
from scipy.ndimage import median_filter

import image_filters as filters


def image(seed=1):
    rng = np.random.default_rng(seed)
    data = rng.normal(0, 50, (2078, 2136)).astype('f4')
    data[:9] = data[2069:] = 0
    data[rng.random(data.shape) < 0.01] = 0      # ties
    return data


def test_strap_backgrounds_touch_but_do_not_overlap():
    for strap, (left, right) in zip(filters.strap_indexes, filters.bkg_indexes):
        assert left[1] == strap[0] and right[0] == strap[-1] + 1


def test_straps_change_only_strap_columns():
    data = image()
    data[:, 117:133] += 500
    before = data.copy()
    out = filters.correct_straps(data)
    assert np.array_equal(data, before)
    straps = np.zeros(2136, bool)
    straps[np.concatenate(filters.strap_indexes)] = True
    assert np.array_equal(out[:, ~straps], data[:, ~straps])
    assert abs(np.median(out[20:2050, 117:133])) < 5


def test_background_matches_2d_filters():
    data = image()
    expect = np.zeros(data.shape)
    for size in (30, 1), (1, 30):
        left = data - expect
        step = np.zeros(data.shape)
        for r0, r1 in filters.row_subs:
            for c0, c1 in filters.col_subs:
                step[r0:r1, c0:c1] = median_filter(left[r0:r1, c0:c1],
                                                   size=size, mode='reflect')
        expect = expect + step
    assert np.array_equal(filters.row_col_background(data), expect)


def test_byte_order_does_not_matter():
    data = image()
    big = data.astype('>f4')
    for f in filters.smooth, filters.correct_straps, filters.row_col_background:
        assert np.array_equal(f(data), f(big))
