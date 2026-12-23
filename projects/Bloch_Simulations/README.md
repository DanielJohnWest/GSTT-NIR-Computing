# Bloch simulations of GRE and TSE sequences

Bloch simulations of PyPulseq gradient-echo (GRE) and
turbo spin-echo (TSE) sequences on a digital T1MES phantom at 0.55 T, alongside
textbook analytical solutions for the same sequences and phantom, optimisers that find
the sequence parameters giving the most contrast between two tissues, and scripts that
reconstruct the scanner's raw data and compare it with the simulations.

| File | What it is |
|---|---|
| `simulate_gre.py` | Simulation of the spoiled GRE sequence in `write_gre.py` |
| `simulate_tse.py` | Simulation of the TSE (CPMG) sequence in `write_tse.py` |
| `analytical_gre.py` | Analytical steady-state GRE signal of each tissue (Ernst equation) |
| `analytical_tse.py` | Analytical steady-state TSE echo train of each tissue (ideal CPMG) |
| `optimise_gre.py` | GRE flip angle, TR and TE for the most contrast between two tissues |
| `optimise_tse.py` | TSE echo train length, echo spacing and TR for the most contrast between two tissues |
| `write_gre.py`, `write_tse.py` | PyPulseq's example sequences, slightly modified (see below) |
| `seq15to14.py` | Converts a Pulseq v1.5 `.seq` file to v1.4.2, for interpreters that only read v1.4 |
| `analysis/` | Raw-data reconstruction of the Pulseq scans and comparison with the simulations |
| `LICENSE-pypulseq` | PyPulseq's MIT licence, which covers the two PyPulseq-derived files |

## Requirements

Python 3.10 or later, then, from this folder:

```bash
pip install -r requirements.txt
```

You do not need the PyPulseq repository. `write_gre.py` and `write_tse.py` come from
PyPulseq's `examples/scripts` (GitHub commit a8cb2a8, 29 Oct 2026, MIT licence in
`LICENSE-pypulseq`); they are not part of the pip package. They have been changed as follows:

- Both take an `n_dummy` argument: the number of dummy TRs (same RF and gradients, no phase
  encoding, no ADC) played before acquisition, so the magnetisation is in steady state.
  Defaults: 0 for GRE, and 1 for TSE (PyPulseq's TSE example already plays one dummy
  excitation).
- System limits are set for our 0.55 T scanner (25 mT/m, 40 T/m/s), with timings lengthened
  to fit them: the GRE readout prephaser and slice rephaser last 1.4 ms (1 ms in PyPulseq),
  and the TSE gradient rise time is 600 us (250 us). The TSE RF pulses start after the RF
  dead time.
- `write_tse.py`: the RF and ADC dead times, RF ringdown time and gradient raster time are
  plain variables (same values) rather than read back from the system settings.
- `write_gre.py`: when run, it writes a `.seq` file for each `main(...)` call at the bottom of
  the script (the standard sequence and any others added there).

All scripts were checked with the PyPI release pypulseq 1.5.0.post1.

## Running

Run any of the scripts from this folder (or in PyCharm):

```bash
python simulate_gre.py
python simulate_tse.py
python analytical_gre.py
python analytical_tse.py
python optimise_gre.py
python optimise_tse.py
```

Sequence parameters (`SEQ_PARAMS`) and the phantom (`TISSUES`) are set at the top of each
simulation script; the analytical and optimisation scripts use the same ones. You can also
call `simulate(seq_params, tissues, n_dummy)` from your own code. Each simulation run plots
the PD, T1 and T2 maps, k-space and the image, and returns the image, k-space and the
simulated signal of each tissue.

Dummy scans can be set in two ways. Use one or the other, not both:

- `n_dummy` in `SEQ_PARAMS`: passed to `write_gre`/`write_tse`, so the dummies are part of the
  sequence and of any `.seq` file written. This is the one to use for a sequence you will run.
- `N_DUMMY` in the simulation scripts: extra dummy TRs in the simulation only, a quick way
  to try different numbers without changing the sequence.

Typical run times at 64 x 64: about 20 s for the GRE simulation and 60 s for TSE; about
1 min for each optimiser with its Bloch check, and a few seconds without it. The analytical
scripts are instant.

### Contrast Examples

- **GRE:** T1 weighting through flip angle and TR, T2* weighting through TE. Short-TR
  settings need a few hundred dummy TRs to reach steady state before acquisition;
  `optimise_gre.py` reports how many.
- **TSE:** `n_echo=1` gives a conventional spin echo. Short TR and short TE give T1
  weighting, long TR and short TE PD weighting, long TR and long (effective) TE T2
  weighting. The effective TE is printed after each run.

## Optimising Contrast

`optimise_gre.py` and `optimise_tse.py` find the sequence parameters that give the most
contrast between two tissues (`TISSUE_A`, `TISSUE_B`; a tube letter is enough), in three steps:

1. **Limits.** The shortest TE, echo spacing and TR the sequence can play are found by
   building it with `write_gre`/`write_tse`; upper limits are set at the top of each script
   (GRE: flip angle up to 90 degrees, TE up to 40 ms, TR up to 1 s; TSE: echo train length
   from `ECHO_TRAINS`, each dividing `n_y`, echo spacing up to 30 ms, TR up to 4 s). The
   refocusing flip angle is fixed at 180 degrees.
2. **Search.** The steady-state signals come from the analytical models (Ernst equation for
   GRE; ideal CPMG at the effective echo, n_echo/2, for TSE), which are fast enough to
   evaluate on a fine grid. `METRIC` sets what is maximised:
   - `'contrast'`: S_a - S_b (signed), so tissue A is made as much brighter than tissue B as
     possible; swapping the two gives the reverse contrast.
   - `'efficiency'`: |S_a - S_b| per square root of time (sqrt(TR) for GRE, sqrt(TR / n_echo)
     for TSE, i.e. per k-space line), the contrast for a fixed scan time. This is the more
     useful measure for a real protocol. It ignores the dummy period, which matters for
     short-TR GRE settings but hardly at all for TSE.
3. **Bloch Check** (`BLOCH_CHECK = True`). The full simulation plays the sequence from full
   relaxation to well past steady state, and reports the steady-state contrast of the real
   sequence (with the slice profile, RF spoiling and stimulated echoes that the analytical
   models ignore), the contrast with no dummies, and the number of dummy TRs needed for the
   first acquired line to be within 1% of steady state.

Each run prints the `main(...)` call to paste into `write_gre.py`/`write_tse.py` to write the
optimised sequence, and plots a contrast map (red: tissue A brighter, blue: tissue B
brighter, dashed line where they swap) and the approach to steady state. To simulate the
optimised sequence, put the same values, including `n_dummy`, in `SEQ_PARAMS`.

## What is Modelled?

- Every RF pulse is integrated on its raster together with the slice-select gradient, so
  the real slice profile is included. RF phase cycling, spoilers and crushers act exactly as
  in the sequence.
- T1, T2 and T2* relaxation. T2* is T2 plus a reversible part (T2'), modelled as a
  Lorentzian spread of off-resonance, so gradient echoes decay with T2* and spin echoes
  refocus to T2.
- To keep it fast, each tissue is simulated once through the slice and the spatial encoding
  is applied afterwards. This is exact for spoiled GRE and for CPMG echo trains; both scripts
  warn if a modified sequence breaks the conditions. Against a pixel-by-pixel simulation the
  TSE image error was below 1%.
- Not modelled: B1 errors, diffusion, flow and noise. Relaxation during an RF pulse is
  applied after it. One slice is simulated.

## Analytical Solutions

`analytical_gre.py` and `analytical_tse.py` use the same `SEQ_PARAMS` and `TISSUES` as the
simulations and give the textbook steady-state signals, in units of PD:

- **GRE:** the Ernst equation, S = PD sin(a) (1 - E1) / (1 - cos(a) E1) exp(-TE/T2*), with
  E1 = exp(-TR/T1). One value per tissue.
- **TSE:** an ideal CPMG train. The 90 degree pulse saturates Mz, each instantaneous 180
  degree pulse inverts it, and T1 recovery runs in between and until the next TR; echo n is
  that steady-state Mz times exp(-n ESP/T2). One value per echo per tissue. With
  `n_echo=1` this is the classic spin-echo formula.

Both print a table and plot the nine tubes, and `steady_state()` returns the values. They
assume a single isochromat, instantaneous pulses with the nominal flip angles (no slice
profile), perfect spoiling and steady state, which the simulations do not.

## Phantom

T1MES phantom (Captur et al., J Cardiovasc Magn Reson 2016;18:58): nine tubes in a gel matrix,
with relaxation times measured on our 0.55 T scanner:

- T1: inversion-recovery spin echo (TR 7.5 s, 8 TIs from 25 to 3500 ms), fitted with an
  inversion-efficiency term.
- T2: single-echo spin echo (TR 6 s, 8 TEs from 15 to 300 ms). A TR of 6 s is needed: with
  TR 2 s, the longest-T1 tube (B, T1 1.4 s) recovers less at long TE and its T2 is
  underestimated by about 5%.
- T2*: multi-echo gradient echo; T2* = T2 within the measurement accuracy in every tube, so
  the simulations set T2* = T2.

The geometry (bottle, tube size and spacing) was measured from scans of the phantom; proton
density is not published and is set to 1. Details are in the comments above `TISSUES` in each
script. Repeat measurements on different days agreed to about 2%.

## Converting to Pulseq v1.4

Some scanner interpreters only read Pulseq v1.4 files, while PyPulseq 1.5 writes v1.5:

```bash
python seq15to14.py gre_pypulseq.seq            # writes gre_pypulseq_v14.seq
```

Only the file format changes; the sequence is identical. The script refuses to convert a file
that uses a v1.5-only feature.

## Comparing with Scanner Data (`analysis/`)

Scripts to reconstruct the Pulseq scans from the Siemens raw data (`.dat`) and compare them
with the simulations. They need the same packages as the rest of this folder.

A session folder holds the raw data (`meas_MID*_<seqname>.dat`, named after the `.seq` files),
the `.seq` files that were run in `seqs_v14/`, and, for the full analysis, the product scans
(DICOM) in `imgs/`, including a B1 map (`tfl_b1map`) and, for `extra_checks.py`, a multi-echo
GRE (`gre_tr100_12echoes`). Point the scripts at it with `PQ_SESSION`; outputs go to
`<session>/analysis/`:

```bash
cd analysis
export PQ_SESSION=/path/to/session

# quick look (e.g. in a teaching session; no B1 map needed)
python recon_pulseq.py
python make_figure.py --quick

# full analysis
python recon_pulseq.py
python compare_contrast.py
python make_figure.py
python extra_checks.py          # optional checks
```

| File | What it does |
|---|---|
| `recon_pulseq.py` | Reconstructs each scan: k-space line order from the `.seq` file, noise prewhitening, 2D FFT, root-sum-of-squares coil combination |
| `compare_contrast.py` | Simulates each `.seq` file (corrected for the flip angle measured in each tube with the B1 map) and compares the measured and simulated contrast: B/G ratio of each demo relative to a PD-weighted reference scan, and all nine tubes |
| `make_figure.py` | Measured images above their simulations, with and without receive-coil shading correction; `--quick` uses nominal flip angles and whichever scans were reconstructed |
| `extra_checks.py` | Scanner settings and timing from the raw-data headers, repeatability and SNR between two sets, T2* against the reference T2, B1 per tube |
| `twix_read.py`, `pq_common.py` | Raw-data reader and shared settings (`SEQ_SETTINGS`: the parameters each `.seq` was written with; add an entry for any new sequence) |

Simulations are cached in `<session>/analysis/results/sim_cache` and re-run automatically if
`TISSUES` changes. The simulation scripts are taken from the folder above `analysis/`, or from
`PQ_BLOCH_SIMS` if set.

In our tests, the four contrast demos agreed with the simulations to within 2-5% (contrast ratio
relative to the reference scan, with the B1 correction); the remaining differences are
consistent with the accuracy of the relaxation times, day-to-day variation of about 2%, and
magnetisation transfer in the gel, which is not modelled.
