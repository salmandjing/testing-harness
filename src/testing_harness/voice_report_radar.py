"""The voice profile: a run's eight voice scores drawn as one shape (voice_report), the round's
means filled, each scored call outlined when there is more than one, and the pass bars dashed.

Drawn only from what the record holds, never filled in: an axis is drawn only for a score the
round's means hold, a call's outline only when it holds every drawn axis, and the bar's shape
only when the record holds a bar for every drawn axis (records from before bars were kept hold
none). Fewer than three axes draw nothing: a shape needs three. A score is placed on a scale of
1 to 5 (1 at the centre), clamped to it, never read as 1 when missing. A mean below its bar marks
its label and its dot, in words as well as colour. The picture has a title and a description that
say every value, for a reader who cannot see it; the meters beside it say them too. Pure: it
returns text."""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence

from testing_harness import voice_scores
from testing_harness.voice_rounds import amount

# The axes' short names: the meters beside the picture carry the full ones.
SHORT = {
    "clarity": "Clarity",
    "listening": "Listening",
    "turn_taking": "Turn-taking",
    "pacing": "Pacing",
    "naturalness": "Naturalness",
    "brevity": "Brevity",
    "empathy_tone": "Empathy",
    "confidence": "Confidence",
}
LOW, HIGH = 1.0, 5.0  # the scale's ends: a score of 1 sits at the centre
RADIUS = 92.0
LABEL_GAP = 14.0  # from the outer ring to a label
# Room around the rings for the labels: the widest label is about 75 units at its size.
SIDE, TOP = 84.0, 26.0
MIN_AXES = 3


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _axes(means: Mapping[str, object]) -> list[str]:
    return [key for key in voice_scores.DIMENSION_LABELS if amount(means.get(key)) is not None]


def _point(index: int, count: int, value: float) -> tuple[float, float]:
    """Where `value` sits on axis `index` of `count`, the first axis straight up."""
    angle = 2 * math.pi * index / count - math.pi / 2
    share = (min(max(value, LOW), HIGH) - LOW) / (HIGH - LOW)
    return share * RADIUS * math.cos(angle), share * RADIUS * math.sin(angle)


def _points(values: Sequence[float]) -> str:
    count = len(values)
    return " ".join(
        f"{x:.1f},{y:.1f}" for x, y in (_point(i, count, v) for i, v in enumerate(values))
    )


def _label(index: int, count: int, key: str, low: bool) -> str:
    angle = 2 * math.pi * index / count - math.pi / 2
    x = (RADIUS + LABEL_GAP) * math.cos(angle)
    y = (RADIUS + LABEL_GAP) * math.sin(angle)
    anchor = "middle" if abs(x) < 6 else ("start" if x > 0 else "end")
    # a label above the shape sits on its line, one below hangs from it
    shift = -2 if y < -6 else (10 if y > 6 else 4)
    css = "rd-label low" if low else "rd-label"
    return (
        f'<text x="{x:.1f}" y="{y + shift:.1f}" text-anchor="{anchor}" class="{css}">'
        f"{_e(SHORT[key])}</text>"
    )


def _below(means: Mapping[str, object], bars: Mapping[str, object], key: str) -> bool:
    mean, bar = amount(means.get(key)), amount(bars.get(key))
    return mean is not None and bar is not None and mean < bar


def _described(
    axes: Sequence[str], means: Mapping[str, object], bars: Mapping[str, object], calls: int
) -> str:
    """Every value in words: the picture's description."""
    said = []
    for key in axes:
        bar = amount(bars.get(key))
        part = f"{voice_scores.DIMENSION_LABELS[key]} {voice_scores.shown(means[key])}"
        if bar is not None:
            part += f" (bar {voice_scores.shown(bars[key])}" + (
                ", below it)" if _below(means, bars, key) else ")"
            )
        said.append(part)
    across = f"Means across {calls} scored call{'s' if calls != 1 else ''}" if calls else "Means"
    return f"{across}, out of 5: " + "; ".join(said) + "."


def svg(
    means: Mapping[str, object],
    bars: Mapping[str, object],
    calls: Sequence[Mapping[str, object]],
    *,
    ident: str = "rd",
) -> str:
    """The voice profile as an inline SVG; "" when fewer than three scores can be drawn. `calls`
    are the scored calls' own scores; `ident` names its title and description."""
    axes = _axes(means)
    if len(axes) < MIN_AXES:
        return ""
    count = len(axes)
    rings = "".join(
        f'<polygon points="{_points([level] * count)}" class="rd-ring'
        f'{" outer" if level == HIGH else ""}"/>'
        for level in (2.0, 3.0, 4.0, 5.0)
    )
    spokes = "".join(
        f'<line x1="0" y1="0" x2="{x:.1f}" y2="{y:.1f}" class="rd-spoke"/>'
        for x, y in (_point(i, count, HIGH) for i in range(count))
    )
    scale = "".join(
        f'<text x="4" y="{-(level - LOW) / (HIGH - LOW) * RADIUS + 3.5:.1f}" class="rd-scale">'
        f"{level:g}</text>"
        for level in (2.0, 3.0, 4.0, 5.0)
    )
    full = [c for c in calls if all(amount(c.get(k)) is not None for k in axes)]
    outlines = (
        "".join(
            f'<polygon points="{_points([amount(c[k]) or LOW for k in axes])}" class="rd-call"/>'
            for c in full
        )
        if len(full) > 1
        else ""
    )
    bar_values = [amount(bars.get(k)) for k in axes]
    bar = (
        f'<polygon points="{_points([b for b in bar_values if b is not None])}" class="rd-bar"/>'
        if all(b is not None for b in bar_values)
        else ""
    )
    mean_values = [amount(means[k]) or LOW for k in axes]
    dots = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{4.5 if low else 3.2}" '
        f'class="rd-dot{" low" if low else ""}"/>'
        for (x, y), low in (
            (_point(i, count, v), _below(means, bars, axes[i])) for i, v in enumerate(mean_values)
        )
    )
    labels = "".join(_label(i, count, k, _below(means, bars, k)) for i, k in enumerate(axes))
    scored = int(amount(means.get("calls")) or 0)
    width, height = 2 * (RADIUS + LABEL_GAP + SIDE), 2 * (RADIUS + LABEL_GAP + TOP)
    box = f"{-width / 2:g} {-height / 2:g} {width:g} {height:g}"
    return (
        f'<svg class="radar" viewBox="{box}" role="img" '
        f'aria-labelledby="{ident}-t {ident}-d">'
        f'<title id="{ident}-t">Voice profile</title>'
        f'<desc id="{ident}-d">{_e(_described(axes, means, bars, scored))}</desc>'
        f"{rings}{spokes}{scale}{outlines}{bar}"
        f'<polygon points="{_points(mean_values)}" class="rd-mean"/>{dots}{labels}</svg>'
    )


def legend(
    means: Mapping[str, object], bars: Mapping[str, object], calls: Sequence[Mapping[str, object]]
) -> str:
    """What each line of the picture is, for the lines it draws."""
    axes = _axes(means)
    if len(axes) < MIN_AXES:
        return ""
    scored = int(amount(means.get("calls")) or 0)
    full = [c for c in calls if all(amount(c.get(k)) is not None for k in axes)]
    items = [f'<li><i class="lg-mean"></i>Mean of {scored} scored call{"s" * (scored != 1)}</li>']
    if len(full) > 1:
        items.append('<li><i class="lg-call"></i>Each call</li>')
    if all(amount(bars.get(k)) is not None for k in axes):
        items.append('<li><i class="lg-bar"></i>Pass bar</li>')
    if any(_below(means, bars, k) for k in axes):
        items.append('<li><i class="lg-low"></i>Mean below its bar</li>')
    return f'<ul class="rd-legend">{"".join(items)}</ul>'
