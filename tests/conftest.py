import os
import sys

import numpy as np
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'util'))


@pytest.fixture(scope='session')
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
