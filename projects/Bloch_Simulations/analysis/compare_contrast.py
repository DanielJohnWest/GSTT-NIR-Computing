"""(2) Compare the reconstructed Pulseq images with the Bloch simulations.

Steps
  1. ROIs: 3x3 tube grid found on the first gre_pd_ref image (8 mm radius ROIs), used for every scan
     (all scans share the slice, FOV and matrix).
  2. Simulations: simulate_gre / simulate_tse (PQ_BLOCH_SIMS folder) for each .seq setting, with the TISSUES
     values in those scripts. Run at flip-angle scales 0.94, 1.00 and 1.06 (all RF pulses scaled), then
     interpolated per tube to the flip-angle factor measured in that tube by the B1 map. Cached in
     results/sim_cache; re-simulated automatically if TISSUES in the simulate scripts changes.
  3. Tube identities: the measured grid is matched to the simulated grid by trying the 8 rotations/flips
     of the 3x3 grid and keeping the one that best reproduces the simulated contrast of all scans.
  4. Contrast: B/G ratio of each demo (a) as measured, (b) divided by the same ratio in gre_pd_ref (removes
     coil sensitivity and any proton-density difference), and the same for the simulation; plus an all-tube
     check: measured/simulated per tube, after removing one fixed factor per tube (coil x PD) estimated
     from the *other* scans (leave-one-out).
Outputs: results/tube_signals.csv, results/contrast_ratios.csv, results/contrast_summary.txt,
         results/contrast_ratios.png, results/all_tubes.png (images: make_figure.py)
"""
import os, sys, csv
import numpy as np
import matplotlib.pyplot as plt
import pq_common as pc

FA_SCALES = (0.94, 1.0, 1.06)
INK, INK2, GRID = '#191919', '#666666', '#e5e5e5'
C_MEAS, C_SIM, C_SIM0 = '#257de0', '#f47230', '#9c9c9c'
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.edgecolor': INK2, 'axes.labelcolor': INK,
                     'xtick.color': INK2, 'ytick.color': INK2, 'axes.spines.top': False, 'axes.spines.right': False})


# ---------------------------------------------------------------- simulations
def simulate(name, fa_scale):
    """Simulated magnitude image for sequence `name` with every RF pulse scaled by fa_scale (cached)."""
    cache = os.path.join(pc.RESULTS_DIR, 'sim_cache', f'{name}_fa{fa_scale:.2f}.npz')
    sys.path.insert(0, pc.BLOCH_SIMS)
    import pypulseq as pp
    import simulate_gre, simulate_tse
    kind, p = pc.SEQ_SETTINGS[name]
    mod = simulate_gre if kind == 'gre' else simulate_tse
    if os.path.exists(cache):
        c = np.load(cache)
        if str(c['tissues']) == str(mod.TISSUES):   # re-simulate if TISSUES has changed since caching
            return c['img']
        print(f'  {name} (FA x{fa_scale:.2f}): TISSUES changed since cached, re-simulating')
    orig = pp.make_sinc_pulse

    def scaled(*a, **k):  # write_gre / write_tse build their pulses with pp.make_sinc_pulse(flip_angle=...)
        k['flip_angle'] = k['flip_angle'] * fa_scale
        return orig(*a, **k)
    pp.make_sinc_pulse = scaled
    try:
        sp = dict(mod.SEQ_PARAMS); sp.update(p)
        img = np.abs(mod.simulate(seq_params=sp, n_dummy=0, plot=False)[0])
    finally:
        pp.make_sinc_pulse = orig
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    np.savez(cache, img=img, tissues=str(mod.TISSUES))
    return img


def sim_layout():
    """Tube letter at each 3x3 grid position (row-major, simulated image coordinates) and grid centres."""
    sys.path.insert(0, pc.BLOCH_SIMS)
    import simulate_gre
    p = simulate_gre.SEQ_PARAMS; n = p['n_x']; px = p['fov'] * 1e3 / n
    ids, centres = [], []
    for r in (-1, 0, 1):
        for c in (-1, 0, 1):
            y, x = r * pc.PITCH_MM, c * pc.PITCH_MM
            ids.append([k.split(':')[0] for k, t in simulate_gre.TISSUES.items() if k != 'gel matrix'
                        and abs(t['ellipse'][0] * 1e3 - x) < 1 and abs(t['ellipse'][1] * 1e3 - y) < 1][0])
            centres.append((y / px + n / 2, x / px + n / 2))
    return ids, np.array(centres), px


def main():
    os.makedirs(pc.RESULTS_DIR, exist_ok=True)
    rec = {}
    for (name, which), _ in pc.dat_files().items():
        rec[(name, which)] = np.load(os.path.join(pc.RECON_DIR, f'{name}_{which}.npz'))['rss']
    ref_img = rec[('gre_pd_ref', 'first')]
    px = 256.0 / ref_img.shape[0]
    centres = pc.grid_centres(ref_img, px)
    masks = pc.roi_masks(ref_img.shape, centres, px)
    meas_grid = {k: pc.roi_means(v, masks) for k, v in rec.items()}

    sim_ids, sim_centres, sim_px = sim_layout()
    sim_masks = pc.roi_masks(ref_img.shape, sim_centres, sim_px)
    sim_grid = {(s, sc): pc.roi_means(simulate(s, sc), sim_masks) for s in pc.SEQS for sc in FA_SCALES}

    # tube identities: best of the 8 symmetries of the 3x3 grid
    g = np.arange(9).reshape(3, 3)
    syms = {'identity': g, 'rot90': np.rot90(g, 1), 'rot180': np.rot90(g, 2), 'rot270': np.rot90(g, 3),
            'transpose': g.T, 'flip LR': np.fliplr(g), 'flip UD': np.flipud(g), 'anti-transpose': np.rot90(g.T, 2)}
    err = {}
    for nm, sym in syms.items():
        perm = sym.ravel(); e = 0
        for s in pc.SEQS[:-1]:
            m = meas_grid[(s, 'first')] / meas_grid[('gre_pd_ref', 'first')]
            q = sim_grid[(s, 1.0)][perm] / sim_grid[('gre_pd_ref', 1.0)][perm]
            e += np.sqrt(np.mean((m / m.mean() - q / q.mean()) ** 2))
        err[nm] = e
    best = min(err, key=err.get); perm = syms[best].ravel()
    meas_ids = [sim_ids[j] for j in perm]
    second = sorted(err.values())[1]
    idx = [meas_ids.index(t) for t in pc.TUBES]
    meas = {k: v[idx] for k, v in meas_grid.items()}                                 # tube order pc.TUBES
    sim = {k: np.array([v[sim_ids.index(t)] for t in pc.TUBES]) for k, v in sim_grid.items()}

    # B1 per tube and B1-interpolated simulation
    b1, b1_slices, b1_loc = pc.b1_per_tube()
    b1v = np.array([b1[t] for t in pc.TUBES])
    simB1 = {}
    for s in pc.SEQS:
        y = np.array([sim[(s, sc)] for sc in FA_SCALES])
        simB1[s] = np.array([np.polyval(np.polyfit(FA_SCALES, y[:, k], 2), b1v[k]) for k in range(9)])
    simN = {s: sim[(s, 1.0)] for s in pc.SEQS}

    iB, iG = pc.TUBES.index('B'), pc.TUBES.index('G')
    bg = lambda v: v[iB] / v[iG]
    sets = ['first', 'repeat']
    lines = [f'Tube grid (measured image, row-major): {meas_ids}  [{best}; fit error {err[best]:.3f} vs next best {second:.3f}]',
             f'B1 (actual/nominal flip angle, B1-map slice at {b1_loc} mm): ' + ' '.join(f'{t} {b1[t]:.3f}' for t in pc.TUBES), '']
    rows = []
    hdr = f'{"demo":8s} {"brighter":>8s} | {"sim nominal":>11s} {"sim B1":>7s} | {"meas 1st":>8s} {"meas rpt":>8s} | ' \
          f'{"meas-sim(B1)":>12s} | raw meas 1st/rpt (no ref)  sim(nominal, no ref)'
    lines += ['Contrast ratio brighter/darker tube, each divided by the same ratio in gre_pd_ref:', hdr]
    for s in pc.DEMOS:
        flip = s.endswith('GB')                     # G-over-B demos: report G/B
        f = (lambda r: 1 / r) if flip else (lambda r: r)
        sN = f(bg(simN[s]) / bg(simN['gre_pd_ref'])); sB = f(bg(simB1[s]) / bg(simB1['gre_pd_ref']))
        m = [f(bg(meas[(s, w)]) / bg(meas[('gre_pd_ref', w)])) for w in sets]
        raw = [f(bg(meas[(s, w)])) for w in sets]
        lines.append(f'{s:8s} {"G" if flip else "B":>8s} | {sN:11.2f} {sB:7.2f} | {m[0]:8.2f} {m[1]:8.2f} | {100 * (np.mean(m) / sB - 1):+11.1f}% | '
                     f'{raw[0]:.2f} / {raw[1]:.2f}   {f(bg(simN[s])):.2f}')
        rows.append(dict(demo=s, brighter_tube='G' if flip else 'B', sim_nominal_refcorr=sN, sim_B1_refcorr=sB,
                         meas_first_refcorr=m[0], meas_repeat_refcorr=m[1], meas_first_raw=raw[0], meas_repeat_raw=raw[1],
                         sim_nominal_raw=f(bg(simN[s])), sim_B1_raw=f(bg(simB1[s]))))

    # all-tube check, leave-one-out per-tube factor (coil sensitivity x PD)
    lines += ['', 'All nine tubes: measured/simulated (B1) after removing a per-tube factor estimated from the other scans',
              f'{"scan":13s} ' + ' '.join(f'{t:>6s}' for t in pc.TUBES) + '   rms']
    resid = {}
    for w in sets:
        for s in pc.SEQS:
            if (s, w) not in meas:
                continue
            others = [o for o in pc.SEQS if o != s]
            F = []
            for o in others:
                key = (o, w) if (o, w) in meas else (o, 'first')
                r = meas[key] / simB1[o]; F.append(np.log(r) - np.log(r).mean())
            fac = np.exp(np.median(F, axis=0))
            q = meas[(s, w)] / fac / simB1[s]; q = q / np.exp(np.log(q).mean())
            resid[(s, w)] = q
            lines.append(f'{s + (" (rpt)" if w == "repeat" else ""):13s} ' + ' '.join(f'{v:6.3f}' for v in q) +
                         f'  {100 * np.sqrt(np.mean(np.log(q) ** 2)):4.1f}%')
    txt = '\n'.join(lines); print(txt)
    open(os.path.join(pc.RESULTS_DIR, 'contrast_summary.txt'), 'w').write(txt + '\n')

    with open(os.path.join(pc.RESULTS_DIR, 'contrast_ratios.csv'), 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    with open(os.path.join(pc.RESULTS_DIR, 'tube_signals.csv'), 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['scan', 'quantity'] + pc.TUBES)
        w.writerow(['', 'B1 factor'] + [round(x, 4) for x in b1v])
        for s in pc.SEQS:
            for wch in sets:
                if (s, wch) in meas:
                    w.writerow([s, f'measured ({wch})'] + [round(x, 4) for x in meas[(s, wch)]])
            w.writerow([s, 'simulated (nominal FA)'] + [round(x, 5) for x in simN[s]])
            w.writerow([s, 'simulated (B1-scaled FA)'] + [round(x, 5) for x in simB1[s]])

    # ---------------- figures (the image comparison is in make_figure.py)
    contrast_figure(rows)
    all_tubes_figure(meas, simB1, sets)
    print('saved', pc.RESULTS_DIR)


# ---------------------------------------------------------------- figures
def contrast_figure(rows):
    """Designed contrast of each demo: simulated (nominal / measured flip angle) vs measured (both sets)."""
    fig, ax = plt.subplots(figsize=(9.5, 5.2))
    x = np.arange(len(rows)); w = 0.24
    for j, (key, lab, col) in enumerate((('sim_nominal_refcorr', 'Simulated, nominal flip angle', C_SIM0),
                                          ('sim_B1_refcorr', 'Simulated, flip angle from B1 map', C_SIM))):
        v = [r[key] for r in rows]
        ax.bar(x + (j - 1) * (w + 0.03), v, w, color=col, label=lab, zorder=2)
        if j == 1:
            for xi, vi in zip(x, v):
                ax.text(xi - (w + 0.03) * 0 + (j - 1) * (w + 0.03), vi + 0.06, f'{vi:.2f}', ha='center', fontsize=8.5, color=INK2)
    m = np.array([(r['meas_first_refcorr'] + r['meas_repeat_refcorr']) / 2 for r in rows])
    ax.bar(x + (w + 0.03), m, w, color=C_MEAS, label='Measured (mean of two sets)', zorder=2)
    for k, key in enumerate(('meas_first_refcorr', 'meas_repeat_refcorr')):
        ax.scatter(x + (w + 0.03) + (k - 0.5) * 0.09, [r[key] for r in rows], s=16, color='white', edgecolor=INK,
                   linewidth=0.8, zorder=3, label='Measured, each set' if k == 0 else None)
    for xi, r, mi in zip(x, rows, m):
        ax.text(xi + (w + 0.03), mi + 0.13, f'{mi:.2f}', ha='center', fontsize=8.5, color=INK, fontweight='bold')
        d = 100 * (mi / r['sim_B1_refcorr'] - 1)
        ax.text(xi, max(mi, r['sim_B1_refcorr'], r['sim_nominal_refcorr']) + 0.42, f'measured vs simulated: {d:+.1f}%',
                ha='center', fontsize=8.5, color=INK)
    ax.set_xticks(x, [f'{r["demo"]}\n{"G/B" if r["brighter_tube"] == "G" else "B/G"} ({r["brighter_tube"]} brighter)' for r in rows],
                  fontsize=10)
    ax.set_ylabel('Contrast ratio, relative to gre_pd_ref')
    ax.set_ylim(0, max(m.max(), max(r['sim_B1_refcorr'] for r in rows)) + 0.9)
    ax.axhline(1, color=INK2, lw=0.8, zorder=1)
    ax.yaxis.grid(True, color=GRID, zorder=0); ax.set_axisbelow(True); ax.set_xlim(-0.55, x[-1] + 0.55)
    h, l = ax.get_legend_handles_labels()
    order = [l.index(t) for t in ('Simulated, nominal flip angle', 'Simulated, flip angle from B1 map',
                                  'Measured (mean of two sets)', 'Measured, each set')]
    ax.legend([h[i] for i in order], [l[i] for i in order], frameon=False, fontsize=8.5, loc='upper center',
              bbox_to_anchor=(0.5, 1.13), ncol=4, handlelength=1.2, columnspacing=1.2)
    fig.suptitle('Designed contrast of each demo: measured vs Bloch simulation', fontsize=12.5, fontweight='bold',
                 color=INK, y=0.985)
    fig.text(0.5, 0.012, 'Ratio of the brighter to the darker target tube (8 mm ROIs), divided by the same ratio in gre_pd_ref\n'
             '(cancels receive-coil shading and proton density; applied identically to measurement and simulation).\n'
             'Two measured sets (first and repeat). T1MES phantom, our 0.55 T scanner.',
             ha='center', va='bottom', fontsize=8, color=INK2, linespacing=1.5)
    fig.subplots_adjust(left=0.08, right=0.98, top=0.84, bottom=0.22)
    fig.savefig(os.path.join(pc.RESULTS_DIR, 'contrast_ratios.png'), dpi=200, facecolor='white'); plt.close(fig)


def _place_labels(ax, xs, ys, labels, bold=()):
    """Place one label per point (display units, points): try offsets on rings of increasing radius and keep
    the first with enough clearance from all points and labels; far labels get a thin leader line."""
    ax.figure.canvas.draw()
    k_pt = 72 / ax.figure.dpi
    P = ax.transData.transform(np.c_[xs, ys]) * k_pt
    placed = []
    angles = np.deg2rad([30, -30, 150, -150, 90, -90, 0, 180, 60, -60, 120, -120])
    order = np.argsort([-np.sum(np.hypot(*(P - p).T) < 25) for p in P])     # crowded points first
    for k in order:
        choice = None
        for rad in (9, 16, 24, 32, 40):
            for a_ in angles:
                c = P[k] + rad * np.array([np.cos(a_), np.sin(a_)])
                obst = np.vstack([P, np.array(placed).reshape(-1, 2)])
                d = np.hypot(*(obst - c).T); d[k] = 99
                if d.min() >= 10:
                    choice = (c, rad); break
            if choice:
                break
        if choice is None:
            choice = (P[k] + np.array([12, 12]), 17)
        c, rad = choice; placed.append(c)
        off = c - P[k]
        hl = labels[k] in bold
        ax.annotate(labels[k], (xs[k], ys[k]), xytext=off, textcoords='offset points', ha='center', va='center',
                    fontsize=8.5, color=C_SIM if hl else INK, fontweight='bold' if hl else 'normal', zorder=5,
                    arrowprops=dict(arrowstyle='-', color=INK2, lw=0.5, shrinkA=4, shrinkB=3) if rad > 12 else None)


def all_tubes_figure(meas, simB1, sets):
    """Every tube of every Pulseq scan: measured vs simulated signal, both relative to gre_pd_ref."""
    scans = ['gre_pypulseq'] + pc.DEMOS
    fig, axs = plt.subplots(2, 3, figsize=(12, 8.2)); axs = axs.ravel()
    rms = {}
    for a, s in zip(axs, scans):
        sv = simB1[s] / simB1['gre_pd_ref']; sv = sv / sv.mean()
        mvs = []
        for w in sets:
            if (s, w) in meas:                          # a scan run once has no repeat set
                mv = meas[(s, w)] / meas[('gre_pd_ref', w)]; mvs.append(mv / mv.mean())
        mm = np.mean(mvs, 0)
        rms[s] = [100 * np.sqrt(np.mean(np.log(v / sv) ** 2)) for v in mvs]
        lo = min(sv.min(), mm.min()); hi = max(sv.max(), mm.max()); pad = 0.1 * (hi - lo)
        lo, hi = lo - pad, hi + pad
        a.plot([lo, hi], [lo, hi], color=INK2, lw=0.8, zorder=1)
        a.scatter(sv, mvs[0], s=46, color=C_MEAS, edgecolor='white', linewidth=1.2, zorder=3)
        if len(mvs) > 1:
            a.scatter(sv, mvs[1], s=14, color='white', edgecolor=INK, linewidth=0.8, zorder=4)
        a.set_xlim(lo, hi); a.set_ylim(lo, hi); a.set_aspect('equal'); a.grid(color=GRID, zorder=0)
        a.set_title(s, fontsize=11.5, color=INK, fontweight='bold')
        a.text(0.04, 0.96, f'rms deviation {np.mean(rms[s]):.1f}%', transform=a.transAxes, va='top', fontsize=8.5,
               color=INK2)
        # tight cluster of tubes (several within 15% of the axis range): label it in a zoomed inset
        cl = sv < lo + 0.3 * (hi - lo)
        if cl.sum() >= 4 and np.ptp(np.r_[sv[cl], mm[cl]]) < 0.12 * (hi - lo):
            ia = a.inset_axes([0.56, 0.07, 0.41, 0.41])
            c0 = min(sv[cl].min(), mm[cl].min()); c1 = max(sv[cl].max(), mm[cl].max()); cp = 0.15 * (c1 - c0)
            c0, c1 = c0 - cp, c1 + cp
            ia.plot([c0, c1], [c0, c1], color=INK2, lw=0.8, zorder=1)
            ia.scatter(sv[cl], mvs[0][cl], s=30, color=C_MEAS, edgecolor='white', linewidth=1, zorder=3)
            if len(mvs) > 1:
                ia.scatter(sv[cl], mvs[1][cl], s=9, color='white', edgecolor=INK, linewidth=0.7, zorder=4)
            ia.set_xlim(c0, c1); ia.set_ylim(c0, c1); ia.set_aspect('equal')
            ia.tick_params(labelsize=7, colors=INK2, length=2); ia.grid(color=GRID, zorder=0)
            for sp in ia.spines.values():
                sp.set_color(INK2); sp.set_linewidth(0.6)
            a.indicate_inset_zoom(ia, edgecolor=INK2, alpha=0.8)
            _place_labels(ia, sv[cl], mm[cl], [t for t, c in zip(pc.TUBES, cl) if c], bold=('B', 'G'))
            _place_labels(a, sv[~cl], mm[~cl], [t for t, c in zip(pc.TUBES, cl) if not c], bold=('B', 'G'))
        else:
            _place_labels(a, sv, mm, pc.TUBES, bold=('B', 'G'))
    for a in axs[3:5]:
        a.set_xlabel('Simulated', fontsize=10)
    for a in axs[[0, 3]]:
        a.set_ylabel('Measured', fontsize=10)
    # sixth panel: rms deviation per scan, both sets
    a = axs[5]; y = np.arange(len(scans))[::-1]
    for k, (w, col) in enumerate(zip(sets, (C_MEAS, C_SIM0))):
        a.barh(y + (0.5 - k) * 0.36, [rms[s][k] if len(rms[s]) > k else 0 for s in scans], 0.34, color=col,
               label='first set' if k == 0 else 'repeat set', zorder=2)
    a.set_yticks(y, scans, fontsize=9); a.set_xlabel('rms deviation from simulation (%)', fontsize=10)
    a.xaxis.grid(True, color=GRID, zorder=0); a.set_axisbelow(True)
    a.legend(frameon=False, fontsize=8.5, loc='upper right'); a.set_title('Agreement per scan', fontsize=11.5,
                                                                         color=INK, fontweight='bold')
    from matplotlib.lines import Line2D
    fig.legend(handles=[Line2D([], [], marker='o', ls='', ms=7, mfc=C_MEAS, mec='white', label='first set'),
                        Line2D([], [], marker='o', ls='', ms=4, mfc='white', mec=INK, label='repeat set'),
                        Line2D([], [], color=INK2, lw=0.8, label='measured = simulated')],
               loc='upper center', bbox_to_anchor=(0.5, 0.955), ncol=3, frameon=False, fontsize=9)
    fig.suptitle('All nine tubes: measured vs Bloch-simulated signal', fontsize=12.5, fontweight='bold', color=INK,
                 y=0.99)
    fig.text(0.5, 0.012, 'Each point is one tube (8 mm ROI). Signal divided by the same tube in gre_pd_ref '
             '(cancels receive-coil shading and proton density), then scaled so the nine tubes average 1;\n'
             'identical treatment for measurement and simulation. Simulation uses the flip angle measured in each '
             'tube (B1 map). B and G (the demo targets) in orange.\nrms deviation = rms of ln(measured / simulated) '
             'over the nine tubes. Scans run once show one set only. T1MES phantom, our 0.55 T scanner.', ha='center', va='bottom', fontsize=8,
             color=INK2, linespacing=1.5)
    fig.subplots_adjust(left=0.06, right=0.98, top=0.88, bottom=0.135, wspace=0.28, hspace=0.32)
    fig.savefig(os.path.join(pc.RESULTS_DIR, 'all_tubes.png'), dpi=200, facecolor='white'); plt.close(fig)


if __name__ == '__main__':
    main()
