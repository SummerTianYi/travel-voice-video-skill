"""Fit shots to the narration, so that nobody hand-tunes `in` and `weight` against it.

The storyboard still decides which pictures appear for which words. This only decides where inside a
registered stretch a clip starts, how the shots of one sentence share its time, and drops a second
shot of the same words when there is no room for it.
"""
from pathlib import Path

from common import is_photo, norm, shot_limits
from materials import LONG_CLIP

SLACK = 0.05


def shows(tags, says):
    says = norm(says or '')
    return not says or any(norm(tag) and norm(tag) in says for tag in tags)


def distance(stretch, wanted):
    """0 when `wanted` starts inside the stretch; its very end belongs to the next one."""
    begin, end = stretch
    return 0 if begin - SLACK <= wanted < end - SLACK else max(begin - wanted, wanted - end, 0) + SLACK


class Footage:
    """Registered stretches of every clip and which parts of them are still unused."""

    def __init__(self, register):
        self.free = {}
        for path, entry in register.items():
            if is_photo(path) or entry.get('usable') is not True:
                continue
            parts = entry.get('parts')
            if not parts:
                seconds = entry.get('seconds', 0)
                parts = [{'from': 0, 'to': seconds, 'shows': entry.get('shows', [])}] if 0 < seconds <= LONG_CLIP else []
            self.free[path] = [(float(p['from']), float(p['to']), p.get('shows', [])) for p in parts]

    def options(self, shot):
        """Unused (from, to) stretches showing what the shot says; None for files this does not manage."""
        stretches = self.free.get(Path(shot['src']).resolve())
        if stretches is None:
            return None
        return [(a, b) for a, b, tags in stretches if shows(tags, shot.get('says'))]

    def point(self, shot, stretch):
        """How much a stretch is about these words: a tag that few stretches carry counts for more."""
        says = norm(shot.get('says') or '')
        stretches = self.free.get(Path(shot['src']).resolve(), [])
        tags = next((t for a, b, t in stretches if (a, b) == stretch), [])
        return sum(1 / sum(tag in other for _, _, other in stretches)
                   for tag in tags if norm(tag) and norm(tag) in says)

    def place(self, shot, need):
        """Set shot['in'] to a stretch long enough, as close to the requested one as possible."""
        options = self.options(shot)
        if options is None:
            return None
        wanted = shot.get('in')
        long_enough = [(a, b) for a, b in options if b - a >= need - SLACK]
        if not long_enough:
            return f"{Path(shot['src']).name} 没有剩下 {need:.2f} 秒且画面对得上的片段"
        if wanted is None:
            a, b = max(long_enough, key=lambda s: (self.point(shot, s), s[1] - s[0]))
            start = a
        else:
            a, b = min(long_enough, key=lambda s: distance(s, wanted))
            fits = a - SLACK <= wanted and wanted + need <= b + SLACK
            start = wanted if fits else min(max(wanted, a), max(a, b - need))
        shot['in'] = round(start, 3)
        self.take(shot['src'], start, start + need)
        return None

    def take(self, source, begin, end):
        path = Path(source).resolve()
        left = []
        for a, b, tags in self.free.get(path, []):
            if end <= a or begin >= b:
                left.append((a, b, tags))
                continue
            if begin - a > SLACK:
                left.append((a, begin, tags))
            if b - end > SLACK:
                left.append((end, b, tags))
        self.free[path] = left

    def limits(self, group, pace):
        """(comfortable, absolute) longest seconds for each shot of one group."""
        chosen, claims = [], {}
        for shot in group:
            options = None if is_photo(shot['src']) else self.options(shot)
            if not options:
                chosen.append(None)
                continue
            wanted = shot.get('in')
            if wanted is None:
                a, b = max(options, key=lambda s: (-claims.get((shot['src'], s), 0), self.point(shot, s), s[1] - s[0]))
            else:
                a, b = min(options, key=lambda s: distance(s, wanted))
            key = (shot['src'], (a, b))
            claims[key] = claims.get(key, 0) + 1
            chosen.append(key)
        result = []
        for shot, key in zip(group, chosen):
            longest = shot_limits(pace, shot['src'])[1]
            room = (key[1][1] - key[1][0]) / claims[key] if key else float('inf')
            result.append((min(longest, room), room))
        return result


def trim(group, seconds, pace):
    """Drop later shots of the same words while there is not enough time to see each of them."""
    group, dropped = list(group), []
    while len(group) > 1:
        spare = [i for i in range(1, len(group))
                 if group[i].get('says') == group[i - 1].get('says') and 'duration' not in group[i]]
        if not spare or sum(shot_limits(pace, s['src'])[0] for s in group) <= seconds + 0.1 * len(group):
            break
        dropped.append(group.pop(spare[-1]))
    return group, dropped


def share(weights, limits, seconds):
    """Split `seconds` by weight without giving any shot more than its footage can supply."""
    lengths = [0.0] * len(weights)
    for level in (0, 1):
        open_ = [i for i in range(len(weights)) if limits[i][level] - lengths[i] > 1e-9]
        while open_ and seconds - sum(lengths) > 1e-9:
            spare = seconds - sum(lengths)
            total = sum(weights[i] for i in open_)
            full = [i for i in open_ if lengths[i] + spare * weights[i] / total >= limits[i][level]]
            if not full:
                for i in open_:
                    lengths[i] += spare * weights[i] / total
                break
            for i in full:
                lengths[i] = limits[i][level]
                open_.remove(i)
    lengths[-1] += seconds - sum(lengths)   # nothing left that fits: the last shot reports the problem
    return lengths
