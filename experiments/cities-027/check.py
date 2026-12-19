import os
for k in ("VECLIB_MAXIMUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[k] = "1"
from city_ctc import ctc, segments, softmax, Gazetteer, decide
from collections import Counter
from itertools import product
import numpy as np

def test():
    # Exactly enumerate acoustic paths, incl. repeated letters.
    rng = np.random.default_rng(21)
    for size in range(1,7):
        probs = softmax(rng.normal(size=(size,3)))
        mass = Counter()
        for path in product(range(3),repeat=size):
            collapsed = tuple(symbol for i,symbol in enumerate(path)
                              if symbol!=2 and (not i or symbol!=path[i-1]))
            mass[collapsed] += float(np.prod(probs[np.arange(size),path]))
        result=ctc(probs,list(mass),2)
        np.testing.assert_allclose(result,list(mass.values()),rtol=1e-13,atol=1e-13)
        np.testing.assert_allclose(result.sum(),1.,rtol=1e-13,atol=1e-13)
    assert segments((1,1,2,1,0,0,1,2),2,0)==[((1,1),0,4),((1,),6,8)]
    names=["Астана","Алматы"]
    alphabet=tuple(sorted(set("астналмыкоирпже ")))+("<blk>",)
    def fake(text, scale=30.):
        ids=[alphabet.index(c) for c in text]
        p=np.zeros((len(ids),len(alphabet)))
        p[np.arange(len(ids)),ids]=scale
        return p
    decoder=Gazetteer(names,alphabet)
    assert decoder.lookup(fake("астана"))=="Астана"
    assert decoder.lookup(fake("астана или алматы")) is None
    assert decoder.lookup(fake("алматы астана")) is None
    assert decoder.lookup(fake("алмато")) is None
    assert decoder.lookup(fake("алматы",scale=.1)) is None
    assert decoder.lookup(fake("не астана")) is None
    assert decoder.lookup(fake("алматы"))=="Алматы"
    assert decoder.lookup(fake("пастана")) is None
    # Unsupported and ambiguous forms cannot be silently dropped.
    for words in ([], ["Новое Село"], ["Томск","Томске"]):
        try:
            Gazetteer(words,alphabet)
        except ValueError:
            continue
        raise AssertionError("unsupported vocabulary")
    print("CTC exact mass, word boundaries, open set and abstention passed")


if __name__=="__main__":
    test()
