# pipeline_latency.py <probe run folder> - 2026-12-13 (README.md, check 1 before stage C).
# One job: from one capture's markers.csv / constants.csv / frames.csv, measure how old a frame's camera is when
# the frame is presented = the most a late warp can win. Per frame id (Reflex marker frame_id = slSetConstants
# token): SIMULATION_START (the game starts the frame; the camera it will draw is decided during the simulation)
# -> SIMULATION_END -> RENDERSUBMIT_START -> slSetConstants -> RENDERSUBMIT_END -> PRESENT_START -> PRESENT_END,
# and our own present hook's stamp (frames.csv). Also: how many newer frames had already started simulating when
# this one was presented (frames in flight). Only frames that have a constants row (3D frames) are counted.
# Read only. Standard library only.
import bisect, csv, os, sys
from collections import Counter

NAMES = {0: 'sim_start', 1: 'sim_end', 2: 'submit_start', 3: 'submit_end', 4: 'present_start', 5: 'present_end'}


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float('nan')


def main():
    folder = sys.argv[1]
    marks = {}
    threads = Counter()
    with open(os.path.join(folder, 'markers.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            t = int(r['marker_type'])
            if t in NAMES:
                marks.setdefault(int(r['frame_id']), {}).setdefault(NAMES[t], int(r['qpc_us']))
                threads[(NAMES[t], r['tid'])] += 1
    cons = {}
    with open(os.path.join(folder, 'constants.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            cons.setdefault(int(r['token']), int(r['qpc_us']))
    ours = {}
    with open(os.path.join(folder, 'frames.csv'), newline='') as fh:
        for r in csv.DictReader(fh):
            if r['kind'] == 'boundary' and r['marker_frame_id'].isdigit():
                ours.setdefault(int(r['marker_frame_id']), int(r['qpc_us']))
    ids = sorted(i for i in cons if i in marks and all(k in marks[i] for k in NAMES.values()))
    print('frames with a camera and all six markers: %d of %d camera frames' % (len(ids), len(cons)))
    sims = sorted(m['sim_start'] for m in marks.values() if 'sim_start' in m)

    def row(name, vals):
        print('   %-52s median %6.2f ms | 10th pct %6.2f | 90th pct %6.2f | 99th pct %6.2f' % (
            name, pct(vals, 0.5) / 1000, pct(vals, 0.1) / 1000, pct(vals, 0.9) / 1000, pct(vals, 0.99) / 1000))

    m = [marks[i] for i in ids]
    row('frame time (sim_start to the next sim_start)', [b['sim_start'] - a['sim_start'] for a, b in zip(m, m[1:]) if 0 < b['sim_start'] - a['sim_start'] < 200000])
    row('sim_start -> sim_end', [x['sim_end'] - x['sim_start'] for x in m])
    row('sim_end -> submit_start', [x['submit_start'] - x['sim_end'] for x in m])
    row('submit_start -> slSetConstants', [cons[i] - marks[i]['submit_start'] for i in ids])
    row('slSetConstants -> present_start', [marks[i]['present_start'] - cons[i] for i in ids])
    row('present_start -> present_end (the Present call)', [x['present_end'] - x['present_start'] for x in m])
    row('CAMERA AGE AT PRESENT: sim_start -> present_start', [x['present_start'] - x['sim_start'] for x in m])
    row('                       sim_end   -> present_start', [x['present_start'] - x['sim_end'] for x in m])
    row('                       sim_start -> present_end', [x['present_end'] - x['sim_start'] for x in m])
    flight = [bisect.bisect_left(sims, x['present_start']) - bisect.bisect_right(sims, x['sim_start']) for x in m]
    c = Counter(flight)
    print('   newer frames already simulating when a frame reaches present_start: %s' % ', '.join('%d: %.1f%%' % (k, 100.0 * v / len(flight)) for k, v in sorted(c.items())))
    print('   marker threads: %s' % ', '.join('%s on %s x%d' % (k[0], k[1], v) for k, v in sorted(threads.items())))
    if ours:
        both = [i for i in ids if i in ours]
        row('our frame boundary - present_start (same frame id)', [ours[i] - marks[i]['present_start'] for i in both])


main()
