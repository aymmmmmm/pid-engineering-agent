"""由当前图的对象、接点和实际路径生成 SVG。原图与重绘不共用底图。"""

from html import escape
from io import BytesIO


from PIL import Image

from field_geometry import segment
from runtime import center
from sheet import number


def intersects(a, b):
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def strokes(g):
    return {
        number(k)
        for o in g["objects"]
        for k in o["paths"] + [d["path"] for d in o.get("contacts", [])]
    }


def commands(s, g, box, draft=None):
    html = []

    def path(d, color, width=1, fill="none"):
        html.append(
            f'<path d="{d}" stroke="{color}" stroke-width="{width}" fill="{fill}"/>'
        )

    def pen(k, color):
        p = s.paths.get(k)
        if p and intersects(p["bbox"], box):
            path(
                p["commands"],
                color,
                max(0.9, p["strokeWidth"] or 0.4),
                color if p["fill"] != "none" else "none",
            )

    from pipe_runs import records

    for run in records(s, g):
        for e in run["segments"]:
            x, y = e["a"]
            u, v = e["b"]
            path(f"M{x} {y} L{u} {v}", "#8c5ba3", 1.5)
        for x, y in run["branches"]:
            html.append(f'<circle cx="{x}" cy="{y}" r="2.4" fill="#8c5ba3"/>')
    inferred = {e["id"] for e in getattr(s, "lines", []) if e.get("interpretation")}
    gaps = set()
    for o in g["objects"]:
        for marks in o.get("arrows", {}).values():
            for k in marks:
                pen(k, "#058156")
        for gap in o.get("assumptions", []):
            gaps.add((tuple(gap["a"]), tuple(gap["b"])))
            if gap["kind"] == "merge":
                x, y = gap["a"]
                html.append(
                    f'<circle cx="{x}" cy="{y}" r="4" fill="none" stroke="#b05b09"/>'
                )
    for e in g["links"]:
        if not gaps and inferred.isdisjoint(e["paths"]):
            path("M" + " L".join(f"{x} {y}" for x, y in e["points"]), "#058156", 2.1)
            continue
        for pid, (x, y), (a, b) in zip(e["paths"], e["points"], e["points"][1:]):
            if pid in inferred or ((x, y), (a, b)) in gaps:
                html.append(
                    f'<path d="M{x} {y} L{a} {b}" stroke="#b05b09" stroke-width="1.6" stroke-dasharray="3 2"/>'
                )
            else:
                path(f"M{x} {y} L{a} {b}", "#058156", 2.1)
    if getattr(s, "raw", {}).get("adaptive", {}).get("topology"):
        used = {p for e in g["links"] for p in e["paths"]}
        for line in getattr(s, "recognition", {}).get("network", {}).get("lines", []):
            if line["id"] in used:
                for marker in line.get("markers", []):
                    pen(number(marker), "#058156")
        for k in {
            number(pid) for e in g["links"] if e.get("arrow") for pid in e["paths"]
        }:
            p = s.paths[k]
            if len(p.get("subpaths", [])) == 1 and p["commands"].count("L") == 3:
                vs = segment(p)
                if len(vs) == 4 and vs[0] == vs[-1]:
                    path(p["commands"], "#058156", 1, "#058156")
    for o in g["objects"]:
        for k in o["paths"]:
            pen(number(k), "#074b83")
        for t in o.get("contacts", []):
            pen(number(t["path"]), "#813894")
        for e in o.get("pressureBranch", {}).get("segments", []):
            x, y = e["a"]
            a, b = e["b"]
            path(f"M{x} {y} L{a} {b}", "#813894", 0.9)
        for label in o.get("evidence", {}).get("labels", []):
            x, y = center(label["bbox"])
            size = (label["bbox"][3] - label["bbox"][1]) * 0.85
            text = o["tag"]
            if label.get("source") == "side OCR":
                a, b, c, d = label["bbox"]
                size = min((c - a) * 0.85, (d - b) / max(len(text) * 0.6, 1))
                html.append(
                    f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="middle" transform="rotate(-90 {x} {y})">{escape(text)}</text>'
                )
                continue
            if label["field"] in ("letters", "upper", "digits"):
                text = text.split("-")[int(label["field"] == "digits")]
            html.append(
                f'<text x="{x}" y="{y + size * 0.32}" font-size="{size}" text-anchor="middle">{escape(text)}</text>'
            )
        for pid in o.get("words", []) + o.get("captionIds", []):
            w = s.words.get(number(pid))
            if w and intersects(w["bbox"], box):
                x, y = center(w["bbox"])
                if o["kind"] == "glyphSpan":
                    # 普通字体的字宽会变，按原图字形沿线方向的尺寸绘制圆圈。
                    axis = 1 if abs(o["tips"][0][0] - o["tips"][1][0]) < 0.5 else 0
                    radius = (w["bbox"][axis + 2] - w["bbox"][axis]) / 2
                    html.append(
                        f'<circle cx="{x}" cy="{y}" r="{radius}" fill="none" stroke="#074b83" stroke-width="0.8"/>'
                    )
                    continue
                size = (w["bbox"][3] - w["bbox"][1]) * 0.85
                html.append(
                    f'<text x="{x}" y="{y + size * 0.32}" font-size="{size}" text-anchor="middle">{escape(w["text"])}</text>'
                )
        for p in o.get("ports", []):
            x, y = p["point"]
            html.append(f'<circle cx="{x}" cy="{y}" r="2.1" fill="#df6100"/>')
    net = getattr(s, "recognition", {}).get("network", {})
    if g["links"] and net.get("openTips"):
        for e in net["lines"]:
            if e["a"] in net["openTips"] or e["b"] in net["openTips"]:
                x, y = e["a"]
                u, v = e["b"]
                path(f"M{x} {y} L{u} {v}", "#058156", 2.1)
        for x, y in net["openTips"]:
            html.append(
                f'<circle cx="{x}" cy="{y}" r="3" fill="white" stroke="#b74916" stroke-width="1.6"/>'
            )
    if draft:
        for k in draft.get("body", []) + draft.get("lines", []):
            pen(k, "#da4c09")
    return "".join(html)


def render(s, g, box, w, h, draft=None):
    import cairo

    x, y, b, c = box
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="{x} {y} {b - x} {c - y}" preserveAspectRatio="none">'
        + commands(s, g, box, draft)
        + "</svg>"
    )
    canvas = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(canvas)
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    import gi

    gi.require_version("Rsvg", "2.0")
    from gi.repository import Rsvg

    bounds = Rsvg.Rectangle()
    bounds.width = w
    bounds.height = h
    Rsvg.Handle.new_from_data(svg.encode()).render_document(ctx, bounds)
    return canvas


def frame(original, s, g, box, compare, draft=None):
    import cairo

    x, y, b, c = box
    scale = min(1020 / (b - x), 850 / (c - y))
    w, h = round((b - x) * scale), round((c - y) * scale)
    width, height = 2 * (w + 50), h + 66
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(0.946, 0.962, 0.975)
    ctx.paint()

    def label(px, py, t, size=14):
        ctx.set_source_rgb(0.09, 0.20, 0.29)
        ctx.select_font_face("DejaVu Sans")
        ctx.set_font_size(size)
        ctx.move_to(px, py)
        ctx.show_text(t)

    def rulers(ox):
        for i in range(11):
            label(ox + w * i / 10 - 10, 51, str(i * 10))
            label(ox - 35, 61 + h * i / 10, str(i * 10))
            ctx.set_source_rgba(0.22, 0.33, 0.45, 0.14)
            ctx.set_line_width(0.65)
            ctx.move_to(ox + w * i / 10, 56)
            ctx.line_to(ox + w * i / 10, 56 + h)
            ctx.move_to(ox, 56 + h * i / 10)
            ctx.line_to(ox + w, 56 + h * i / 10)
            ctx.stroke()

    buf = BytesIO()
    original.crop((x * 3, y * 3, b * 3, c * 3)).resize((w, h), Image.LANCZOS).save(
        buf, format="PNG"
    )
    buf.seek(0)
    ctx.set_source_surface(cairo.ImageSurface.create_from_png(buf), 40, 56)
    ctx.paint()
    label(40, 24, "A   PDF", 19)
    rulers(40)
    if compare:
        ctx.set_source_surface(render(s, g, box, w, h, draft), 90 + w, 56)
        ctx.paint()
        label(90 + w, 24, "B   REBUILD" + ("   /   DRAFT" if draft else ""), 19)
        rulers(90 + w)
    else:
        label(90 + w, 24, "B   HIDDEN", 19)
    stream = BytesIO()
    surface.write_to_png(stream)
    stream.seek(0)
    return Image.open(stream).convert("RGB")
