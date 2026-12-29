"""The library gives the values that mrj_phot writes to disk.

Needs ISIS_DIR, with mrj_phot and the library built in its subtract directory:
    make -B mrj_phot library
"""

import os
import subprocess

import numpy as np
import pytest
from astropy.io import fits

from stream.isis import SubtractError, Subtractor

SUBTRACT = os.path.join(os.environ.get('ISIS_DIR', ''), 'subtract')
MRJ_PHOT = os.path.join(SUBTRACT, 'mrj_phot')
CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'setup', 'default_config')

pytestmark = pytest.mark.skipif(
    not os.path.isfile(os.path.join(SUBTRACT, 'libisis_subtract.so')),
    reason='the ISIS library is not built')


@pytest.fixture(scope='module')
def pair():
    """Two images of the same stars, with a different PSF and background."""
    rng = np.random.default_rng(1)
    shape = (1100, 1200)
    x, y = rng.uniform(0, 1200, 6000), rng.uniform(0, 1100, 6000)
    flux = 10**rng.uniform(3.5, 6, 6000)
    out = []
    for sigma, sky, gain in (1.0, 5e4, 1.0), (1.15, 5.2e4, 0.98):
        im = np.full(shape, sky)
        for a, b, f in zip(x, y, flux):
            i, j = int(a), int(b)
            jj, ii = np.mgrid[max(j-7, 0):min(j+8, 1100), max(i-7, 0):min(i+8, 1200)]
            im[jj, ii] += gain*f/(2*np.pi*sigma**2) * np.exp(
                -((ii-a)**2 + (jj-b)**2)/(2*sigma**2))
        out.append(rng.normal(im, np.sqrt(im)).astype('f4'))
    return out


def test_matches_mrj_phot(pair, tmp_path):
    for name, im in zip(('interp_ref.fits', 'interp_im.fits'), pair):
        fits.writeto(tmp_path/name, im)
    subprocess.run([MRJ_PHOT, 'interp_ref.fits', 'interp_im.fits', '-c', CONFIG],
                   cwd=tmp_path, check=True, stdout=subprocess.DEVNULL)

    sub = Subtractor(CONFIG, pair[0])
    for repeat in range(2):       # nothing carries over between images
        got = sub.subtract(pair[1])
        with open(tmp_path/'conv.fits', 'rb') as f:
            f.seek(2880)
            conv = np.fromfile(f, '>f4', pair[0].size).reshape(pair[0].shape)
        assert np.array_equal(got.diff, conv)
        assert np.count_nonzero(conv) > 0.9*conv.size
        for k in range(16):
            kc = np.fromfile(tmp_path/('kc_%iinterp_im.fits' % k))
            assert np.array_equal(got.coeffs[k], kc)
        sums = np.loadtxt(tmp_path/'sum_kernel.dat', usecols=1)
        assert np.allclose(got.sum_kernel, sums, rtol=0, atol=6e-11)


def test_failed_region_leaves_the_others(pair):
    sub = Subtractor(CONFIG, pair[0])
    good = sub.subtract(pair[1])
    bad = pair[1].copy()
    bad[20, 20] = np.nan
    with pytest.raises(SubtractError) as err:
        sub.subtract(bad)
    got = err.value.result
    assert got.status[0] == 7 and not got.status[1:].any()
    assert np.array_equal(got.coeffs[1:], good.coeffs[1:])
    assert not got.diff[9:200, 9:200].any()
    assert np.array_equal(sub.subtract(pair[1]).diff, good.diff)


def test_bad_setup(tmp_path):
    ref = np.ones((1100, 1200))
    with pytest.raises(SubtractError, match='config file'):
        Subtractor(tmp_path/'missing', ref)
    with pytest.raises(SubtractError, match='image size'):
        Subtractor(CONFIG, np.ones((50, 50)))
