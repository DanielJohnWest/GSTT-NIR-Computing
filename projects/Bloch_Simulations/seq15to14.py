#!/usr/bin/env python3
"""Convert a Pulseq v1.5.x .seq file to v1.4.2 format, for interpreters that only read v1.4.

Usage:  python seq15to14.py input.seq [output.seq]     (default output: input_v14.seq)

Only the file format changes; the sequence (timings, RF, gradients, ADC) is unchanged.
Changes:
  [VERSION]   1.5.x -> 1.4.2
  [RF]        drop center, freqPPM, phasePPM and use  (v1.4: id amp mag phase time delay freq phase)
  [GRADIENTS] drop first and last                     (v1.4: id amp amp_shape time_shape delay)
  [ADC]       drop freqPPM, phasePPM and phase_id     (v1.4: id num dwell delay freq phase)
  [SIGNATURE] md5 recalculated for the new content
Refuses to convert if a v1.5-only feature is actually used (non-zero ppm offsets, an ADC phase
shape, an unknown section or extension), since v1.4 cannot represent it.

Checked: for the GRE and TSE sequences in this folder the output is byte-identical (signature included)
to the same sequence written directly with PyPulseq 1.4.2.
"""
import hashlib, re, sys
from pathlib import Path

KNOWN = {'VERSION', 'DEFINITIONS', 'BLOCKS', 'RF', 'GRADIENTS', 'TRAP', 'ADC', 'DELAYS',
         'EXTENSIONS', 'SHAPES', 'SIGNATURE'}
RF_HEADER = ['# Format of RF events:',
             '# id amplitude mag_id phase_id time_shape_id delay freq phase',
             '# ..        Hz   ....     ....          ....    us   Hz   rad']
GRAD_HEADER = ['# Format of arbitrary gradients:',
               '#   time_shape_id of 0 means default timing (stepping with grad_raster starting at 1/2 of grad_raster)',
               '# id amplitude amp_shape_id time_shape_id delay',
               '# ..      Hz/m       ..         ..          us']
ADC_HEADER = ['# Format of ADC events:',
              '# id num dwell delay freq phase',
              '# ..  ..    ns    us   Hz   rad']


def nonzero(x):
    return float(x) != 0.0


def drop_fields(line, drop):
    """Remove the fields with the given indices, keeping the original spacing of the rest."""
    parts = re.findall(r'\s+|\S+', line)
    out, k = [], -1
    for p in parts:
        if p.isspace():
            out.append(p)
            continue
        k += 1
        if k in drop:
            if out and out[-1].isspace():
                out.pop()  # remove the separator before the dropped field
            continue
        out.append(p)
    return ''.join(out)


def convert(text):
    idx = text.find('\n[SIGNATURE]')
    body_in = text if idx < 0 else text[:idx]
    out, comments, section = [], [], None
    for raw in body_in.split('\n'):
        line = raw.rstrip('\r')
        m = re.match(r'^\[(\w+)\]\s*$', line)
        if line.startswith('#'):
            comments.append(line)  # hold: may be the format header of the next section
            continue
        if m:
            section = m.group(1)
            if section not in KNOWN:
                raise ValueError(f'Section [{section}] does not exist in v1.4; cannot convert.')
            header = {'RF': RF_HEADER, 'GRADIENTS': GRAD_HEADER, 'ADC': ADC_HEADER}.get(section)
            out += header if header else comments
            comments = []
            out.append(line)
            continue
        out += comments
        comments = []
        if not line.strip():
            out.append(line)
            continue
        if section == 'EXTENSIONS' and line.startswith('extension'):
            name = line.split()[1]
            if name not in ('TRIGGERS', 'LABELSET', 'LABELINC'):
                raise ValueError(f'Extension {name} is not supported in v1.4; cannot convert.')
        if section == 'VERSION':
            if line.startswith('minor'):
                line = 'minor 4'
            elif line.startswith('revision'):
                line = 'revision 2'
        elif section == 'RF':
            f = line.split()
            if len(f) != 12:
                raise ValueError(f'Unexpected [RF] line (expected 12 fields in v1.5): {line}')
            if nonzero(f[7]) or nonzero(f[8]):
                raise ValueError(f'RF event {f[0]} uses a ppm offset (v1.5 only).')
            line = drop_fields(line, {5, 7, 8, 11})
        elif section == 'GRADIENTS':
            if len(line.split()) != 7:
                raise ValueError(f'Unexpected [GRADIENTS] line (expected 7 fields in v1.5): {line}')
            line = drop_fields(line, {2, 3})
        elif section == 'ADC':
            f = line.split()
            if len(f) != 9:
                raise ValueError(f'Unexpected [ADC] line (expected 9 fields in v1.5): {line}')
            if nonzero(f[4]) or nonzero(f[5]) or int(f[8]) != 0:
                raise ValueError(f'ADC event {f[0]} uses a ppm offset or phase shape (v1.5 only).')
            line = drop_fields(line, {4, 5, 8})
        out.append(line)
    body = '\n'.join(out + comments)
    md5 = hashlib.md5(body.encode('utf-8')).hexdigest()
    sig_block = ('\n[SIGNATURE]\n'
                 '# This is the hash of the Pulseq file, calculated right before the [SIGNATURE] section was added\n'
                 '# It can be reproduced/verified with md5sum if the file trimmed to the position right above [SIGNATURE]\n'
                 '# The new line character preceding [SIGNATURE] BELONGS to the signature (and needs to be stripped away for '
                 'recalculating/verification)\n'
                 f'Type md5\nHash {md5}\n')
    return body + sig_block


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(src.stem + '_v14.seq')
    text = src.read_text()
    if not re.search(r'\[VERSION\]\s*major 1\s*minor 5', text):
        sys.exit(f'{src} is not a Pulseq v1.5 file.')
    dst.write_text(convert(text))
    print(f'Wrote {dst}')


if __name__ == '__main__':
    main()
