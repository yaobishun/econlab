"""Split the author's Grid30.mat into clean solver inputs and an independent reference.

Usage: python -I prepare_inputs.py <path/to/qse2017/Grid30.mat> <output_dir>

Grid30.mat also stores a MATLAB graphics object that Octave cannot load, so only plain
numeric fields are copied. The productivity draw (a/fund) and the graydist distances
(dist, already raised to 0.33) are taken from the archive because MATLAB's RNG stream
and Image Processing Toolbox cannot be regenerated identically in Octave.
"""
import sys
from pathlib import Path

import numpy as np
from scipy.io import loadmat, savemat

INPUTS = ['alpha', 'sigma', 'LL', 'LLwest', 'LLeast', 'F', 'NN', 'N', 'dist', 'Iwest', 'Ieast',
          'bord', 'bordcty', 'cbord', 'cbordcty', 'a', 'H', 'fund']
REFERENCE = ['w', 'L', 'P', 'r', 'realwage', 'cw', 'cL', 'cP', 'cr', 'crealwage',
             'ccw', 'ccL', 'ccP', 'ccr', 'ccrealwage', 'tradesh', 'ctradesh', 'cctradesh']


def main(source, out_dir):
    data = loadmat(source)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    savemat(out / 'inputs.mat', {k: np.asarray(data[k], dtype=float) for k in INPUTS}, format='5')
    savemat(out / 'reference.mat', {k: np.asarray(data[k], dtype=float) for k in REFERENCE}, format='5')
    dist = np.asarray(data['dist'], dtype=float)
    print('inputs.mat / reference.mat written to', out, '| dist diagonal all 1:', bool(np.allclose(np.diag(dist), 1)))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
