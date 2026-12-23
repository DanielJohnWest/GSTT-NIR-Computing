"""Minimal reader for Siemens VD/VE/XA raw data (.dat, multi-RAID), for the Pulseq scans.

read_twix(path) -> list of measurements; each is a dict:
    'prot'   : protocol name
    'hdr'    : dict of header text buffers (MeasYaps, Meas, Config, ...)
    'yaps'   : dict of MeasYaps (ASCCONV) entries, e.g. yaps['sTXSPEC.asNucleusInfo[0].flReferenceAmplitude']
    'scans'  : list of dicts with 'mask' (eval-info bits), 'line', 'echo', 'nsamp', 'nch', 'data' (nch x nsamp complex64),
               'time' (2.5 ms timestamp ticks), 'flags' (set of flag names)
Only the structures needed here are decoded; sync data is skipped.
"""
import re, struct
import numpy as np

FLAGS = {0: 'ACQEND', 1: 'RTFEEDBACK', 2: 'HPFEEDBACK', 5: 'SYNCDATA', 24: 'REFLECT', 25: 'NOISEADJSCAN',
         22: 'PATREFSCAN', 23: 'PATREFANDIMASCAN', 46: 'MDH_VOP'}


def _parse_yaps(txt):
    out = {}
    m = re.search(r'### ASCCONV BEGIN.*?###(.*?)### ASCCONV END ###', txt, re.S)
    body = m.group(1) if m else txt
    for line in body.splitlines():
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip(); v = v.split('#')[0].strip().strip('"')
        try:
            v = float(v) if re.match(r'^[-+0-9.eE]+$', v) and not v.startswith('0x') else int(v, 16) if v.startswith('0x') else v
        except ValueError:
            pass
        out[k] = v
    return out


def read_twix(path):
    b = open(path, 'rb').read()
    _, count = struct.unpack_from('<II', b, 0)
    meas = []
    for i in range(count):
        o = 8 + i * 152
        mid, fid, off, ln = struct.unpack_from('<IIQQ', b, o)
        prot = b[o + 88:o + 152].split(b'\0')[0].decode(errors='replace')
        hdr_len, nbuf = struct.unpack_from('<II', b, off)
        p, hdr = off + 8, {}
        for _ in range(nbuf):
            e = b.index(b'\0', p)
            name = b[p:e].decode()
            L = struct.unpack_from('<I', b, e + 1)[0]
            hdr[name] = b[e + 5:e + 5 + L].decode('latin-1')
            p = e + 5 + L
        scans, p, end = [], off + hdr_len, off + ln
        while p + 192 <= end:
            fl, = struct.unpack_from('<I', b, p)
            dma = fl & 0x1FFFFFF
            m1, m2 = struct.unpack_from('<II', b, p + 40)
            mask = m1 | (m2 << 32)
            if mask & 1:  # ACQEND
                break
            if mask & (1 << 5):  # SYNCDATA
                p += dma
                continue
            nsamp, nch = struct.unpack_from('<HH', b, p + 48)
            lc = struct.unpack_from('<14H', b, p + 52)
            t, = struct.unpack_from('<I', b, p + 12)
            q = p + 192
            data = np.empty((nch, nsamp), np.complex64)
            for c in range(nch):
                data[c] = np.frombuffer(b, np.complex64, nsamp, q + 32)
                q += 32 + 8 * nsamp
            scans.append(dict(mask=mask, line=lc[0], echo=lc[4], seg=lc[8], nsamp=nsamp, nch=nch, data=data, time=t,
                              flags={n for k, n in FLAGS.items() if mask >> k & 1}))
            p = q
        meas.append(dict(prot=prot, mid=mid, hdr=hdr, yaps=_parse_yaps(hdr.get('MeasYaps', '')), scans=scans))
    return meas
