"""Trainer Master hub for FireRed: team picker, summary window and sprite loading in one file (needs Pillow)."""
import base64, json, os, queue, re, socket, struct, sys, threading, traceback, zlib, tkinter as tk
from tkinter import messagebox
from PIL import Image, ImageTk


# ---------------- sprites and animations (formerly py) ----------------
HERE = os.environ.get("TM_ASSETS") or os.path.dirname(os.path.abspath(__file__))   # the launcher points this at its data folder

def files(_c=[]):
    """Listed on first use, so the team picker opens without waiting. Saves are never searched."""
    if not _c:
        found = []
        for root, dirs, names in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in ("profiles", "__pycache__", "games", "backups") and not d.endswith(".app") and not d.startswith(".")]
            found += [os.path.join(root, n) for n in names]
        _c.append(found)
    return _c[0]

key = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())

def in_folder(path, folder):
    """"front" must not pick up the "front shiny" folder; shiny folders are used only when asked for."""
    name = key(os.path.basename(os.path.dirname(path)))
    return name.startswith(key(folder)) and ("shiny" in name) == ("shiny" in folder)

def find(folder, name):
    name = {"nidoranm": "nidoranma", "nidoranf": "nidoranfe"}.get(key(name), key(name))
    for f in files():
        if f.lower().endswith(".png") and key(os.path.basename(f)[:-4]) == name \
                and in_folder(f, folder):
            return Image.open(f).convert("RGBA")

def sprite(folder, name, _c={}):
    if (folder, name) not in _c:
        im = find(folder, name)
        if im and folder == "icons": im = im.crop((0, 0, im.width // 2, im.height))
        _c[folder, name] = im
    return _c[folder, name]

def background(i=1):
    f = next((f for f in files() if "backgrounds" in f.lower() and "battle" in f.lower() and f.lower().endswith(".png")), None)
    if not f: return Image.new("RGBA", (512, 288), "#cfe8c4")
    x, y = 6 + i % 3 * 243, 6 + i // 3 * 114 + (1 if i // 3 else 0)
    return Image.open(f).convert("RGBA").crop((x, y, x + 240, y + 112)).resize((512, 288), Image.NEAREST)

# item number -> (row y, column) on the item sheet (item_icons.png)
ITEM_TILES = {}
for first, last, y, col in ((1,12,42,0), (13,37,76,0), (121,132,244,0), (133,160,278,0), (161,175,303,0)):
    ITEM_TILES.update({first + i: (y, col + i) for i in range(last - first + 1)})
ITEM_TILES.update({i: (101, n) for n, i in enumerate((63,64,65,66,67,69,70,71))})
misc = {68: 35, 103: 48, 104: 49, 197: 70, 200: 69, 204: 74, 205: 75, 224: 90, 225: 91}
misc.update({i: i - 52 for i in range(73, 80)}); misc.update({i: i + 4 for i in range(39, 44)})
misc.update({i: i - 130 for i in range(206, 218)})
ITEM_TILES.update({i: (135 + n // 28 * 25, n % 28) for i, n in misc.items()})

def item_icon(item, _c={}):
    """Items not yet matched on the sheet show its ? placeholder."""
    f = os.path.join(HERE, "item_icons.png")
    if item not in _c and os.path.exists(f):
        y, x = ITEM_TILES.get(item, (396, None))
        x = 558 if x is None else 8 + 25 * x
        im = Image.open(f).convert("RGBA").crop((x, y, x + 24, y + 24))
        im.putdata([(0, 0, 0, 0) if p[:3] == (255, 127, 39) else p for p in im.getdata()])
        _c[item] = im
    return _c.get(item)

class Marshal:
    """Just enough of Ruby's Marshal format to read Essentials animation files."""
    def __init__(self, data): self.d, self.i, self.syms, self.objs = data, 2, [], []
    def byte(self): self.i += 1; return self.d[self.i - 1]
    def num(self):
        c = struct.unpack("b", bytes([self.byte()]))[0]
        if c == 0: return 0
        if c > 4: return c - 5
        if c < -4: return c + 5
        n = int.from_bytes(self.d[self.i:self.i + abs(c)], "little"); self.i += abs(c)
        return n if c > 0 else n - (1 << 8 * abs(c))
    def raw(self):
        n = self.num(); self.i += n; return self.d[self.i - n:self.i]
    def keep(self, o): self.objs.append(o); return o
    def read(self):
        t = chr(self.byte())
        if t in "0TF": return {"0": None, "T": True, "F": False}[t]
        if t == "i": return self.num()
        if t == '"': return self.keep(self.raw().decode("utf-8", "replace"))
        if t == ":": self.syms.append(self.raw().decode()); return self.syms[-1]
        if t == ";": return self.syms[self.num()]
        if t == "@": return self.objs[self.num()]
        if t == "f": return self.keep(float(self.raw().decode().split("\0")[0]))
        if t == "I":
            o = self.read()
            for _ in range(self.num()): self.read(); self.read()
            return o
        if t in "Ce": self.read(); return self.read()
        if t == "[":
            a = self.keep([]); a.extend(self.read() for _ in range(self.num())); return a
        if t == "{":
            h = self.keep({})
            for _ in range(self.num()): k = self.read(); h[k] = self.read()
            return h
        if t in "oS":
            o = self.keep({}); self.read()
            for _ in range(self.num()): k = self.read(); o[k.lstrip("@")] = self.read()
            return o
        if t == "u": self.read(); self.raw(); return self.keep(None)
        if t == "l":
            self.byte(); n = self.num(); self.i += n * 2; return self.keep(0)
        raise ValueError("unsupported Marshal type " + t)

def load_animations():
    out = {}
    def walk(o):
        if isinstance(o, dict) and "name" in o and "array" in o: out[key(o["name"] or "")] = o
        elif isinstance(o, dict): [walk(v) for v in o.values()]
        elif isinstance(o, list): [walk(v) for v in o]
    for f in files():
        if not (f.lower().endswith(".anm") or os.path.basename(f).lower().startswith("pkmnanimations")): continue
        data = open(f, "rb").read()
        if data[:2] != b"\x04\x08":
            try: data = base64.b64decode(data)
            except ValueError: continue
        try:
            if data[:2] != b"\x04\x08": data = zlib.decompress(data)
            walk(Marshal(data).read())
        except Exception as e: print("Skipped animation file", f, e)
    print(f"Loaded {len(out)} animations from {HERE}")
    if not out and any(f.lower().endswith(".zip") for f in files()):
        print("Found a .zip here: extract it first, files inside a zip are not read")
    return out

def paste(scene, im, x, y, zx=100, zy=100, angle=0, mirror=0, opacity=255):
    if not im or zx <= 0 or zy <= 0 or opacity <= 0: return
    if mirror: im = im.transpose(Image.FLIP_LEFT_RIGHT)
    im = im.resize((max(1, im.width * zx // 100), max(1, im.height * zy // 100)), Image.NEAREST)
    if angle: im = im.rotate(angle, expand=True)
    if opacity < 255: im.putalpha(im.getchannel("A").point(lambda a: a * opacity // 255))
    scene.paste(im, (int(x - im.width / 2), int(y - im.height / 2)), im)

def place(cel, user, target):
    """Essentials stores positions relative to its editor: user (128,224), target (384,96)."""
    x, y = cel[0] or 0, cel[1] or 0
    focus = cel[26] if len(cel) > 26 else 4
    if focus == 1: x, y = x - 384 + target[0], y - 96 + target[1]
    elif focus == 2: x, y = x - 128 + user[0], y - 224 + user[1]
    elif focus == 3:
        x = user[0] + (x - 128) / 256 * (target[0] - user[0])
        y = user[1] + (y - 224) / -128 * (target[1] - user[1])
    return x, y

def draw_frame(scene, anim, n, user, target, mons):
    """mons maps position -> image; pattern -1/-2 cels move and stretch the user/target sprite."""
    sheet = find("animations", anim.get("graphic") or "")
    cels = []
    for c in anim["array"][n]:
        if not c or len(c) < 9 or c[6] == 0: continue
        cels.append(c)
    moved = {user if c[7] == -1 else target for c in cels if c[7] in (-1, -2)}
    for pos, im in mons.items():
        if pos not in moved: paste(scene, im, *pos)
    for c in cels:
        p = c[7]
        if p in (-1, -2): im = mons.get(user if p == -1 else target)
        elif sheet and p >= 0 and (p // 5) * 192 < sheet.height:
            im = sheet.crop((p % 5 * 192, p // 5 * 192, p % 5 * 192 + 192, p // 5 * 192 + 192))
        else: continue
        zy = c[11] if len(c) > 11 and c[11] is not None else c[2]
        paste(scene, im, *place(c, user, target), c[2], zy, c[3] or 0, c[4], c[8])


# ---------------- PC box picker (formerly box_ui.py) ----------------
TYPES = "Normal Fighting Flying Poison Ground Rock Bug Ghost Steel ??? Fire Water Grass Electric Psychic Ice Dragon Dark".split()
W, H = 72, 70

class BoxUI:
    def __init__(self, parent, pick, summary):
        self.summary, self.candy_mode = summary, False
        self.pick, self.boxes, self.index, self.picks, self.hovered = pick, [], 0, [], None
        frame = tk.Frame(parent, bg="#586878"); frame.pack(padx=4, pady=4)
        self.data = tk.Canvas(frame, width=170, height=360, bg="#a8b8c8", highlightthickness=0); self.data.pack(side="left", padx=4, pady=4)
        right = tk.Frame(frame, bg="#586878"); right.pack(side="left", padx=4)
        head = tk.Frame(right, bg="#586878"); head.pack(fill="x", pady=4)
        tk.Button(head, text="\u25c0", command=lambda: self.turn(-1)).pack(side="left")
        tk.Button(head, text="\u25b6", command=lambda: self.turn(1)).pack(side="right")
        self.title = tk.Label(head, bg="#e8c858", font=("Courier", 14, "bold")); self.title.pack(fill="x", expand=True, padx=4)
        self.cv = tk.Canvas(right, width=6 * W, height=5 * H, bg="#d8b880", highlightthickness=0); self.cv.pack(pady=(0, 4))
        self.images = []
        self.info(None)

    def show(self, pool, allowed, picks):
        """One run of boxes per allowed type; a dual-type Pokemon is listed under both."""
        name = self.boxes[self.index][0] if self.boxes else None
        self.boxes, self.picks = [], picks
        for t in sorted(allowed if allowed is not None else range(18), key=lambda t: TYPES[t]):
            mons = [m for m in pool if t in (m[3], m[4])]
            for i in range(0, len(mons), 30):
                self.boxes.append((f"{TYPES[t].upper()} BOX {i // 30 + 1}", mons[i:i + 30]))
        names = [b[0] for b in self.boxes]
        self.index = names.index(name) if name in names else 0
        self.draw()

    def turn(self, step):
        if self.boxes:
            self.index = (self.index + step) % len(self.boxes); self.draw()

    def draw(self):
        self.cv.delete("all"); self.images = []
        title, mons = self.boxes[self.index] if self.boxes else ("NO POKEMON", [])
        self.title["text"] = f"CANDY: {title}" if self.candy_mode else title
        self.title["bg"] = "#e888b8" if self.candy_mode else "#e8c858"
        self.cv["cursor"] = "star" if self.candy_mode else ""
        for i, m in enumerate(mons):
            x, y, tag = i % 6 * W, i // 6 * H, f"m{i}"
            chosen = m[0] in self.picks
            self.cv.create_rectangle(x + 2, y + 2, x + W - 2, y + H - 2, fill="#f8e0a0" if chosen else "#d8b880",
                                     outline="#c03028" if chosen else "#d8b880", width=2, tags=tag)
            icon = sprite("icons", m[1])
            if icon:
                self.images.append(ImageTk.PhotoImage(icon))
                self.cv.create_image(x + W // 2, y + H // 2, image=self.images[-1], tags=tag)
            else:
                self.cv.create_text(x + W // 2, y + H // 2, text=m[1][:8], tags=tag)
            self.cv.create_text(x + W // 2 - 8, y + H - 9, text=f"Lv{m[2]}", font=("Courier", 8, "bold"), tags=tag)
            held = m[7] and item_icon(m[7])
            if held:
                self.images.append(ImageTk.PhotoImage(held))
                self.cv.create_image(x + W - 14, y + H - 13, image=self.images[-1], tags=tag)
            if chosen:
                self.cv.create_text(x + 11, y + 11, text=str(self.picks.index(m[0]) + 1), font=("Courier", 13, "bold"), fill="#c03028", tags=tag)
            self.cv.tag_bind(tag, "<Enter>", lambda e, m=m: self.info(m))
            self.cv.tag_bind(tag, "<Button-1>", lambda e, m=m: self.pick(m))
            # right-click is Button-2 on most Mac versions of Tk, Button-3 elsewhere
            for click in (("<Button-2>", "<Button-3>", "<Control-Button-1>") if sys.platform == "darwin" else ("<Button-3>",)):
                self.cv.tag_bind(tag, click, lambda e, m=m: self.summary(m))

    def info(self, m):
        c = self.data; c.delete("all")
        c.create_text(85, 14, text="PKMN DATA", font=("Courier", 13, "bold"))
        c.create_rectangle(8, 28, 162, 182, fill="#d0e8f8", outline="white", width=3)
        if not m: return
        front = sprite("front", m[1])
        if front:
            front = front.copy(); front.thumbnail((150, 150))
            self.front = ImageTk.PhotoImage(front)
            c.create_image(85, 105, image=self.front)
        types = "/".join(TYPES[t].upper() for t in dict.fromkeys((m[3], m[4])))
        for i, line in enumerate((m[1], f"Lv{m[2]}")):
            c.create_text(12, 196 + i * 18, anchor="w", text=line, font=("Courier", 11, "bold"))
        held = m[7] and item_icon(m[7])
        if held:
            self.held = ImageTk.PhotoImage(held); c.create_image(22, 232, image=self.held)
        c.create_text(38 if held else 12, 232, anchor="w", text=m[8] if m[7] else "No item", font=("Courier", 9, "bold"))
        for i, line in enumerate((types, "", *m[6].split(","))):
            c.create_text(12, 252 + i * 18, anchor="w", text=line, font=("Courier", 11, "bold"))


# ---------------- summary window (formerly summary_ui.py) ----------------
NATURES = ("Hardy Lonely Brave Adamant Naughty Bold Docile Relaxed Impish Lax Timid Hasty Serious Jolly Naive "
           "Modest Mild Quiet Bashful Rash Calm Gentle Sassy Careful Quirky").split()
TYPE_COLORS = ("#a8a878 #c03028 #a890f0 #a040a0 #e0c068 #b8a038 #a8b820 #705898 #b8b8d0 #68a090 "
               "#f08030 #6890f0 #78c850 #f8d030 #f85888 #98d8d8 #7038f8 #705848").split()
TITLES = {"INFO": "POKéMON INFO", "SKILLS": "POKéMON SKILLS", "MOVES": "KNOWN MOVES"}

def font(size): return ("Courier", -size, "bold")

class SummaryUI:
    def __init__(self, root):
        self.root, self.window, self.mon, self.tab, self.move = root, None, None, "INFO", 0

    def show(self, mon):
        if not (self.window and self.window.winfo_exists()):
            self.window = tk.Toplevel(self.root)
            self.window.resizable(False, False)
            self.cv = tk.Canvas(self.window, width=540, height=356, highlightthickness=0); self.cv.pack()
        self.mon, self.move = mon, 0
        self.window.title(f"Summary: {mon['nick']}")
        self.window.lift()
        self.refresh()
        if sys.platform == "darwin": self.window.after(100, self.repaint)

    def select(self, tab=None, move=None):
        if tab: self.tab = tab
        if move is not None: self.move = move
        self.refresh()

    def refresh(self):
        """Draws the summary; if that fails, says why in the window instead of leaving it empty."""
        try: self.draw()
        except Exception:
            error = traceback.format_exc()
            print(error)
            self.cv.create_rectangle(0, 0, 540, 356, fill="white", outline="")
            self.cv.create_text(8, 8, text=error[-1200:], anchor="nw", width=524, fill="black", font=font(12))

    def repaint(self):
        """Some Mac versions of Tk leave a new window blank until its size changes, so nudge it."""
        if not self.window.winfo_exists(): return
        self.window.geometry("540x357")
        self.window.after(100, lambda: self.window.winfo_exists() and self.window.geometry("540x356"))

    def text(self, x, y, value, size=18, anchor="w", fill="#404040", **more):
        return self.cv.create_text(x, y, text=value, font=font(size), anchor=anchor, fill=fill, **more)

    def label(self, x, y, value, width=96):
        self.cv.create_rectangle(x, y - 9, x + width, y + 9, fill="#707888", outline="#707888")
        self.text(x + width // 2, y, value, 15, "center", "white")

    def row(self, y, name, value):
        self.label(280, y, name)
        self.cv.create_rectangle(386, y - 13, 534, y + 13, fill="#f8f8e0", outline="")
        self.text(528, y, value, 17, "e")

    def draw(self):
        c, m = self.cv, self.mon
        c.delete("all")
        c.create_rectangle(0, 0, 540, 356, fill="#f0d870", outline="")
        c.create_rectangle(0, 0, 540, 38, fill="#3878b8", outline="")
        c.create_rectangle(0, 0, 250, 38, fill="#e0d8a0", outline="")
        self.text(8, 19, TITLES[self.tab], 22, fill="#303030")
        for i, tab in enumerate(TITLES):
            x, tag, on = 264 + i * 92, f"tab{i}", tab == self.tab
            c.create_rectangle(x, 6, x + 86, 32, fill="#f8f8f8" if on else "#88c0d0", outline="#204868", width=2, tags=tag)
            c.create_text(x + 43, 19, text=tab, font=font(16), fill="#204868", tags=tag)
            c.tag_bind(tag, "<Button-1>", lambda e, t=tab: self.select(tab=t))

        # picture panel, the same on every tab
        c.create_rectangle(5, 42, 270, 220, fill="#88d8d8", outline="#586070", width=3)
        c.create_rectangle(10, 74, 265, 215, fill="#f0f0f0", outline="")
        self.text(12, 58, f"Lv{m['level']}", 20, fill="white")
        self.text(80, 58, m["nick"], 20, fill="white")
        self.text(262, 58, m["gender"], 24, "e", "#d04848" if m["gender"] == "♀" else "#3848c0")
        front = (m["shiny"] and sprite("front shiny", m["species"])) or sprite("front", m["species"])
        if front:
            front = front.copy(); front.thumbnail((136, 136), Image.NEAREST)
            self.picture = ImageTk.PhotoImage(front)
            c.create_image(137, 144, image=self.picture)
        else:
            self.text(137, 144, m["species"], 18, "center")
        if m["shiny"]: self.text(248, 90, "★", 24, "center", "#e8b030")

        getattr(self, "draw_" + self.tab.lower())(m)

    def category_icon(self, x, y, category, tag=""):
        """0 physical (burst), 1 special (rings), 2 status (two bars); x, y is the centre."""
        c = self.cv
        c.create_rectangle(x - 13, y - 9, x + 13, y + 9, fill=("#d8482c", "#3858c0", "#808084")[category],
                           outline="", tags=tag)
        if category == 0:
            burst = (0, -7, 2, -2, 9, -3, 4, 0, 9, 3, 2, 2, 0, 7, -2, 2, -9, 3, -4, 0, -9, -3, -2, -2)
            c.create_polygon(*(v + (x if i % 2 == 0 else y) for i, v in enumerate(burst)), fill="#ffe860", tags=tag)
        elif category == 1:
            c.create_oval(x - 7, y - 7, x + 7, y + 7, outline="white", width=2, tags=tag)
            c.create_oval(x - 2, y - 2, x + 2, y + 2, fill="white", outline="white", tags=tag)
        else:
            for dy in (-3, 3):
                c.create_rectangle(x - 7, y + dy - 1, x + 7, y + dy + 1, fill="white", outline="", tags=tag)

    def draw_info(self, m):
        kinds = "/".join(TYPES[t].upper() for t in dict.fromkeys(m["types"]))
        nature = NATURES[m["nature"]].upper()
        for i, (name, value) in enumerate((("No", f"{m['dex']:03d}"), ("NAME", m["species"]), ("TYPE", kinds),
                ("OT", m["ot"]), ("ID No", f"{m['id']:05d}"), ("ITEM", m["item"] or "NONE"))):
            self.row(58 + i * 30, name, value)
        self.cv.create_rectangle(8, 232, 532, 348, fill="#f8f8e0", outline="")
        self.label(16, 248, "TRAINER MEMO", 150)
        met = "Hatched from an EGG" if m["met"] == 0 else f"Met at Lv{m['met']}"
        if m["place"]: met += f" in {m['place']}"
        self.text(18, 278, f"{nature} nature.", 20)
        self.text(18, 300, f"{met}.", 18, "nw", width=500)

    def draw_skills(self, m):
        hp, attack, defense, speed, spa, spd = m["stats"]
        self.row(58, "HP", f"{m['hp']}/{hp}")
        self.cv.create_rectangle(400, 75, 528, 83, fill="#585858", outline="")
        part = m["hp"] / max(1, hp)
        self.cv.create_rectangle(402, 77, 402 + 124 * part, 81, outline="",
                                 fill="#70f8a8" if part > .5 else "#f8e038" if part > .2 else "#f85838")
        for i, (name, value) in enumerate((("ATTACK", attack), ("DEFENSE", defense), ("SP.ATK", spa),
                                           ("SP.DEF", spd), ("SPEED", speed))):
            self.row(98 + i * 27, name, value)
        self.cv.create_rectangle(150, 232, 532, 288, fill="#f8f8e0", outline="")
        self.label(16, 246, "EXP.", 130)
        for y, name, value in ((246, "EXP. POINTS", m["exp"]), (272, "NEXT LV.", m["next"])):
            self.text(160, y, name); self.text(524, y, value, 18, "e")
        self.cv.create_rectangle(380, 291, 528, 298, fill="#585858", outline="")
        self.cv.create_rectangle(382, 293, 382 + 144 * m["into"], 296, fill="#40c8f8", outline="")
        self.label(16, 307, "ABILITY", 130)
        self.text(160, 307, m["ability"], 20)
        self.cv.create_rectangle(8, 322, 532, 350, fill="#f8f8e0", outline="")
        self.text(16, 336, m["ability_text"], 16, width=510)

    def draw_moves(self, m):
        self.cv.create_rectangle(276, 42, 534, 220, fill="#f8f8e0", outline="")
        for i, move in enumerate(m["moves"]):
            y, tag = 64 + i * 43, f"move{i}"
            self.cv.create_rectangle(279, y - 20, 531, y + 20, fill="#f8d8a0" if i == self.move else "#f8f8e0",
                                     outline="#c03028" if i == self.move else "", width=2, tags=tag)
            self.cv.create_rectangle(284, y - 10, 356, y + 10, fill=TYPE_COLORS[move["type"]], outline="", tags=tag)
            self.cv.create_text(320, y, text=TYPES[move["type"]].upper()[:8], font=font(13), fill="white", tags=tag)
            self.cv.create_text(364, y - 8, text=move["name"], font=font(16), anchor="w", tags=tag)
            if "category" in move: self.category_icon(514, y - 8, move["category"], tag)
            self.cv.create_text(524, y + 9, text=f"PP {move['pp']}/{move['max']}", font=font(14), anchor="e", tags=tag)
            self.cv.tag_bind(tag, "<Button-1>", lambda e, i=i: self.select(move=i))
        self.cv.create_rectangle(8, 232, 532, 348, fill="#f8f8e0", outline="")
        if not m["moves"]: return
        move = m["moves"][self.move]
        self.label(16, 248, "POWER")
        self.text(124, 248, move["power"] if move["power"] > 1 else "---", 20)
        self.label(220, 248, "ACCURACY", 110)
        self.text(342, 248, move["accuracy"] or "---", 20)
        if "category" in move:
            self.category_icon(410, 248, move["category"])
            self.text(430, 248, ("PHYSICAL", "SPECIAL", "STATUS")[move["category"]], 15)
        self.text(18, 270, move["text"], 17, "nw", width=505)


# ---------------- hub ----------------

SAVE = "trainer_master_fr.json"
N, FI, FL, PO, GR, RO, BU, GH, ST, FIRE, WA, GRASS, EL, PS, IC, DR, DA = 0,1,2,3,4,5,6,7,8,10,11,12,13,14,15,16,17
# by trainer name (leaders, Elite Four), then by class. Not listed = any type.
THEMES = {"Brock":{RO}, "Misty":{WA}, "Lt- Surge":{EL}, "LT- SURGE":{EL}, "Erika":{GRASS}, "Koga":{PO}, "Sabrina":{PS},
 "Blaine":{FIRE}, "Giovanni":{GR,N,PO}, "Lorelei":{IC,WA}, "Bruno":{FI,RO}, "Agatha":{GH,PO}, "Lance":{DR,FL},
 "bug catcher":{BU}, "hiker":{RO,GR,FI}, "fisherman":{WA}, "swimmerm":{WA}, "swimmerf":{WA}, "sailor":{WA,FI}, "black belt":{FI},
 "crush girl":{FI}, "bird keeper":{FL}, "psychic":{PS}, "channeler":{GH}, "biker":{PO}, "burglar":{FIRE},
 "engineer":{EL}, "rocker":{EL}, "scientist":{EL,PO,ST}, "team rocket":{PO,N,DA}, "youngster":{N,PO,GR},
 "lass":{N,PO,GRASS}, "camper":{N,GR,RO}, "picnicker":{N,GRASS}, "beauty":{GRASS,N,WA}}
THEMES = {k.lower(): v for k, v in THEMES.items()}

class Hub:
    def __init__(self, root):
        self.dead = {"1": [], "2": []}
        if os.path.exists(SAVE):
            with open(SAVE) as f: self.dead = json.load(f)
        self.q, self.conn, self.p1, self.p2 = queue.Queue(), {}, {}, {}
        self.team, self.pool, self.picks, self.shown = [], [], [], None
        self.raw, self.candy_mode = {}, False
        self.summary = SummaryUI(root)
        root.title("Trainer Master: FireRed"); self.root = root
        self.count = tk.Label(root, font=("TkDefaultFont", 11, "bold")); self.count.pack()
        self.info = tk.Label(root, text="Waiting for players...", width=60); self.info.pack()
        self.teampage = tk.Frame(root); self.teampage.pack()
        self.boxui = BoxUI(self.teampage, self.click, self.ask_summary)
        row = tk.Frame(self.teampage); row.pack()
        tk.Button(row, text="Send team", command=self.send_team).pack(side="left")
        tk.Button(row, text="Clear picks", command=self.clear).pack(side="left")
        tk.Button(row, text="Use original team", command=self.original_team).pack(side="left")
        self.status = tk.Label(self.teampage, text="Left-click: add to team. Right-click: summary"); self.status.pack()
        self.candy = tk.Button(self.teampage, command=self.toggle_candy); self.candy.pack(pady=(0, 4))
        self.show_candy()
        root.resizable(False, False)
        threading.Thread(target=self.serve, daemon=True).start()
        self.show_count(); self.tick()

    def serve(self):
        srv = socket.socket(); srv.bind(("127.0.0.1", 8766)); srv.listen(2)
        def read(c):
            try:
                for line in c.makefile("r", encoding="utf-8", errors="replace"): self.q.put((c, json.loads(line)))
            except (OSError, ValueError): pass
            self.q.put((c, {"left": True}))
        while True:
            c = srv.accept()[0]
            self.q.put((c, {"join": True}))
            threading.Thread(target=read, args=(c,), daemon=True).start()

    def send(self, p, text):
        try: self.conn[p].sendall((text + "\n").encode())
        except (KeyError, OSError): pass

    def show_count(self):
        who = ", ".join(f"P{p}" for p in sorted(self.conn)) or "nobody yet"
        self.count["text"] = f"Players connected: {len(self.conn)}/2 ({who})"

    def join(self, c):
        free = [p for p in (1, 2) if p not in self.conn]
        if not free: return c.close()
        self.conn[free[0]] = c
        self.send(free[0], f"ASSIGN {free[0]}")
        self.show_count()

    def leave(self, c):
        for p, other in list(self.conn.items()):
            if other is c:
                del self.conn[p]
                if p == 1:
                    self.p1 = {}
                else: self.p2 = {}
                self.info["text"] = f"Player {p} disconnected"
        self.show_count()

    def release(self):
        """Never leave P1 frozen when there is no P2 to answer."""
        ask = self.p1.get("ask")
        if ask and 2 not in self.conn:
            self.send(1, "TEAM -" if ask["kind"] == "team" else "ORDER ")

    def clear(self):
        self.picks = []; self.fill()

    def fill(self):
        t = THEMES.get(self.p1.get("trainer", "").lower(), THEMES.get(self.p1.get("class", "").lower()))
        if self.candy_mode: t = None                    # candies work on any Pokemon
        self.pool = [m for m in self.p2.get("mons", []) if m[0] not in self.dead["2"] and (t is None or t & {m[3], m[4]})]
        self.boxui.show(self.pool, t, self.picks)

    def pick(self, uid):
        if uid in self.picks: self.picks.remove(uid)
        elif len(self.picks) < self.p1.get("size", 0): self.picks.append(uid)
        self.fill()

    def show_candy(self):
        left = self.dead.get("candy", 0)
        self.candy["text"] = f"Exit candy mode ({left} left)" if self.candy_mode else f"Use Super Rare Candy ({left})"
        self.candy["relief"] = "sunken" if self.candy_mode else "raised"

    def toggle_candy(self):
        self.candy_mode = self.boxui.candy_mode = not self.candy_mode
        self.status["text"] = ("Candy mode: left-click a Pokemon to level it" if self.candy_mode
                               else "Left-click: add to team. Right-click: summary")
        self.show_candy(); self.fill()

    def click(self, m):
        if self.candy_mode: self.use_candy(m)
        else: self.pick(m[0])

    def ask_summary(self, m):
        if 2 not in self.conn:
            self.status["text"] = "Player 2 is not connected"
        else:
            self.send(2, f"INFO {m[0]}")

    def add_candy(self, n):
        self.dead["candy"] = self.dead.get("candy", 0) + n
        self.show_candy()
        with open(SAVE, "w") as f: json.dump(self.dead, f)

    def use_candy(self, m):
        if not self.dead.get("candy") or 2 not in self.conn:
            self.status["text"] = "No Super Rare Candy" if 2 in self.conn else "Player 2 is not connected"
        elif self.dead.get("boost"):
            self.status["text"] = "Finish leveling the last Super Rare Candy Pokemon first"
        elif messagebox.askyesno("Super Rare Candy", f"Level {m[1]} (Lv{m[2]}) up to the level cap?"):
            self.dead["boost"] = m[0]; self.add_candy(-1); self.send(2, f"CANDY {m[0]}")
            self.status["text"] = "P2: stand still; advance any move-learning/evolution prompts"

    def leveling(self):
        """No team goes to P1 while a Super Rare Candy is still being used."""
        if self.dead.get("boost"):
            self.status["text"] = "Finish leveling in P2's game first, then send your team"
            return True

    def original_team(self):
        if not self.leveling(): self.send(1, "TEAM -")

    def send_team(self):
        if self.leveling(): return
        picks = self.picks
        need = 2 if self.p1.get("double") else 1
        if (self.p1.get("ask") or {}).get("kind") != "team":
            msg = "P1 is not waiting for a team right now"
        elif len(picks) < need:
            msg = f"Pick at least {need}: click a Pokemon in the box"
        elif any(u not in self.raw for u in picks):
            msg = "Still loading that Pokemon from P2's game. Is P2's script running?"
        else:
            self.send(1, "TEAM " + ",".join(self.raw[u] for u in picks))
            msg = f"Sent {len(picks)} Pokemon to P1"
        self.status["text"] = msg

    def handle(self, pkt):
        p = str(pkt["player"])
        if "detail" in pkt:                # P2's game answered a summary request
            if pkt["detail"].get("missing"): self.status["text"] = "Could not read that Pokemon right now"
            else: self.summary.show(pkt["detail"])
            return
        if "ko" in pkt:                    # P2 knocked out one of P1's Pokemon
            if 2 in self.conn:
                self.send(2, f"MONEY {pkt['ko']}"); self.add_candy(2)
            return
        if "boost_done" in pkt:
            self.status["text"] = "Super Rare Candy finished"
            return self.raw.pop(self.dead.pop("boost", None), None)   # wait for the new level's data
        if "refund" in pkt:
            self.dead.pop("boost", None)
            self.status["text"] = {"battle": "No Super Rare Candy during a battle",
                "missing": "Could not find that Pokemon", "bag": "P2's Items pocket is full"}.get(
                pkt.get("why"), "That Pokemon is already at the cap")
            return self.add_candy(1)
        if "buried" in pkt:                # fainted: remember it even if a blackout heals it
            self.dead[p] += [u for u in pkt["buried"] if u not in self.dead[p]]
            return
        if "raw" in pkt:
            return self.raw.update(pkt["raw"])
        if "order" in pkt:                 # P2 chose in their own game
            return self.send(1, "ORDER " + pkt["order"])
        if "held" in pkt:                  # P2's held items after the battle
            for uid, item in pkt["held"]: self.send(2, f"ITEM {uid} {item}")
            return
        if "gift" in pkt:                  # P1 challenged a Gym Leader; only the first pick counts
            g = pkt["gift"]
            return self.dead.setdefault("gifts", {}).setdefault(str(g["leader"]), g["mon"])
        if "fx" in pkt:                    # P1's battle display commands, passed to P2's game
            return self.send(2, "FX " + pkt["fx"])
        if p == "1" and "badges" in pkt: self.dead["badges"] = pkt["badges"]     # saved with the run
        if p == "2" and "badges" in self.dead: self.send(2, f"BADGES {self.dead['badges']}")
        if p == "2":                       # resent until saved: P2's game ignores ones it already has
            for leader, mon in self.dead.get("gifts", {}).items(): self.send(2, f"GIFT {leader} {mon}")
        if p == "1" and "keys" in pkt: self.dead["keys"] = [pkt["story"], *pkt["keys"]]
        if p == "2" and "keys" in self.dead: self.send(2, "KEYS " + " ".join(map(str, self.dead["keys"])))
        if p == "2" and self.dead.get("boost"): self.send(2, f"CANDY {self.dead['boost']}")
        if p == "1" and pkt.get("champ"): self.dead["champ"] = True
        if p == "2" and self.dead.get("champ"): self.send(2, "CHAMP")
        self.send(pkt["player"], "DEADS " + " ".join(self.dead[p]))
        for uid, hp in pkt["party"]:
            if hp == 0 and uid not in self.dead[p]: self.dead[p].append(uid)
            elif hp and uid in self.dead[p]: self.send(pkt["player"], "DEAD " + uid)
        if p == "2":
            changed, self.p2 = pkt.get("mons") != self.p2.get("mons"), pkt
            if changed: self.fill()
            return
        ask = pkt.get("ask")
        new = ask and ask["kind"] == "team" and ask != (self.p1.get("ask"))
        self.p1 = pkt
        if new:
            self.picks = []; self.fill()
            self.status["text"] = "P1 is waiting: pick a team, then Send team"
        mine = {m[0] for m in self.p2.get("mons", [])}
        for uid, hp in pkt.get("foes", []):
            if hp == 0 and uid in mine and uid not in self.dead["2"]: self.dead["2"].append(uid)
        if pkt["battle"]:
            state = f"P1 IS PAUSED: {ask['kind']}" if ask else "Waiting for the turn"
            kind = "DOUBLE: send at least 2" if pkt["double"] else ""
            self.info["text"] = f"{pkt['class']} {pkt['trainer']}, up to {pkt['size']} {kind}\n{state}"
        else:
            self.info["text"] = "No trainer battle"

    def tick(self):
        changed = False
        while not self.q.empty():
            c, pkt = self.q.get()
            if "join" in pkt: self.join(c)
            elif "left" in pkt: self.leave(c)
            elif c in self.conn.values(): self.handle(pkt); changed = True
            self.release()
        if changed:
            with open(SAVE, "w") as f: json.dump(self.dead, f)
        self.root.after(100, self.tick)

if __name__ == "__main__":
    r = tk.Tk(); Hub(r); r.mainloop()
