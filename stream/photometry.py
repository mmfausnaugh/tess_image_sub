"""Forced PSF photometry of many sources on NumPy arrays.

Calls the library built with ``make library`` in the ``Cphot`` directory of the
isis repository.  It measures what ``Cphot`` measures, without files.  One thing
differs: ``Cphot`` interpolates a PSF that sums to 1 linearly, which makes its
fluxes a few percent too high.  The library uses a cubic spline instead.

    from stream.isis import Subtractor
    from stream.photometry import Photometer, read_psf_table, read_sources

    sub = Subtractor('default_config', ref)
    src = read_sources('phot.data')
    psfs, psf_index = read_psf_table('psf_table', src.x, src.y)
    phot = Photometer('default_config', 'phot_config', sub.layout,
                      src.x, src.y, src.xi, src.yi, psfs, psf_index)

    result = sub.subtract(image)                 # for each image
    m = phot.measure([result.diff], image, result.coeffs)

Set ISIS_DIR to the isis directory, or pass the path of the library.
"""

import ctypes
import os
from collections import namedtuple

import numpy as np
from astropy.io import fits

from .isis import ERRORS, IsisError, Layout, array_type, load_library

ERRORS = dict(ERRORS)
ERRORS[9] = 'x, y and xi, yi differ by more than one pixel'

#: Columns of phot.data
Sources = namedtuple('Sources', 'x y xi yi name')

#: flux  one row per image and one column per source, column 2 of a Cphot file
#: err   one value per source, column 3
#: sky   one row per image, column 7: flux of the local sky, already taken
#:       off flux
Measurement = namedtuple('Measurement', 'flux err sky')


class PhotometryError(IsisError):
    pass


class _Info(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in
                ('psf_width', 'nshapes', 'npixels', 'ncoeffs')]


def read_sources(path):
    """Read the sources from a phot.data file."""
    rows = np.genfromtxt(path, dtype=None, encoding=None, usecols=range(5),
                         names=Sources._fields)
    rows = np.atleast_1d(rows)
    return Sources(*(rows[name] for name in Sources._fields))


def read_psf_table(path, x, y):
    """Read the PSFs listed in psf_table, and pick one for each source.

    Returns the PSFs, and an index into them for each source.  The index is -1
    where no PSF covers the source.
    """
    # Cphot truncates the position, and the last line that matches wins
    x, y = np.asarray(x).astype(int), np.asarray(y).astype(int)
    names, index = [], np.full(len(x), -1)
    with open(path) as f:
        for line in f:
            if not line.strip():
                continue
            name, x0, y0, x1, y1 = line.split()[:5]
            covered = ((x >= int(x0)) & (x < int(x1)) &
                       (y >= int(y0)) & (y < int(y1)))
            if name not in names:
                names.append(name)
            index[covered] = names.index(name)
    folder = os.path.dirname(os.path.abspath(path))
    psfs = [fits.getdata(os.path.join(folder, name)) for name in names]
    return np.array(psfs, dtype=np.float64), index


def _load(path):
    lib = load_library('Cphot', 'libisis_phot.so', path)
    ints, doubles = array_type(np.intc), array_type(np.float64)
    floats, n = array_type(np.float32), ctypes.c_int
    lib.isis_phot_setup.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                    ctypes.POINTER(_Info)]
    lib.isis_phot_prepare.argtypes = [n, doubles, doubles, ints, ints, doubles,
                                      ints, floats, n]
    lib.isis_phot_measure.argtypes = [
        n, n, n, ctypes.POINTER(ctypes.c_void_p), doubles,
        ctypes.POINTER(Layout), doubles, n, ints, ints, floats,
        doubles, doubles, doubles, n]
    return lib


class Photometer:
    """Measure a fixed list of sources on many images.

    Creating one convolves the PSF of every source, which is the slow part, and
    keeps the result in ``table`` (about 17 kB per source).  Create it once,
    then fork the worker processes, so that they share that memory.

    Only the newest Photometer in a process works.

    layout          the ``layout`` of the Subtractor
    x, y            positions in pixels, counted from 0
    xi, yi          the pixel each source is centered on, as in phot.data
    psfs, psf_index as returned by read_psf_table
    threads         threads to use here.  ``measure`` always uses one
    """

    _active = None

    def __init__(self, config, phot_config, layout, x, y, xi, yi, psfs,
                 psf_index, threads=1, library=None):
        self.layout = layout
        self._lib = _load(library)
        info = _Info()
        Photometer._active = None
        self._check(self._lib.isis_phot_setup(
            os.fsencode(config), os.fsencode(phot_config), ctypes.byref(info)))

        x, y = (np.array(v, np.float64, ndmin=1) for v in (x, y))
        self.xi, self.yi = (np.array(v, np.intc, ndmin=1) for v in (xi, yi))
        index = np.array(psf_index, np.intc, ndmin=1)
        if not x.shape == y.shape == self.xi.shape == self.yi.shape == index.shape:
            raise ValueError('x, y, xi, yi and psf_index differ in length')
        psfs = np.ascontiguousarray(psfs, dtype=np.float64)
        if psfs.ndim != 3 or psfs.shape[1:] != (info.psf_width,)*2:
            raise ValueError('the PSFs are %s, but psf_width is %i'
                             % (psfs.shape[1:], info.psf_width))
        if len(index) and not (-1 <= index.min() and index.max() < len(psfs)):
            raise ValueError('psf_index is out of range')

        self.no_psf = index < 0
        index[self.no_psf] = 0
        self.table = np.empty((len(x), info.nshapes, info.npixels), np.float32)
        self._check(self._lib.isis_phot_prepare(
            len(x), x, y, self.xi, self.yi, psfs, index, self.table, threads))
        Photometer._active = self

    def measure(self, images, weight, coeffs):
        """Measure every source on images that share one kernel.

        images  such as [difference image, background image]
        weight  the smoothed science image, used as the variance of each pixel
        coeffs  the ``coeffs`` from Subtractor.subtract

        A source is NaN if no kernel or PSF covers it, or its sub-region failed.
        """
        if Photometer._active is not self:
            raise PhotometryError('a newer Photometer replaced this one')
        images = [np.ascontiguousarray(im, dtype=np.float64) for im in images]
        weight = np.ascontiguousarray(weight, dtype=np.float64)
        coeffs = np.ascontiguousarray(coeffs, dtype=np.float64)
        if weight.ndim != 2 or any(im.shape != weight.shape for im in images):
            raise ValueError('the images and the weight differ in shape')
        if coeffs.shape != (self.layout.nx*self.layout.ny, self.layout.ncoeffs):
            raise ValueError('coeffs do not match the layout')
        height, width = weight.shape
        # the sub-regions must fit in the image, or sources would be misplaced
        if (self.layout.nx*self.layout.step_x + 2*self.layout.border > width or
                self.layout.ny*self.layout.step_y + 2*self.layout.border > height):
            raise ValueError('the images are smaller than the layout')

        n = len(self.xi)
        m = Measurement(np.empty((len(images), n)), np.empty(n),
                        np.empty((len(images), n)))
        pointers = (ctypes.c_void_p*len(images))(*(im.ctypes.data for im in images))
        self._check(self._lib.isis_phot_measure(
            width, height, len(images), pointers, weight,
            ctypes.byref(self.layout), coeffs, n, self.xi, self.yi, self.table,
            m.flux, m.sky, m.err, 1))
        for values in m:
            values[..., self.no_psf] = np.nan
        return m

    @staticmethod
    def _check(code):
        if code:
            raise PhotometryError(ERRORS[code])
