"""Shared settings and helpers for the analysis of a Pulseq scan session.

Session folder layout expected:
    <SESSION>/meas_MID*_<seqname>[_repeat].dat     raw data (Pulseq scans)
    <SESSION>/seqs_v14/<seqname>.seq               the sequence files that were run
    <SESSION>/imgs/<series folders>/*.dcm          product scans (T2* GRE, B1 map), for the full analysis
Outputs go to <SESSION>/analysis/recon and <SESSION>/analysis/results.

The session folder is PQ_SESSION if set, otherwise the folder above this one (so a copy of this folder
placed inside a session folder needs no settings). The simulation scripts (simulate_gre.py etc.) are
taken from PQ_BLOCH_SIMS if set, otherwise from the folder above this one (the repository layout).
"""
import os, re, glob, struct
import numpy as np
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION = os.path.abspath(os.environ.get('PQ_SESSION', os.path.dirname(HERE)))
SEQ_DIR = os.path.join(SESSION, 'seqs_v14')
IMG_DIR = os.path.join(SESSION, 'imgs')
BLOCH_SIMS = os.path.abspath(os.environ.get('PQ_BLOCH_SIMS', os.path.dirname(HERE)))
if not os.path.exists(os.path.join(BLOCH_SIMS, 'simulate_gre.py')):
    raise SystemExit(f'simulate_gre.py not found in {BLOCH_SIMS}: set PQ_BLOCH_SIMS to the folder of the simulation scripts')
RECON_DIR = os.path.join(SESSION, 'analysis', 'recon')
RESULTS_DIR = os.path.join(SESSION, 'analysis', 'results')

SEQS = ['gre_pypulseq', 'gre_BG', 'gre_GB', 'tse_BG', 'tse_GB', 'gre_pd_ref']
DEMOS = ['gre_BG', 'gre_GB', 'tse_BG', 'tse_GB']
TUBES = ['I', 'F', 'C', 'H', 'E', 'B', 'G', 'D', 'A']          # T1MES tubes (scanner DICOM layout, row-major)
# Settings each .seq was written with (write_gre / write_tse defaults otherwise) - used for the simulations.
# Add an entry here for any new sequence.
SEQ_SETTINGS = {'gre_pypulseq': ('gre', dict(flip_angle_deg=10, tr=12e-3, te=5e-3, n_dummy=0)),
                'gre_BG': ('gre', dict(flip_angle_deg=41.5, tr=1.0, te=0.04, n_dummy=0)),
                'gre_GB': ('gre', dict(flip_angle_deg=90, tr=0.567, te=0.00482, n_dummy=1)),
                'gre_pd_ref': ('gre', dict(flip_angle_deg=15, tr=0.5, te=0.00482, n_dummy=10)),
                'tse_BG': ('tse', dict(n_echo=8, te=0.02238, tr=4.0, n_dummy=1)),
                'tse_GB': ('tse', dict(n_echo=1, te=0.01138, tr=0.527, n_dummy=5))}
PITCH_MM, TUBE_R_MM, ROI_R_MM = 35.0, 14.0, 8.0


def dat_files():
    """{(seqname, 'first'|'repeat'): path}. The second gre_pd_ref (higher MID) belongs to the repeat set."""
    out = {}
    fs = sorted(glob.glob(os.path.join(SESSION, 'meas_MID*.dat')), key=lambda f: int(re.search(r'MID(\d+)', f).group(1)))
    for f in fs:
        name = re.sub(r'^meas_MID\d+_FID\d+_', '', os.path.basename(f))[:-4]
        rep = name.endswith('_repeat'); name = name.replace('_repeat', '')
        key = (name, 'repeat' if rep or (name, 'first') in out else 'first')
        out[key] = f
    return out


# ---------------------------------------------------------------- tubes / ROIs
def phantom_mask(img, frac=0.08):
    m = img > frac * np.percentile(img, 99.5)
    m = ndi.binary_fill_holes(ndi.binary_opening(m))
    lab, _ = ndi.label(m)
    return lab == (np.argmax(np.bincount(lab.ravel())[1:]) + 1)


def grid_centres(img, px_mm):
    """Centres (row, col) of the 3x3 tube grid, row-major in image coordinates. Rigid grid (35 mm pitch)
    placed to maximise the tube-vs-surround contrast, searched on a 1/4-pixel grid."""
    ph = phantom_mask(img)
    cy, cx = ndi.center_of_mass(ph)
    p, rt, up = PITCH_MM / px_mm, TUBE_R_MM / px_mm, 4
    big = ndi.zoom(img.astype(float), up, order=1)
    yy, xx = np.mgrid[:big.shape[0], :big.shape[1]] / up
    best = None
    for dy in np.arange(-1.2 * p, 1.2 * p + 1e-9, 0.25):
        for dx in np.arange(-1.2 * p, 1.2 * p + 1e-9, 0.25):
            sc = 0.0
            for r in (-1, 0, 1):
                for c in (-1, 0, 1):
                    d = np.hypot(yy - (cy + dy + r * p), xx - (cx + dx + c * p))
                    sc += abs(big[d < rt - 1].mean() - big[(d > rt + 0.3) & (d < rt + 1.3)].mean())
            if best is None or sc > best[0]:
                best = (sc, cy + dy, cx + dx)
    return np.array([(best[1] + r * p, best[2] + c * p) for r in (-1, 0, 1) for c in (-1, 0, 1)])


def roi_masks(shape, centres, px_mm, r_mm=ROI_R_MM):
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    return [np.hypot(yy - y, xx - x) * px_mm <= r_mm for y, x in centres]


def roi_means(img, masks):
    return np.array([img[m].mean() for m in masks])


# ---------------------------------------------------------------- minimal DICOM reader (uncompressed, little endian)
_LONG = {b'OB', b'OW', b'OF', b'SQ', b'UT', b'UN', b'OD', b'OL', b'OV', b'UC', b'UR'}


def read_dicom(path):
    buf = open(path, 'rb').read()
    pos = 132 if buf[128:132] == b'DICM' else 0
    tags = {}
    while pos + 8 <= len(buf):
        g, e = struct.unpack_from('<HH', buf, pos)
        if g == 0xFFFE:
            pos += 8; continue
        vr = buf[pos + 4:pos + 6]
        if vr.isalpha() and vr.isupper():
            if vr in _LONG:
                L = struct.unpack_from('<I', buf, pos + 8)[0]; s = pos + 12
            else:
                L = struct.unpack_from('<H', buf, pos + 6)[0]; s = pos + 8
        else:
            L = struct.unpack_from('<I', buf, pos + 4)[0]; s = pos + 8
        if L == 0xFFFFFFFF:
            pos = s; continue
        tags.setdefault((g, e), buf[s:s + L])
        if (g, e) == (0x7FE0, 0x0010):
            break
        pos = s + L
    u16 = lambda t: struct.unpack('<H', tags[t][:2])[0]
    txt = lambda t: tags[t].rstrip(b'\0 ').decode(errors='replace') if t in tags else None
    rows, cols = u16((0x0028, 0x0010)), u16((0x0028, 0x0011))
    signed = u16((0x0028, 0x0103)) if (0x0028, 0x0103) in tags else 0
    img = np.frombuffer(tags[(0x7FE0, 0x0010)], '<i2' if signed else '<u2', rows * cols).reshape(rows, cols).astype(float)
    px = float(txt((0x0028, 0x0030)).split('\\')[0])
    return img, dict(TE=float(txt((0x0018, 0x0081)) or 'nan'), TR=float(txt((0x0018, 0x0080)) or 'nan'),
                     type=txt((0x0008, 0x0008)), slice_loc=float(txt((0x0020, 0x1041)) or 'nan'), px=px,
                     series=txt((0x0008, 0x103E)))


def dicom_series(pattern):
    """All images of the series whose folder name ends with pattern, sorted by file name."""
    fs = sorted(glob.glob(os.path.join(IMG_DIR, f'*_{pattern}', '*.dcm')))
    return [read_dicom(f) for f in fs]


# ---------------------------------------------------------------- B1 map (tfl_b1map)
def b1_per_tube(slice_loc=None):
    """Actual/nominal flip angle in each tube from the tfl_b1map flip-angle map (pixel value = 10 x angle,
    nominal 80 deg -> 800). Uses the B1-map slice nearest slice_loc (default: the middle one).
    Returns dict tube -> factor, plus the per-slice values."""
    import glob as _g
    folders = sorted(_g.glob(os.path.join(IMG_DIR, '*_tfl_b1map')), key=lambda d: int(re.search(r'_(\d+)_tfl', d).group(1)))
    mag = [read_dicom(f) for f in sorted(_g.glob(os.path.join(folders[0], '*.dcm')))]
    fam = [read_dicom(f) for f in sorted(_g.glob(os.path.join(folders[1], '*.dcm')))]
    assert 'FLIP ANGLE MAP' in fam[0][1]['type'], 'second tfl_b1map series should be the flip-angle map'
    per_slice = {}
    for (a, ma), (fa, mf) in zip(mag, fam):
        c = grid_centres(a, ma['px']); ms = roi_masks(a.shape, c, ma['px'], 7.0)
        per_slice[round(ma['slice_loc'], 2)] = dict(zip(TUBES, roi_means(fa, ms) / 800.0))
    locs = sorted(per_slice)
    use = locs[len(locs) // 2] if slice_loc is None else min(locs, key=lambda x: abs(x - slice_loc))
    return per_slice[use], per_slice, use
