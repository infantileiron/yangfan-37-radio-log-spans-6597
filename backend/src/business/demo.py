from random import Random

BANDS = ("31 米", "41 米", "49 米")


def demo_rows():
    rng = Random(371129)
    rows = []
    for split, tag, count in (("训练","T",180),("校准","C",60),("留出","H",60),("待处理","P",6)):
        for idx in range(count):
            if tag == "P":
                raw, clear, overlap, spill, reels = [
                    (42,16,5,.25,2),(55,51,6,.05,4),(45,22,6,.24,3),(87,68,10,.11,5),
                    (60,25,4,.43,5),(65,44,12,.08,5),
                ][idx]
                usable = None
            else:
                raw = rng.uniform(22,110)
                clear = raw*rng.uniform(.33,.94)
                overlap = clear*rng.uniform(.04,.48)
                spill, reels = rng.uniform(.03,.6),rng.randint(1,7)
                usable = max(0, min(clear, .98*clear-.90*overlap-9*spill+.4*reels+rng.gauss(0,1.9)))
            rows.append(dict(sample_id=f"HB-{tag}{idx+1:02d}",split=split,band=BANDS[idx%3],raw=raw,
                             clear=clear,overlap=overlap,spill=spill,reels=reels,usable=usable))
    return rows
