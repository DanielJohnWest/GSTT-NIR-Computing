"""Shareable summary figure: every Pulseq scan (measured, first set) above its Bloch simulation.

Both rows are shown in the scanner's display orientation (tube layout I F C / H E B / G D A, as in the
DICOMs) and cropped to the phantom. Each simulated image is scaled by one factor (least squares over the
nine tube ROIs) to the measured image, and the pair shares one grey scale, so grey levels compare directly.
Measured images also contain receive-coil shading (brighter top row), which the simulation does not model.
The simulation fills the bottle with gel, whereas the real phantom has mostly the tube holder between tubes (narrow gel
strips), so the gel is masked out of the simulated images for display (tubes only; values are unaffected).

Numbers under each pair: B/G signal ratio. For the demos, measured and simulated ratios are both divided
by the same ratio in gre_pd_ref (cancels coil shading and proton density), and the simulation uses the
flip angle measured in each tube (B1 map) - the same numbers as results/contrast_summary.txt.
Writes results/measured_vs_simulated.png, and results/measured_vs_simulated_coilcorr.png with the measured
images divided by a smooth receive-shading map (needs gre_pd_ref).

Two ways to run:
  python make_figure.py           full analysis: run after recon_pulseq.py and compare_contrast.py
                                  (uses their B1-corrected contrast numbers; needs the B1 map)
  python make_figure.py --quick   quick look, e.g. in a teaching session: run straight after recon_pulseq.py.
                                  No B1 map or compare_contrast.py needed; uses whichever scans were reconstructed
                                  (first set), simulates them at nominal flip angles (a few minutes the first time,
                                  then cached), and computes the B/G numbers directly from the images.
                                  Every scan must have an entry in SEQ_SETTINGS in pq_common.py.
"""
import os, csv, sys
import numpy as np
import matplotlib.pyplot as plt
import pq_common as pc
import compare_contrast as cc

LABEL = {'gre_pypulseq': ('gre_pypulseq', 'GRE 10°, TR 12 ms, TE 5 ms', 'PyPulseq example'),
         'gre_BG':       ('gre_BG', 'GRE 41.5°, TR 1000 ms, TE 40 ms', 'B brighter than G'),
         'gre_GB':       ('gre_GB', 'GRE 90°, TR 567 ms, TE 4.8 ms', 'G brighter than B'),
         'tse_BG':       ('tse_BG', 'TSE ETL 8, TR 4000 ms, TEeff 89 ms', 'B brighter than G'),
         'tse_GB':       ('tse_GB', 'SE, TR 527 ms, TE 11 ms', 'G brighter than B'),
         'gre_pd_ref':   ('gre_pd_ref', 'GRE 15°, TR 500 ms, TE 4.8 ms', 'reference (PD-weighted)')}
INK, INK2, ACC = '#191919', '#666666', '#f47230'
HALF = 17          # crop half-width in pixels (4 mm): 136 mm square around the phantom
to_display_meas = np.fliplr   # raw recon is mirrored left-right relative to the scanner DICOMs
to_display_sim = np.flipud    # simulated grid G D A / H E B / I F C -> scanner layout I F C / ...


def shading_map(ref_meas, ref_sim_tubes, cen, shape):
    """Smooth receive-shading estimate: a quadratic surface fitted (in log) to measured/simulated gre_pd_ref
    at the nine tube centres. Low order on purpose, so it follows the coil pattern rather than individual tubes.
    It cannot separate coil sensitivity from proton-density differences: it removes their smooth part."""
    q = ref_meas / ref_sim_tubes
    y, x = np.array(cen).T
    A = lambda yy, xx: np.stack([np.ones_like(xx), xx, yy, xx ** 2, yy ** 2, xx * yy], -1)
    c = np.linalg.lstsq(A(y, x), np.log(q / np.median(q)), rcond=None)[0]
    yy, xx = np.mgrid[:shape[0], :shape[1]].astype(float)
    return np.clip(np.exp(A(yy, xx) @ c), 0.5, 2.0)


def available_scans():
    """Scans with a first-set reconstruction, in the order of pc.SEQS, then any others found."""
    have = {f[:-len('_first.npz')] for f in os.listdir(pc.RECON_DIR) if f.endswith('_first.npz')}
    scans = [s for s in pc.SEQS if s in have] + sorted(have - set(pc.SEQS))
    missing = [s for s in scans if s not in pc.SEQ_SETTINGS]
    if missing:
        print('skipped (no entry in SEQ_SETTINGS in pq_common.py, so cannot be simulated):', ', '.join(missing))
    return [s for s in scans if s in pc.SEQ_SETTINGS]


def main(coil_correct=False, quick=False):
    scans = available_scans() if quick else pc.SEQS
    if not scans:
        sys.exit('no reconstructed scans found in ' + pc.RECON_DIR + ' (run recon_pulseq.py first)')
    rec = {s: np.load(os.path.join(pc.RECON_DIR, f'{s}_first.npz'))['rss'] for s in scans}
    sim = {s: cc.simulate(s, 1.0) for s in scans}
    has_ref = 'gre_pd_ref' in rec
    if coil_correct and not has_ref:
        print('no gre_pd_ref: coil-corrected figure skipped'); return
    roi_ref = 'gre_pd_ref' if has_ref else scans[0]   # tube grid is fitted on this image
    if not has_ref:
        print(f'no gre_pd_ref: tube positions fitted on {roi_ref}; check the tube letters on the figure')
    px = 256.0 / rec[roi_ref].shape[0]
    m_masks = pc.roi_masks(rec[roi_ref].shape, pc.grid_centres(rec[roi_ref], px), px)
    ids, s_centres, s_px = cc.sim_layout()
    s_masks = pc.roi_masks(sim[roi_ref].shape, s_centres, s_px)
    tube_only = np.any(pc.roi_masks(sim[roi_ref].shape, s_centres, s_px, 14.0), axis=0)   # display mask: tubes only
    ratios = {} if quick else {r['demo']: r for r in csv.DictReader(open(os.path.join(pc.RESULTS_DIR, 'contrast_ratios.csv')))}

    # crop centre: phantom centre of mass in the measured reference (display orientation)
    ref_d = to_display_meas(rec[roi_ref])
    cy, cx = (int(round(v)) for v in np.argwhere(pc.phantom_mask(ref_d)).mean(0))
    crop_m = (slice(cy - HALF, cy + HALF), slice(cx - HALF, cx + HALF))
    n = sim[roi_ref].shape[0]
    crop_s = (slice(n // 2 - HALF, n // 2 + HALF),) * 2

    # tube label positions in display coordinates (from the measured ROI centres)
    meas_grid = ['C', 'F', 'I', 'B', 'E', 'H', 'A', 'D', 'G']     # raw-recon grid order (compare_contrast)
    cen = pc.grid_centres(rec[roi_ref], px)
    if coil_correct:
        ids_, _, _ = cc.sim_layout()
        ref_sim = np.array([pc.roi_means(sim['gre_pd_ref'], s_masks)[ids.index(t)] for t in meas_grid])
        shade = shading_map(pc.roi_means(rec['gre_pd_ref'], m_masks), ref_sim, cen, rec['gre_pd_ref'].shape)
        rec = {k: v / shade for k, v in rec.items()}
        fit_q = np.array([shade[int(round(yc)), int(round(xc))] for yc, xc in cen])
        print('shading at tube centres (raw grid order C F I B E H A D G):', np.round(fit_q, 2))
    lab_pos = {t: (cen[k][0] - crop_m[0].start, (rec[roi_ref].shape[1] - 1 - cen[k][1]) - crop_m[1].start)
               for k, t in enumerate(meas_grid)}

    plt.rcParams.update({'font.family': 'DejaVu Sans', 'text.color': INK})
    fig, ax = plt.subplots(2, len(scans), figsize=(2.55 * len(scans) + 0.6 * (len(scans) < 4), 6.9), squeeze=False)
    if has_ref:
        mref = pc.roi_means(rec['gre_pd_ref'], m_masks)
        sref = np.array([pc.roi_means(sim['gre_pd_ref'], s_masks)[ids.index(t)] for t in meas_grid])
    for j, s in enumerate(scans):
        m_img, s_img = rec[s], sim[s]
        mv = pc.roi_means(m_img, m_masks)
        sv = np.array([pc.roi_means(s_img, s_masks)[ids.index(t)] for t in meas_grid])
        k = (mv @ sv) / (sv @ sv)                     # one scale factor for the simulated image
        md, sd = to_display_meas(m_img)[crop_m], to_display_sim(s_img * k * tube_only)[crop_s]
        vmax = np.percentile(md, 99.7)
        for a, im in zip(ax[:, j], (md, sd)):
            a.imshow(im, cmap='gray', vmin=0, vmax=vmax, interpolation='nearest')
            a.set_xticks([]); a.set_yticks([])
            for sp in a.spines.values():
                sp.set_visible(False)
        for t, (y, x) in lab_pos.items():
            hl = t in ('B', 'G')
            ax[0, j].text(x, y, t, color=ACC if hl else 'white', fontsize=8 if hl else 6.5, ha='center', va='center',
                          fontweight='bold' if hl else 'normal', alpha=1 if hl else 0.7)
        name, prot, purpose = LABEL.get(s, (s, '', ''))
        ax[0, j].set_title(f'{name}\n', fontsize=11, fontweight='bold', color=INK, pad=2)
        ax[0, j].text(0.5, 1.02, f'{prot}', transform=ax[0, j].transAxes, ha='center', va='bottom', fontsize=7.5, color=INK2)
        # numbers under the simulated image
        iB, iG = meas_grid.index('B'), meas_grid.index('G')
        if quick and has_ref and s != 'gre_pd_ref':
            # same metric as compare_contrast.py, but nominal flip angles (no B1 map)
            rm = (mv[iB] / mv[iG]) / (mref[iB] / mref[iG]); rs = (sv[iB] / sv[iG]) / (sref[iB] / sref[iG])
            q = 'B/G'
            if rm < 1:
                rm, rs, q = 1 / rm, 1 / rs, 'G/B'
            txt = f'{purpose}\n{q} rel. to ref:  measured {rm:.2f}  |  sim {rs:.2f}\n({100 * (rm / rs - 1):+.1f}%)'
        elif s in ratios:
            r = ratios[s]; flip = r['brighter_tube'] == 'G'; q = 'G/B' if flip else 'B/G'
            meas = (float(r['meas_first_refcorr']) + float(r['meas_repeat_refcorr'])) / 2
            simv = float(r['sim_B1_refcorr'])
            txt = f'{purpose}\n{q} rel. to ref:  measured {meas:.2f}  |  sim {simv:.2f}\n({100 * (meas / simv - 1):+.1f}%)'
        else:
            note = '(coil-corrected)' if coil_correct else '(includes coil shading)'
            txt = f'{purpose}\nB/G:  measured {mv[iB] / mv[iG]:.2f}  |  sim {sv[iB] / sv[iG]:.2f}\n{note}'
        ax[1, j].text(0.5, -0.04, txt, transform=ax[1, j].transAxes, ha='center', va='top', fontsize=7.5, color=INK2,
                      linespacing=1.5)
    ax[0, 0].set_ylabel('Measured, coil-corrected' if coil_correct else 'Measured (scanner)', fontsize=11, color=INK, labelpad=8)
    ax[1, 0].set_ylabel('Simulated (Bloch)', fontsize=11, color=INK, labelpad=8)
    fig.suptitle('T1MES phantom on our 0.55 T scanner: Pulseq scans vs Bloch simulation', fontsize=13,
                 fontweight='bold', x=0.5, y=0.995)
    paras = ['Measured: raw-data reconstruction, first set, 4 mm pixels, scanner display orientation. Simulated: Bloch '
             'simulation of the same .seq file (nominal flip angles), scaled by one factor per scan; each pair shares a grey scale.',
             ('Measured images divided by a smooth receive-shading map (quadratic fit to measured/simulated gre_pd_ref at the '
              'nine tubes). ' if coil_correct else 'Measured images include receive-coil shading (brighter top row). ') +
             (('Contrast ratios are divided by gre_pd_ref to cancel coil shading; ' if has_ref else
               'No gre_pd_ref in this session, so the B/G ratios are raw and include coil shading; ') +
              'quick mode: simulated at nominal flip angles (no B1 correction).' if quick else 'Contrast ratios are divided by gre_pd_ref to cancel coil shading; simulated '
              'ratios use the flip angle measured in each tube.'),
             'Simulated images show the tubes only: the gel the simulation places between the tubes (mostly the tube holder in '
             'the real phantom) is masked out for display. Tube values are unaffected.']
    import textwrap
    fw, fh = fig.get_size_inches()
    def wrap(text, width):
        """Wrap, widening by up to 8 characters if that avoids a single word alone on the last line."""
        for w in range(width, width + 9):
            out = textwrap.wrap(text, width=w)
            if len(out) < 2 or ' ' in out[-1]:
                return out
        return textwrap.wrap(text, width=width)
    lines = [l for p_ in paras for l in wrap(p_, max(int(fw * 16), 95))]
    cap_in = 0.17 * len(lines) + 0.1                 # caption height (inches)
    fig.set_size_inches(fw, fh + cap_in - 0.55)       # the original layout had room for ~3 lines
    fw, fh = fig.get_size_inches()
    fig.text(0.5, 0.06 / fh, '\n'.join(lines), ha='center', va='bottom', fontsize=7.5, color=INK2, linespacing=1.5)
    fig.subplots_adjust(left=0.035 * 15.3 / fw, right=0.995, top=1 - 0.83 / fh, bottom=(0.72 + cap_in) / fh,
                        wspace=0.06, hspace=0.06)
    out = os.path.join(pc.RESULTS_DIR, 'measured_vs_simulated' + ('_coilcorr' if coil_correct else '') + '.png')
    fig.savefig(out, dpi=200, facecolor='white'); plt.close(fig)
    print('saved', out)


if __name__ == '__main__':
    quick = '--quick' in sys.argv[1:]
    main(quick=quick)
    main(coil_correct=True, quick=quick)
