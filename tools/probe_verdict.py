# probe_verdict.py <probe run folder> [--from S] [--to S] - 2026-12-13 (README.md stage A).
# One job: read one fwprobe capture (info.txt + the six CSVs) and print the facts PLAN.md's verdict needs:
#   1. slSetConstants: every frame? axes finite / unit / orthogonal, handedness, the world's up axis, FOV, jitter
#   2. tags: which buffer types each frame, their format / size / extent / owner module (depth = type 0)
#   3. evals: which features, which command list module
#   4. markers and tokens: marker types a frame, token vs marker frame_id
#   5. ORBIT FIT: in 2 s windows, how much of the eye's movement is explained by one fixed arm turning with the
#      camera (eye = pivot + R * arm, pivot at rest): window R2 and the arm. Windows where they stood still and
#      turned the camera should read near 1.00 if a fixed-arm warp can keep the character still.
# --from / --to: seconds after the first constants row, to look at one stretch only (sections 1 and 5).
# Read only. Standard library only.
import csv, math, os, sys
from collections import Counter, defaultdict

BUFFER = {0: 'Depth', 1: 'MotionVectors', 2: 'HUDLessColor', 3: 'ScalingInputColor', 4: 'ScalingOutputColor',
          23: 'UIColorAndAlpha', 53: 'Backbuffer'}
MARKER = {0: 'SIMULATION_START', 1: 'SIMULATION_END', 2: 'RENDERSUBMIT_START', 3: 'RENDERSUBMIT_END',
          4: 'PRESENT_START', 5: 'PRESENT_END', 6: 'INPUT_SAMPLE', 7: 'TRIGGER_FLASH', 8: 'PC_LATENCY_PING',
          9: 'OUT_OF_BAND_RENDERSUBMIT_START', 10: 'OUT_OF_BAND_RENDERSUBMIT_END', 11: 'OUT_OF_BAND_PRESENT_START',
          12: 'OUT_OF_BAND_PRESENT_END'}
FEATURE = {0: 'DLSS', 1: 'NRD', 2: 'NIS', 3: 'Reflex', 4: 'PCL', 5: 'DeepDVC', 6: 'LatewarpOrOther', 1000: 'DLSS_G',
           1001: 'DLSS_RR', 1002: 'NvPerf', 1003: 'DirectSR'}


def rows(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return []
    with open(path, newline='', encoding='utf-8', errors='replace') as f:
        return list(csv.DictReader(f))


def fl(r, k):
    try:
        return float(r[k])
    except (KeyError, ValueError, TypeError):
        return float('nan')


def vec(r, name):
    return [fl(r, name + '_x'), fl(r, name + '_y'), fl(r, name + '_z')]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def norm(a):
    return math.sqrt(dot(a, a))


def solve3(A, b):
    # Cramer; None when near singular
    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    d = det(A)
    scale = max(abs(x) for row in A for x in row) or 1.0
    if abs(d) < 1e-9 * scale ** 3:
        return None
    out = []
    for i in range(3):
        m = [row[:] for row in A]
        for j in range(3):
            m[j][i] = b[j]
        out.append(det(m) / d)
    return out


def pct(n, d):
    return '%.1f%%' % (100.0 * n / d) if d else 'n/a'


def main():
    args = sys.argv[1:]
    t_from, t_to = 0.0, float('inf')
    for flag in ('--from', '--to'):
        if flag in args:
            i = args.index(flag)
            if flag == '--from':
                t_from = float(args[i + 1])
            else:
                t_to = float(args[i + 1])
            del args[i:i + 2]
    if len(args) != 1:
        print('usage: probe_verdict.py <probe run folder> [--from S] [--to S]')
        sys.exit(2)
    folder = args[0]
    info = os.path.join(folder, 'info.txt')
    if os.path.exists(info):
        for line in open(info, encoding='utf-8', errors='replace').read().splitlines():
            if line.startswith(('hooks', 'installed at', 'stopped', 'rows', 'dropped', 'tags past', 'sl.interposer.dll file',
                                'process start', 'ini dx12_sl_probe_seconds')):
                print('info: ' + line)
    else:
        print('info: NO info.txt in ' + folder)

    # --- 1. constants ---------------------------------------------------------------------------------------
    cons = rows(folder, 'constants.csv')
    print('\n== 1. slSetConstants: %d rows' % len(cons))
    if cons:
        t0 = fl(cons[0], 'qpc_us')
        span = (fl(cons[-1], 'qpc_us') - t0) / 1e6
        print('   over %.1f s = %.1f a second; results: %s; struct_ok 1 in %s; viewports: %s; struct versions: %s' % (
            span, len(cons) / span if span > 0 else 0, dict(Counter(r['result'] for r in cons)),
            pct(sum(r['struct_ok'] == '1' for r in cons), len(cons)), dict(Counter(r['viewport'] for r in cons)),
            dict(Counter(r['structVersion'] for r in cons))))
        tok = Counter(r['token'] for r in cons)
        print('   distinct tokens %d; tokens set more than once: %d (max %d times)' % (
            len(tok), sum(1 for v in tok.values() if v > 1), max(tok.values())))
        good = [r for r in cons if r['struct_ok'] == '1' and t_from <= (fl(r, 'qpc_us') - t0) / 1e6 <= t_to]
        unit = ortho = finite = 0
        hand = Counter()
        up_axis = Counter()
        for r in good:
            R, U, F = vec(r, 'cameraRight'), vec(r, 'cameraUp'), vec(r, 'cameraFwd')
            if all(math.isfinite(x) for x in R + U + F + vec(r, 'cameraPos')):
                finite += 1
            else:
                continue
            if all(abs(norm(v) - 1) < 1e-3 for v in (R, U, F)):
                unit += 1
            if max(abs(dot(R, U)), abs(dot(R, F)), abs(dot(U, F))) < 1e-3:
                ortho += 1
            hand['right x up = +fwd' if dot(cross(R, U), F) > 0 else 'right x up = -fwd'] += 1
            up_axis['xyz'[max(range(3), key=lambda i: abs(U[i]))] + ('+' if U[max(range(3), key=lambda i: abs(U[i]))] > 0 else '-')] += 1
        n = len(good)
        print('   in the window: %d rows; finite %s, unit axes %s, orthogonal %s' % (n, pct(finite, n), pct(unit, n), pct(ortho, n)))
        print('   handedness: %s; cameraUp points mostly along: %s' % (dict(hand), dict(up_axis)))
        if good:
            def rng(k):
                v = [fl(r, k) for r in good if math.isfinite(fl(r, k))]
                return '%.6g .. %.6g' % (min(v), max(v)) if v else 'n/a'
            print('   cameraPos x %s | y %s | z %s' % (rng('cameraPos_x'), rng('cameraPos_y'), rng('cameraPos_z')))
            print('   FOV %s, aspect %s, near %s, far %s' % (rng('cameraFOV'), rng('cameraAspectRatio'), rng('cameraNear'), rng('cameraFar')))
            print('   flags: depthInverted %s, orthographic %s, reset %s, cameraMotionIncluded %s, mvec3D %s, mvecDilated %s, mvecJittered %s' % tuple(
                dict(Counter(r[k] for r in good)) for k in ('depthInverted', 'orthographicProjection', 'reset',
                                                             'cameraMotionIncluded', 'motionVectors3D', 'motionVectorsDilated', 'motionVectorsJittered')))
            print('   jitterOffset x %s | y %s; mvecScale x %s | y %s' % (rng('jitterOffset_x'), rng('jitterOffset_y'), rng('mvecScale_x'), rng('mvecScale_y')))
            print('   cameraViewToClip: r0c0 %s, r1c1 %s, r2c0 %s, r2c1 %s (r2c0 / r2c1 moving = jitter inside the projection), r2c2 %s, r2c3 %s, r3c2 %s' % tuple(
                rng('cameraViewToClip_' + k) for k in ('r0c0', 'r1c1', 'r2c0', 'r2c1', 'r2c2', 'r2c3', 'r3c2')))

    # --- 2. tags ---------------------------------------------------------------------------------------------
    tags = rows(folder, 'tags.csv')
    print('\n== 2. slSetTagForFrame: %d tag rows' % len(tags))
    by = defaultdict(list)
    for r in tags:
        by[r['type']].append(r)
    frames_with = len(set(r['token'] for r in tags))
    for t in sorted(by, key=lambda x: int(x) if x.isdigit() else 999):
        rs = by[t]
        shapes = Counter((r['desc_Format'], r['desc_Width'], r['desc_Height'], r['extent_width'], r['extent_height'],
                          r['lifecycle'], r['state'], r['native_module'], r['cmd_module'], r['resource_ok'], r['desc_ok']) for r in rs)
        print('   type %s (%s): %d rows in %d of %d tagged frames' % (
            t, BUFFER.get(int(t), '?') if t.isdigit() else '?', len(rs), len(set(r['token'] for r in rs)), frames_with))
        for shape, c in shapes.most_common(4):
            print('      %6d x  format %s %sx%s, extent %sx%s, lifecycle %s, state %s, native in %s, list in %s, resource_ok %s desc_ok %s' % ((c,) + shape))
        null_native = sum(1 for r in rs if r['native'] in ('', '0x0000000000000000'))
        if null_native:
            print('      %d rows with a null native resource' % null_native)

    # --- 3. evals --------------------------------------------------------------------------------------------
    evals = rows(folder, 'evals.csv')
    print('\n== 3. slEvaluateFeature: %d rows' % len(evals))
    for (feat, res, mod), c in Counter((r['feature'], r['result'], r['cmd_module']) for r in evals).most_common(8):
        print('   %6d x  feature %s (%s), result %s, command list in %s' % (c, feat, FEATURE.get(int(feat), '?') if feat.isdigit() else '?', res, mod))
    feats = rows(folder, 'features.csv')
    print('   slGetFeatureFunction: %d rows: %s' % (len(feats), ', '.join('%s/%s=%s' % (r['feature'], r['name'], r['result']) for r in feats[:24])))

    # --- 4. markers, frames ------------------------------------------------------------------------------------
    marks = rows(folder, 'markers.csv')
    print('\n== 4. Reflex markers: %d rows' % len(marks))
    if marks:
        span = (fl(marks[-1], 'qpc_us') - fl(marks[0], 'qpc_us')) / 1e6 or 1
        for mt, c in sorted(Counter(r['marker_type'] for r in marks).items(), key=lambda x: x[0]):
            print('   type %s (%s): %d = %.1f a second' % (mt, MARKER.get(int(mt), '?') if mt.isdigit() else '?', c, c / span))
        print('   statuses: %s; threads: %d' % (dict(Counter(r['status'] for r in marks)), len(set(r['tid'] for r in marks))))
        ids = sorted(set(int(r['frame_id']) for r in marks if r['frame_id'].isdigit()))
        toks = sorted(set(int(r['token']) for r in cons if r['token'].isdigit()))
        if ids and toks:
            print('   marker frame_id %d .. %d (%d distinct); constants token %d .. %d (%d distinct); ids that are also tokens: %s' % (
                ids[0], ids[-1], len(ids), toks[0], toks[-1], len(toks), pct(len(set(ids) & set(toks)), len(ids))))
    frs = rows(folder, 'frames.csv')
    pres = [r for r in frs if r['kind'] == 'present']
    print('   our frames.csv: %d boundaries (sources %s), %d presents; back buffer: %s' % (
        sum(r['kind'] == 'boundary' for r in frs), dict(Counter(r['source'] for r in frs if r['kind'] == 'boundary')), len(pres),
        dict(Counter((r['bb_format'], r['bb_width'], r['bb_height']) for r in pres))))
    print('   threads: constants %s, tags %s, evals %s, presents %s' % (
        dict(Counter(r['tid'] for r in cons)), dict(Counter(r['tid'] for r in tags)), dict(Counter(r['tid'] for r in evals)),
        dict(Counter(r['tid'] for r in pres))))

    # --- 5. orbit fit ------------------------------------------------------------------------------------------
    print('\n== 5. Orbit fit (eye = pivot + R * arm; R columns = right, up, fwd), 2 s windows')
    seq = []
    seen = set()
    for r in cons:
        if r['struct_ok'] != '1' or r['token'] in seen:
            continue
        seen.add(r['token'])
        t = (fl(r, 'qpc_us') - fl(cons[0], 'qpc_us')) / 1e6
        if not (t_from <= t <= t_to):
            continue
        R, U, F, P = vec(r, 'cameraRight'), vec(r, 'cameraUp'), vec(r, 'cameraFwd'), vec(r, 'cameraPos')
        if all(math.isfinite(x) for x in R + U + F + P):
            seq.append((t, R, U, F, P))
    if len(seq) < 30:
        print('   too few usable rows (%d)' % len(seq))
        return
    out = []
    start = seq[0][0]
    while start < seq[-1][0]:
        win = [s for s in seq if start <= s[0] < start + 2.0]
        start += 2.0
        if len(win) < 20:
            continue
        # differences to the window's first row: d_eye = (R_i - R_0) * arm (+ pivot movement, which the fit cannot know)
        _, R0, U0, F0, P0 = win[0]
        A = [[0.0] * 3 for _ in range(3)]
        b = [0.0] * 3
        tot = 0.0
        turn = 0.0
        eqs = []
        for _, R, U, F, P in win[1:]:
            d = [P[i] - P0[i] for i in range(3)]
            M = [[R[i] - R0[i], U[i] - U0[i], F[i] - F0[i]] for i in range(3)]   # 3 equations, unknown arm (3)
            eqs.append((M, d))
            turn = max(turn, math.degrees(math.acos(max(-1.0, min(1.0, dot(F, F0))))))
            tot += dot(d, d)
            for i in range(3):
                for j in range(3):
                    b[j] += M[i][j] * d[i]
                    for k in range(3):
                        A[j][k] += M[i][j] * M[i][k]
        arm = solve3(A, b)
        if arm is None:
            out.append((win[0][0], len(win), turn, math.sqrt(tot / len(eqs)), None, None))
            continue
        res = 0.0
        for M, d in eqs:
            e = [d[i] - sum(M[i][j] * arm[j] for j in range(3)) for i in range(3)]
            res += dot(e, e)
        out.append((win[0][0], len(win), turn, math.sqrt(tot / len(eqs)), 1 - res / tot if tot > 0 else float('nan'), arm))
    print('   start s | rows | camera turned (deg, max) | eye moved (rms, world units) | R2 of the fixed arm | arm (right, up, fwd)')
    for t, n, turn, moved, r2, arm in out:
        print('   %7.1f | %4d | %6.1f | %9.4f | %s | %s' % (
            t, n, turn, moved, 'n/a (no turn)' if r2 is None else '%.3f' % r2,
            '' if arm is None else '%.3f, %.3f, %.3f (length %.3f)' % (arm[0], arm[1], arm[2], norm(arm))))
    turning = [o for o in out if o[4] is not None and o[2] >= 5.0]
    if turning:
        good = [o for o in turning if o[4] >= 0.9]
        print('   windows with a turn of 5 deg or more: %d; of them R2 >= 0.90: %d (%s); median R2 %.3f' % (
            len(turning), len(good), pct(len(good), len(turning)), sorted(o[4] for o in turning)[len(turning) // 2]))
        # A real orbit gives THE SAME arm in every window; a smooth path that only looks like one (the harness's
        # straight flight reads R2 0.99 in its single window) gives a different arm each time. So: the arms' spread.
        if len(good) >= 2:
            mean = [sum(o[5][i] for o in good) / len(good) for i in range(3)]
            dev = max(norm([o[5][i] - mean[i] for i in range(3)]) for o in good)
            print('   arms of the R2 >= 0.90 windows: mean %.3f, %.3f, %.3f (length %.3f), largest distance from the mean %.3f = %s of its length' % (
                mean[0], mean[1], mean[2], norm(mean), dev, pct(dev, norm(mean)) if norm(mean) > 0 else 'n/a'))
            print('   A FIXED-ARM ORBIT = high R2 AND the same arm across windows (a spread of a few % of its length).')
        print('   READ WITH CARE: a window in which the character walked has a moving pivot and a low R2 by itself;'
              ' judge by the stretches in which they stood still and only turned the camera.')
    else:
        print('   no window with a camera turn of 5 degrees or more')


main()
