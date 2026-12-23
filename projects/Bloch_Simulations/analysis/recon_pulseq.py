"""(1) Reconstruct the Pulseq scans from the Siemens raw data (.dat).

For each meas_MID*.dat in the session folder:
  - read the raw data and the noise-adjust scan (from the AdjCoilSens measurement in the same file);
  - get the k-space line of every readout from the .seq file that was run (seqs_v14), via
    pypulseq's calculate_kspace (needed for the TSE, whose echo trains fill k-space out of order);
  - noise-prewhiten the coils, place the lines, 2D inverse FFT, root-sum-of-squares coil combination.
Writes recon/<name>.npz (rss image, coil images, k-space, header values) and recon/recon_montage.png.

Needs numpy, scipy, matplotlib and pypulseq. Folders: see pq_common.py.
"""
import os
import numpy as np
import pypulseq as pp
import matplotlib.pyplot as plt
import pq_common as pc
from twix_read import read_twix

HDR_KEYS = {'ref_amp_V': 'sTXSPEC.asNucleusInfo[0].flReferenceAmplitude', 'f0_Hz': 'sTXSPEC.asNucleusInfo[0].lFrequency',
            'shim_x': 'sGRADSPEC.asGPAData[0].lOffsetX', 'shim_y': 'sGRADSPEC.asGPAData[0].lOffsetY',
            'shim_z': 'sGRADSPEC.asGPAData[0].lOffsetZ', 'pos_sag': 'sSliceArray.asSlice[0].sPosition.dSag',
            'pos_cor': 'sSliceArray.asSlice[0].sPosition.dCor', 'pos_tra': 'sSliceArray.asSlice[0].sPosition.dTra'}


def kspace_lines(seq_file):
    """Phase-encode line (0..ny-1) of each ADC, in acquisition order, from the sequence's own trajectory."""
    seq = pp.Sequence(); seq.read(seq_file)
    ktraj_adc = seq.calculate_kspace()[0]
    dk = 1 / seq.definitions['FOV'][1]
    ky = ktraj_adc[1]
    return ky, dk


def recon_one(dat_file, seq_file):
    meas = read_twix(dat_file)
    img_meas = meas[-1]
    data = np.array([s['data'] for s in img_meas['scans']])            # (n_adc, n_ch, n_samp)
    n_adc, n_ch, n_samp = data.shape
    ky, dk = kspace_lines(seq_file)
    ky = ky.reshape(n_adc, n_samp)[:, n_samp // 2] / dk                  # ky at the echo centre, in units of 1/FOV
    lines = np.round(ky).astype(int) + n_adc // 2
    assert sorted(lines) == list(range(n_adc)), 'every line must be acquired once'
    noise = [s['data'] for m in meas[:-1] for s in m['scans'] if 'NOISEADJSCAN' in s['flags']]
    W = np.eye(n_ch)
    if noise:
        noise = np.concatenate(noise, axis=1)
        W = np.linalg.inv(np.linalg.cholesky(np.cov(noise)))            # prewhitening: noise covariance -> identity
    k = np.zeros((n_ch, n_adc, n_samp), complex)
    k[:, lines, :] = np.transpose(data, (1, 0, 2))
    k = np.einsum('ij,jyx->iyx', W, k)
    coil = np.fft.fftshift(np.fft.ifft2(np.fft.ifftshift(k, axes=(1, 2)), axes=(1, 2)), axes=(1, 2)) * np.sqrt(n_adc * n_samp)
    rss = np.sqrt((np.abs(coil) ** 2).sum(0))
    y = img_meas['yaps']
    hdr = {k_: y.get(v) for k_, v in HDR_KEYS.items()}
    t = np.array([s['time'] for s in img_meas['scans']]) * 2.5e-3          # s (2.5 ms ticks)
    return dict(rss=rss, coil=coil, kspace=k, lines=lines, adc_times=t, n_noise_samples=0 if not len(noise) else noise.shape[1],
                prot=img_meas['prot'], **hdr)


def main():
    os.makedirs(pc.RECON_DIR, exist_ok=True)
    files = pc.dat_files()
    ncol = 6; nrow = max(1, -(-len(files) // ncol))
    fig, ax = plt.subplots(nrow, ncol, figsize=(20, 3.75 * nrow), squeeze=False); ax = ax.ravel()
    for i, ((name, which), f) in enumerate(sorted(files.items(), key=lambda kv: os.path.basename(kv[1]))):
        r = recon_one(f, os.path.join(pc.SEQ_DIR, name + '.seq'))
        out = os.path.join(pc.RECON_DIR, f'{name}_{which}.npz')
        np.savez_compressed(out, **{k: v for k, v in r.items() if k != 'kspace'}, kspace=r['kspace'].astype(np.complex64))
        print(f'{os.path.basename(f):45s} -> {os.path.basename(out):24s} ref {r["ref_amp_V"]:.3f} V, f0 {r["f0_Hz"]:.0f} Hz, '
              f'TR from timestamps {np.diff(r["adc_times"]).mean()*1e3:.1f} ms between readouts')
        ax[i].imshow(r['rss'], cmap='gray'); ax[i].set_title(f'{name} ({which})', fontsize=10); ax[i].axis('off')
    for a in ax[len(files):]:
        a.axis('off')
    fig.suptitle('Pulseq scans reconstructed from raw data (prewhitened RSS); scanner left-right is mirrored relative to the DICOMs')
    fig.tight_layout(); fig.savefig(os.path.join(pc.RECON_DIR, 'recon_montage.png'), dpi=110)
    print('saved', pc.RECON_DIR)


if __name__ == '__main__':
    main()
