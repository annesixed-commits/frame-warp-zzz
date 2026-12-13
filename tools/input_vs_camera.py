# input_vs_camera.py <probe run folder> <input log folder> - 2026-12-13 (README.md, the
# premise test). One job: say how ZZZ's camera turn follows the mouse, from one capture's constants.csv and the
# elevated input_log.py's mouse.csv (same QPC clock):
#   1. the delay: for which shift L does "mouse counts in (t[i-1]-L, t[i]-L]" best explain the yaw step of frame i
#      (t = the time slSetConstants was called for the frame)
#   2. the gain: radians per mouse count, yaw from dx and pitch from dy
#   3. the shape: the yaw step of frame i regressed on the counts of the last 8 frame intervals at that shift.
#      One weight near 1 and the rest near 0 = the camera follows the mouse at once (a warp can use raw mouse);
#      weights spread over several frames = the game smooths the camera (a warp must copy that smoothing).
#   4. R2 per 10 s stretch: where the mouse steers the camera at all (fights with an auto camera read low).
# Read only. Standard library only.
import bisect, csv, math, os, sys

TAPS = 8


def solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            return None
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    return [M[i][n] / M[i][i] for i in range(n)]


def fit(X, y):
    n = len(X[0])
    A = [[sum(r[j] * r[k] for r in X) for k in range(n)] for j in range(n)]
    b = [sum(r[j] * v for r, v in zip(X, y)) for j in range(n)]
    w = solve(A, b)
    if w is None:
        return None, float('nan')
    ss = sum(v * v for v in y)
    res = sum((v - sum(wj * rj for wj, rj in zip(w, r))) ** 2 for r, v in zip(X, y))
    return w, 1 - res / ss if ss > 0 else float('nan')


def main():
    if len(sys.argv) != 3:
        print('usage: input_vs_camera.py <probe run folder> <input log folder>')
        sys.exit(2)
    mt, cx, cy = [], [0], [0]
    with open(os.path.join(sys.argv[2], 'mouse.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            if r['flags'] != '0':
                continue
            mt.append(int(r['qpc_us']))
            cx.append(cx[-1] + int(r['dx']))
            cy.append(cy[-1] + int(r['dy']))

    def counts(cum, t0, t1):         # mouse counts with t0 < stamp <= t1
        return cum[bisect.bisect_right(mt, t1)] - cum[bisect.bisect_right(mt, t0)]

    frames = []
    with open(os.path.join(sys.argv[1], 'constants.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            if r['struct_ok'] != '1':
                continue
            try:
                f = (float(r['cameraFwd_x']), float(r['cameraFwd_y']), float(r['cameraFwd_z']))
            except ValueError:
                continue
            frames.append((int(r['qpc_us']), r['viewport'], math.atan2(f[0], f[2]), math.asin(max(-1.0, min(1.0, f[1]))), r['reset']))
    print('frames %d, mouse packets %d (%.1f s .. %.1f s after the first frame)' % (
        len(frames), len(mt), (mt[0] - frames[0][0]) / 1e6, (mt[-1] - frames[0][0]) / 1e6))
    # runs of consecutive frames (same viewport, no reset, gaps under 50 ms, away from the poles)
    steps = []      # (index into frames, t_prev, t, dyaw, dpitch, run id)
    run = 0
    for i in range(1, len(frames)):
        a, b = frames[i - 1], frames[i]
        if a[1] != b[1] or b[4] == '1' or b[0] - a[0] > 50000 or abs(b[3]) > 1.3 or abs(a[3]) > 1.3:
            run += 1
            continue
        dy = (b[2] - a[2] + math.pi) % (2 * math.pi) - math.pi
        steps.append((i, a[0], b[0], dy, b[3] - a[3], run))
    # only steps that have TAPS predecessors in the same run
    usable = [k for k in range(TAPS, len(steps)) if steps[k][5] == steps[k - TAPS][5] and steps[k][0] - steps[k - TAPS][0] == TAPS]
    print('frame steps %d, usable (with %d steps of history) %d' % (len(steps), TAPS, len(usable)))

    # 1 + 2: one-tap fit at each shift
    print('\n1. delay scan (yaw step against dx in one frame interval, shifted back by L):')
    best = None
    for L in range(0, 121, 4):
        X = [[counts(cx, steps[k][1] - L * 1000, steps[k][2] - L * 1000)] for k in usable]
        y = [steps[k][3] for k in usable]
        w, r2 = fit(X, y)
        if w and (best is None or r2 > best[1]):
            best = (L, r2, w[0])
        if w and L % 8 == 0:
            print('   L = %3d ms: R2 %.3f, gain %+.6f rad per count' % (L, r2, w[0]))
    L = best[0]
    print('   best: L = %d ms, R2 %.3f, yaw gain %+.6f rad per count (%.4f deg; a full turn = %.0f counts)' % (
        L, best[1], best[2], math.degrees(best[2]), 2 * math.pi / abs(best[2]) if best[2] else 0))
    X = [[counts(cy, steps[k][1] - L * 1000, steps[k][2] - L * 1000)] for k in usable]
    w, r2 = fit(X, [steps[k][4] for k in usable])
    if w:
        print('   pitch at the same L: R2 %.3f, gain %+.6f rad per count' % (r2, w[0]))

    # 3: the shape
    print('\n3. shape: yaw step of frame i on the dx of the last %d frame intervals (shift L = %d ms), weights / the one-tap gain:' % (TAPS, L))
    X, y = [], []
    for k in usable:
        X.append([counts(cx, steps[k - j][1] - L * 1000, steps[k - j][2] - L * 1000) for j in range(TAPS)])
        y.append(steps[k][3])
    w, r2 = fit(X, y)
    if w:
        g = sum(w)
        print('   ' + ' | '.join('%d: %+.2f' % (j, wj / g if g else 0) for j, wj in enumerate(w)) + '   (0 = the newest interval)')
        print('   R2 %.3f with all %d (one tap alone: %.3f); summed gain %+.6f rad per count' % (r2, TAPS, best[1], g))
        acc = 0.0
        half = None
        for j, wj in enumerate(w):
            acc += wj / g
            if half is None and acc >= 0.5:
                half = j
        print('   half of the turn has arrived after %s frame interval(s) beyond the shift' % (half if half is not None else '?'))

    # 4: where the mouse steers
    print('\n4. per 10 s: frames, mouse counts |dx|, yaw turned (deg), R2 of the %d-tap fit there:' % TAPS)
    t0 = frames[0][0]
    by = {}
    for k, row, v in zip(usable, X, y):
        by.setdefault((steps[k][2] - t0) // 10_000_000, []).append((row, v))
    for b in sorted(by):
        rows = by[b]
        pred = [sum(wj * rj for wj, rj in zip(w, r)) for r, _ in rows]
        ss = sum(v * v for _, v in rows)
        res = sum((v - p) ** 2 for (_, v), p in zip(rows, pred))
        print('   %4d s: %4d frames, %6d counts, %7.1f deg, R2 %s' % (
            b * 10, len(rows), sum(abs(r[0]) for r, _ in rows), math.degrees(sum(abs(v) for _, v in rows)),
            '%.3f' % (1 - res / ss) if ss > 1e-9 else 'n/a'))


main()
