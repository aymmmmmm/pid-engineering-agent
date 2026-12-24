"""直笔端点与设备真实轮廓的实接判定，供原笔建泵、无模型脚本和部件图共用。

外框中线判定只覆盖正对外框边界的径向接管。圆壳顶部引出的切向出口、
偏离中线的管嘴需要按笔的真实端点对照轮廓。几何接触不证明介质流向。
"""

from math import dist, hypot

from runtime import distance_to_segment

SAMPLES = (0.1, 0.25, 0.5, 0.75, 1)


def on_outline(point, outlines, eps):
    return any(
        distance_to_segment(point, a, b) <= eps
        for v in outlines
        for a, b in zip(v, v[1:])
    )


def enclosed(point, v):
    x, y = point
    return (
        sum(
            1
            for (a, b), (c, d) in zip(v, v[1:])
            if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b)
        )
        % 2
        == 1
    )


def along_edge(point, toward, outlines, eps):
    """采样点贴着一条与笔平行的直边时，笔是沿壳重描而不是离壳。"""
    ux, uy = toward[0] - point[0], toward[1] - point[1]
    n = hypot(ux, uy)
    if not n:
        return True
    for v in outlines:
        for a, b in zip(v, v[1:]):
            ex, ey = b[0] - a[0], b[1] - a[1]
            length = hypot(ex, ey)
            if length <= eps or distance_to_segment(point, a, b) > eps:
                continue
            if abs(ux * ey - uy * ex) / (n * length) < 0.035:
                return True
    return False


def crossings(a, b, outlines, eps):
    """去掉接触端附近后，笔与轮廓的非平行相交次数。"""
    n = dist(a, b)
    if n <= 4 * eps:
        return 0
    f = 2 * eps / n
    a = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
    count = 0
    for v in outlines:
        for c, d in zip(v, v[1:]):
            r = (b[0] - a[0], b[1] - a[1])
            q = (d[0] - c[0], d[1] - c[1])
            den = r[0] * q[1] - r[1] * q[0]
            if abs(den) < 1e-9:
                continue
            t = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / den
            u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
            if 0 <= t <= 1 and 0 <= u <= 1:
                count += 1
    return count


def departs(a, b, outlines, eps, box=None):
    """a 在轮廓上。检查笔从 a 向 b 是否真正离开壳体。

    另一端须在轮廓外且不在闭合壳内，中途不得进入壳内、穿壳或沿直边重描。
    给出 box 时，另一端还须落在外框之外。
    """
    if dist(a, b) <= 2 * eps or on_outline(b, outlines, eps):
        return False
    if box is not None and (
        box[0] - eps <= b[0] <= box[2] + eps and box[1] - eps <= b[1] <= box[3] + eps
    ):
        return False
    shells = [v for v in outlines if len(v) >= 4 and dist(v[0], v[-1]) <= eps]
    samples = [(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f) for f in SAMPLES]
    for p in samples:
        if any(enclosed(p, v) for v in shells) and not on_outline(p, outlines, eps):
            return False
    if on_outline(samples[2], outlines, eps):
        return False
    if along_edge(samples[0], b, outlines, eps):
        return False
    return not crossings(a, b, outlines, eps)


def face_contacts(outlines, box, axis, eps):
    """原判定。直笔一端正对外框边界，且该点落在轮廓上。"""
    i, t, lo, hi = axis
    found = []
    for face, end in ((box[i], hi), (box[i + 2], lo)):
        p = (face, t) if not i else (t, face)
        if abs(end - face) < eps and on_outline(p, outlines, eps):
            found.append(list(p))
    return found


def nozzle_contacts(outlines, box, axis, eps):
    """返回直笔与轮廓的实接点。先用原判定，未命中再按真实端点核对。"""
    found = face_contacts(outlines, box, axis, eps)
    if found:
        return found
    i, t, lo, hi = axis
    ends = [(lo, t) if not i else (t, lo), (hi, t) if not i else (t, hi)]
    touching = [on_outline(p, outlines, eps) for p in ends]
    if sum(touching) != 1:
        return []
    near, far = ends if touching[0] else ends[::-1]
    return [list(near)] if departs(near, far, outlines, eps, box) else []


def process_width(paths, keys):
    """按长度加权的直笔线宽众数。缺少线宽时返回 None。"""
    weight = {}
    for k in keys:
        p = paths.get(k)
        w = (p or {}).get("strokeWidth")
        if not w:
            continue
        b = p["bbox"]
        w = round(w, 2)
        weight[w] = weight.get(w, 0) + max(b[2] - b[0], b[3] - b[1])
    return max(weight, key=lambda w: (weight[w], w)) if weight else None


def hairline(paths, keys, k, ratio=0.4):
    """所选笔明显细于本页直笔主线宽时返回 (线宽, 主线宽)。"""
    width = (paths.get(k) or {}).get("strokeWidth")
    modal = process_width(paths, keys)
    if width and modal and width < modal * ratio:
        return width, modal
    return None
