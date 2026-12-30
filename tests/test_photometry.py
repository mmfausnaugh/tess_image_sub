"""The library measures what Cphot measures, apart from the PSF interpolation.

Needs ISIS_DIR, with these built in it:
    subtract:  make -B mrj_phot library
    Cphot:     make -B Cphot library
"""

import multiprocessing
import os
import subprocess

import numpy as np
import pytest
from astropy.io import fits

from stream.isis import Subtractor
from stream.photometry import (Photometer, PhotometryError, read_psf_table,
                               read_sources)

ISIS = os.environ.get('ISIS_DIR', '')
SETUP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     'setup')
CONFIG = os.path.join(SETUP, 'default_config')
PHOT_CONFIG = os.path.join(SETUP, 'phot_config')
SHAPE = (1100, 1200)

pytestmark = pytest.mark.skipif(
    not all(os.path.isfile(os.path.join(ISIS, name)) for name in
            ('subtract/libisis_subtract.so', 'Cphot/libisis_phot.so')),
    reason='the ISIS libraries are not built')


def psf(dx=0., dy=0., sx=1.2, sy=1.2):
    y, x = np.mgrid[-16:17, -16:17]
    p = np.exp(-(x-dx)**2/(2*sx**2) - (y-dy)**2/(2*sy**2))
    return p/p.sum()


@pytest.fixture(scope='module')
def run(pair, tmp_path_factory):
    """Subtract with mrj_phot, and list sources and PSFs as the pipeline does."""
    path = tmp_path_factory.mktemp('phot')
    for name, im in zip(('interp_ref.fits', 'interp_im.fits'), pair):
        fits.writeto(path/name, im)
    subprocess.run([os.path.join(ISIS, 'subtract', 'mrj_phot'),
                    'interp_ref.fits', 'interp_im.fits', '-c', CONFIG],
                   cwd=path, check=True, stdout=subprocess.DEVNULL)
    (path/'conv.fits').rename(path/'conv_im.fits')

    rng = np.random.default_rng(2)
    x, y = rng.uniform(3, SHAPE[1]-4, 200), rng.uniform(3, SHAPE[0]-4, 200)
    with open(path/'phot.data', 'w') as f:
        for k in range(200):
            f.write('%.6f %.6f %i %i lc_%03i\n'
                    % (x[k], y[k], np.floor(x[k]+.5), np.floor(y[k]+.5), k))
    # Cphot's spline fails for a PSF that sums to 1, and works for these.
    fits.writeto(path/'psf0.fits', (1e3*psf(.2, -.1, 1.1, 1.4)).astype('f4'))
    fits.writeto(path/'psf1.fits', (1e3*psf(-.1, .3)).astype('f4'))
    (path/'psf_table').write_text('psf0.fits 0 0 600 1100 0 0\n'
                                  'psf1.fits 600 0 1200 1000 0 0\n')
    return path


def photometer(run, layout, **kwargs):
    src = read_sources(run/'phot.data')
    psfs, index = read_psf_table(run/'psf_table', src.x, src.y)
    return Photometer(CONFIG, PHOT_CONFIG, layout, *src[:4], psfs, index, **kwargs)


def test_matches_cphot(pair, run):
    subprocess.run([os.path.join(ISIS, 'Cphot', 'Cphot'), '-i', 'conv_im.fits',
                    '-j', 'interp_im.fits', '-o', 'phot.data', '-e', '1',
                    '-c', CONFIG, '-d', PHOT_CONFIG],
                   cwd=run, check=True, stdout=subprocess.DEVNULL)
    expect = np.full((200, 13), np.nan)
    for k in range(200):
        if (run/('lc_%03i' % k)).exists():
            expect[k] = np.loadtxt(run/('lc_%03i' % k))

    sub = Subtractor(CONFIG, pair[0])
    result = sub.subtract(pair[1])
    phot = photometer(run, sub.layout, threads=2)
    got = phot.measure([result.diff, 2*result.diff], pair[1], result.coeffs)

    flux, err, sky = expect[:, 1], expect[:, 2], expect[:, 6]
    assert 100 < np.isfinite(flux).sum() < 200
    # Cphot prints 4 decimals
    np.testing.assert_allclose(got.flux[0], flux, rtol=2e-6, atol=3e-3)
    np.testing.assert_allclose(got.err, err, rtol=2e-6, atol=1e-4)
    np.testing.assert_allclose(got.sky[0], sky, rtol=2e-6, atol=3e-3)
    np.testing.assert_allclose(got.flux[1], 2*got.flux[0], rtol=1e-9)


def test_recovers_known_fluxes_with_a_psf_that_sums_to_1(pair):
    """Stars at many sub-pixel positions.  Cphot is up to 6% high here."""
    ref, _ = pair
    layout = Subtractor(CONFIG, ref).layout
    dx, dy = [a.ravel() for a in np.meshgrid(np.linspace(-.5, .5, 7),
                                             np.linspace(-.5, .5, 7))]
    xi, yi = 60 + 40*(np.arange(49) % 7), 60 + 40*(np.arange(49)//7)
    image = np.zeros(SHAPE)
    for x, y, u, v in zip(xi, yi, dx, dy):
        image[y-16:y+17, x-16:x+17] += 1e6*psf(u, v)
    # the first kernel shape, with the same weight in every sub-region
    coeffs = np.zeros((layout.nx*layout.ny, layout.ncoeffs))
    coeffs[:, 1] = 1.
    flux = {}
    for scale in (1., 1e3):
        phot = Photometer(CONFIG, PHOT_CONFIG, layout, xi+dx, yi+dy, xi, yi,
                          scale*psf()[None], np.zeros(49, int))
        flux[scale] = phot.measure([image], np.full(SHAPE, 1e4), coeffs).flux[0]
    centered = flux[1.][24]
    assert abs(flux[1.]/centered - 1).max() < 0.01
    np.testing.assert_allclose(flux[1.], 1e3*flux[1e3], rtol=1e-6)


def test_failed_region_is_nan(pair, run):
    sub = Subtractor(CONFIG, pair[0])
    result = sub.subtract(pair[1])
    phot = photometer(run, sub.layout)
    good = phot.measure([result.diff], pair[1], result.coeffs).flux[0]
    result.coeffs[0] = 0            # what subtract returns for a failure
    bad = phot.measure([result.diff], pair[1], result.coeffs).flux[0]
    border = sub.layout.border
    first = ((phot.xi < sub.layout.step_x + border) &
             (phot.yi < sub.layout.step_y + border))
    assert np.isnan(bad[first]).all() and np.isfinite(good[first]).any()
    assert np.array_equal(bad[~first], good[~first], equal_nan=True)


def test_forked_workers_share_the_table(pair, run):
    sub = Subtractor(CONFIG, pair[0])
    result = sub.subtract(pair[1])
    phot = photometer(run, sub.layout, threads=2)
    expect = phot.measure([result.diff], pair[1], result.coeffs).flux

    def work(queue):
        queue.put(phot.measure([result.diff], pair[1], result.coeffs).flux)

    context = multiprocessing.get_context('fork')
    queue = context.Queue()
    workers = [context.Process(target=work, args=(queue,), daemon=True)
               for _ in range(2)]
    for w in workers:
        w.start()
    for w in workers:
        assert np.array_equal(queue.get(timeout=30), expect, equal_nan=True)


def test_bad_input(pair, run, tmp_path):
    layout = Subtractor(CONFIG, pair[0]).layout
    good = dict(x=[100.2], y=[100.2], xi=[100], yi=[100], psfs=psf()[None],
                psf_index=[0])

    def make(config=CONFIG, **change):
        return Photometer(config, PHOT_CONFIG, layout, **{**good, **change})

    make()
    with pytest.raises(PhotometryError, match='config file'):
        make(config=tmp_path/'missing')
    with pytest.raises(PhotometryError, match='more than one pixel'):
        make(xi=[102])
    with pytest.raises(ValueError, match='psf_width'):
        make(psfs=np.ones((1, 21, 21)))
    with pytest.raises(ValueError, match='psf_index'):
        make(psf_index=[1])
