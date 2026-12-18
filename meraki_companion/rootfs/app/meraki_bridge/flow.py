"""Cup-flow estimates from scale samples."""


def saved_cup_flow(samples, *, trailing=False):
    """Estimate cup flow with the same centered window as the saved-shot view."""
    segments = [[]]
    for row in samples:
        if segments[-1]:
            previous = segments[-1][-1]
            if not 0 < row[0] - previous[0] <= 0.85 or row[1] < previous[1] - 2:
                segments.append([])
        segments[-1].append(row)
    rates = []
    for segment in segments:
        left = right = 0
        for time, *_ in segment:
            while segment[left][0] < time - (5 if trailing else 2.5):
                left += 1
            while right < len(segment) and segment[right][0] <= time + (0 if trailing else 2.5):
                right += 1
            window = segment[left:right]
            if len(window) < 3 or window[-1][0] - window[0][0] < 2:
                rates.append(None)
                continue
            xs = [row[0] - time for row in window]
            ys = [row[1] for row in window]
            n = len(window)
            slope = (n * sum(x * y for x, y in zip(xs, ys)) - sum(xs) * sum(ys)) / (
                n * sum(x * x for x in xs) - sum(xs) ** 2
            )
            rates.append(max(0, slope) if slope >= -0.1 else None)
    return rates


def first_drip(samples, stop):
    """Build 145's sustained scale rise, with a measured near-zero baseline."""
    import math

    if len(samples) < 3 or stop is None:
        return None
    tare = samples[:3]
    if any(not all(math.isfinite(v) for v in row[:2]) for row in samples):
        return None
    if any(t < 0 or t > 1.5 or abs(w) > 0.300001 for t, w, *_ in tare):
        return None
    weights = sorted(row[1] for row in tare)
    if weights[-1] - weights[0] > 0.200001:
        return None
    baseline = weights[1]
    previous, previous_weight, candidate, sustained = 0, baseline, None, 0
    for t, w, *_ in samples:
        if t > stop:
            break
        if t < previous or t - previous > 0.85 or w < previous_weight - 2 or w - previous_weight > 10:
            return None
        if w - baseline >= 0.3 - 1e-8:
            if not sustained:
                candidate = t
            sustained += 1
            if sustained >= 2:
                return candidate if candidate > 0 else None
        else:
            sustained, candidate = 0, None
        previous, previous_weight = t, w
    return None
