"""
Bloch simulation of write_tse.py sequence (turbo spin echo, CPMG echo train).

  1. Bloch simulation: for each tissue, isochromats spread through the slice (z) are
     played through every block. Each RF pulse is integrated at its raster together
     with the slice-select gradient (so the real slice profile is included); between
     events the spins precess under the exact gradient moments and off-resonance and
     relax with T1/T2. RF phase cycling and spoilers act exactly as in the sequence.
  2. Spatial encoding: the z-summed signal of each tissue is spread over that tissue's
     pixels with exp(-i 2 pi k.r), using k(t) from seq.calculate_kspace(), and the
     image is reconstructed with an FFT.

  Step 2 is exact for echoes that refocus like the primary spin echo. In a CPMG train
  (readout moment between refocusing pulses = 2 x the moment before the first one, phase
  encoding rewound after every echo) all spin and stimulated echoes coincide, so this holds;
  other echo pathways are dephased by the crushers. The script checks the CPMG condition.
  Lines are acquired out of k-space order, so they are sorted by ky before the FFT.

T2* is modelled as T2 plus a reversible part T2' (1/T2* = 1/T2 + 1/T2'): each tissue's
isochromats get a Lorentzian spread of off-resonance, which a spin echo would refocus.
Not modelled: B1 errors, diffusion, flow, noise. Relaxation during an RF pulse is applied after it.
RF pulses stored as a few time points (e.g. block pulses) are resampled onto RF_RASTER.
"""

from typing import Any

import numpy as np
import matplotlib.pyplot as plt
from pypulseq.Sequence.sequence import Sequence  # the class (pypulseq.Sequence is also a folder)
from scipy.spatial.transform import Rotation

from write_tse import main as build_tse

# --------------------------------------------------------------------------
# Sequence parameters (passed straight to write_tse.main)
# --------------------------------------------------------------------------
SEQ_PARAMS: dict[str, Any] = dict(
    fov=256e-3,  # m, or (fov_x, fov_y)
    n_x=64,  # readout samples
    n_y=64,  # phase-encode lines (a multiple of n_echo)
    n_echo=16,  # echo train length; n_echo=1 gives a conventional spin echo (one line per TR)
    n_slices=1,  # this simulation models one slice
    rf_flip_deg=180,  # refocusing flip angle (an int, as write_tse expects)
    slice_thickness=5e-3,  # m
    te=12e-3,  # s, echo spacing (= TE of the first echo)
    tr=2000e-3,  # s
    n_dummy=1,  # dummy TRs in the sequence (write_tse; 1 = PyPulseq original)
)

# Dummy TRs added in the simulation only (the sequence and .seq file are unchanged): a quick
# way to try different numbers. Use this or n_dummy in SEQ_PARAMS, not both.
N_DUMMY = 0

# --------------------------------------------------------------------------
# TISSUES: T1, T2, T2s (= T2*) in s, proton density, off-resonance df (Hz), and an ellipse
# (centre x, centre y, radius x, radius y) in metres. T2s must not exceed T2 (T2s = T2: no T2').
#
# T1MES phantom (Captur et al., JCMR 2016;18:58), at 0.55 T:
# - Tubes A-I in the 3 x 3 layout of Fig. 4A viewed from the feet end (I at top left of the image).
# - Measured on our 0.55 T scanner, 18 Dec 2026, phantom at ~20 degC, single 10 mm transverse slice
#   through the middle of the tubes:
#   - T1: inversion-recovery spin echo, TR 7.5 s, TE 15 ms, 8 TIs (25-3500 ms); fit with a fitted
#     inversion efficiency, c*|1 - (1+k)exp(-TI/T1) + k exp(-TR/T1)|.
#   - T2: measured 22 Dec 2026 (phantom ~21 degC, same slice): single-echo spin echo, TR 6 s (long
#     enough that incomplete T1 recovery is negligible), 8 TEs (15-300 ms), no stimulated echoes;
#     exponential fit with a constant offset, on echoes above 3x the noise.
#     The 18 Dec TR 2 s series underestimated B's T2 (TR short for its T1 of 1.4 s).
#   - T2*: multi-echo gradient echo (3 mm slice, 12 echoes, 4.55-70.55 ms) gave T2* = T2 within the
#     fit uncertainty in every tube (T2' negligible), so T2s = T2.
# - Gel matrix: T1 confirmed (~770 ms). T2 is less certain (~110-160 ms across our fits) as the gel
#   strips are narrow; kept at 150 ms. T2s = T2 as for the tubes.
# - PD is not published; set to 1. All tubes are on resonance (df = 0).
# - Geometry measured from 1.5 T scans of the phantom:
#   bottle 119.7 x 122.0 mm (x by y) with rounded corners (superellipse
#   power 5.2), tubes 28.0 mm across on a 35.0 mm grid centred in the bottle, not rotated.
# --------------------------------------------------------------------------
TISSUES = {
    'gel matrix':                dict(T1=0.772, T2=0.1500, T2s=0.1500, PD=1.0, df=0.0, ellipse=(0.000, 0.000, 0.0599, 0.0610), power=5.2),
    'I: med. post-GBCA myo':     dict(T1=0.444, T2=0.0422, T2s=0.0422, PD=1.0, df=0.0, ellipse=(-0.035, 0.035, 0.014, 0.014)),
    'F: med. native myo':        dict(T1=0.908, T2=0.0466, T2s=0.0466, PD=1.0, df=0.0, ellipse=(0.000, 0.035, 0.014, 0.014)),
    'C: long post-GBCA blood':   dict(T1=0.485, T2=0.2026, T2s=0.2026, PD=1.0, df=0.0, ellipse=(0.035, 0.035, 0.014, 0.014)),
    'H: long post-GBCA myo':     dict(T1=0.594, T2=0.0436, T2s=0.0436, PD=1.0, df=0.0, ellipse=(-0.035, 0.000, 0.014, 0.014)),
    'E: long native myo':        dict(T1=1.167, T2=0.0471, T2s=0.0471, PD=1.0, df=0.0, ellipse=(0.000, 0.000, 0.014, 0.014)),
    'B: native blood':           dict(T1=1.398, T2=0.2374, T2s=0.2374, PD=1.0, df=0.0, ellipse=(0.035, 0.000, 0.014, 0.014)),
    'G: short post-GBCA myo':    dict(T1=0.317, T2=0.0406, T2s=0.0406, PD=1.0, df=0.0, ellipse=(-0.035, -0.035, 0.014, 0.014)),
    'D: short native myo':       dict(T1=0.772, T2=0.0459, T2s=0.0459, PD=1.0, df=0.0, ellipse=(0.000, -0.035, 0.014, 0.014)),
    'A: short post-GBCA blood':  dict(T1=0.271, T2=0.1635, T2s=0.1635, PD=1.0, df=0.0, ellipse=(0.035, -0.035, 0.014, 0.014)),
}

# Isochromats per cycle of the largest crusher/spoiler twist through the slice. Higher = more
# echo pathways resolved without aliasing (matters most for long T2, e.g. blood) but slower.
ISO_PER_CYCLE = 256
SLICE_EXTENT = 1.5  # simulate z within +/- SLICE_EXTENT * slice thickness (sinc side lobes)
RF_RASTER = 1e-6  # s; integration step for RF shapes stored as a few time points (Pulseq default raster)

# --------------------------------------------------------------------------
# PHANTOM
# --------------------------------------------------------------------------
def make_phantom(fov, n_x, n_y, tissues):
    """Pixel coordinates (m) and a tissue label map (-1 = background)."""
    fov_x, fov_y = (fov, fov) if np.isscalar(fov) else fov
    X, Y = np.meshgrid((np.arange(n_x) - n_x / 2) * fov_x / n_x,
                       (np.arange(n_y) - n_y / 2) * fov_y / n_y)  # rows = y, cols = x
    label = np.full((n_y, n_x), -1)
    for i, t in enumerate(tissues.values()):
        cx, cy, rx, ry = t['ellipse']
        n = t.get('power', 2)  # 2 = ellipse; larger = rectangle with rounded corners
        label[np.abs((X - cx) / rx) ** n + np.abs((Y - cy) / ry) ** n <= 1] = i
    return X, Y, label

def tissue_map(tissues, label, key):
    """Image of one tissue property (NaN in the background), for display."""
    return np.array([t[key] for t in tissues.values()] + [np.nan])[label]

# --------------------------------------------------------------------------
# GRADIENTS (Pulseq units: Hz/m, moments in 1/m)
# --------------------------------------------------------------------------
def breakpoints(g):
    """Piecewise-linear (times, amplitudes) of a gradient within its block; a flat zero if absent."""
    if g is None:
        return np.array([0.0, 1.0]), np.zeros(2)
    if g.type == 'trap':
        t = g.delay + np.cumsum([0, g.rise_time, g.flat_time, g.fall_time])
        return t, np.array([0, g.amplitude, g.amplitude, 0])
    # Extended trapezoids and arbitrary waveforms; arbitrary ones are sampled at raster
    # centres, so add their start and end values (first/last) at the shape's edges.
    t, a = g.delay + np.asarray(g.tt, float), np.asarray(g.waveform, float)
    if t[0] > g.delay:
        t, a = np.r_[g.delay, t], np.r_[g.first, a]
    if t[-1] < g.delay + g.shape_dur:
        t, a = np.r_[t, g.delay + g.shape_dur], np.r_[a, g.last]
    return t, a

def moment(bp, t_end: float) -> float:
    """Gradient area from the block start to t_end."""
    t, a = bp
    t_end = min(t_end, float(t[-1]))
    if t_end <= t[0]:
        return 0.0
    tt = np.r_[t[t < t_end], t_end]
    aa = np.interp(tt, t, a)
    return float(np.sum(0.5 * (aa[:-1] + aa[1:]) * np.diff(tt)))

def rf_samples(rf) -> tuple[np.ndarray, np.ndarray]:
    """RF sample times (s, from the pulse delay) and complex B1 (Hz) on a uniform raster.
    Shapes stored as a few time points (e.g. block pulses: start and end only) are piecewise
    linear in Pulseq, so they are interpolated onto RF_RASTER."""
    t, s = np.asarray(rf.t, float), rf.signal
    if t.size < 2 or not np.allclose(np.diff(t), RF_RASTER):
        n = max(2, int(round((t[-1] - t[0]) / RF_RASTER)))
        tn = t[0] + (np.arange(n) + 0.5) * (t[-1] - t[0]) / n
        s = np.asarray(np.interp(tn, t, np.real(s)) + 1j * np.interp(tn, t, np.imag(s)))
        t = tn
    return t, np.asarray(s)

def is_excitation(b):
    return b.rf is not None and getattr(b.rf, 'use', 'excitation') != 'refocusing'

# --------------------------------------------------------------------------
# Sequence bookkeeping.
# --------------------------------------------------------------------------
def play_list(seq: Sequence, n_dummy=0):
    """[(block, is_dummy, rf_phase)]; dummies repeat the first TR without the ADC."""
    blocks = [seq.get_block(i) for i in seq.block_events]
    played = [(b, False, b.rf.phase_offset if b.rf else None) for b in blocks]
    if not n_dummy:
        return played
    rf_idx = [i for i, b in enumerate(blocks) if is_excitation(b)]  # TR = excitation to excitation
    first_tr = blocks[rf_idx[0]:rf_idx[1]]
    # Extend the quadratic RF-spoiling schedule backwards: phase(n) = p0 + c1 n + c2 n(n+1)/2
    p0, p1, p2 = (blocks[i].rf.phase_offset for i in rf_idx[:3])
    c2 = p2 - 2 * p1 + p0
    c1 = p1 - p0 - c2
    # Every pulse of a dummy TR is shifted by the same phase as its excitation, so the
    # refocusing pulses keep their own phase relative to it (CPMG).
    dummies = [(b, True, b.rf.phase_offset + c1 * n + c2 * n * (n + 1) / 2 if b.rf else None)
               for n in range(-n_dummy, 0) for b in first_tr]
    return dummies + played

def dephasing_moment(seq: Sequence):
    """Largest net z-moment between consecutive RF pulses (sets the z spacing of isochromats);
    warns if the echo train breaks the CPMG condition that the encoding step relies on."""
    m, exc = [], []
    for i in seq.block_events:
        b = seq.get_block(i)
        if b.rf is not None:
            m.append(np.zeros(3))
            exc.append(is_excitation(b))
        if m:
            m[-1] += [moment(breakpoints(g), np.inf) for g in (b.gx, b.gy, b.gz)]
    m, exc = np.array(m, dtype=float), np.array(exc)
    to_ref = np.r_[~exc[1:], False]  # intervals that end with a refocusing pulse
    ref, first = m[to_ref & ~exc, :2], m[to_ref & exc, :2]  # x, y moments
    tol = 0.1  # 1/m
    if len(ref) and not (np.allclose(ref, ref[0], atol=tol) and np.allclose(ref[:, 1], 0, atol=tol)
                         and np.allclose(2 * first, ref[0], atol=tol)):
        print('WARNING: the echo train does not meet the CPMG condition, '
              'so the tissue-level encoding used here may be inaccurate.')
    return float(np.max(np.abs(m[:, 2])))

def quaternion_product(a, b):
    """a * b for quaternions stored as (w, x, y, z) along axis 0: rotation b, then a."""
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
                     w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
                     w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                     w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2])

# --------------------------------------------------------------------------
# BLOCH SIMULATION (tissue, z)
# --------------------------------------------------------------------------
class BlochSim:
    def __init__(self, tissues, slice_thickness, net_gz):
        self.T1, self.T2, self.df = (np.array([t[k] for t in tissues])[:, None] for k in ('T1', 'T2', 'df'))
        # Space z so the spoiler advances the phase by 2*pi/ISO_PER_CYCLE per isochromat.
        self.dz = 1 / (net_gz * ISO_PER_CYCLE) if net_gz * slice_thickness >= 1 else slice_thickness / 200
        n_half = int(np.ceil(SLICE_EXTENT * slice_thickness / self.dz))
        self.z = ((np.arange(-n_half, n_half) + 0.5) * self.dz)[None, :]
        # T2': Lorentzian spread of off-resonance (half-width 1/(2 pi T2')) across each tissue's
        # isochromats, so their sum decays as exp(-t/T2') on top of T2. Quantiles follow a golden
        # ratio sequence, which spreads every frequency band evenly over the spoiler's z cycle.
        r2p = np.array([1 / t.get('T2s', t['T2']) - 1 / t['T2'] for t in tissues])[:, None]  # 1/T2'
        u = (np.arange(self.z.size) * 0.6180339887498949 + 0.5 / self.z.size) % 1.0
        self.df = self.df + r2p / (2 * np.pi) * np.tan(np.pi * (u - 0.5))
        self.mxy = np.zeros((len(tissues), self.z.size), complex)  # PD = 1 here (scaled later)
        self.mz = np.ones((len(tissues), self.z.size))
        self.rf_cache = {}
        print(f'{len(tissues)} tissues x {self.z.size} isochromats through the slice')

    def relax(self, dt):
        self.mxy *= np.exp(-dt / self.T2)
        self.mz = 1 + (self.mz - 1) * np.exp(-dt / self.T1)

    def precess(self, dt, gz_moment):
        if dt > 0:
            self.mxy *= np.exp(-2j * np.pi * (self.df * dt + gz_moment * self.z))
            self.relax(dt)

    def rf_matrix(self, rf, gz_bp):
        """3x3 rotation per (tissue, z) for this pulse with zero phase (cached)."""
        key = (rf.signal.tobytes(), rf.delay, rf.freq_offset, gz_bp[1].tobytes())
        if key not in self.rf_cache:
            t, sig = rf_samples(rf)
            dt = np.diff(t, append=2 * t[-1] - t[-2])
            b1 = 2 * np.pi * sig * np.exp(2j * np.pi * rf.freq_offset * t)  # rad/s
            gz = np.asarray(np.interp(rf.delay + t, *gz_bp, left=0, right=0))
            q = np.zeros((4, self.mz.size))  # Rotation as quaternions (w, x, y, z)
            q[0] = 1
            for k in range(t.size):
                w = 2 * np.pi * (self.z * gz[k] + self.df)  # rad/s, (tissue, z)
                r = -np.stack(np.broadcast_arrays(b1[k].real, b1[k].imag, w)).reshape(3, -1) * dt[k]
                angle = np.linalg.norm(r, axis=0)  # dM/dt = gamma M x B: rotate by -B dt
                step = np.vstack([np.cos(angle / 2), r * 0.5 * np.sinc(angle / (2 * np.pi))])
                q = quaternion_product(step, q)
            R = Rotation.from_quat(np.roll(q, -1, axis=0).T).as_matrix()  # (x, y, z, w)
            self.rf_cache[key] = R.reshape(self.mz.shape + (3, 3))
        return self.rf_cache[key]

    def apply_rf(self, rf, phase, gz_bp):
        R = self.rf_matrix(rf, gz_bp)
        m = self.mxy * np.exp(-1j * phase)  # Pulse with phase p = rotate frame by p.
        M = np.einsum('tzij,tzj->tzi', R, np.stack([m.real, m.imag, self.mz], -1))
        self.mxy = (M[..., 0] + 1j * M[..., 1]) * np.exp(1j * phase)
        self.mz = M[..., 2]

    def run(self, play):
        """Return the z-integrated signal at every ADC sample, shape (tissue, sample)."""
        signal = []
        for n, (b, dummy, rf_phase) in enumerate(play):
            gz = breakpoints(b.gz)
            if b.rf is not None and (b.gx is not None or b.gy is not None):
                raise NotImplementedError('x/y gradients during RF are not supported')
            t_now = 0.0

            def free_to(t):
                nonlocal t_now
                self.precess(t - t_now, moment(gz, t) - moment(gz, t_now))
                t_now = t

            if b.rf is not None:
                t_rf = rf_samples(b.rf)[0]
                free_to(b.rf.delay + t_rf[0])
                self.apply_rf(b.rf, rf_phase, gz)  # Includes gz and off-resonance in the pulse.
                t_end = b.rf.delay + 2 * t_rf[-1] - t_rf[-2]
                self.relax(t_end - t_now)
                t_now = t_end
            if b.adc is not None and not dummy:
                demod = np.exp(-1j * b.adc.phase_offset)
                for t_adc in b.adc.delay + (np.arange(b.adc.num_samples) + 0.5) * b.adc.dwell:
                    free_to(t_adc)
                    signal.append(self.mxy.sum(axis=1) * self.dz * demod)
            free_to(b.block_duration)
            if (n + 1) % 100 == 0 or n + 1 == len(play):
                print(f'\r  block {n + 1}/{len(play)}', end='', flush=True)
        print()
        return np.array(signal, dtype=complex).T

# --------------------------------------------------------------------------
# MAIN
# --------------------------------------------------------------------------
def simulate(seq_params=None, tissues=None, n_dummy=None, plot=True):
    p: dict[str, Any] = dict(SEQ_PARAMS if seq_params is None else seq_params)
    tissues = TISSUES if tissues is None else tissues
    n_dummy = N_DUMMY if n_dummy is None else n_dummy

    if p['n_slices'] != 1:
        raise ValueError('simulate_tse models a single slice: set n_slices=1')
    # write_tse's docstring says 'pypulseq.Sequence', which PyCharm reads as the folder, not the class.
    # noinspection PyTypeChecker
    seq: Sequence = build_tse(plot=False, write_seq=False, **p)
    X, Y, label = make_phantom(p['fov'], p['n_x'], p['n_y'], tissues)

    # 1. Bloch simulation of each tissue through the sequence.
    sim = BlochSim(list(tissues.values()), p['slice_thickness'], dephasing_moment(seq))
    tissue_signal = sim.run(play_list(seq, n_dummy)) / p['slice_thickness']  # units of PD

    # 2. Spatial encoding with the sequence's own k-space trajectory, then FFT.
    ktraj_adc, _, t_exc, _, t_adc = seq.calculate_kspace()
    kx, ky = ktraj_adc[:2]
    data = np.zeros(kx.size, complex)
    for i, t in enumerate(tissues.values()):
        sel = label == i
        enc = np.exp(-2j * np.pi * (np.outer(kx, X[sel]) + np.outer(ky, Y[sel]))).sum(axis=1)
        data += t['PD'] * tissue_signal[i] * enc
    lines = np.argsort(ky.reshape(-1, p['n_x'])[:, 0], kind='stable')  # sort lines by ky
    kspace = data.reshape(-1, p['n_x'])[lines]
    img = np.fft.fftshift(np.fft.ifft2(np.fft.ifftshift(kspace)))

    # Effective TE: time from the excitation to the echo that samples the centre of k-space.
    i0 = int(np.argmin(np.abs(kx) + np.abs(ky)))
    t_exc = np.asarray(t_exc)
    te_eff = float(t_adc[i0] - t_exc[t_exc <= t_adc[i0]].max())
    print(f'Effective TE {te_eff * 1e3:.0f} ms')

    if plot:
        plot_results(tissues, label, kspace, img)
    return img, kspace, tissue_signal

def plot_results(tissues, label, kspace, img):
    fig, ax = plt.subplots(1, 5, figsize=(18, 3.8))
    for a, (key, title) in zip(ax[:3], [('PD', 'PD'), ('T1', 'T1 (s)'), ('T2', 'T2 (s)')]):
        im = a.imshow(tissue_map(tissues, label, key), cmap='viridis', origin='lower')
        a.set_title(title)
        fig.colorbar(im, ax=a, shrink=0.8)
    ax[3].imshow(np.log10(np.abs(kspace) + 1e-3), cmap='gray', origin='lower')
    ax[3].set_title('|k-space| (log)')
    im = ax[4].imshow(np.abs(img), cmap='gray', origin='lower')
    fig.colorbar(im, ax=ax[4], shrink=0.8)
    for a in ax:
        a.set_xticks([])
        a.set_yticks([])
    fig.tight_layout()
    plt.show()

if __name__ == '__main__':
    simulate()