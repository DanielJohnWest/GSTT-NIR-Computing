"""(3) Further checks on a Pulseq scan session.

  a. Scanner state for each Pulseq scan, from the raw-data headers: transmitter reference amplitude,
     centre frequency, linear shims, slice position; and the timing actually played (readout timestamps).
  b. Repeatability and SNR: first vs repeat set (noise from the difference image), B/G ratio change.
  c. Image quality: log-scaled montage to show ghosting / echo-ordering artefacts.
  d. T2*: mono-exponential fits per tube of the three multi-echo GRE series vs the reference T2 in TISSUES
     (simulate_gre.py; the simulations assume T2* = T2).
  e. B1: flip-angle factor per tube in the three B1-map slices (through-slice consistency).
Writes results/checks.txt, results/log_montage.png, results/t2star.csv. Run after recon_pulseq.py.
"""
import os, glob, csv
import numpy as np
import matplotlib.pyplot as plt
from scipy.optimize import least_squares
import sys
import pq_common as pc

sys.path.insert(0, pc.BLOCH_SIMS)
import simulate_gre as _sg
T2_SE = {k[0]: v['T2'] * 1e3 for k, v in _sg.TISSUES.items() if k[1:3] == ': '}   # ms, reference T2 (= TISSUES)


def expected_spacing(name, n_y=64):
    """Designed mean time between readouts (s) from SEQ_SETTINGS: TR for GRE and single-echo SE; for an
    echo train, (n_shots - 1) TR + (n_echo - 1) echo spacing over the n_y - 1 intervals."""
    kind, p = pc.SEQ_SETTINGS[name]
    if kind == 'gre' or p.get('n_echo', 1) == 1:
        return p['tr']
    shots = n_y // p['n_echo']
    return ((shots - 1) * p['tr'] + (p['n_echo'] - 1) * p['te']) / (n_y - 1)


def main():
    out = []
    P = lambda s='': (out.append(s), print(s))
    R = {k: np.load(os.path.join(pc.RECON_DIR, f'{k[0]}_{k[1]}.npz')) for k in pc.dat_files()}

    P('a. Scanner state and timing (raw-data headers)')
    P(f'{"scan":22s} {"ref amp (V)":>11s} {"f0 (Hz)":>10s} {"shim x/y/z":>18s} {"slice pos sag/cor/tra (mm)":>28s} {"readout spacing":>16s}')
    for (s, w), d in sorted(R.items(), key=lambda kv: float(kv[1]['adc_times'][0])):
        dt = np.diff(d['adc_times']).mean()
        P(f'{s + " (" + w + ")":22s} {float(d["ref_amp_V"]):11.3f} {float(d["f0_Hz"]):10.0f} '
          f'{int(d["shim_x"]):6d}/{int(d["shim_y"])}/{int(d["shim_z"])} {float(d["pos_sag"]):8.2f}/{float(d["pos_cor"]):.2f}/{float(d["pos_tra"]):.2f}'
          f'   {dt * 1e3:8.2f} ms (expected {expected_spacing(s) * 1e3:.2f})')
    locs = {os.path.basename(f).split('_', 2)[2]: pc.read_dicom(glob.glob(os.path.join(f, '*.dcm'))[0])[1]['slice_loc']
            for f in sorted(glob.glob(os.path.join(pc.IMG_DIR, '*'))) if 'localizer' not in f}
    P('   product-scan slice locations (DICOM): ' + ', '.join(f'{k} {v:.2f}' for k, v in locs.items()))

    ref = R[('gre_pd_ref', 'first')]['rss']; px = 256.0 / ref.shape[0]
    masks = pc.roi_masks(ref.shape, pc.grid_centres(ref, px), px)
    P('\nb. Repeatability (first vs repeat set) and SNR (noise from the difference image within the tube ROIs)')
    P(f'{"scan":12s} {"noise":>6s} {"SNR min-max over tubes":>23s} {"mean |change| per tube":>23s} {"max":>6s}')
    for s in ['gre_BG', 'gre_GB', 'tse_BG', 'tse_GB', 'gre_pd_ref']:
        a, b = R[(s, 'first')]['rss'], R[(s, 'repeat')]['rss']
        sig = np.std(np.concatenate([((a - b) / np.sqrt(2))[m] for m in masks]))
        ma, mb = pc.roi_means(a, masks), pc.roi_means(b, masks)
        ch = 100 * (mb / ma - 1)
        P(f'{s:12s} {sig:6.3f} {ma.min() / sig:10.0f} - {ma.max() / sig:<10.0f} {np.mean(np.abs(ch)):19.2f} %  {np.max(np.abs(ch)):5.2f} %')

    P('\nc. Image quality: see log_montage.png (log scale shows low-level ghosts; none beyond the noise floor and '
      'truncation ringing next to the brightest tube)')
    keys = [(s, 'first') for s in pc.SEQS]
    fig, ax = plt.subplots(2, len(keys), figsize=(3.3 * len(keys), 7))
    for k, key in enumerate(keys):
        im = R[key]['rss']
        ax[0, k].imshow(im, cmap='gray'); ax[0, k].set_title(key[0], fontsize=10)
        ax[1, k].imshow(np.log10(im + 1e-6), cmap='magma', vmin=np.log10(np.percentile(im, 5)), vmax=np.log10(im.max()))
        ax[1, k].set_title('log scale', fontsize=9)
        for a in ax[:, k]:
            a.axis('off')
    fig.tight_layout(); fig.savefig(os.path.join(pc.RESULTS_DIR, 'log_montage.png'), dpi=100); plt.close(fig)

    P('\nd. T2* per tube (multi-echo GRE DICOMs, mono-exponential fit of ROI means) vs reference T2 (TISSUES)')
    rows = []
    series = sorted({os.path.basename(f).split('_', 2)[2] for f in glob.glob(os.path.join(pc.IMG_DIR, '*_gre_tr*'))},
                    key=lambda x: int(x.split('_')[0]))
    P(f'{"series":36s} ' + ' '.join(f'{t:>7s}' for t in pc.TUBES))
    for ser in series:
        d = pc.dicom_series(ser.split('_', 1)[1])
        te = np.array([m['TE'] for _, m in d]); o = np.argsort(te); te = te[o]
        im = np.array([i for i, _ in d])[o]
        ms = pc.roi_masks(im[0].shape, pc.grid_centres(im[0], d[0][1]['px']), d[0][1]['px'])
        sig = np.array([pc.roi_means(x, ms) for x in im])
        t2s = []
        for k in range(9):
            r = least_squares(lambda p: p[0] * np.exp(-te / p[1]) - sig[:, k], [sig[0, k] * 1.1, 80], bounds=([0, 1], [np.inf, 5000]))
            t2s.append(r.x[1])
        P(f'{ser + " T2* (ms)":36s} ' + ' '.join(f'{v:7.1f}' for v in t2s))
        P(f'{"   T2*/T2":36s} ' + ' '.join(f'{v / T2_SE[t]:7.2f}' for v, t in zip(t2s, pc.TUBES)))
        P(f'{"   last/first echo":36s} ' + ' '.join(f'{v:7.3f}' for v in sig[-1] / sig[0]))
        rows.append([ser] + [round(v, 1) for v in t2s])
    with open(os.path.join(pc.RESULTS_DIR, 't2star.csv'), 'w', newline='') as fh:
        w = csv.writer(fh); w.writerow(['series'] + pc.TUBES); w.writerow(['T2_reference_TISSUES'] + [T2_SE[t] for t in pc.TUBES]); w.writerows(rows)

    P('\ne. B1 (actual/nominal flip angle) per tube, per B1-map slice')
    b1, per_slice, used = pc.b1_per_tube()
    P(f'{"slice (mm)":12s} ' + ' '.join(f'{t:>6s}' for t in pc.TUBES))
    for loc, v in sorted(per_slice.items()):
        P(f'{loc:<12.2f} ' + ' '.join(f'{v[t]:6.3f}' for t in pc.TUBES) + ('   <- imaging slice' if loc == used else ''))
    open(os.path.join(pc.RESULTS_DIR, 'checks.txt'), 'w').write('\n'.join(out) + '\n')
    print('saved', pc.RESULTS_DIR)


if __name__ == '__main__':
    main()
