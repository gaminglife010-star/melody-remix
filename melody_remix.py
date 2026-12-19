"""
MelodyRemix - generate NEW melody ideas from a MIDI melody.

1. Reads a MIDI melody (monophonic line, highest note is used).
2. Analyzes key / rhythm / contour.
3. Generates new melodies (different mode + root, new rhythm, loosened contour).
4. Rejects any result that is too similar to the original.
5. Saves accepted results as .mid files.
"""
import os
import random
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

import mido

TPB = 480  # ticks per beat for output files

MODES = {
    "Major": [0, 2, 4, 5, 7, 9, 11],
    "Minor": [0, 2, 3, 5, 7, 8, 10],
    "Dorian": [0, 2, 3, 5, 7, 9, 10],
    "Lydian": [0, 2, 4, 6, 7, 9, 11],
    "Mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "Pentatonic Minor": [0, 3, 5, 7, 10],
    "Pentatonic Major": [0, 2, 4, 7, 9],
}
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


# ---------------------------------------------------------------- load / save
def load_melody(path):
    """Return (notes, tempo). notes = list of (pitch, duration_in_beats)."""
    mid = mido.MidiFile(path)
    tpb = mid.ticks_per_beat
    tempo = None
    events = []
    for track in mid.tracks:
        t = 0
        active = {}
        for m in track:
            t += m.time
            if m.type == "set_tempo" and tempo is None:
                tempo = m.tempo
            if m.type in ("note_on", "note_off") and getattr(m, "channel", 0) == 9:
                continue  # skip drums
            if m.type == "note_on" and m.velocity > 0:
                active[m.note] = t
            elif m.type == "note_off" or (m.type == "note_on" and m.velocity == 0):
                if m.note in active:
                    start = active.pop(m.note)
                    events.append((start, m.note, t - start))
    # keep highest note at each start time = melody line
    events.sort(key=lambda e: (e[0], -e[1]))
    notes, last_start = [], None
    for start, pitch, dur in events:
        if start == last_start:
            continue
        last_start = start
        notes.append((pitch, max(0.25, dur / tpb)))
    return notes, tempo or 500000


def save_midi(path, notes, tempo):
    mid = mido.MidiFile(ticks_per_beat=TPB)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=tempo, time=0))
    for pitch, dur in notes:
        track.append(mido.Message("note_on", note=pitch, velocity=90, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=int(dur * TPB)))
    mid.save(path)


# ------------------------------------------------------------------- analysis
def analyze_key(notes):
    """Best (root, mode_name) among Major/Minor by duration-weighted fit."""
    best, best_score = (0, "Major"), -1
    for root in range(12):
        for mode in ("Major", "Minor"):
            scale = MODES[mode]
            score = sum(d for p, d in notes if (p - root) % 12 in scale)
            if (notes[-1][0] - root) % 12 == 0:
                score += 1  # ending on the tonic is a good hint
            if score > best_score:
                best, best_score = (root, mode), score
    return best


def sign(x):
    return (x > 0) - (x < 0)


# ----------------------------------------------------------------- generation
def make_variation(orig, rng):
    pitches = [n[0] for n in orig]
    durs = [n[1] for n in orig]
    _, mode = analyze_key(orig)

    target_mode = rng.choice([m for m in MODES if m != mode])
    target_root = rng.randrange(12)

    lo, hi = min(pitches) - 3, max(pitches) + 3
    while hi - lo < 12:
        hi += 1
    pool = [p for p in range(lo, hi + 1) if (p - target_root) % 12 in MODES[target_mode]]
    tonics = [i for i, p in enumerate(pool) if (p - target_root) % 12 == 0]
    if not tonics:
        return None

    # contour: invert and/or reverse the original shape, then loosen it
    ivs = [sign(b - a) for a, b in zip(pitches, pitches[1:])]
    if rng.random() < 0.5:
        ivs = [-s for s in ivs]
    if rng.random() < 0.5:
        ivs.reverse()

    n = max(4, len(orig) + rng.randint(-2, 2))

    # rhythm: shuffle original durations, then mutate some
    base = durs[:]
    rng.shuffle(base)
    rhythm = [base[i % len(base)] for i in range(n)]
    rhythm = [rng.choice([0.5, 0.5, 1, 1, 1.5, 2]) if rng.random() < 0.25 else d for d in rhythm]
    rhythm[-1] = max(rhythm[-1], 2)

    idx = rng.choice(tonics)
    out = [pool[idx]]
    for i in range(n - 2):
        s = ivs[i % len(ivs)] if ivs else 0
        if s == 0 or rng.random() < 0.3:
            s = rng.choice([-1, 1])
        # interval scaling: mostly different step sizes than a plain walk
        size = rng.choice([2, 3]) if rng.random() < 0.5 else rng.choice([1, 1, 2])
        new_idx = idx + s * size
        if new_idx < 0 or new_idx >= len(pool):
            new_idx = idx - s * size
        idx = max(0, min(len(pool) - 1, new_idx))
        out.append(pool[idx])
    # end on nearest tonic
    last = min(tonics, key=lambda t: abs(t - idx))
    out.append(pool[last])

    return list(zip(out, rhythm)), (target_root, target_mode)


# ------------------------------------------------------------ similarity check
def longest_common_run(a, b):
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def too_similar(orig, new):
    """Return a reason string if too close to the original, else None."""
    op = [p for p, _ in orig]
    np_ = [p for p, _ in new]
    oi = [b - a for a, b in zip(op, op[1:])]
    ni = [b - a for a, b in zip(np_, np_[1:])]
    if longest_common_run(oi, ni) >= 3:
        return "same interval run (4+ notes shape)"
    opair = [(i, round(d, 2)) for i, (_, d) in zip(oi, orig[1:])]
    npair = [(i, round(d, 2)) for i, (_, d) in zip(ni, new[1:])]
    if longest_common_run(opair, npair) >= 2:
        return "same interval + rhythm pair"
    m = min(len(oi), len(ni))
    if m:
        same = sum(1 for a, b in zip(oi[:m], ni[:m]) if sign(a) == sign(b))
        if same / m > 0.75:
            return "contour too close"
    if np_ == op[: len(np_)]:
        return "identical pitches"
    return None


def too_similar_global(orig, new):
    """Loose check against a whole long song: only reject long exact runs."""
    op = [p for p, _ in orig]
    np_ = [p for p, _ in new]
    oi = [b - a for a, b in zip(op, op[1:])]
    ni = [b - a for a, b in zip(np_, np_[1:])]
    if longest_common_run(oi, ni) >= 6:
        return "copies 7+ notes from the song"
    return None


# ------------------------------------------------------------------ pipeline
def run(in_path, out_dir, count, seed, log, phrase_len=8):
    orig, tempo = load_melody(in_path)
    if len(orig) < 4:
        log("Melody needs at least 4 notes.")
        return
    root, mode = analyze_key(orig)
    bpm = round(mido.tempo2bpm(tempo))
    log(f"Input: {os.path.basename(in_path)}")
    log(f"Notes: {len(orig)} | Key guess: {NOTE_NAMES[root]} {mode} | Tempo: {bpm} BPM")

    if phrase_len and len(orig) > phrase_len:
        phrases = [orig[i:i + phrase_len] for i in range(0, len(orig) - phrase_len + 1, phrase_len)]
        log(f"Long melody: split into {len(phrases)} phrases of {phrase_len} notes")
    else:
        phrases = [orig]

    rng = random.Random(seed if seed else None)
    base = os.path.splitext(os.path.basename(in_path))[0]
    os.makedirs(out_dir, exist_ok=True)

    saved, rejected = 0, 0
    for _ in range(count * 300):
        if saved >= count:
            break
        pi = rng.randrange(len(phrases))
        src = phrases[pi]
        result = make_variation(src, rng)
        if not result:
            continue
        new, (troot, tmode) = result
        if too_similar(src, new) or (len(phrases) > 1 and too_similar_global(orig, new)):
            rejected += 1
            continue
        saved += 1
        name = f"{base}_p{pi + 1:03d}_new_{saved:02d}_{NOTE_NAMES[troot]}_{tmode.replace(' ', '')}.mid"
        save_midi(os.path.join(out_dir, name), new, tempo)
        log(f"Saved {name}")
    log(f"Done: {saved} saved, {rejected} rejected as too similar.")
    if saved < count:
        log("Tip: try a different seed or a longer phrase length.")


# ------------------------------------------------------------------------ GUI
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MelodyRemix - new melody ideas from MIDI")
        self.geometry("640x520")

        self.in_var = tk.StringVar()
        self.out_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "MelodyRemix_Output"))
        self.count_var = tk.IntVar(value=5)
        self.seed_var = tk.IntVar(value=0)
        self.phrase_var = tk.IntVar(value=8)

        pad = {"padx": 8, "pady": 4}
        tk.Label(self, text="Input MIDI file(s):").grid(row=0, column=0, sticky="w", **pad)
        tk.Entry(self, textvariable=self.in_var, width=56).grid(row=0, column=1, **pad)
        tk.Button(self, text="Browse", command=self.pick_in).grid(row=0, column=2, **pad)

        tk.Label(self, text="Output folder:").grid(row=1, column=0, sticky="w", **pad)
        tk.Entry(self, textvariable=self.out_var, width=56).grid(row=1, column=1, **pad)
        tk.Button(self, text="Browse", command=self.pick_out).grid(row=1, column=2, **pad)

        tk.Label(self, text="Variations per file:").grid(row=2, column=0, sticky="w", **pad)
        tk.Spinbox(self, from_=1, to=50, textvariable=self.count_var, width=6).grid(row=2, column=1, sticky="w", **pad)

        tk.Label(self, text="Seed (0 = random):").grid(row=3, column=0, sticky="w", **pad)
        tk.Spinbox(self, from_=0, to=999999, textvariable=self.seed_var, width=8).grid(row=3, column=1, sticky="w", **pad)

        tk.Label(self, text="Phrase length (notes, 0 = whole file):").grid(row=4, column=0, sticky="w", **pad)
        tk.Spinbox(self, from_=0, to=64, textvariable=self.phrase_var, width=6).grid(row=4, column=1, sticky="w", **pad)

        tk.Button(self, text="Generate new melodies", command=self.go, height=2).grid(row=5, column=0, columnspan=3, pady=8)

        self.logbox = scrolledtext.ScrolledText(self, width=76, height=18, state="disabled")
        self.logbox.grid(row=6, column=0, columnspan=3, **pad)

    def log(self, text):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", text + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")
        self.update_idletasks()

    def pick_in(self):
        paths = filedialog.askopenfilenames(filetypes=[("MIDI", "*.mid *.midi")])
        if paths:
            self.in_var.set(";".join(paths))

    def pick_out(self):
        d = filedialog.askdirectory()
        if d:
            self.out_var.set(d)

    def go(self):
        paths = [p for p in self.in_var.get().split(";") if p.strip()]
        if not paths:
            messagebox.showwarning("MelodyRemix", "Choose at least one MIDI file.")
            return
        for p in paths:
            try:
                run(p, self.out_var.get(), self.count_var.get(), self.seed_var.get(), self.log, self.phrase_var.get())
            except Exception as e:  # keep the GUI alive
                self.log(f"Error on {os.path.basename(p)}: {e}")


if __name__ == "__main__":
    App().mainloop()
