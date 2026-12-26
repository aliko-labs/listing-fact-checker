"""Read-only checks over the download zip and the listing. Nothing is extracted to disk."""
import collections
import fnmatch
import io
import json
import re
import struct
import wave
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
AUDIO_EXT = (".wav", ".ogg")


class Pack:
    def __init__(self, zip_path, listing_text):
        self.zip = zipfile.ZipFile(zip_path)
        self.names = [n for n in self.zip.namelist() if not n.endswith("/")]
        self.zip_mb = round(Path(zip_path).stat().st_size / 1e6, 1)
        self.listing = listing_text

    def match(self, glob, ext=None):
        """Case-insensitive glob over full paths inside the zip; '*' also crosses '/'."""
        pattern = glob.lower()
        hits = [n for n in self.names if fnmatch.fnmatchcase(n.lower(), pattern)
                or fnmatch.fnmatchcase(n.lower(), "*/" + pattern)]
        return [n for n in hits if not ext or n.lower().endswith(ext)]

    def image(self, name):
        return Image.open(io.BytesIO(self.zip.read(name)))

    def audio(self, name):
        """(rate, channels, bits or None, seconds, samples or None)."""
        data = self.zip.read(name)
        if name.lower().endswith(".wav"):
            with wave.open(io.BytesIO(data)) as w:
                rate, ch, width, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
                raw = w.readframes(n)
            samples = None
            if width == 2:
                samples = np.frombuffer(raw, dtype="<i2").reshape(-1, ch).astype(np.float64) / 32768.0
            return rate, ch, width * 8, n / rate, samples
        head = data.index(b"\x01vorbis")
        ch = data[head + 11]
        rate = struct.unpack_from("<I", data, head + 12)[0]
        last = data.rindex(b"OggS")
        granule = struct.unpack_from("<q", data, last + 6)[0]
        return rate, ch, None, granule / rate, None


def image_seam(img, skip_flat=False):
    """Ratio of the wrap-around edge step to the normal neighbour step, per axis."""
    a = np.asarray(img.convert("RGBA"), dtype=np.float64)
    a[..., :3] *= a[..., 3:] / 255.0
    out = {}
    for key, axis in (("x", 1), ("y", 0)):
        inner = np.abs(np.diff(a, axis=axis)).mean(axis=(1 - axis, 2))
        first, last = a.take(0, axis=axis), a.take(-1, axis=axis)
        seam = np.abs(first - last).mean()
        if skip_flat:  # nearest-neighbour upscales: most neighbour steps are exactly 0
            inner = inner[inner > 0] if (inner > 0).any() else inner
        limit = max(np.percentile(inner, 99) * 1.25, 2.0)
        out[key] = bool(seam <= limit)
    return out


def audio_seam(samples):
    steps = np.abs(np.diff(samples, axis=0)).max(axis=1)
    jump = np.abs(samples[0] - samples[-1]).max()
    return bool(jump <= max(np.percentile(steps, 99.9), 0.01))


def _dist(values, limit=8):
    c = collections.Counter(values)
    out = {str(k): v for k, v in c.most_common(limit)}
    if len(c) > limit:
        out["other_values"] = len(c) - limit
    return out


# ---------------------------------------------------------------- v1: first draft, per-file rows

def v1_list_files(pack, glob="*"):
    hits = pack.match(glob)
    return {"total": len(hits), "files": hits[:200]}


def v1_count_files(pack, pattern):
    rx = re.compile(pattern)
    hits = [n for n in pack.names if rx.search(n)]
    return {"count": len(hits), "files": hits[:100]}


def v1_image_info(pack, glob):
    hits = pack.match(glob, IMAGE_EXT)
    rows = []
    for n in hits[:100]:
        im = pack.image(n)
        rows.append({"file": n, "width": im.width, "height": im.height, "mode": im.mode, "format": im.format})
    return {"total": len(hits), "images": rows}


def v1_seam_test(pack, glob):
    hits = pack.match(glob, IMAGE_EXT + (".wav",))
    rows = []
    for n in hits[:60]:
        if n.lower().endswith(".wav"):
            rows.append({"file": n, "loops": audio_seam(pack.audio(n)[4])})
        else:
            rows.append({"file": n, **image_seam(pack.image(n))})
    return {"total": len(hits), "results": rows}


def v1_audio_info(pack, glob):
    hits = pack.match(glob, AUDIO_EXT)
    rows = []
    for n in hits[:100]:
        rate, ch, bits, secs, _ = pack.audio(n)
        rows.append({"file": n, "sample_rate": rate, "channels": ch, "bit_depth": bits, "seconds": round(secs, 2)})
    return {"total": len(hits), "audio": rows}


def read_text(pack, path):
    hits = pack.match(path)
    if not hits:
        raise ValueError("no such file in the zip: " + path)
    return {"file": hits[0], "text": pack.zip.read(hits[0]).decode("utf-8", "replace")[:3000]}


def search_listing(pack, query):
    q = query.lower()
    return {"matches": [ln.strip() for ln in pack.listing.splitlines() if q in ln.lower()][:10]}


# ---------------------------------------------------------------- v2: aggregated, compact

def _short(names, n=6):
    return [x for x in names[:n]]


def v2_list_files(pack, glob="*"):
    """Folder tree with counts per extension instead of every file name."""
    hits = pack.match(glob)
    if not hits:
        raise ValueError("nothing matches %r; top-level entries: %s" % (
            glob, sorted({n.split("/")[0] for n in pack.names})[:20]))
    folders = collections.defaultdict(collections.Counter)
    for n in hits:
        folder, _, base = n.rpartition("/")
        folders[folder or "."][base.rsplit(".", 1)[-1].lower()] += 1
    rows = ["%s: %s" % (f, " ".join("%d %s" % (v, k) for k, v in c.items())) for f, c in sorted(folders.items())]
    out = {"total": len(hits), "folders": rows[:60]}
    if len(hits) <= 15:
        out["files"] = hits
    if len(rows) > 60:
        out["folders_omitted"] = len(rows) - 60
    return out


def v2_count_files(pack, patterns):
    """Several counts in one call."""
    if isinstance(patterns, str):
        patterns = [patterns]
    out = {}
    for p in patterns[:30]:
        hits = pack.match(p)
        out[p] = {"count": len(hits), "example": hits[0] if hits else None}
    return out


def v2_image_info(pack, globs):
    if isinstance(globs, str):
        globs = [globs]
    out = {}
    for g in globs[:20]:
        hits = pack.match(g, IMAGE_EXT)
        ims = [pack.image(n) for n in hits]
        out[g] = {"count": len(hits), "sizes": _dist("%dx%d" % i.size for i in ims),
                  "modes": _dist(i.mode for i in ims), "formats": _dist(i.format for i in ims)}
    return out


def v2_seam_test(pack, globs, skip_flat=False):
    if isinstance(globs, str):
        globs = [globs]
    out = {}
    for g in globs[:20]:
        hits = pack.match(g, IMAGE_EXT + (".wav",))
        if not hits:
            out[g] = {"tested": 0, "note": "no image or wav matches"}
            continue
        images, audio = {"x": [], "y": []}, []
        n_img = n_wav = 0
        for n in hits:
            if n.lower().endswith(".wav"):
                n_wav += 1
                if not audio_seam(pack.audio(n)[4]):
                    audio.append(n)
            else:
                n_img += 1
                r = image_seam(pack.image(n), skip_flat)
                for k in "xy":
                    if not r[k]:
                        images[k].append(n)
        res = {"tested": len(hits)}
        if n_img:
            res["images"] = n_img
            for k, label in (("x", "left_right"), ("y", "top_bottom")):
                res[label + "_seamless"] = n_img - len(images[k])
                if images[k]:
                    res[label + "_failing_examples"] = _short(images[k], 4)
        if n_wav:
            res["wav_loop_ok"] = n_wav - len(audio)
            if audio:
                res["wav_loop_failing_examples"] = _short(audio, 4)
        out[g] = res
    return out


def v2_audio_info(pack, globs):
    if isinstance(globs, str):
        globs = [globs]
    out = {}
    for g in globs[:20]:
        hits = pack.match(g, AUDIO_EXT)
        info = [(n, pack.audio(n)) for n in hits]
        secs = [i[3] for _, i in info]
        out[g] = {"count": len(hits), "extensions": _dist(n.rsplit(".", 1)[-1] for n in hits),
                  "sample_rates": _dist(i[0] for _, i in info), "channels": _dist(i[1] for _, i in info),
                  "wav_bit_depths": _dist(i[2] for _, i in info if i[2]),
                  "seconds_min_max": [round(min(secs), 2), round(max(secs), 2)] if secs else None}
    return out


# ---------------------------------------------------------------- v3: fixes found in the v2 traces

def v3_list_files(pack, glob="*"):
    """v2 failed on glob="" in every run; also report the archive size (a claim v2 could not check)."""
    return {"zip_download_mb": pack.zip_mb, **v2_list_files(pack, glob or "*")}


def v3_count_files(pack, patterns):
    out = v2_count_files(pack, patterns)
    if any(v["count"] == 0 for v in out.values()):  # v2 kept guessing folder names that do not exist
        out["hint_folders"] = sorted({n.rpartition("/")[0] for n in pack.names})[:25]
    return out


def v3_seam_test(pack, globs):
    """v2 reported 4 seamless 4x upscales as not looping."""
    return v2_seam_test(pack, globs, skip_flat=True)


# ---------------------------------------------------------------- schemas

def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
L = {"type": "array", "items": {"type": "string"}}

REPORT_SCHEMA = _fn(
    "submit_report", "Submit the final fact-check report. Call once, when all claims are checked.",
    {"claims": {"type": "array", "items": {"type": "object", "properties": {
        "claim": S, "verdict": {"type": "string", "enum": ["true", "false", "cannot_check"]}, "evidence": S},
        "required": ["claim", "verdict", "evidence"]}}}, ["claims"])

V1_TOOLS = {
    "list_files": (v1_list_files, _fn("list_files", "List files in the download zip.", {"glob": S}, [])),
    "count_files": (v1_count_files, _fn("count_files", "Count files whose path matches a regex.", {"pattern": S}, ["pattern"])),
    "image_info": (v1_image_info, _fn("image_info", "Width, height, mode and format of images matching a glob.", {"glob": S}, ["glob"])),
    "seam_test": (v1_seam_test, _fn("seam_test", "Test whether images tile or WAV files loop.", {"glob": S}, ["glob"])),
    "audio_info": (v1_audio_info, _fn("audio_info", "Sample rate, channels, bit depth and length of audio matching a glob.", {"glob": S}, ["glob"])),
    "read_text": (read_text, _fn("read_text", "Read a text file from the zip.", {"path": S}, ["path"])),
    "search_listing": (search_listing, _fn("search_listing", "Find listing lines containing a phrase.", {"query": S}, ["query"])),
}

V2_TOOLS = {
    "list_files": (v2_list_files, _fn("list_files", "Folder tree of the zip with file counts per extension. Call this first.", {"glob": S}, [])),
    "count_files": (v2_count_files, _fn("count_files", "Count files for up to 30 globs in ONE call. Globs match paths inside the zip, e.g. '*/WAV/*.wav', '*loop*.wav'. Not regex.", {"patterns": L}, ["patterns"])),
    "image_info": (v2_image_info, _fn("image_info", "Size/mode/format totals over ALL images per glob. Up to 20 globs in one call.", {"globs": L}, ["globs"])),
    "seam_test": (v2_seam_test, _fn("seam_test", "Tiling test (left_right and top_bottom counted separately) for images, loop-point test for WAV, over ALL files per glob.", {"globs": L}, ["globs"])),
    "audio_info": (v2_audio_info, _fn("audio_info", "Sample rate/channel/bit-depth/length totals over ALL audio per glob.", {"globs": L}, ["globs"])),
    "read_text": (read_text, _fn("read_text", "Read a text file from the zip (e.g. LICENSE.txt).", {"path": S}, ["path"])),
    "search_listing": (search_listing, _fn("search_listing", "Find listing lines containing a phrase.", {"query": S}, ["query"])),
}


V3_TOOLS = {**V2_TOOLS,
            "list_files": (v3_list_files, V2_TOOLS["list_files"][1]),
            "count_files": (v3_count_files, V2_TOOLS["count_files"][1]),
            "seam_test": (v3_seam_test, V2_TOOLS["seam_test"][1])}


def dumps(result):
    return json.dumps(result, separators=(",", ":"))
