#!/usr/bin/env python
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import numpy as np
from astropy.io import fits

from image_filters import row_col_background


imlist = np.genfromtxt('dates',usecols=(0),dtype=str)

for im in np.nditer(imlist):

    f = fits.open('conv_' + str(im) ,'update')
    bkg = row_col_background(f[0].data)
    fits.writeto('bkg_' + str(im), bkg, overwrite=True)
