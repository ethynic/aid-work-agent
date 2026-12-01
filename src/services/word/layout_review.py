"""Compare editable source content and saved DOCX at the same physical positions."""

from bisect import bisect_left
from collections import Counter, defaultdict
import re

from .layout import layout_regions, unique_paragraphs
from .layout_text import text_groups
from .placeholders import iter_scalar_placeholder_spans


_NUMBER = r"\d+(?:[,，]\d{3})*(?:\.\d+)?"
_CURRENCY_CODES = r"USD|CNY|RMB|EUR"
_CURRENCY = rf"(?:[$€¥￥]|\b(?:{_CURRENCY_CODES})\s)"
_UNIT = (
    r"(?:[%％]|个百分点|亿元|万元|美元|欧元|万|元|工作日|天|个月|分|人|项|件|倍"
    rf"|(?:{_CURRENCY_CODES}|days?|weeks?|months?|people|persons?|items?|units?)\b)"
)
_BUSINESS_NUMBER = re.compile(
    rf"(?<!\d)(?<!\d[.,，])(?:{_CURRENCY}\s*{_NUMBER}(?!\d|[.,，]\d)|{_NUMBER}\s*{_UNIT})",
    re.IGNORECASE,
)
_INLINE_CONTROLS = re.compile(r"[\r\n\t]")


def _common_prefix_length(left, right):
    return next((index for index, (old, new) in enumerate(zip(left, right)) if old != new),
                min(len(left), len(right)))


def _common_affixes(original, value):
    prefix = _common_prefix_length(original, value)
    suffix = _common_prefix_length(original[prefix:][::-1], value[prefix:][::-1])
    return prefix, suffix


def _inside_changed_range(start, end, length, prefix, suffix):
    return prefix <= start and end <= length - suffix


def _replaced_placeholders(operations):
    """Pair markers entirely replaced within one write, even across text groups."""
    retained = {}
    for ranges in operations:
        replacements, changed_ranges = [], []
        for group, left, right, value in ranges:
            original = group.text[left:right]
            if value == original:
                continue
            prefix, suffix = _common_affixes(original, value)
            changed_ranges.append((group, left, right, prefix, suffix))
            segments = _INLINE_CONTROLS.split(value)
            length = sum(map(len, segments))
            offset = 0
            for segment in segments:
                for start, end, name, syntax in iter_scalar_placeholder_spans(segment):
                    if _inside_changed_range(offset + start, offset + end, length, prefix, suffix):
                        replacements.append(((group, left, right), offset + start, offset + end, name, syntax))
                offset += len(segment)
        if not replacements:
            continue
        source = Counter(
            (name, syntax)
            for group, left, right, prefix, suffix in changed_ranges
            for start, end, name, syntax in iter_scalar_placeholder_spans(group.text)
            if left <= start and end <= right
            and _inside_changed_range(start - left, end - left, right - left, prefix, suffix)
        )
        for position, start, end, name, syntax in replacements:
            marker = name, syntax
            if source[marker]:
                retained.setdefault(position, []).append((start, end, name, syntax))
                source[marker] -= 1
    return retained


def _placeholder_fragments(groups, retained):
    """Project each marker's surviving characters into the saved paragraph."""
    offset = 0
    for group in groups:
        text = group.text
        delta, previous = 0, 0
        original_ranges = []
        for start, end, value in sorted(group.edits):
            visible_value = _INLINE_CONTROLS.sub("", value)
            original = text[start:end]
            if value == visible_value == original:
                continue
            # Identical affixes still belong to the source even inside a wider write.
            prefix, suffix = _common_affixes(original, value)
            original_ranges.append((previous, start + prefix, delta))
            for new_start, new_end, name, syntax in retained.get((group, start, end), ()):
                base = offset + start + delta
                yield name, syntax, ((base + new_start, base + new_end),)
            delta += len(visible_value) - (end - start)
            previous = end - suffix
        original_ranges.append((previous, len(text), delta))
        for start, end, name, syntax in iter_scalar_placeholder_spans(text):
            fragments = []
            for left, right, shift in original_ranges:
                shared_start, shared_end = max(start, left), min(end, right)
                if shared_start < shared_end:
                    base = offset + shift
                    fragments.append((base + shared_start, base + shared_end))
            if fragments:
                yield name, syntax, tuple(fragments)
        offset += len(text) + delta


def _retained_markers(source, saved):
    """Match each source and saved marker at most once by same-name overlap."""
    positions = defaultdict(list)
    for name, syntax, (position,) in saved:
        positions[name, syntax].append(position)
    for name, syntax, fragments in source:
        candidates = positions[name, syntax]
        # Saved placeholders are ordered and disjoint. Only one can start
        # before the first fragment and still intersect it.
        first = max(0, bisect_left(candidates, (fragments[0][0],)) - 1)
        last = bisect_left(candidates, (fragments[-1][1],))
        scores = [
            sum(max(0, min(end, right) - max(start, left)) for start, end in fragments)
            for left, right in candidates[first:last]
        ]
        best = max(scores, default=0)
        if best:
            candidates.pop(first + scores.index(best))
            yield name, syntax


def _business_numbers(text):
    return (re.sub(r"\s+", "", match.group()).casefold() for match in _BUSINESS_NUMBER.finditer(text))


def _paragraph_numbers(groups):
    # Word tabs and soft breaks can separate a value from its unit. Domains such
    # as a field, link or drawing make a hard boundary.
    chunks, pending = [], []
    for group in groups:
        pending.append(group.text)
        if group.separator:
            pending.append(group.separator)
        else:
            chunks.append("".join(pending))
            pending.clear()
    if pending:
        chunks.append("".join(pending))
    return Counter(number for chunk in chunks for number in _business_numbers(chunk))


def review_snapshot(document, edits=None):
    """Capture positions after row assembly; the original XML stays untouched."""
    seen, snapshot = set(), {}
    planned_groups = edits.paragraphs if edits is not None else {}
    retained = _replaced_placeholders(edits.match_ranges) if edits is not None else {}
    for region in layout_regions(document):
        for index, paragraph in unique_paragraphs(region, seen):
            groups = planned_groups.get(paragraph._p)
            if groups is None:
                groups = text_groups(paragraph)
            positions = sorted(_placeholder_fragments(groups, retained), key=lambda marker: marker[2][0])
            numbers = _paragraph_numbers(groups)
            if positions or numbers:
                snapshot[region.coord, index] = positions, numbers
    return snapshot


def compare_review(source, saved, preserved, declared_samples, report):
    declared = {number for sample in declared_samples for number in _business_numbers(sample)}
    placeholders, numbers = Counter(), Counter()
    for location, (projected_markers, original_numbers) in source.items():
        if location not in saved:
            continue
        coord, _ = location
        saved_markers, saved_numbers = saved[location]
        for name, syntax in _retained_markers(projected_markers, saved_markers):
            if name not in preserved:
                placeholders[name, syntax, coord] += 1
        numbers[coord] += sum(count for number, count in (original_numbers & saved_numbers).items()
                              if number not in declared)

    for (name, syntax, coord), count in placeholders.items():
        key = "unfilled_placeholders" if syntax == "double_brace" else "possible_unfilled_placeholders"
        report[key].append({"name": name, "syntax": syntax, "coord": coord, "count": count})
    for coord, count in numbers.items():
        if count:
            report["suspected_sample_locations"].append({"coord": coord, "count": count})
    if report["unfilled_placeholders"]:
        report["errors"].append({
            "code": "unfilled_placeholders",
            "affected_count": sum(item["count"] for item in report["unfilled_placeholders"]),
        })
