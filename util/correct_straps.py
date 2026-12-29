#!/usr/bin/env python

import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import numpy  as np
from astropy.io import fits

from image_filters import correct_straps


imlist = np.genfromtxt('dates',usecols=(0),dtype=str)

for im in np.nditer(imlist):

    f = fits.open('conv_' + str(im),'update')
    f[0].data = correct_straps(f[0].data)
    f.flush()
