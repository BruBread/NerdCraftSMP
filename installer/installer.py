"""NerdCraft installer GUI (tkinter). Layout and wording follow layout.html.

GUI:  python installer.py [--manifest <url-or-path>]
CLI:  python installer.py --cli --manifest <path> --mode potato --keep cinematic,hud --dir <folder> [--launchers none|official,prism]
"""
import argparse
import os
import queue
import shutil
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import core
import launchers

# Colours from layout.html :root (dark).
BG, WIN, PANEL, PANEL2, LINE = "#04061a", "#070b26", "#0b1233", "#101940", "#1d2a5e"
TEXT, MUTED, ACCENT, INK, SOFT = "#eef1fb", "#a7b2d8", "#e3b538", "#1a1300", "#142057"
WARN, WARN_SOFT = "#f0894a", "#3a2420"
FONT = ("Segoe UI", 10)
STEPS = ["1. Version", "2. Features", "3. Folder", "4. Install", "5. Done"]
LAUNCHER_DESC = {
    "official": "Adds a NerdCraft profile. Close the launcher first.",
    "sk": "Gets the same NerdCraft profile as the official launcher.",
    "tl": "TLauncher only has one folder, so the pack goes in there. Your old mods and settings get moved to a nerdcraft-backup folder first.",
    "prism": "Adds a NerdCraft instance. Prism grabs NeoForge on its own.",
}


def style(root):
    root.configure(bg=WIN)
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=WIN, foreground=TEXT, font=FONT, bordercolor=LINE, lightcolor=PANEL2, darkcolor=PANEL2,
                troughcolor=PANEL, fieldbackground=PANEL, focuscolor=ACCENT, selectbackground=SOFT, selectforeground=TEXT)
    for name, bg in (("TFrame", WIN), ("Panel.TFrame", PANEL), ("Card.TFrame", PANEL), ("Sel.TFrame", SOFT), ("Warn.TFrame", WARN_SOFT)):
        s.configure(name, background=bg)
    s.configure("TLabel", background=WIN, foreground=TEXT)
    s.configure("Muted.TLabel", foreground=MUTED)
    s.configure("H1.TLabel", font=("Segoe UI", 15, "bold"))
    s.configure("H2.TLabel", font=("Segoe UI", 11, "bold"))
    for bg in (PANEL, SOFT, WARN_SOFT):
        key = {PANEL: "P", SOFT: "S", WARN_SOFT: "W"}[bg]
        s.configure(f"{key}.TLabel", background=bg)
        s.configure(f"{key}Muted.TLabel", background=bg, foreground=MUTED)
        s.configure(f"{key}Bold.TLabel", background=bg, font=("Segoe UI", 10, "bold"))
        s.configure(f"{key}H2.TLabel", background=bg, font=("Segoe UI", 13, "bold"))
        s.configure(f"{key}.TCheckbutton", background=bg)
        s.map(f"{key}.TCheckbutton", background=[("active", bg)], indicatorcolor=[("selected", ACCENT), ("!selected", PANEL2)])
    s.configure("TButton", background=PANEL2, foreground=TEXT, padding=(14, 6), borderwidth=1)
    s.map("TButton", background=[("disabled", PANEL), ("active", LINE)], foreground=[("disabled", LINE)])
    s.configure("Small.TButton", padding=(8, 2), font=("Segoe UI", 9))
    s.configure("Accent.TButton", background=ACCENT, foreground=INK, font=("Segoe UI", 10, "bold"))
    s.map("Accent.TButton", background=[("disabled", PANEL2), ("active", "#f0c75a")], foreground=[("disabled", LINE)])
    s.configure("TEntry", foreground=TEXT, insertcolor=TEXT, padding=6)
    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL, bordercolor=LINE)


class Scroll(ttk.Frame):
    """Vertical scrolling frame; put children in .inner."""

    def __init__(self, parent):
        super().__init__(parent)
        c = tk.Canvas(self, bg=WIN, highlightthickness=0, height=300)
        sb = ttk.Scrollbar(self, orient="vertical", command=c.yview)
        self.inner = ttk.Frame(c)
        self.inner.bind("<Configure>", lambda e: c.configure(scrollregion=c.bbox("all")))
        win = c.create_window((0, 0), window=self.inner, anchor="nw")
        c.bind("<Configure>", lambda e: c.itemconfigure(win, width=e.width))
        c.configure(yscrollcommand=sb.set)
        c.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        c.bind_all("<MouseWheel>", lambda e: c.yview_scroll(-e.delta // 120, "units") if c.winfo_ismapped() else None)


class App:
    def __init__(self, root, manifest_src):
        self.root, self.src = root, manifest_src
        self.m = None
        self.screen = 0
        self.mode = None
        self.keep = {}  # feature id -> BooleanVar
        self.state = core.read_state(core.DEFAULT_DIR)
        self.installing = self.installed = False
        self.q = queue.Queue()
        self.result = None

        root.title("NerdCraft Installer")
        root.geometry("820x560")
        root.minsize(720, 520)
        style(root)

        self.steps_bar = ttk.Frame(root, padding=(20, 10, 20, 0))
        self.steps_bar.pack(fill="x")
        self.step_labels = []
        for i, name in enumerate(STEPS):
            f = ttk.Frame(self.steps_bar)
            f.pack(side="left", fill="x", expand=True, padx=2)
            lbl = ttk.Label(f, text=name, style="Muted.TLabel", font=("Segoe UI", 9))
            lbl.pack(anchor="w")
            bar = tk.Frame(f, height=3, bg=LINE)
            bar.pack(fill="x", pady=(3, 0))
            self.step_labels.append((lbl, bar))

        foot = ttk.Frame(root, style="Panel.TFrame", padding=(20, 10))
        foot.pack(side="bottom", fill="x")
        tk.Frame(root, height=1, bg=LINE).pack(side="bottom", fill="x")
        self.back = ttk.Button(foot, text="Back", command=lambda: self.go(-1))
        self.back.pack(side="left")
        self.next = ttk.Button(foot, text="Next", style="Accent.TButton", command=self.on_next)
        self.next.pack(side="right")
        self.foot_note = ttk.Label(foot, style="PMuted.TLabel")
        self.foot_note.pack(side="right", padx=12)

        self.main = ttk.Frame(root, padding=(20, 14))
        self.main.pack(fill="both", expand=True)
        self.loading()

    # ------------------------------------------------------------ loading

    def loading(self):
        for w in self.main.winfo_children():
            w.destroy()
        self.back.state(["disabled"])
        self.next.state(["disabled"])
        ttk.Label(self.main, text="Loading the pack info...", style="H1.TLabel").pack(anchor="w")
        threading.Thread(target=self._load, daemon=True).start()
        self.root.after(100, self.poll)

    def _load(self):
        try:
            self.q.put(("manifest", core.load_manifest(self.src)))
        except core.InstallError as e:
            self.q.put(("manifest_err", str(e)))

    def load_failed(self, msg):
        for w in self.main.winfo_children():
            w.destroy()
        ttk.Label(self.main, text="Couldn't reach GitHub", style="H1.TLabel").pack(anchor="w")
        ttk.Label(self.main, text="Check your internet and try again.\n\n" + msg, style="Muted.TLabel", wraplength=740).pack(anchor="w", pady=8)
        ttk.Button(self.main, text="Try again", command=self.loading).pack(anchor="w")

    def loaded(self, m):
        self.m = m
        feats = [f["id"] for f in m["features"]]
        st = self.state or {}
        self.keep = {f: tk.BooleanVar(value=f in st.get("keep", [])) for f in feats}
        self.mode = st.get("mode")
        self.path = tk.StringVar(value=str(core.DEFAULT_DIR))
        self.path.trace_add("write", lambda *a: self.refresh())
        self.launchers = launchers.detect()
        picked = st.get("launchers")
        self.lvars = {l.id: tk.BooleanVar(value=l.found and (picked is None or l.id in picked)) for l in self.launchers}
        for w in self.main.winfo_children():
            w.destroy()
        self.screens = [self.build_welcome(), self.build_features(), self.build_folder(), self.build_install(), self.build_done()]
        self.show()

    # ------------------------------------------------------------ screens

    def frame(self):
        return ttk.Frame(self.main)

    def h1(self, parent, text, sub=None):
        lbl = ttk.Label(parent, text=text, style="H1.TLabel")
        lbl.pack(anchor="w")
        if sub:
            ttk.Label(parent, text=sub, style="Muted.TLabel", wraplength=760).pack(anchor="w", pady=(2, 12))
        return lbl

    def banner(self, parent, text, warn=False):
        f = tk.Frame(parent, bg=WARN_SOFT if warn else SOFT, highlightthickness=1, highlightbackground=WARN if warn else ACCENT)
        tk.Label(f, text=text, bg=f["bg"], fg=TEXT, font=FONT, wraplength=740, justify="left").pack(anchor="w", padx=10, pady=8)
        return f

    def build_welcome(self):
        f = self.frame()
        if self.state:
            self.banner(f, f"Found your old install in {core.DEFAULT_DIR} ({self.state.get('mode', '?').title()}, "
                           f"{self.state.get('date', '')[:10]}). Your picks are filled in and your keybinds stay the same.").pack(fill="x", pady=(0, 12))
        self.h1(f, "Welcome to NerdCraftSMP", "Pick whichever one your PC can handle. You can run this again later to switch.")
        cards = ttk.Frame(f)
        cards.pack(fill="both", expand=True)
        cards.columnconfigure((0, 1), weight=1, uniform="c")
        self.cards = {}
        data = [
            ("full", "Good PC", "Full", "The full NerdCraftSMP experience",
             ["Every animation, particle, wave and weather effect",
              f"About {self.mb('full')} MB to download", "Best with 16 GB of RAM"]),
            ("potato", "8 GB RAM", "Potato", "Everything you need to join, just without it being pretty!",
             ["Pick which extras you want to keep", "Low graphics settings out of the box", "Runs on 8 GB laptops"]),
        ]
        for col, (mode, tag, name, desc, bullets) in enumerate(data):
            c = tk.Frame(cards, bg=PANEL, highlightthickness=2, highlightbackground=LINE, takefocus=1, cursor="hand2")
            c.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 7, 7 if col == 0 else 0))
            parts = [
                tk.Label(c, text=f" {tag} ", bg=PANEL2, fg=TEXT, font=("Segoe UI", 8)),
                tk.Label(c, text=name, font=("Segoe UI", 14, "bold")),
                tk.Label(c, text=desc, wraplength=330, justify="left", font=FONT),
                tk.Label(c, text="\n".join("•  " + b for b in bullets), justify="left", wraplength=330, font=FONT),
            ]
            for i, w in enumerate(parts):
                if i:
                    w.configure(bg=PANEL, fg=MUTED if i == 3 else TEXT)
                w.pack(anchor="w", padx=16, pady=(16 if i == 0 else 4, 0))
            for w in [c] + parts:
                w.bind("<Button-1>", lambda e, m=mode: self.pick(m))
            c.bind("<space>", lambda e, m=mode: self.pick(m))
            c.bind("<Return>", lambda e, m=mode: self.pick(m))
            self.cards[mode] = (c, parts)
        return f

    def mb(self, mode):
        if not self.m:
            return 0
        return round(core.download_size(self.m, mode, [k for k, v in self.keep.items() if v.get()]) / 1e6)

    def pick(self, mode):
        self.mode = mode
        self.refresh()

    def build_features(self):
        f = self.frame()
        self.h1(f, "Pick what to keep", "Ticked stuff gets installed. Unticked stuff doesn't.")
        quick = ttk.Frame(f)
        quick.pack(fill="x", pady=(0, 8))
        rec = {x["id"] for x in self.m["features"] if x.get("recommended")}
        for text, ids in (("Recommended for 8 GB", rec), ("Select all", set(self.keep)), ("Select none", set())):
            ttk.Button(quick, text=text, style="Small.TButton", command=lambda ids=ids: self.set_keep(ids)).pack(side="left", padx=(0, 8))
        self.count = ttk.Label(quick, style="Muted.TLabel", font=("Segoe UI", 9))
        self.count.pack(side="right")
        sc = Scroll(f)
        sc.pack(fill="both", expand=True)
        for feat in self.m["features"]:
            row = ttk.Frame(sc.inner, style="Panel.TFrame", padding=(10, 6))
            row.pack(fill="x", pady=(0, 6), padx=(0, 6))
            row.columnconfigure(2, weight=1)
            ttk.Checkbutton(row, variable=self.keep[feat["id"]], style="P.TCheckbutton", command=self.refresh).grid(row=0, column=0)
            ttk.Label(row, text=feat["name"], style="PBold.TLabel", width=18).grid(row=0, column=1, sticky="w")
            ttk.Label(row, text=feat["desc"], style="PMuted.TLabel", wraplength=420).grid(row=0, column=2, sticky="w")
            more = ttk.Label(row, text=feat.get("contents", ""), style="PMuted.TLabel", wraplength=620, font=("Segoe UI", 9))
            btn = ttk.Button(row, text="What's in it", style="Small.TButton")
            btn.configure(command=lambda m=more: m.grid_remove() if m.winfo_ismapped() else m.grid(row=1, column=1, columnspan=3, sticky="w", pady=(4, 0)))
            btn.grid(row=0, column=3, padx=(8, 0))
        ttk.Label(f, text="You always get: HUD Compass, Just Zoom, Dynamic Crosshair, roxy, JEI, the world map, voice chat, and the FPS mods "
                          "(Sodium, ImmediatelyFast, FerriteCore, ModernFix, Entity Culling).",
                  style="Muted.TLabel", wraplength=760, font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 0))
        return f

    def set_keep(self, ids):
        for k, v in self.keep.items():
            v.set(k in ids)
        self.refresh()

    def build_folder(self):
        f = self.frame()
        self.h1(f, "Install folder", "NerdCraft goes in its own folder so it doesn't mess with your normal Minecraft.")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.path).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=self.browse).pack(side="left", padx=(8, 0))
        self.space = ttk.Label(f, style="Muted.TLabel")
        self.space.pack(anchor="w", pady=(6, 6))
        self.foreign = self.banner(f, "There's already a different Minecraft install in here. Its mods would get replaced, so pick an empty folder.", warn=True)
        ttk.Label(f, text="Your launchers", style="H2.TLabel").pack(anchor="w", pady=(10, 0))
        self.launch_note = ttk.Label(f, text="Pick which ones to set up. NeoForge gets installed for you.", style="Muted.TLabel")
        self.launch_note.pack(anchor="w")
        for l in self.launchers:
            r = ttk.Frame(f, style="Panel.TFrame", padding=(10, 5))
            r.pack(fill="x", pady=(5, 0))
            r.columnconfigure(2, weight=1)
            cb = ttk.Checkbutton(r, variable=self.lvars[l.id], style="P.TCheckbutton", command=self.refresh)
            cb.grid(row=0, column=0, sticky="n")
            ttk.Label(r, text=l.name + ("" if l.found else " (not found)"), style="PBold.TLabel", width=26).grid(row=0, column=1, sticky="nw")
            ttk.Label(r, text=LAUNCHER_DESC.get(l.id, ""), style="PMuted.TLabel", wraplength=470, font=("Segoe UI", 9)).grid(row=0, column=2, sticky="w")
            if not l.found:
                cb.state(["disabled"])
        ttk.Label(f, text="Using CurseForge, Modrinth or ATLauncher? You'll have to set those up yourself. The last page shows how.",
                  style="Muted.TLabel", font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 0))
        return f

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.path.get(), title="Pick a folder for NerdCraft")
        if d:
            self.path.set(str(Path(d)))

    def is_foreign(self):
        p = Path(self.path.get())
        return (p / "mods").is_dir() and core.read_state(p) is None

    def build_install(self):
        f = self.frame()
        self.sum_title = self.h1(f, "Ready to install")
        self.summary = tk.Frame(f, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.summary.pack(fill="x", pady=(8, 10))
        self.prog_wrap = ttk.Frame(f)
        self.prog_steps = ttk.Frame(self.prog_wrap)
        self.prog_steps.pack(fill="x", pady=(0, 6))
        self.bar = ttk.Progressbar(self.prog_wrap, maximum=1000)
        self.bar.pack(fill="x")
        self.log = tk.Text(self.prog_wrap, height=8, bg=PANEL, fg=MUTED, font=("Consolas", 9), relief="flat",
                           highlightthickness=1, highlightbackground=LINE, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, pady=(8, 0))
        return f

    def fill_summary(self):
        for w in self.summary.winfo_children():
            w.destroy()
        off = [x["name"] for x in self.m["features"] if not self.keep[x["id"]].get()]
        rows = [("Version", "Full" if self.mode == "full" else "Potato")]
        if self.mode == "potato":
            rows += [("Left out", ", ".join(off) or "Nothing"),
                     ("Graphics", "Render distance 6, mipmaps 0, Fast graphics, no clouds or shadows, particles Minimal")]
        else:
            rows.append(("Includes", "Everything"))
        rows += [("Folder", self.path.get()),
                 ("Launchers", ", ".join(l.name for l in self.chosen()) or "None (manual setup)"),
                 ("Download", f"Up to {self.mb(self.mode)} MB from GitHub. Updates only grab what changed.")]
        for i, (k, v) in enumerate(rows):
            tk.Label(self.summary, text=k, bg=PANEL, fg=MUTED, font=FONT).grid(row=i, column=0, sticky="nw", padx=(12, 12), pady=2)
            tk.Label(self.summary, text=v, bg=PANEL, fg=TEXT, font=FONT, wraplength=560, justify="left").grid(row=i, column=1, sticky="w", pady=2)

    def build_done(self):
        f = self.frame()
        self.h1(f, "You're all set!", "How to play:")
        self.done_lines = ttk.Frame(f)
        self.done_lines.pack(fill="x")
        self.ram = ttk.Label(f, style="Muted.TLabel", wraplength=760)
        self.ram.pack(anchor="w", pady=(10, 10))
        ttk.Button(f, text="Open folder", command=lambda: os.startfile((self.result or {}).get("targets", [self.path.get()])[0])).pack(anchor="w")
        return f

    def fill_done(self):
        for w in self.done_lines.winfo_children():
            w.destroy()
        ids = {l.id for l in self.chosen()}
        lines = []
        if ids & {"official", "sk"}:
            lines.append(("Official launcher / SKlauncher:", "pick the NerdCraft profile and hit Play."))
        if "tl" in ids:
            vid = (self.result or {}).get("version_id") or f"neoforge-{self.m['neoforge']}"
            bk = (self.result or {}).get("tl_backup")
            lines.append(("TLauncher:", f"pick {vid} from the version list." + (f" Your old mods and settings are in {bk}." if bk else "")))
        if "prism" in ids:
            lines.append(("Prism:", "start the NerdCraft instance. The first launch downloads NeoForge, so give it a minute."))
        lines.append(("Anything else:", f"make a NeoForge {self.m['neoforge']} profile and point its game folder at {self.path.get()}."))
        for i, (a, b) in enumerate(lines, 1):
            r = ttk.Frame(self.done_lines)
            r.pack(fill="x", pady=3)
            ttk.Label(r, text=f"{i}. {a}", font=("Segoe UI", 10, "bold")).pack(side="left", anchor="n")
            ttk.Label(r, text=b, wraplength=520).pack(side="left", padx=(6, 0))
        self.ram.configure(text=f"Give Minecraft at least {'6' if self.mode == 'full' else '4'} GB of RAM in your launcher.")

    # ------------------------------------------------------------ navigation

    def chosen(self):
        return [l for l in self.launchers if l.found and self.lvars[l.id].get()]

    def order(self):
        return [0, 1, 2, 3, 4] if self.mode == "potato" else [0, 2, 3, 4]

    def go(self, d):
        o = self.order()
        self.screen = o[max(0, min(len(o) - 1, o.index(self.screen) + d))]
        self.show()

    def show(self):
        for i, s in enumerate(self.screens):
            if i == self.screen:
                s.pack(fill="both", expand=True)
            else:
                s.pack_forget()
        if self.screen == 3:
            self.fill_summary()
        if self.screen == 4:
            self.fill_done()
        self.refresh()

    def refresh(self):
        if not self.m:
            return
        for i, (lbl, bar) in enumerate(self.step_labels):
            on = i == self.screen
            skip = self.mode == "full" and i == 1
            lbl.configure(style="TLabel" if on else "Muted.TLabel", foreground=LINE if skip else "")
            bar.configure(bg=ACCENT if on else LINE)
        for mode, (c, parts) in self.cards.items():
            bg = SOFT if mode == self.mode else PANEL
            c.configure(bg=bg, highlightbackground=ACCENT if mode == self.mode else LINE)
            for w in parts[1:]:
                w.configure(bg=bg)
        self.count.configure(text=f"{sum(v.get() for v in self.keep.values())} of {len(self.keep)} kept")
        foreign = self.is_foreign()
        if foreign:
            self.foreign.pack(fill="x", after=self.space, pady=(0, 4))
        else:
            self.foreign.pack_forget()
        try:
            p = Path(self.path.get())
            anc = next(a for a in [p, *p.parents] if a.exists())
            free = f" Free on {anc.anchor}: {shutil.disk_usage(anc).free // 10**9} GB."
        except (StopIteration, OSError):
            free = ""
        self.space.configure(text=f"Needs about {self.mb(self.mode or 'full') + 100} MB.{free}")

        if self.installed:
            self.sum_title.configure(text="Done!")
        elif self.installing:
            self.sum_title.configure(text="Installing, hang tight...")
        else:
            self.sum_title.configure(text="Ready to update" if self.state else "Ready to install")

        b, n = self.back, self.next
        b.state(["disabled"] if self.screen == 0 or self.installing or self.installed else ["!disabled"])
        bad = (self.screen == 0 and not self.mode) or (self.screen == 2 and (foreign or not self.path.get().strip())) or self.installing
        n.state(["disabled"] if bad else ["!disabled"])
        n.configure(text="Close" if self.screen == 4 else ("Next" if self.installed else ("Update" if self.state else "Install")) if self.screen == 3 else "Next")
        self.foot_note.configure(text="Pick one to continue" if self.screen == 0 and not self.mode else "")

    def on_next(self):
        if self.screen == 3 and not self.installed:
            return self.start_install()
        if self.screen == 4:
            return self.root.destroy()
        self.go(1)

    # ------------------------------------------------------------ install

    def start_install(self):
        while True:
            running = launchers.launcher_running()
            if not running:
                break
            if not messagebox.askretrycancel("Close your launcher",
                                             f"{', '.join(running)} is open. Close it first, otherwise it can undo the new profile.\n\nRetry once it's closed."):
                return
        ids = [l.id for l in self.chosen()]
        names = []
        if any(i in core.FORGE_LAUNCHERS for i in ids):
            if launchers.find_java() is None:
                names.append("Get Java")
            names.append("Install NeoForge")
        self.step_names = ["Download pack", "Verify files"] + names + ["Install mods", "Apply configs", "Set up launchers", "Done"]
        for w in self.prog_steps.winfo_children():
            w.destroy()
        self.step_widgets = {}
        for n in self.step_names:
            w = tk.Label(self.prog_steps, text=n, bg=WIN, fg=MUTED, font=("Segoe UI", 8), highlightthickness=1, highlightbackground=LINE, padx=4, pady=2)
            w.pack(side="left", fill="x", expand=True, padx=(0, 4))
            self.step_widgets[n] = w
        self.cur_step = 0
        self.prog_wrap.pack(fill="both", expand=True)
        self.installing = True
        self.refresh()
        keep = [k for k, v in self.keep.items() if v.get()]
        args = (self.m, self.mode, keep, Path(self.path.get()), ids)
        threading.Thread(target=self._work, args=args, daemon=True).start()

    def _work(self, *args):
        q = self.q
        try:
            res = core.install(*args, log=lambda s: q.put(("log", s)), progress=lambda d, t: q.put(("prog", d, t)),
                               step=lambda n: q.put(("step", n)))
            q.put(("done", res))
        except (core.InstallError, launchers.LauncherError, OSError) as e:
            q.put(("error", str(e)))
        except Exception as e:  # show anything else too, the log stays up
            q.put(("error", f"{type(e).__name__}: {e}"))

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "manifest":
                    self.loaded(msg[1])
                elif kind == "manifest_err":
                    self.load_failed(msg[1])
                elif kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", msg[1] + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "step":
                    if msg[1] in self.step_names:
                        self.cur_step = self.step_names.index(msg[1])
                    for i, n in enumerate(self.step_names):
                        w = self.step_widgets[n]
                        w.configure(bg=SOFT if i < self.cur_step else WIN, fg=TEXT if i <= self.cur_step else MUTED,
                                    highlightbackground=ACCENT if i == self.cur_step else LINE)
                    self.bar["value"] = 1000 * self.cur_step / len(self.step_names)
                elif kind == "prog":
                    d, t = msg[1], msg[2]
                    frac = d / t if t else 0
                    self.bar["value"] = 1000 * (self.cur_step + frac) / len(self.step_names)
                elif kind == "done":
                    self.result = msg[1]
                    self.installing, self.installed = False, True
                    self.bar["value"] = 1000
                    for w in self.step_widgets.values():
                        w.configure(bg=SOFT, fg=TEXT, highlightbackground=LINE)
                    self.refresh()
                elif kind == "error":
                    self.installing = False
                    self.refresh()
                    messagebox.showerror("Install failed", msg[1])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


def cli(a):
    m = core.load_manifest(a.manifest or core.MANIFEST_URL)
    ids = [] if a.launchers in (None, "none", "") else a.launchers.split(",")
    keep = [k for k in (a.keep or "").split(",") if k]
    last = [-1]

    def prog(d, t):
        pct = int(100 * d / t) if t else 0
        if pct // 10 != last[0]:
            last[0] = pct // 10
            print(f"  {pct}%")

    res = core.install(m, a.mode, keep, Path(a.dir or core.DEFAULT_DIR), ids, log=print, progress=prog,
                       step=lambda n: print(f"== {n}"))
    print(res)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--manifest")
    ap.add_argument("--mode", choices=["full", "potato"], default="potato")
    ap.add_argument("--keep")
    ap.add_argument("--dir")
    ap.add_argument("--launchers")
    a = ap.parse_args()
    if a.cli:
        return cli(a)
    root = tk.Tk()
    App(root, a.manifest or core.MANIFEST_URL)
    root.mainloop()


if __name__ == "__main__":
    main()
