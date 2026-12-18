"""Coordinator-owned TV quality settings, shared across compatible encoders."""
import hashlib
import json
import math

from encoders import HARDWARE


def series_key(media, profile, tune):
    if not tune or media['type'] != 'TV':
        return None
    # Use the library's series identity, not a worker-specific mount path.
    # Include the effective profile (including overrides) and sampling recipe.
    fields = ['6x30-v1', media['scope'], media['hdr'], dict(profile, rf=float(profile['rf']))]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def valid_rf(profile, rf):
    hardware = profile['encoder'] in HARDWARE
    return (type(rf) in (float, int) and 14 <= rf <= (46 if hardware else 34)
            and (rf if hardware else rf * 2) % 1 == 0)


def slope(first, second):
    """Estimate quality steps per doubling, rejecting implausible measurements."""
    if first and second and first['kbps'] > 0 and second['kbps'] > 0 and first['kbps'] != second['kbps']:
        value = (second['rf'] - first['rf']) / math.log2(first['kbps'] / second['kbps'])
        if 0.5 < value < 20:
            return value
    return None


def calibration(job):
    rf = job['rf']
    if not valid_rf(job['profile'], rf):
        raise ValueError('Invalid series quality')
    rounds = job['rounds']
    learned = slope(*rounds[-2:]) if len(rounds) >= 2 else None
    return dict(rf=rf, version=job['job'], slope=learned or 3)


def refine(entry, job, kbps):
    """Mirror engine.sh drift correction, once per generation of parallel jobs."""
    if not entry or entry['version'] != job.get('tuningVersion') or 'audioBudget' not in job or kbps <= 0:
        return
    p = job['profile']
    audio = job['audioBudget'] if job['highTier'] else 0
    low, high = p['min'] + audio, p['max'] + audio
    if low * 85 // 100 <= kbps <= high * 115 // 100:
        return
    measurement = dict(rf=entry['rf'], kbps=kbps)
    factor = slope(entry.get('previous'), measurement) or entry['slope']
    delta = 0.7 * factor * math.log2(kbps / ((low + high) // 2))
    hardware = p['encoder'] in HARDWARE
    step = 1 if hardware else 0.5
    value = entry['rf'] + max(-2.5, min(2.5, delta))
    rf = max(14, min(46 if hardware else 34, int(value / step + 0.5) * step))
    if rf != entry['rf']:
        # Other encodes started at the old quality must not compound this change.
        entry.update(rf=rf, version=job['job'] + '-corrected', previous=measurement, slope=factor)
        return rf
