# orbit_model.py <probe run folder> - 2026-12-13 (README.md stage B, step 1).
# One job: from a capture's constants.csv, fit ZZZ's orbit camera and say how wrong three ways of guessing the
# NEXT frame's eye are, in pixels at the character, given the next frame's true rotation:
#   A no warp        : the picture stays as rendered (how far the character's spot moves on screen in one frame)
#   B rotation only  : the eye stays, only the rotation is new (the add-on's generic path)
#   C orbit          : eye = pivot + right*r + up*u(s) + fwd*f(s), s = sin(pitch), u and f quadratic in s;
#                      the pivot is taken as unmoved over the one frame
#   D orbit + pivot speed : as C, but the pivot keeps the speed it had over the frame before (walking, dodging);
#                      a warp can know that speed, it comes from frames already rendered
# The fit: least squares over consecutive frame pairs that turn 0.3 deg or more, 3 rounds, each dropping the pairs
# whose leftover is over 3x the median (walking / dodging moves the pivot: not the model's to explain).
# RULE WRITTEN BEFORE THE FIRST RUN: C passes with a median of 1 px or less and a 90th percentile of 4 px or less
# (at the back buffer's width) on the turning pairs, and C's median at most a third of B's. Otherwise the model
# needs more (camera damping, collision) before any warp is built on it.
# FIRST RUN 12-13: C NOT MET (median 18.5 px), but the capture is nearly all walking and fights, and C charges
# the character's own movement to the model (0.08 units a frame = walking speed). D was added for that; THE SAME
# RULE is applied to D (its numbers were not known when this was written). The arm is fitted a second time on
# D's leftover (frame triples), which walking at a steady speed does not disturb.
# Read only. Standard library only.
import csv, math, os, sys

WIDTH = 2560.0


def fl(r, k):
    try:
        return float(r[k])
    except (KeyError, ValueError):
        return float('nan')


def vec(r, n):
    return (fl(r, n + '_x'), fl(r, n + '_y'), fl(r, n + '_z'))


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def norm(a):
    return math.sqrt(dot(a, a))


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


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float('nan')


# parameters: right r0 | up u0 u1 u2 | fwd f0 f1 f2   (axis index, power of s)
PARAMS = [(0, 0), (1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (2, 2)]


def arm(x, s):
    return (x[0], x[1] + x[2] * s + x[3] * s * s, x[4] + x[5] * s + x[6] * s * s)


def offset(f, x):
    a = arm(x, f['s'])
    return tuple(f['axes'][0][i] * a[0] + f['axes'][1][i] * a[1] + f['axes'][2][i] * a[2] for i in range(3))


def main():
    if len(sys.argv) != 2:
        print('usage: orbit_model.py <probe run folder>')
        sys.exit(2)
    frames = []
    with open(os.path.join(sys.argv[1], 'constants.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            if r['struct_ok'] != '1':
                continue
            axes = (vec(r, 'cameraRight'), vec(r, 'cameraUp'), vec(r, 'cameraFwd'))
            pos = vec(r, 'cameraPos')
            if not all(math.isfinite(v) for a in axes + (pos,) for v in a):
                continue
            frames.append({'t': fl(r, 'qpc_us') / 1e6, 'vp': r['viewport'], 'axes': axes, 'pos': pos, 's': axes[2][1],
                           'focal': fl(r, 'cameraViewToClip_r0c0') * WIDTH / 2, 'reset': r['reset']})
    pairs = []
    for a, b in zip(frames, frames[1:]):
        if a['vp'] != b['vp'] or b['t'] - a['t'] > 0.05 or b['reset'] == '1' or abs(a['focal'] - b['focal']) > 1e-3 * a['focal']:
            continue
        turn = math.degrees(math.acos(max(-1.0, min(1.0, dot(a['axes'][2], b['axes'][2])))))
        pairs.append((a, b, turn))
    turning = [p for p in pairs if p[2] >= 0.3]
    print('frames %d, consecutive pairs %d, turning 0.3 deg or more in one frame: %d (median turn %.2f deg, 90th pct %.2f)' % (
        len(frames), len(pairs), len(turning), pct([p[2] for p in turning], 0.5), pct([p[2] for p in turning], 0.9)))
    if len(turning) < 200:
        print('too few turning pairs')
        return

    def basis(f, k):
        axis, power = PARAMS[k]
        return tuple(f['axes'][axis][i] * f['s'] ** power for i in range(3))

    use = turning
    x = None
    for rnd in range(4):
        n = len(PARAMS)
        A = [[0.0] * n for _ in range(n)]
        rhs = [0.0] * n
        for a, b, _ in use:
            d = sub(b['pos'], a['pos'])
            cols = [sub(basis(b, k), basis(a, k)) for k in range(n)]
            for j in range(n):
                rhs[j] += dot(cols[j], d)
                for k in range(n):
                    A[j][k] += dot(cols[j], cols[k])
        x = solve(A, rhs)
        if x is None:
            print('the fit is singular')
            return
        res = [norm(sub(sub(b['pos'], a['pos']), sub(offset(b, x), offset(a, x)))) for a, b, _ in turning]
        med = pct(res, 0.5)
        print('round %d: fitted on %d pairs; leftover eye movement on all turning pairs: median %.4f, 90th pct %.4f world units' % (
            rnd + 1, len(use), med, pct(res, 0.9)))
        if rnd < 3:
            use = [p for p, r in zip(turning, res) if r <= 3 * max(med, 1e-6)]
    print('arm: right %.3f | up %.3f %+.3f s %+.3f s^2 | fwd %.3f %+.3f s %+.3f s^2   (s = sin(pitch) = cameraFwd.y)' % tuple(x))
    for s in (-0.5, -0.25, 0.0, 0.25, 0.5):
        a = arm(x, s)
        print('   pitch %+5.1f deg: arm right %.2f, up %.2f, fwd %.2f (distance %.2f)' % (math.degrees(math.asin(s)), a[0], a[1], a[2], norm(a)))
    srange = [p[0]['s'] for p in turning]
    print('   pitch seen in the turning pairs: %.1f .. %.1f deg' % (math.degrees(math.asin(min(srange))), math.degrees(math.asin(max(srange)))))

    # errors in pixels at the pivot's depth
    ea, eb, ec = [], [], []
    for a, b, turn in turning:
        dist = max(norm(arm(x, b['s'])), 0.5)
        px = b['focal'] / dist
        d_eye = sub(b['pos'], a['pos'])
        fwd = b['axes'][2]

        def across(v):          # the part of v across the view direction = what shows as a shift on screen
            along = dot(v, fwd)
            return norm((v[0] - along * fwd[0], v[1] - along * fwd[1], v[2] - along * fwd[2]))
        eb.append(across(d_eye) * px)
        ec.append(across(sub(d_eye, sub(offset(b, x), offset(a, x)))) * px)
        # A: the pivot's spot in the old picture against the new one: rotation alone moves it by focal * tan(turn)
        # less what the orbit's eye movement gives back; taken straight from the two views of the model's pivot
        pivot = sub(a['pos'], offset(a, x))

        def spot(f):
            v = sub(pivot, f['pos'])
            z = dot(v, f['axes'][2])
            if z < 0.05:
                return None
            return (dot(v, f['axes'][0]) / z * f['focal'], dot(v, f['axes'][1]) / z * f['focal'])
        p0, p1 = spot(a), spot(b)
        if p0 and p1:
            ea.append(math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    print('\nerror at the character, pixels of a %d wide picture, turning pairs only:' % WIDTH)
    for name, e in (('A no warp (the character spot itself moves)', ea), ('B rotation-only guess', eb), ('C orbit guess', ec)):
        print('   %-44s median %7.2f | 90th pct %7.2f | 99th pct %8.2f' % (name, pct(e, 0.5), pct(e, 0.9), pct(e, 0.99)))
    ok = pct(ec, 0.5) <= 1.0 and pct(ec, 0.9) <= 4.0 and pct(ec, 0.5) * 3 <= pct(eb, 0.5)
    print('RULE (C median <= 1 px, 90th pct <= 4 px, C median <= B median / 3): %s' % ('PASS' if ok else 'NOT MET'))
    # ---- D: the same on frame triples (a, b, c): the pivot moves b->c as it moved a->b
    triples = [(p[0], p[1], q[1], q[2]) for p, q in zip(pairs, pairs[1:]) if p[1] is q[0] and q[2] >= 0.3]

    def second(f3, xx):          # leftover of the eye's second difference after the orbit's
        a, b, c = f3
        dd = tuple(c['pos'][i] - 2 * b['pos'][i] + a['pos'][i] for i in range(3))
        oa, ob, oc = offset(a, xx), offset(b, xx), offset(c, xx)
        return tuple(dd[i] - (oc[i] - 2 * ob[i] + oa[i]) for i in range(3))

    xd = x
    used = triples
    for rnd in range(4):
        n = len(PARAMS)
        A = [[0.0] * n for _ in range(n)]
        rhs = [0.0] * n
        for a, b, c, _ in used:
            dd = tuple(c['pos'][i] - 2 * b['pos'][i] + a['pos'][i] for i in range(3))
            cols = [tuple(basis(c, k)[i] - 2 * basis(b, k)[i] + basis(a, k)[i] for i in range(3)) for k in range(n)]
            for j in range(n):
                rhs[j] += dot(cols[j], dd)
                for k in range(n):
                    A[j][k] += dot(cols[j], cols[k])
        got = solve(A, rhs)
        if got is None:
            break
        xd = got
        res = [norm(second(t[:3], xd)) for t in triples]
        med = pct(res, 0.5)
        if rnd < 3:
            used = [t for t, r in zip(triples, res) if r <= 3 * max(med, 1e-6)]
    print('\nD fit on %d triples (kept %d): arm right %.3f | up %.3f %+.3f s %+.3f s^2 | fwd %.3f %+.3f s %+.3f s^2' % ((len(triples), len(used)) + tuple(xd)))
    for sv in (-0.5, -0.25, 0.0, 0.25, 0.5):
        a = arm(xd, sv)
        print('   pitch %+5.1f deg: arm right %.2f, up %.2f, fwd %.2f (distance %.2f)' % (math.degrees(math.asin(sv)), a[0], a[1], a[2], norm(a)))
    ed, turns_d = [], []
    for a, b, c, turn in triples:
        fwd = c['axes'][2]
        v = second((a, b, c), xd)
        along = dot(v, fwd)
        e = norm((v[0] - along * fwd[0], v[1] - along * fwd[1], v[2] - along * fwd[2]))
        ed.append(e * c['focal'] / max(norm(arm(xd, c['s'])), 0.5))
        turns_d.append(turn)
    print('   D orbit + pivot speed                        median %7.2f | 90th pct %7.2f | 99th pct %8.2f   (%d triples)' % (
        pct(ed, 0.5), pct(ed, 0.9), pct(ed, 0.99), len(ed)))
    okd = pct(ed, 0.5) <= 1.0 and pct(ed, 0.9) <= 4.0 and pct(ed, 0.5) * 3 <= pct(eb, 0.5)
    print('RULE on D (median <= 1 px, 90th pct <= 4 px, median <= B median / 3): %s' % ('PASS' if okd else 'NOT MET'))
    print('D by turn in one frame:')
    for lo, hi in ((0.3, 1), (1, 2), (2, 4), (4, 8), (8, 180)):
        e = [c for c, t in zip(ed, turns_d) if lo <= t < hi]
        if e:
            print('   %4.1f - %5.1f deg: %5d triples, median %6.2f px, 90th pct %7.2f px' % (lo, hi, len(e), pct(e, 0.5), pct(e, 0.9)))
    # how C's error goes with the turn speed (damping would show as an error that grows with it)
    print('C by turn in one frame:')
    for lo, hi in ((0.3, 1), (1, 2), (2, 4), (4, 8), (8, 180)):
        e = [c for c, (_, _, t) in zip(ec, turning) if lo <= t < hi]
        if e:
            print('   %4.1f - %5.1f deg: %5d pairs, median %6.2f px, 90th pct %7.2f px' % (lo, hi, len(e), pct(e, 0.5), pct(e, 0.9)))


main()
