"""Follow the speaker: a 9:16 window, as tall as the video, that moves with the main person's face.

The "Fill the screen" layout always shows the middle of the picture, so someone standing to one side, or walking
about, ends up half out of the clip. This layout looks at the clip's own frames (the same way the podcast split does,
studio/split.py), finds the main face in each look, and moves the window after it the way a calm camera operator
would: it stays still while the face moves a little, glides when the face moves further, and jumps at once when the
camera cuts to another shot. Nobody seen in enough of the clip: no plan, and the clip is made over a blurred fill.

Runs on the processor with OpenCV's face finder: free, no service, no AI.

A plan is {"fps", "w", "h", "cw", "keys": [(seconds, x), ...]}: the window is cw x h pixels of the source (after the
style's own crop), and its left edge is at x, moving in straight lines between the keys.
"""
from . import config, split
from .facecam import YUNET

AW = 480              # the width the frames are looked at
EVERY = 3             # faces are looked for in every 3rd frame (about 10 times a second)
FACE_MIN = 0.03       # a face narrower than this share of the frame is too far away to follow
SEEN = 0.35           # the main face must be seen in this share of the looks, or there is nothing to follow
DEAD = 0.07           # share of the window's width the face may drift from its middle before the window moves
EASE = 0.22           # how much of the remaining distance the window covers at each look (smaller: calmer)
KEEP = 3.0            # source pixels: a key the straight line through its neighbours already passes this close to is dropped
MAX_KEYS = 150        # the most keys a clip keeps (the ffmpeg expression grows with each one)


def _even(v):
    return max(2, int(round(v / 2)) * 2)


def window_width(src_w, src_h) -> int:
    """The 9:16 window's width in source pixels: as tall as the video."""
    return _even(min(src_w, src_h * 9 / 16))


def pick(faces, prev, aw):
    """The main face's centre x among this look's faces: the biggest, unless the one followed so far is still there
    and close to as big (two people in the shot: the window doesn't flick between them every look)."""
    faces = [f for f in faces if f[2] >= aw * FACE_MIN]
    if not faces:
        return None
    big = max(f[2] for f in faces)
    if prev is not None:
        near = [f for f in faces if f[2] >= big * 0.6 and abs(f[0] - prev) < max(aw * 0.12, f[2] * 1.5)]
        if near:
            return min(near, key=lambda f: abs(f[0] - prev))[0]
    return max(faces, key=lambda f: f[2])[0]


def smooth(targets, win, dead=DEAD, ease=EASE):
    """Where the window's middle is at each look, from where the face is (None: not seen). Within one shot: a face
    not seen keeps the window where it is; the window stays still inside the dead zone and eases after the face
    beyond it. Positions are in the looked-at frame's pixels; win is the window's width there."""
    seen = [t for t in targets if t is not None]
    if not seen:
        return []
    out, c = [], None
    first = next(t for t in targets if t is not None)
    for t in targets:
        if c is None:
            c = first
        if t is not None:
            err = t - c
            zone = dead * win
            if abs(err) > zone:
                c += (err - (zone if err > 0 else -zone)) * ease
        out.append(c)
    return out


def simplify(keys, tol=KEEP, cap=MAX_KEYS):
    """Drop keys the line through their neighbours already passes close to; a sudden jump (a cut) is always kept."""
    if len(keys) <= 2:
        return list(keys)
    out = [keys[0]]
    for i in range(1, len(keys) - 1):
        (t0, x0), (t1, x1), (t2, x2) = out[-1], keys[i], keys[i + 1]
        guess = x0 + (x2 - x0) * (t1 - t0) / (t2 - t0) if t2 > t0 else x1
        if abs(guess - x1) > tol:
            out.append(keys[i])
    out.append(keys[-1])
    while len(out) > cap:        # still too many: drop the key whose loss moves the window least
        best, at = None, None
        for i in range(1, len(out) - 1):
            (t0, x0), (t1, x1), (t2, x2) = out[i - 1], out[i], out[i + 1]
            err = abs(x0 + (x2 - x0) * (t1 - t0) / (t2 - t0) - x1) if t2 > t0 else 0
            if best is None or err < best:
                best, at = err, i
        del out[at]
    return out


def build(diffs, looks, src_w, src_h, aw, fps):
    """The plan from what was seen: diffs per frame (for camera cuts), looks [(frame, faces)] in the small frames."""
    total = len(diffs)
    if not total or not looks:
        return None
    k = src_w / aw
    cw = window_width(src_w, src_h)
    win = cw / k
    edges = [0, *split.cuts(diffs), total]
    found = 0
    keys = []
    for a, b in zip(edges, edges[1:]):
        shot = [x for x in looks if a <= x[0] < b]
        prev, targets = None, []
        for _, faces in shot:
            t = pick(faces, prev, aw)
            targets.append(t)
            if t is not None:
                prev = t
                found += 1
        mids = smooth(targets, win)
        if not mids:              # nobody in this shot: hold the last place (or the middle)
            mids = [keys[-1][1] / k + win / 2 if keys else aw / 2] * max(1, len(shot))
            frames = [x[0] for x in shot] or [a]
        else:
            frames = [x[0] for x in shot]
        frames[0] = a             # the shot's first frame starts in its own place: a cut is a jump, not a glide
        for n, m in zip(frames, mids):
            x = max(0.0, min(src_w - cw, m * k - cw / 2))
            if keys and n == a and a > 0:
                keys.append(((a - 1) / fps, keys[-1][1]))     # hold the old place up to the frame before the cut
            keys.append((n / fps, x))
    if found < len(looks) * SEEN:
        return None
    keys.append((total / fps, keys[-1][1]))
    keys = simplify(sorted(set(keys)))
    return {"fps": fps, "w": src_w, "h": src_h, "cw": cw, "keys": [(round(t, 3), _even(x) if x >= 1 else 0) for t, x in keys]}


def plan(src, start, end, src_w, src_h, prefilter="", nice=()) -> dict:
    """Look at the clip start..end of `src` and plan where the window goes. `prefilter`: a crop applied first, src_w x
    src_h being the size after it. None when there's nothing to follow (a vertical video, no face finder, nobody)."""
    import cv2
    if src_w / max(1, src_h) < split.MIN_ASPECT or not YUNET.is_file() or not hasattr(cv2, "FaceDetectorYN"):
        return None
    fps = config.OUT_FPS
    aw = min(AW, _even(src_w))
    ah = _even(round(aw * src_h / src_w))
    faces = split._finder(aw, ah)
    diffs, looks, prev = [], [], None
    for n, img in enumerate(split._read(src, start, end - start, prefilter, aw, ah, fps, list(nice))):
        small = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA)
        diffs.append(0.0 if prev is None else float(cv2.absdiff(small, prev).mean()))
        prev = small
        if n % EVERY == 0 or diffs[-1] > 14:
            looks.append((n, faces(img)))
    return build(diffs, looks, src_w, src_h, aw, fps)


def x_expr(keys) -> str:
    """The window's left edge as an ffmpeg expression of the time t: straight lines between the keys, written as a
    sum (no nesting, so a long clip can't run into the expression parser's limits)."""
    if not keys:
        return "0"
    out = [str(keys[0][1])]
    for (t0, x0), (t1, x1) in zip(keys, keys[1:]):
        if x1 != x0:
            d = max(t1 - t0, 0.001)
            out.append(f"{'+' if x1 > x0 else '-'}{abs(x1 - x0)}*clip((t-{t0:.3f})/{d:.3f},0,1)")
    return "".join(out)


def graph(p, prefilter="") -> str:
    """The ffmpeg filter that draws a plan: from [0:v] to [v0], ready for the captions."""
    W, H = config.OUT_W, config.OUT_H
    return (f"[0:v]{prefilter}fps={p['fps']},crop={p['cw']}:{_even(p['h'])}:'{x_expr(p['keys'])}':0,"
            f"scale={W}:{H},setsar=1[v0];")
