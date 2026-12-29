"""The filters that the pipeline applies to whole images, as functions.

Each takes an image as a 2D array and returns a new array.  They do not read or
write files.  quick_smooth.py, correct_straps.py and
median_filter_diff_row_col.py apply them to FITS files.
"""

import numpy as np
from scipy.ndimage import gaussian_filter, median_filter


def _native(data):
    #FITS data are big-endian, which newer versions of scipy refuse
    return data.astype(data.dtype.newbyteorder('='))


def smooth(data, sigma=0.9):
    """Smooth an image with a Gaussian before subtraction."""
    return gaussian_filter(data, sigma, mode='constant')


#col indices with straps
#the end is excluded, so 117:133 is 16 columns, 117 to 132
#all are 16 columns, except two of 11 (713:724 and 1413:1424)
strap_indexes = [np.r_[117:133],
                 np.r_[245:261],
                 np.r_[373:389],
                 np.r_[501:517],
                 np.r_[557:573],
                 np.r_[629:645],

                 np.r_[713:724],

                 np.r_[758:774],
                 np.r_[886:902],
                 np.r_[1015:1031],
                 np.r_[1108:1124],
                 np.r_[1236:1252],
                 np.r_[1364:1380],

                 np.r_[1413:1424],

                 np.r_[1492:1508],
                 np.r_[1565:1581],
                 np.r_[1619:1635],
                 np.r_[1748:1764],
                 np.r_[1876:1892],
                 np.r_[2004:2020]
                  ]

#to estimate the local background, it is median of -10/+10 columns around the strap
bkg_indexes = np.array([   [[108,117],[133,142]],
                           [[236,245],[261,270]],
                           [[364,373],[389,398]],
                           [[492,501],[517,526]],
                           [[548,557],[573,582]],
                           [[620,629],[645,654]],
                           [[703,713],[724,734]],
                           [[749,758],[774,783]],
                           [[877,886],[902,911]],
                           [[1006,1015],[1031,1040]],
                           [[1099,1108],[1124,1133]],
                           [[1227,1236],[1252,1261]],
                           [[1355,1364],[1380,1389]],
                           [[1403,1413],[1424,1434]],
                           [[1483,1492],[1508,1517]],
                           [[1556,1565],[1581,1590]],
                           [[1610,1619],[1635,1644]],
                           [[1739,1748],[1764,1773]],
                           [[1867,1876],[1892,1901]],
                           [[1995,2004],[2020,2029]]
                      ])

#rows that are filtered separately
strap_rows = [ [0,524],[524,1039],[1039,1547],[1547,2078] ]

strap_filter_size = 100


def correct_straps(data):
    """Remove the straps from a difference image.

    In each strap column, replaces the running median along the column with the
    median of the columns on either side of the strap.
    """
    data = _native(data)
    out = data.copy()

    for col_idx, (bkg_reg1, bkg_reg2) in zip(strap_indexes, bkg_indexes):
        bkg_level = np.median(np.c_[data[:,bkg_reg1[0]:bkg_reg1[1]],
                                    data[:,bkg_reg2[0]:bkg_reg2[1]] ],axis=1)
        for k in col_idx:
            col = np.zeros(data.shape[0])
            for r0, r1 in strap_rows:
                col[r0:r1] = median_filter(data[r0:r1, k],
                                           size=strap_filter_size,
                                           mode='reflect')
            out[:,k] = out[:,k] - col + bkg_level

    return out


#16 sub stamps, with slices for col,row
col_subs = [ [44,540],[540,1069],[1069,1598],[1598,2095] ]
row_subs = [ [9,524],[524,1039],[1039,1554],[1554,2048] ]

filter_size = 30


def _median_along_columns(data):
    #same values as size=(filter_size,1), and much faster with newer scipy
    out = np.empty(data.shape)
    for k in range(data.shape[1]):
        out[:,k] = median_filter(data[:,k], size=filter_size, mode='reflect')
    return out


def row_col_background(data):
    """Background of a difference image, from running medians.

    Takes the median along columns, then the median along rows of what is left,
    separately in each of 16 sub stamps.  Pixels outside them are 0.
    """
    data = _native(data)
    bkg = np.zeros(data.shape)
    for r0, r1 in row_subs:
        for c0, c1 in col_subs:
            bkg[r0:r1, c0:c1] = _median_along_columns(data[r0:r1, c0:c1])
    bkg[np.isnan(bkg)] = 0.0

    out = data - bkg

    bkg2 = np.zeros(data.shape)
    for r0, r1 in row_subs:
        for c0, c1 in col_subs:
            bkg2[r0:r1, c0:c1] = _median_along_columns(out[r0:r1, c0:c1].T).T

    return bkg + bkg2
