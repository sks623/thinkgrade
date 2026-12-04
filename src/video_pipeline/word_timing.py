from difflib import SequenceMatcher
import math
import re

from .content import normalize


ALIASES = {
    "h5n1": ("h five n one", "h 5 n 1", "ଏଚ ପାଞ୍ଚ ଏନ ଏକ", "ଏଚ ଫାଇଭ ଏନ ୱାନ"),
    "nasa": ("ନାସା", "n a s a"),
    "voyager": ("ଭଏଜର", "ଭୟେଜର", "ଭୋୟେଜର"),
    "icar nihsad": ("icar nih sad", "i c a r n i h s a d", "ଆଇସିଏଆର ନିହସାଦ"),
    "2 3 2 1a": ("2 3 2 1 a", "two three two one a", "two point three point two point one a",
                 "ଦୁଇ ତିନି ଦୁଇ ଏକ ଏ"),
    "light day": ("lightday", "ଲାଇଟ ଡେ"),
    "kilometres": ("kilometers",),
    "swayamprep": ("swayam prep", "ସ୍ୱୟଂ ପ୍ରେପ"),
    "un": ("u n", "ୟୁ ଏନ", "ୟୁଏନ"),
    "rbi": ("r b i", "ଆର ବି ଆଇ", "ଆରବିଆଇ"),
    "isro": ("i s r o", "ଇସ୍ରୋ", "ଆଇ ଏସ ଆର ଓ"),
    "drdo": ("d r d o", "ଡିଆରଡିଓ", "ଡି ଆର ଡି ଓ"),
    "upsc": ("u p s c", "ୟୁପିଏସସି", "ୟୁ ପି ଏସ ସି"),
    "opsc": ("o p s c", "ଓପିଏସସି", "ଓ ପି ଏସ ସି"),
    "ossc": ("o s s c", "ଓଏସଏସସି"),
    "osssc": ("o s s s c", "ଓଏସଏସଏସସି"),
    "odisha": ("ଓଡ଼ିଶା", "ଓଡିଶା"),
    "current affairs": ("କରେଣ୍ଟ ଅଫେୟାର୍ସ", "କରେଣ୍ଟ ଆଫେୟାର୍ସ"),
}
TAGS = re.compile(r"<(?:short pause|long pause|breath|chuckle)>")
FILLER = {"a", "the", "of", "in", "is", "did", "and", "to", "as", "which", "what"}


def tokens(value):
    return [word for word in TAGS.sub(" ", value).split() if normalize(word)]


def _stream(words):
    atoms = [(atom, i) for i, word in enumerate(words) for atom in normalize(word).split()]
    alternatives = [(tuple(normalize(variant).split()), canonical)
                    for canonical, aliases in ALIASES.items() for variant in (canonical, *aliases)]
    alternatives.sort(key=lambda pair: -len(pair[0]))
    out, index = [], 0
    while index < len(atoms):
        for pattern, canonical in alternatives:
            end = index + len(pattern)
            if tuple(a for a, _ in atoms[index:end]) == pattern:
                out.append((canonical, atoms[index][1], atoms[end - 1][1]))
                index = end
                break
        else:
            atom, word = atoms[index]
            out.append((atom, word, word))
            index += 1
    return out


def align_transcript(text, heard, duration):
    """Return measured spans with indices into the locked display tokens."""
    expected = tokens(text)
    measured = []
    for word in heard:
        start, end = word["start"], word["end"]
        if (normalize(word["text"]) and math.isfinite(start) and math.isfinite(end)
                and 0 <= start < end <= duration + 0.02
                and (not measured or start >= measured[-1]["start"])):
            measured.append(dict(word, end=min(end, duration)))
    wanted, actual = _stream(expected), _stream([w["text"] for w in measured])
    match = SequenceMatcher(None, [x[0] for x in wanted], [x[0] for x in actual], autojunk=False)
    paired = {a + n: b + n for a, b, width in match.get_matching_blocks() for n in range(width)}
    spans, indices = [], set()
    i = 0
    while i < len(wanted):
        _, first, last = wanted[i]
        j = i + 1
        while j < len(wanted) and wanted[j][1] <= last:
            last = max(last, wanted[j][2])
            j += 1
        if all(n in paired for n in range(i, j)):
            b, e = paired[i], paired[j - 1]
            contiguous = e - b == j - i - 1
            if contiguous and (b == 0 or actual[b - 1][2] < actual[b][1]) and (
                    e + 1 == len(actual) or actual[e][2] < actual[e + 1][1]):
                start, end = measured[actual[b][1]]["start"], measured[actual[e][2]]["end"]
                if start < end and (not spans or start >= spans[-1]["end"] - 0.05):
                    spans.append({"text": " ".join(expected[first:last + 1]), "first": first,
                                  "last": last, "start": start, "end": end})
                    indices.update(range(first, last + 1))
        i = j
    critical = set(i for i, w in enumerate(expected) if normalize(w) not in FILLER)
    return {"spans": spans, "coverage": len(indices) / max(1, len(expected)),
            "heard_coverage": len(paired) / max(1, len(actual)),
            "critical_matched": critical.issubset(indices), "all_matched": len(indices) == len(expected)}
