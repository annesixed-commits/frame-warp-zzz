# warp_replay.py <fit run folder> <test run folder> [<input log folder of the test run>] - 2026-12-13
# (README.md, checks 2 + 3 before stage C). One job: replay a capture and score, in pixels,
# what a warp to a PREDICTED camera would show against the camera the game really drew h frames later.
#   fit run  : the turn predictor (next yaw / pitch step from the last two) and the orbit arm are fitted here
#   test run : scored here (another capture = the numbers are not flattered by the fit)
# Per frame i and lead h (1 and 2 frames):
#   no warp   : the picture stays at camera i
#   predicted : yaw / pitch stepped on by the fitted rule, eye = pivot (moving on at its last speed) + the orbit arm
#   + mouse   : (only with an input log) the same with the mouse counts known at present time added to the rule,
#               fitted on the first half of the test run's free-camera time and scored on the second half
# Error = how far a world point lands from where the true camera i+h shows it: the CHARACTER (the orbit pivot) and
# a FAR point (200 units ahead). Frames are grouped by what the camera does: steady turn, start, stop, reversal.
# RULE WRITTEN BEFORE THE RUN: over all turning frames, "predicted" must be under "no warp" at the median AND at
# the 90th percentile, at both points, for h = 1. Stops and reversals are printed as the cost (overshoot): there
# "no warp" is nearly perfect by itself, so the prediction can only lose; how much is the wobble to expect.
# Also printed: the frames a warp must pass through untouched (reset flag, viewport change, FOV change, gaps).
# Read only. Standard library only.
import bisect, csv, math, os, sys

WIDTH = 2560.0
FAR = 200.0


def solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-15:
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
    return solve(A, b)


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float('nan')


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def unit(a):
    n = math.sqrt(dot(a, a)) or 1.0
    return (a[0] / n, a[1] / n, a[2] / n)


def axes_of(yaw, pitch):            # no roll; the game's axes obey right x up = -fwd, so right = fwd x up_world
    fwd = (math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch))
    right = unit(cross(fwd, (0.0, 1.0, 0.0)))
    return right, cross(right, fwd), fwd


def load(folder):
    out = []
    with open(os.path.join(folder, 'constants.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            if r['struct_ok'] != '1':
                continue
            try:
                ax = tuple(tuple(float(r['camera%s_%s' % (n, c)]) for c in 'xyz') for n in ('Right', 'Up', 'Fwd'))
                pos = tuple(float(r['cameraPos_%s' % c]) for c in 'xyz')
                focal = float(r['cameraViewToClip_r0c0']) * WIDTH / 2
            except ValueError:
                continue
            f = ax[2]
            out.append({'t': int(r['qpc_us']), 'vp': r['viewport'], 'reset': r['reset'], 'ax': ax, 'pos': pos, 'focal': focal,
                        'yaw': math.atan2(f[0], f[2]), 'pitch': math.asin(max(-1.0, min(1.0, f[1])))})
    return out


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def chains(fr, need):
    """indices i with frames i-2 .. i+need all consecutive (same viewport, no reset, same FOV, gaps under 50 ms)"""
    ok = [False] * len(fr)
    for i in range(1, len(fr)):
        a, b = fr[i - 1], fr[i]
        ok[i] = (a['vp'] == b['vp'] and b['reset'] != '1' and b['t'] - a['t'] < 50000 and abs(a['focal'] - b['focal']) < 1e-3 * a['focal']
                 and abs(b['pitch']) < 1.3)
    return [i for i in range(2, len(fr) - need) if all(ok[i - 1:i + need + 1])], ok


ARM_PARAMS = [(0, 0), (1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (2, 2)]


def arm_offset(f_ax, s, x):
    a = (x[0], x[1] + x[2] * s + x[3] * s * s, x[4] + x[5] * s + x[6] * s * s)
    return tuple(f_ax[0][i] * a[0] + f_ax[1][i] * a[1] + f_ax[2][i] * a[2] for i in range(3))


def fit_arm(fr, idx):
    def basis(f, k):
        axis, power = ARM_PARAMS[k]
        return tuple(f['ax'][axis][i] * f['ax'][2][1] ** power for i in range(3))
    tri = [i for i in idx if math.degrees(math.acos(max(-1.0, min(1.0, dot(fr[i]['ax'][2], fr[i + 1]['ax'][2]))))) >= 0.3]
    used = tri
    x = None
    for rnd in range(4):
        X, y = [], []
        for i in used:
            a, b, c = fr[i - 1], fr[i], fr[i + 1]
            cols = [tuple(basis(c, k)[j] - 2 * basis(b, k)[j] + basis(a, k)[j] for j in range(3)) for k in range(7)]
            dd = tuple(c['pos'][j] - 2 * b['pos'][j] + a['pos'][j] for j in range(3))
            for j in range(3):
                X.append([col[j] for col in cols])
                y.append(dd[j])
        x = fit(X, y)
        res = []
        for i in tri:
            a, b, c = fr[i - 1], fr[i], fr[i + 1]
            o = [arm_offset(f['ax'], f['ax'][2][1], x) for f in (a, b, c)]
            v = tuple(c['pos'][j] - 2 * b['pos'][j] + a['pos'][j] - (o[2][j] - 2 * o[1][j] + o[0][j]) for j in range(3))
            res.append(math.sqrt(dot(v, v)))
        med = pct(res, 0.5)
        used = [i for i, r in zip(tri, res) if r <= 3 * max(med, 1e-6)]
    return x


def steps_of(fr, i):
    return (wrap(fr[i]['yaw'] - fr[i - 1]['yaw']), wrap(fr[i - 1]['yaw'] - fr[i - 2]['yaw']),
            fr[i]['pitch'] - fr[i - 1]['pitch'], fr[i - 1]['pitch'] - fr[i - 2]['pitch'])


def project(point, ax, pos, focal):
    v = sub(point, pos)
    z = dot(v, ax[2])
    if z < 0.05:
        return None
    return (dot(v, ax[0]) / z * focal, dot(v, ax[1]) / z * focal)


def score(fr, i, h, cam, x):
    """px error of the character and of a far point when the picture is shown with camera `cam` instead of frame i+h's"""
    t = fr[i + h]
    pivot = sub(t['pos'], arm_offset(t['ax'], t['ax'][2][1], x))
    far = add(t['pos'], mul(t['ax'][2], FAR))
    out = []
    for p in (pivot, far):
        a, b = project(p, t['ax'], t['pos'], t['focal']), project(p, cam[0], cam[1], t['focal'])
        out.append(math.hypot(a[0] - b[0], a[1] - b[1]) if a and b else None)
    return out


def predicted_cam(fr, i, h, wy, wp, x, extra=None):
    dy1, dy2, dp1, dp2 = steps_of(fr, i)
    yaw, pitch = fr[i]['yaw'], fr[i]['pitch']
    for k in range(h):
        ny = wy[0] * dy1 + wy[1] * dy2 + (extra[k] if extra else 0.0)
        npi = wp[0] * dp1 + wp[1] * dp2
        yaw, pitch = yaw + ny, max(-1.5, min(1.5, pitch + npi))
        dy1, dy2, dp1, dp2 = ny, dy1, npi, dp1
    ax = axes_of(yaw, pitch)
    piv_i = sub(fr[i]['pos'], arm_offset(fr[i]['ax'], fr[i]['ax'][2][1], x))
    piv_p = sub(fr[i - 1]['pos'], arm_offset(fr[i - 1]['ax'], fr[i - 1]['ax'][2][1], x))
    pivot = add(piv_i, mul(sub(piv_i, piv_p), h))
    return ax, add(pivot, arm_offset(ax, ax[2][1], x))


def kind(fr, i):
    w0 = math.degrees(math.acos(max(-1.0, min(1.0, dot(fr[i]['ax'][2], fr[i - 1]['ax'][2])))))
    w1 = math.degrees(math.acos(max(-1.0, min(1.0, dot(fr[i + 1]['ax'][2], fr[i]['ax'][2])))))
    dy0, dy1 = wrap(fr[i]['yaw'] - fr[i - 1]['yaw']), wrap(fr[i + 1]['yaw'] - fr[i]['yaw'])
    if w0 < 0.03 and w1 < 0.03:
        return 'still'
    if w0 < 0.1 and w1 >= 0.3:
        return 'start'
    if w0 >= 0.3 and w1 < 0.1:
        return 'stop'
    if w0 >= 0.3 and w1 >= 0.3 and dy0 * dy1 < 0 and abs(math.degrees(dy0)) >= 0.3 and abs(math.degrees(dy1)) >= 0.3:
        return 'reversal'
    if w0 >= 0.3 and w1 >= 0.3:
        return 'steady turn'
    return 'slow / other'


def table(title, rows):
    print(title)
    print('   %-14s %6s | %-31s | %-31s' % ('', 'frames', 'CHARACTER px: median / 90th pct', 'FAR POINT px: median / 90th pct'))
    for name, n, cols in rows:
        print('   %-14s %6d | %s' % (name, n, ' | '.join(cols)))


def main():
    if len(sys.argv) not in (3, 4):
        print('usage: warp_replay.py <fit run folder> <test run folder> [<input log folder>]')
        sys.exit(2)
    fit_fr = load(sys.argv[1])
    idx, _ = chains(fit_fr, 1)
    x = fit_arm(fit_fr, idx)
    print('fit run: %d frames; orbit arm: right %.3f | up %.3f %+.3f s %+.3f s^2 | fwd %.3f %+.3f s %+.3f s^2' % ((len(fit_fr),) + tuple(x)))
    turning = [i for i in idx if kind(fit_fr, i) not in ('still',)]
    wy = fit([[steps_of(fit_fr, i)[0], steps_of(fit_fr, i)[1]] for i in turning], [wrap(fit_fr[i + 1]['yaw'] - fit_fr[i]['yaw']) for i in turning])
    wp = fit([[steps_of(fit_fr, i)[2], steps_of(fit_fr, i)[3]] for i in turning], [fit_fr[i + 1]['pitch'] - fit_fr[i]['pitch'] for i in turning])
    print('turn rule from the fit run: next yaw step = %+.3f x last %+.3f x the one before; pitch: %+.3f, %+.3f' % (wy[0], wy[1], wp[0], wp[1]))

    fr = load(sys.argv[2])
    t0 = fr[0]['t']
    # roll check: do the logged axes equal the no-roll axes of their yaw / pitch?
    dev = sorted(math.degrees(math.acos(max(-1.0, min(1.0, dot(axes_of(f['yaw'], f['pitch'])[0], f['ax'][0]))))) for f in fr if abs(f['pitch']) < 1.3)
    print('\ntest run: %d frames; roll check (logged right axis against the no-roll one): median %.3f deg, 99th pct %.3f deg' % (len(fr), pct(dev, 0.5), pct(dev, 0.99)))
    _, ok = chains(fr, 2)
    print('frames a warp must pass through untouched: %d of %d (reset flag %d, viewport change %d, gap over 50 ms %d, FOV change %d)' % (
        sum(1 for i in range(1, len(fr)) if not ok[i]), len(fr), sum(1 for f in fr if f['reset'] == '1'),
        sum(1 for a, b in zip(fr, fr[1:]) if a['vp'] != b['vp']), sum(1 for a, b in zip(fr, fr[1:]) if b['t'] - a['t'] >= 50000),
        sum(1 for a, b in zip(fr, fr[1:]) if abs(a['focal'] - b['focal']) >= 1e-3 * a['focal'])))

    for h in (1, 2):
        idx, _ = chains(fr, h)
        groups = {}
        for i in idx:
            k = kind(fr, i)
            if k == 'still':
                continue
            nw = score(fr, i, h, (fr[i]['ax'], fr[i]['pos']), x)
            pr = score(fr, i, h, predicted_cam(fr, i, h, wy, wp, x), x)
            if None in nw or None in pr:
                continue
            for g in (k, 'ALL TURNING'):
                groups.setdefault(g, []).append((nw, pr))
        rows = []
        for g in ('ALL TURNING', 'steady turn', 'start', 'stop', 'reversal', 'slow / other'):
            v = groups.get(g, [])
            if not v:
                continue
            cols = []
            for p in (0, 1):
                a, b = [e[0][p] for e in v], [e[1][p] for e in v]
                cols.append('no warp %6.1f / %6.1f' % (pct(a, 0.5), pct(a, 0.9)))
            rows.append((g, len(v), cols))
            cols = []
            for p in (0, 1):
                b = [e[1][p] for e in v]
                cols.append('predicted %4.1f / %6.1f' % (pct(b, 0.5), pct(b, 0.9)))
            rows.append(('', len(v), cols))
        table('\n== lead h = %d frame(s) (%.0f ms): error against the camera the game drew %d frame(s) later' % (h, h * 16.67, h), rows)
        if h == 1 and 'ALL TURNING' in groups:
            v = groups['ALL TURNING']
            good = all(pct([e[1][p] for e in v], q) < pct([e[0][p] for e in v], q) for p in (0, 1) for q in (0.5, 0.9))
            print('RULE (predicted under no warp at the median and the 90th pct, both points, all turning frames, h = 1): %s' % ('PASS' if good else 'NOT MET'))

    if len(sys.argv) == 4:
        mt, cx = [], [0]
        with open(os.path.join(sys.argv[3], 'mouse.csv'), newline='') as fh:
            for r in csv.DictReader(fh):
                mt.append(int(r['qpc_us']))
                cx.append(cx[-1] + int(r['dx']))

        def counts(a, b):
            return cx[bisect.bisect_right(mt, b)] - cx[bisect.bisect_right(mt, a)]
        idx, _ = chains(fr, 1)
        # mouse known when frame i is presented (about 1 ms after its slSetConstants): the last 6 frame intervals
        TAPS = 6

        def taps(i):
            return [counts(fr[i - j - 1]['t'] if i - j - 1 >= 0 else fr[0]['t'], fr[i - j]['t']) for j in range(TAPS)]
        have = [i for i in idx if i > TAPS and mt[0] < fr[i - TAPS]['t'] and fr[i]['t'] < mt[-1] and kind(fr, i) != 'still']
        free = [i for i in have if 20e6 <= fr[i]['t'] - t0 <= 100e6]
        half = len(free) // 2
        train, test = free[:half], free[half:]
        if len(train) > 200:
            w = fit([[steps_of(fr, i)[0], steps_of(fr, i)[1]] + taps(i) for i in train], [wrap(fr[i + 1]['yaw'] - fr[i]['yaw']) for i in train])
            w0 = fit([[steps_of(fr, i)[0], steps_of(fr, i)[1]] for i in train], [wrap(fr[i + 1]['yaw'] - fr[i]['yaw']) for i in train])
            print('\n== with the mouse (test run, free camera 20-100 s; fitted on its first half, scored on the second), h = 1')
            print('   yaw rule with mouse: %+.3f x last %+.3f x before, mouse x1e6 per count: %s' % (w[0], w[1], ' '.join('%+.0f' % (v * 1e6) for v in w[2:])))
            rows = []
            groups = {}
            for i in test:
                extra = [sum(wj * c for wj, c in zip(w[2:], taps(i)))]
                a = score(fr, i, 1, predicted_cam(fr, i, 1, w0, wp, x), x)
                b = score(fr, i, 1, predicted_cam(fr, i, 1, w[:2], wp, x, extra), x)
                n = score(fr, i, 1, (fr[i]['ax'], fr[i]['pos']), x)
                if None in a or None in b or None in n:
                    continue
                for g in (kind(fr, i), 'ALL TURNING'):
                    groups.setdefault(g, []).append((n, a, b))
            for g in ('ALL TURNING', 'steady turn', 'start', 'stop', 'reversal'):
                v = groups.get(g, [])
                if not v:
                    continue
                for label, k in (('no warp', 0), ('own motion', 1), ('+ mouse', 2)):
                    rows.append((g if k == 0 else '', len(v), ['%-10s %6.1f / %6.1f' % (label, pct([e[k][p] for e in v], 0.5), pct([e[k][p] for e in v], 0.9)) for p in (0, 1)]))
            table('', rows)
        # the fight / auto camera stretch of the test run, own motion only
        auto = [i for i in idx if 150e6 <= fr[i]['t'] - t0 <= 260e6 and kind(fr, i) != 'still']
        if auto:
            v = [(score(fr, i, 1, (fr[i]['ax'], fr[i]['pos']), x), score(fr, i, 1, predicted_cam(fr, i, 1, wy, wp, x), x)) for i in auto]
            v = [e for e in v if None not in e[0] and None not in e[1]]
            table('\n== the fight (150-260 s, automatic camera, no mouse movement), h = 1', [
                ('turning', len(v), ['no warp %6.1f / %6.1f' % (pct([e[0][p] for e in v], 0.5), pct([e[0][p] for e in v], 0.9)) for p in (0, 1)]),
                ('', len(v), ['predicted %4.1f / %6.1f' % (pct([e[1][p] for e in v], 0.5), pct([e[1][p] for e in v], 0.9)) for p in (0, 1)])])


main()
