"""Experimental open-set city evidence. Never writes a transcript or picks a destination."""
from dataclasses import dataclass
from collections import defaultdict
import re
import numpy as np


@dataclass(frozen=True)
class Evidence:
    city: str
    form: str
    start: int
    stop: int
    score: float
    free: float
    alternate: float
    literal: bool


def softmax(logits):
    if logits.ndim != 2 or not len(logits) or not np.isfinite(logits).all():
        raise ValueError("CTC scores")
    x = logits.astype(np.float64)
    x -= x.max(axis=1, keepdims=True)
    z = np.exp(x)
    return z / z.sum(axis=1, keepdims=True)


def ctc(p, branches, blank):
    """Exact sequence masses on this interval, including blank and repeated letters.

    Only appends a symbol to a state behind a separator or a different symbol.
    Uses ordinary probabilities in float64. Very low masses may underflow to zero
    on long clips, so the caller never compares ratios without absolute support.
    """
    lengths = np.asarray([len(b) for b in branches], dtype=int)
    n = len(branches)
    if not n:
        return np.zeros(0)
    symbols = np.full((n, 2*max(lengths)+1), blank, dtype=np.int32)
    for i,b in enumerate(branches):
        symbols[i, 1:2*len(b):2] = b
    skip = ((symbols[:, 2:] != blank) & (symbols[:, :-2] != symbols[:, 2:]))
    state = np.zeros(symbols.shape, dtype=np.float64)
    state[:, 0] = 1.
    for row in p:
        curr = state.copy()
        curr[:, 1:] += state[:, :-1]
        curr[:, 2:] += state[:, :-2] * skip
        state = curr * row[symbols]
    end = 2 * lengths
    rows = np.arange(n)
    return state[rows, end] + (lengths>0)*state[rows, end-1]


def segments(ids, blank, space):
    """Free greedy words and their intervals: stop at every emitted space."""
    words, tokens = [], []
    left = 0
    last = blank
    for i, idx in enumerate(ids):
        if idx == space:
            if tokens:
                words.append((tuple(tokens),left,i))
                tokens = []
            left = i+1
        elif idx != blank and idx != last:
            tokens.append(int(idx))
        last = idx
    if tokens:
        words.append((tuple(tokens),left,len(ids)))
    return words


def forms(name):
    # Conservative productive endings for the demo's single-word -ск names.
    # No hand-written acoustic variants. Other names are nominative only.
    surface = name.casefold()
    suffixes = ("",)
    if surface.endswith("ск"):
        suffixes += ("е","а","у","ом","іде","ідегі","інде","і","ке","тің","те","тегі")
    return [surface+s for s in suffixes]


class Gazetteer:
    def __init__(self, names, labels):
        names = sorted(set(n.strip() for n in names))
        if not names or len(names)>128 or not all(re.fullmatch(r"[^\W\d_]{4,25}", s) for s in names):
            raise ValueError("use only a small, approved, single-word city lexicon")
        self.labels = tuple(labels)
        lookup = {name: i for i,name in enumerate(self.labels)}
        self.blank, self.space = lookup["<blk>"], lookup[" "]
        variant = {}
        for name in names:
            for form in forms(name):
                if form in variant and variant[form] != name:
                    raise ValueError("ambiguous case form")
                variant[form] = name
        self.forms = variant
        self.paths = {word: tuple(lookup[x] for x in word) for word in variant}
        self.minimum = min(map(len, self.paths))
        self.maximum = max(map(len, self.paths))

    def letters(self, tokens):
        return "".join(self.labels[i] for i in tokens)

    def evidence(self, logits):
        if logits.ndim!=2 or logits.shape[1]!=len(self.labels):
            raise ValueError("wrong alphabet")
        prob = softmax(logits)
        pieces = segments(prob.argmax(axis=1), self.blank, self.space)
        words = [self.letters(ids) for ids,_,_ in pieces]
        scores = []
        for i,(tokens, left, right) in enumerate(pieces):
            # Consider only whole words, including a possible erroneous internal
            # space. A merged multi-word proposal is diagnostic only.
            for width in (1, 2):
                if width==2:
                    if i+1 == len(pieces):
                        continue
                    extra,_,right = pieces[i+1]
                    tokens = (*tokens, self.space, *extra)
                if len(tokens)<self.minimum-3 or len(tokens)>self.maximum+2 or right-left>120:
                    continue
                window = prob[left:right]
                support = window.max(axis=0)
                # A path that includes an undetected name character is not
                # recovered by fitting a dictionary to the other letters.
                choices = [text for text,seq in self.paths.items()
                           if len(seq)<=len(window) and all(support[x]>=1e-4 for x in seq)]
                if not choices:
                    continue
                masses = ctc(window, [tokens,*(self.paths[x] for x in choices)], self.blank)
                free = float(masses[0])
                by_name = defaultdict(list)
                for text,value in zip(choices, masses[1:], strict=True):
                    by_name[self.forms[text]].append((float(value), text))
                groups = sorted(((sum(v for v,_ in options),name,max(options)[1])
                                 for name,options in by_name.items()),reverse=True)
                for mass,name,form in groups:
                    if mass<1e-10:
                        continue
                    alt = max((v for v,k,_ in groups if k!=name), default=0.)
                    scores.append(Evidence(name,form,i,i+width,mass,free,alt,
                                           self.forms.get(self.letters(tokens))==name))
        return words, sorted(scores,key=lambda e:e.score,reverse=True)

    def lookup(self, logits):
        """API for a clarification hint only. Empty result means no safe hint."""
        words, scores = self.evidence(logits)
        return decide(words,scores)["strict"]


AMBIGUOUS = frozenset(("или", "либо", "не", "нет", "и", "әлде", "немесе",
                       "емес", "жоқ", "және", "пен", "па", "пе", "не"))


def decide(words, scores):
    answer = dict(strict=None, guarded=None, liberal=None)
    if not scores or AMBIGUOUS.intersection(words):
        return answer
    first = scores[0]
    rival = max([first.alternate] + [e.score for e in scores[1:] if e.city!=first.city])
    if first.score < 10*rival or rival>.01:
        return answer
    if first.score>=.01 and first.score>=.01*first.free:
        answer["liberal"] = first.city
    if first.stop!=first.start+1:
        return answer
    if first.score>=.15 and first.score>=.25*first.free:
        answer["guarded"] = first.city
    if first.score>=.80 and first.literal:
        answer["strict"] = first.city
    return answer
