"""ISIS image subtraction on NumPy arrays.

Calls the library built with ``make library`` in the ``subtract`` directory of
the isis repository.  It runs the same code as ``mrj_phot``.

    from stream.isis import Subtractor

    sub = Subtractor('default_config', ref)
    result = sub.subtract(image)      # result.diff is what conv.fits would hold

Set ISIS_DIR to the isis directory, as config/setup-dia.sh does, or pass the
path of the library.
"""

import ctypes
import os
from collections import namedtuple

import numpy as np

# from isis_subtract.h
ERRORS = {1: 'cannot read the config file',
          2: 'out of memory',
          3: 'the config values do not fit the image size',
          4: 'the library is not set up',
          5: 'no usable stars',
          6: 'singular matrix in the kernel fit',
          7: 'NaN or infinity in the images or the kernel',
          8: 'at least one sub-region failed'}

#: diff        difference image (reference - image), float32, as in conv.fits
#: coeffs      kernel solution of each sub-region, as in the kc_ files
#: sum_kernel  kernel sum at the center of each sub-region
#: status      0 for each sub-region that worked, or a key of ERRORS
Subtraction = namedtuple('Subtraction', 'diff coeffs sum_kernel status')


class IsisError(RuntimeError):
    """The library is missing."""


class SubtractError(IsisError):
    """A subtraction failed.

    If only some sub-regions failed, ``result`` holds the Subtraction, with
    zeros in the sub-regions that failed.  Otherwise it is None.
    """

    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


class Layout(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in
                ('nx', 'ny', 'step_x', 'step_y', 'border', 'ncoeffs')]


def array_type(dtype):
    """The ctypes type of a C-ordered array."""
    return np.ctypeslib.ndpointer(dtype, flags='C_CONTIGUOUS')


def load_library(directory, name, path=None):
    """Load a library from a directory of isis, or from the given path."""
    if path is None:
        if 'ISIS_DIR' not in os.environ:
            raise IsisError('set ISIS_DIR to the isis directory')
        path = os.path.join(os.environ['ISIS_DIR'], directory, name)
    if not os.path.isfile(path):
        raise IsisError('%s not found, run "make library" in the %s '
                            'directory of isis' % (path, directory))
    return ctypes.CDLL(os.path.abspath(path))


def _load(path=None):
    lib = load_library('subtract', 'libisis_subtract.so', path)
    doubles = array_type(np.float64)
    lib.isis_subtract_setup.argtypes = [ctypes.c_char_p, ctypes.c_int,
                                        ctypes.c_int, ctypes.POINTER(Layout)]
    lib.isis_subtract.argtypes = [doubles, doubles, array_type(np.float32),
                                  doubles, doubles, array_type(np.intc)]
    lib.isis_subtract_free.argtypes = []
    lib.isis_subtract_free.restype = None
    return lib


class Subtractor:
    """Subtract images from one reference.

    The library keeps its state in global variables.  Only the newest
    Subtractor in a process works, and it must not be used from two threads at
    once.  Use one process per CPU.
    """

    _active = None

    def __init__(self, config, ref, library=None):
        self.ref = np.array(ref, dtype=np.float64, order='C')
        if self.ref.ndim != 2:
            raise ValueError('the reference must be a 2D array')
        self._lib = _load(library)
        self.layout = Layout()
        Subtractor._active = None
        height, width = self.ref.shape
        code = self._lib.isis_subtract_setup(os.fsencode(config), width, height,
                                             ctypes.byref(self.layout))
        if code:
            raise SubtractError('%s: %s' % (config, ERRORS[code]))
        Subtractor._active = self

    def subtract(self, image):
        """Fit the kernels and return a Subtraction.

        Raises SubtractError if any sub-region fails.
        """
        if Subtractor._active is not self:
            raise SubtractError('a newer Subtractor replaced this one')
        image = np.ascontiguousarray(image, dtype=np.float64)
        if image.shape != self.ref.shape:
            raise ValueError('image is %s but the reference is %s'
                             % (image.shape, self.ref.shape))

        n = self.layout.nx * self.layout.ny
        result = Subtraction(np.empty(image.shape, np.float32),
                             np.empty((n, self.layout.ncoeffs)),
                             np.empty(n), np.empty(n, np.intc))
        code = self._lib.isis_subtract(self.ref, image, *result)
        if code == 8:
            failed = ', '.join('%i (%s)' % (k, ERRORS[s])
                               for k, s in enumerate(result.status) if s)
            raise SubtractError('sub-regions failed: ' + failed, result)
        if code:
            raise SubtractError(ERRORS[code])
        return result
