"""Plain Python counts used to check the agent's verdicts by hand. No model involved.
Usage: python ground_truth.py label [label ...]"""
import collections
import json
import re
import sys
from pathlib import Path

from factchecker import tools

HERE = Path(__file__).resolve().parent


def facts(label):
    item = json.loads((HERE / "listings.json").read_text(encoding="utf-8"))[label]
    base = HERE.parent
    pack = tools.Pack(base / item["zip"], (base / item["listing"]).read_text(encoding="utf-8"))
    names = [n for n in pack.names]
    print("=====", label, "files:", len(names), "zip MB: %.1f" % ((base / item["zip"]).stat().st_size / 1e6))
    print("by extension:", dict(collections.Counter(n.rsplit(".", 1)[-1] for n in names)))
    print("text files:", [n for n in names if n.lower().endswith((".txt", ".md", ".json"))])
    folders = collections.Counter(n.rsplit("/", 1)[0] for n in names if "/" in n)
    print("folders:", dict(folders) if len(folders) <= 90 else len(folders))
    images = [n for n in names if n.lower().endswith(tools.IMAGE_EXT)]
    if images:
        c = collections.Counter()
        for n in images:
            im = pack.image(n)
            c[(im.width, im.height, im.mode)] += 1
        print("image (w,h,mode):", dict(c))
    audio = [n for n in names if n.lower().endswith(tools.AUDIO_EXT)]
    if audio:
        c = collections.Counter()
        for n in audio:
            r, ch, bits, _, _ = pack.audio(n)
            c[(n.rsplit(".", 1)[-1], r, ch, bits)] += 1
        print("audio (ext,rate,ch,bits):", dict(c))
        fam = collections.Counter(re.sub(r"_\d+\.wav$", "", n.rsplit("/", 1)[-1]) for n in audio if n.endswith(".wav"))
        print("wav families:", dict(fam))
        loops = [n for n in audio if "loop" in n.lower() and n.endswith(".wav")]
        print("loop wavs:", len(loops), "passing loop test:", sum(tools.audio_seam(pack.audio(n)[4]) for n in loops))


if __name__ == "__main__":
    for label in sys.argv[1:]:
        facts(label)
