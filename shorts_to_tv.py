# -*- coding: utf-8 -*-
"""
Shorts to TV - превращает вертикальное видео (shorts/reels/tiktok)
в широкоформатное 16:9 с красивым фоном вместо чёрных полос.
"""
import os
import re
import sys
import json
import queue
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "Shorts to TV"
VERSION = "1.1"

NO_WINDOW = 0
if os.name == "nt":
    NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# ---------------------------------------------------------------- ffmpeg

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    here = app_dir()
    candidates = [
        os.path.join(here, exe),
        os.path.join(here, "ffmpeg", exe),
        os.path.join(here, "bin", exe),
        os.path.join(here, "_internal", exe),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    found = shutil.which(name)
    if found:
        return found
    return None


FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")


def run_quiet(args):
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          creationflags=NO_WINDOW)

# ---------------------------------------------------------------- стили

STYLES = [
    ("blur", "Размытый фон (классика)",
     "Фон — размытая копия самого видео. Универсальный, аккуратный вариант."),
    ("gradient", "Тёмно-синий градиент + золотая рамка",
     "Строгий официальный фон. Видео в тонкой золотой рамке. Для презентаций и совещаний."),
    ("mirror", "Зеркальное размытие",
     "Картинка плавно «разливается» на весь экран. Самый эффектный вариант."),
    ("frozen", "Замороженный фон",
     "Фон из одного неподвижного размытого кадра. Спокойный, не отвлекает."),
    ("blurframe", "Размытие + виньетка + рамка",
     "Тёмный размытый фон с затемнёнными краями и светлой рамкой вокруг видео."),
    ("fill", "Заполнить экран (без фона)",
     "Картинка на весь экран: лёгкое растяжение плюс обрезка верха и низа. "
     "Фона нет совсем, но часть кадра не поместится."),
]

# «Заполнить экран»: во сколько раз картинке позволено стать шире.
# 1.0 — без искажений, но обрезка максимальная; больше — шире лицо, но
# в кадре остаётся больше по высоте. 1.3 — проверенный компромисс.
FILL_STRETCH = 1.3
# насколько сдвинуть окно кадрирования вниз (0 — верх кадра, 1 — низ).
# Говорящего обычно снимают в верхней половине, поэтому держимся верха.
FILL_OFFSET = 0.05

RESOLUTIONS = [
    ("Full HD 1920×1080 (рекомендуется)", 1920, 1080),
    ("4K UHD 3840×2160", 3840, 2160),
    ("HD 1280×720 (лёгкий файл)", 1280, 720),
]


def even(x):
    return max(2, int(round(x / 2.0)) * 2)

# ---------------------------------------------------------------- инфо о видео

class VideoInfo(object):
    def __init__(self, width, height, duration, has_audio):
        self.width = width
        self.height = height
        self.duration = duration
        self.has_audio = has_audio


def probe_with_ffmpeg(path):
    """Определяет параметры видео одним ffmpeg, без ffprobe."""
    r = run_quiet([FFMPEG, "-hide_banner", "-i", path])
    txt = (r.stderr or "") + (r.stdout or "")
    vm = re.search(r"Stream #\d+:\d+.*?: Video: (.*)", txt)
    if not vm:
        raise RuntimeError("В файле нет видеодорожки.")
    vline = vm.group(1)
    # размер кадра ищем в строке видеопотока, пропуская SAR/DAR
    dim = None
    for m in re.finditer(r"(?<![\d:/])(\d{2,5})x(\d{2,5})(?![\d:/])", vline):
        dim = (int(m.group(1)), int(m.group(2)))
        break
    if not dim:
        raise RuntimeError("Не удалось определить размер видео.")
    w, h = dim
    rot = 0
    rm = re.search(r"rotation of ([-\d.]+) degrees", txt)
    if rm:
        try:
            rot = int(float(rm.group(1)))
        except ValueError:
            rot = 0
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = 0.0
    dm = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", txt)
    if dm:
        dur = (int(dm.group(1)) * 3600 + int(dm.group(2)) * 60
               + float(dm.group(3)))
    has_audio = re.search(r"Stream #\d+:\d+.*?: Audio:", txt) is not None
    return VideoInfo(w, h, dur, has_audio)


def probe(path):
    if not FFPROBE:
        return probe_with_ffmpeg(path)
    args = [FFPROBE, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", path]
    r = run_quiet(args)
    if r.returncode != 0:
        raise RuntimeError("Не удалось прочитать файл:\n" + (r.stderr or "")[:500])
    data = json.loads(r.stdout)
    v = None
    has_audio = False
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and v is None:
            v = s
        if s.get("codec_type") == "audio":
            has_audio = True
    if v is None:
        raise RuntimeError("В файле нет видеодорожки.")
    w = int(v.get("width") or 0)
    h = int(v.get("height") or 0)
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                rot = int(float(sd["rotation"]))
            except (TypeError, ValueError):
                rot = 0
    tags = v.get("tags") or {}
    if not rot and "rotate" in tags:
        try:
            rot = int(float(tags["rotate"]))
        except (TypeError, ValueError):
            rot = 0
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = 0.0
    for src in (v.get("duration"), (data.get("format") or {}).get("duration")):
        try:
            dur = float(src)
            if dur > 0:
                break
        except (TypeError, ValueError):
            continue
    if w <= 0 or h <= 0:
        raise RuntimeError("Не удалось определить размер видео.")
    return VideoInfo(w, h, dur, has_audio)

# ---------------------------------------------------------------- фильтры

def make_gradient(tmpdir, W, H):
    path = os.path.join(tmpdir, "grad_%dx%d.png" % (W, H))
    if os.path.isfile(path):
        return path
    args = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
            "gradients=s=%dx%d:c0=0x071428:c1=0x14355f:x0=0:y0=0:x1=%d:y1=%d:nb_colors=2:d=1"
            % (W, H, W, H), "-frames:v", "1", path]
    r = run_quiet(args)
    if r.returncode != 0 or not os.path.isfile(path):
        # запасной вариант — однотонный тёмно-синий
        args = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                "color=c=0x0d2240:s=%dx%d" % (W, H), "-frames:v", "1", path]
        run_quiet(args)
    return path


def make_still(tmpdir, src, at):
    path = os.path.join(tmpdir, "still.png")
    if os.path.isfile(path):
        return path
    args = [FFMPEG, "-v", "error", "-y", "-ss", "%.2f" % at, "-i", src,
            "-frames:v", "1", path]
    r = run_quiet(args)
    if r.returncode != 0 or not os.path.isfile(path):
        args = [FFMPEG, "-v", "error", "-y", "-i", src, "-frames:v", "1", path]
        run_quiet(args)
    return path


def build_graph(style, W, H, info, tmpdir, src):
    """Возвращает (список доп. входов, строка filter_complex, метка выхода)."""
    k = H / 1080.0           # коэффициент масштаба относительно 1080p
    q = 4                    # во сколько раз уменьшаем фон перед размытием
    bw, bh = even(W / q), even(H / q)
    fgw = even(H * info.width / float(info.height))
    inputs = []

    # Видео и так широкое — просто вписываем с полями, фон не нужен
    if fgw >= W:
        fc = ("[0:v]scale=%d:%d:force_original_aspect_ratio=decrease,"
              "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p[v]"
              % (W, H, W, H))
        return inputs, fc, "[v]"

    if style == "fill":
        # полоса исходника, которая после растяжения заполнит кадр целиком
        band = even(FILL_STRETCH * info.width * H / float(W))
        band = min(info.height, band)
        y = even((info.height - band) * FILL_OFFSET)
        fc = ("[0:v]crop=in_w:%d:0:%d,scale=%d:%d,setsar=1,format=yuv420p[v]"
              % (band, y, W, H))
        return inputs, fc, "[v]"

    if style == "gradient":
        grad = make_gradient(tmpdir, W, H)
        inputs.append(grad)
        fh = even(H * 0.926)
        b = max(2, even(3 * k))
        fc = (
            "[1:v]scale=%d:%d,vignette=PI/4.5[bg];"
            "[0:v]scale=-2:%d,setsar=1,pad=iw+%d:ih+%d:%d:%d:0xC9A227[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
            % (W, H, fh, b * 2, b * 2, b, b)
        )
        return inputs, fc, "[v]"

    if style == "mirror":
        sw = even((W - fgw) / 2.0 + 8)
        sbw, sbh = even(sw / q), even(H / q)
        side = ("scale=%d:%d,hflip,gblur=sigma=%.1f,"
                "eq=brightness=-0.16:saturation=1.25,scale=%d:%d"
                % (sbw, sbh, 75.0 * k / q, sw, H))
        fc = (
            "color=c=0x05101f:s=%dx%d:d=%.2f[base];"
            "[0:v]split=3[a][b][c];"
            "[a]scale=-2:%d,setsar=1[fg];"
            "[b]%s[l];[c]%s[r];"
            "[base][l]overlay=0:0[s1];"
            "[s1][r]overlay=%d:0[s2];"
            "[s2][fg]overlay=(W-w)/2:0:shortest=1,format=yuv420p[v]"
            % (W, H, max(1.0, info.duration + 1), H, side, side, W - sw)
        )
        return inputs, fc, "[v]"

    if style == "frozen":
        still = make_still(tmpdir, src, min(1.0, max(0.0, info.duration / 3.0)))
        inputs.append(still)
        fc = (
            "[1:v]scale=%d:-2,crop=%d:%d:0:%d,gblur=sigma=%.1f,"
            "eq=brightness=-0.04:saturation=1.1,scale=%d:%d,vignette=PI/5[bg];"
            "[0:v]scale=-2:%d,setsar=1[fg];"
            "[bg][fg]overlay=(W-w)/2:0:shortest=1,format=yuv420p[v]"
            % (bw, bw, bh, even(120 * k / q), 55.0 * k / q, W, H, H)
        )
        return inputs, fc, "[v]"

    if style == "blurframe":
        fh = even(H * 0.955)
        b = max(2, even(2 * k))
        fc = (
            "[0:v]split=2[bg][fg];"
            "[bg]scale=%d:-2,crop=%d:%d,gblur=sigma=%.1f,"
            "eq=brightness=-0.22:saturation=1.2,scale=%d:%d,vignette=PI/4[bgb];"
            "[fg]scale=-2:%d,setsar=1,pad=iw+%d:ih+%d:%d:%d:0xE6E6E6[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
            % (bw, bw, bh, 55.0 * k / q, W, H, fh, b * 2, b * 2, b, b)
        )
        return inputs, fc, "[v]"

    # style == "blur"
    fc = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=%d:-2,crop=%d:%d,gblur=sigma=%.1f,"
        "eq=brightness=-0.12:saturation=1.1,scale=%d:%d[bgb];"
        "[fg]scale=-2:%d,setsar=1[fgs];"
        "[bgb][fgs]overlay=(W-w)/2:0,format=yuv420p[v]"
        % (bw, bw, bh, 40.0 * k / q, W, H, H)
    )
    return inputs, fc, "[v]"

# ---------------------------------------------------------------- рендер

def preview_args(src, style, W, H, info, tmpdir, out_png, at):
    inputs, fc, label = build_graph(style, W, H, info, tmpdir, src)
    args = [FFMPEG, "-v", "error", "-y", "-ss", "%.2f" % at, "-i", src]
    for p in inputs:
        args += ["-i", p]
    args += ["-filter_complex", fc, "-map", label, "-frames:v", "1",
             "-update", "1", out_png]
    return args


def render_args(src, style, W, H, info, tmpdir, out_file, progress_file):
    inputs, fc, label = build_graph(style, W, H, info, tmpdir, src)
    args = [FFMPEG, "-v", "error", "-y", "-progress", progress_file, "-nostats",
            "-i", src]
    for p in inputs:
        args += ["-loop", "1", "-i", p] if p.endswith(".png") and style == "frozen" else ["-i", p]
    crf = "20" if H >= 2000 else "18"
    args += ["-filter_complex", fc, "-map", label]
    args += ["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"]
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", crf,
             "-profile:v", "high", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", "-shortest", out_file]
    return args

# ---------------------------------------------------------------- GUI

BG = "#1e1f26"
FG = "#e9e9ee"
ACC = "#4a7dbd"


class App(tk.Tk):
    def __init__(self, initial_file=None):
        tk.Tk.__init__(self)
        self.title("%s %s" % (APP_NAME, VERSION))
        self.configure(bg=BG)
        self.geometry("1010x830")
        self.minsize(880, 520)

        self.tmpdir = tempfile.mkdtemp(prefix="shorts2tv_")
        self.src = None
        self.info = None
        self.preview_img = None
        self.proc = None
        self.preview_token = 0
        self.rendering = False
        self.last_out = None

        self.q = queue.Queue()

        self.style_var = tk.StringVar(value="blur")
        self.res_var = tk.IntVar(value=0)
        self.outdir_var = tk.StringVar(value="")

        self._set_icon()
        self._build_ui()
        self._style_ttk()

        if not FFMPEG:
            self.after(300, self._no_ffmpeg)
        elif initial_file:
            self.after(200, lambda: self.load_file(initial_file))

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._pump)

    # все обращения к интерфейсу из фоновых потоков идут через очередь
    def post(self, fn):
        self.q.put(fn)

    def _pump(self):
        while True:
            try:
                fn = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass
        self.after(100, self._pump)

    def _set_icon(self):
        base = getattr(sys, "_MEIPASS", app_dir())
        for c in (os.path.join(app_dir(), "icon.ico"),
                  os.path.join(base, "icon.ico"),
                  os.path.join(app_dir(), "docs", "icon.ico")):
            if os.path.isfile(c):
                try:
                    self.iconbitmap(c)
                except tk.TclError:
                    pass
                return

    # ---------------- интерфейс

    def _style_ttk(self):
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure("Vertical.TScrollbar", troughcolor="#23242c",
                    background="#3a3d4a", bordercolor="#23242c",
                    arrowcolor="#9aa0ad", lightcolor="#3a3d4a",
                    darkcolor="#3a3d4a")
        s.configure("TProgressbar", troughcolor="#2b2d37",
                    background=ACC, bordercolor=BG, lightcolor=ACC, darkcolor=ACC)

    def _build_ui(self):
        pad = dict(padx=16)

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", pady=(14, 6), **pad)
        tk.Label(head, text="Shorts → большой экран", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 17)).pack(anchor="w")
        tk.Label(head, text="Вертикальное видео превращается в 16:9 — без чёрных полос по бокам.",
                 bg=BG, fg="#9aa0ad", font=("Segoe UI", 10)).pack(anchor="w")

        # шаг 1 — файл
        f1 = tk.Frame(self, bg=BG)
        f1.pack(fill="x", pady=(12, 0), **pad)
        tk.Label(f1, text="1. Видео", bg=BG, fg=ACC,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        row = tk.Frame(f1, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        self.file_lbl = tk.Label(row, text="Файл не выбран", bg="#2b2d37", fg=FG,
                                 font=("Segoe UI", 10), anchor="w", padx=10, pady=7)
        self.file_lbl.pack(side="left", fill="x", expand=True)
        tk.Button(row, text="Выбрать видео…", command=self.pick_file,
                  bg=ACC, fg="white", relief="flat", padx=14, pady=6,
                  font=("Segoe UI Semibold", 10), cursor="hand2",
                  activebackground="#5d90d0", activeforeground="white"
                  ).pack(side="left", padx=(8, 0))

        # середина окна прокручивается: окно можно уменьшать как угодно,
        # содержимое не обрежется, а кнопки внизу всегда остаются на виду
        container = tk.Frame(self, bg=BG)
        self.scroll = tk.Canvas(container, bg=BG, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(container, orient="vertical",
                                 command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=self._on_scroll_set)
        self.scroll.pack(side="left", fill="both", expand=True)
        body = tk.Frame(self.scroll, bg=BG)
        self._body_id = self.scroll.create_window((0, 0), window=body,
                                                  anchor="nw")
        body.bind("<Configure>", self._on_body_configure)
        self.scroll.bind("<Configure>", self._on_canvas_configure)
        self.bind_all("<MouseWheel>", self._on_wheel)

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        tk.Label(left, text="2. Стиль фона", bg=BG, fg=ACC,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        for key, title, desc in STYLES:
            holder = tk.Frame(left, bg=BG)
            holder.pack(fill="x", pady=(5, 0))
            tk.Radiobutton(holder, text=title, value=key, variable=self.style_var,
                           command=self.on_style, bg=BG, fg=FG, selectcolor=BG,
                           activebackground=BG, activeforeground=FG,
                           font=("Segoe UI", 10), anchor="w",
                           highlightthickness=0, bd=0).pack(anchor="w")
            tk.Label(holder, text=desc, bg=BG, fg="#848b99",
                     font=("Segoe UI", 8), anchor="w", justify="left",
                     wraplength=380).pack(anchor="w", padx=(24, 0))

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="y", padx=(20, 0))
        tk.Label(right, text="Предпросмотр", bg=BG, fg=ACC,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        self.canvas = tk.Label(right, bg="#121318", width=68, height=18,
                               text="Выберите видео —\nздесь появится предпросмотр",
                               fg="#5d6472", font=("Segoe UI", 9))
        self.canvas.pack(pady=(6, 0))
        self.meta_lbl = tk.Label(right, text="", bg=BG, fg="#848b99",
                                 font=("Segoe UI", 9), justify="left")
        self.meta_lbl.pack(anchor="w", pady=(8, 0))

        tk.Label(right, text="3. Размер", bg=BG, fg=ACC,
                 font=("Segoe UI Semibold", 11)).pack(anchor="w", pady=(16, 0))
        for i, (title, _w, _h) in enumerate(RESOLUTIONS):
            tk.Radiobutton(right, text=title, value=i, variable=self.res_var,
                           command=self.on_style, bg=BG, fg=FG, selectcolor=BG,
                           activebackground=BG, activeforeground=FG,
                           font=("Segoe UI", 10), anchor="w",
                           highlightthickness=0, bd=0).pack(anchor="w", pady=(3, 0))

        # низ
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(side="bottom", fill="x", pady=(10, 16), **pad)
        self.prog = ttk.Progressbar(bottom, maximum=100)
        self.prog.pack(fill="x")
        self.status = tk.Label(bottom, text="", bg=BG, fg="#9aa0ad",
                               font=("Segoe UI", 9), anchor="w")
        self.status.pack(fill="x", pady=(5, 8))
        brow = tk.Frame(bottom, bg=BG)
        brow.pack(fill="x")
        self.go_btn = tk.Button(brow, text="Сделать видео", command=self.start_render,
                                bg="#2f9e5a", fg="white", relief="flat",
                                padx=26, pady=10, font=("Segoe UI Semibold", 11),
                                cursor="hand2", state="disabled",
                                activebackground="#38b96b", activeforeground="white")
        self.go_btn.pack(side="left")
        self.open_btn = tk.Button(brow, text="Открыть папку", command=self.open_folder,
                                  bg="#3a3d4a", fg=FG, relief="flat", padx=18, pady=10,
                                  font=("Segoe UI", 10), cursor="hand2", state="disabled",
                                  activebackground="#4a4e5e", activeforeground=FG)
        self.open_btn.pack(side="left", padx=(10, 0))

        # низ зарезервирован, остальное место отдаём основной части
        container.pack(fill="both", expand=True, pady=(14, 10), **pad)

    # ---------------- прокрутка

    def _on_body_configure(self, _e=None):
        self.scroll.configure(scrollregion=self.scroll.bbox("all"))

    def _on_canvas_configure(self, e):
        self.scroll.itemconfigure(self._body_id, width=e.width)

    def _on_scroll_set(self, first, last):
        # полоса появляется только тогда, когда содержимое не помещается
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.vsb.pack_forget()
        else:
            self.vsb.pack(side="right", fill="y")
        self.vsb.set(first, last)

    def _on_wheel(self, e):
        try:
            first, last = self.scroll.yview()
        except tk.TclError:
            return
        if first <= 0.0 and last >= 1.0:
            return
        self.scroll.yview_scroll(-1 if e.delta > 0 else 1, "units")

    # ---------------- вспомогательное

    def _no_ffmpeg(self):
        messagebox.showerror(
            APP_NAME,
            "Не найден ffmpeg.exe.\n\n"
            "Похоже, папку скопировали не целиком. Скопируйте её заново "
            "полностью — вместе с ffmpeg.exe и папкой _internal.")

    def cur_res(self):
        _t, w, h = RESOLUTIONS[self.res_var.get()]
        return w, h

    def pick_file(self):
        path = filedialog.askopenfilename(
            title="Выберите видео",
            filetypes=[("Видео", "*.mp4 *.mov *.m4v *.mkv *.avi *.webm *.wmv *.3gp"),
                       ("Все файлы", "*.*")])
        if path:
            self.load_file(path)

    def load_file(self, path):
        if not os.path.isfile(path):
            messagebox.showerror(APP_NAME, "Файл не найден:\n%s" % path)
            return
        try:
            info = probe(path)
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        self.src = path
        self.info = info
        # новый файл — чистим кэш кадров
        for f in os.listdir(self.tmpdir):
            if f.startswith("still") or f.startswith("prev"):
                try:
                    os.remove(os.path.join(self.tmpdir, f))
                except OSError:
                    pass
        self.outdir_var.set(os.path.dirname(path))
        self.file_lbl.config(text=os.path.basename(path))
        mm = int(info.duration // 60)
        ss = int(info.duration % 60)
        self.meta_lbl.config(text="Исходник: %d×%d, %d:%02d%s"
                             % (info.width, info.height, mm, ss,
                                "" if info.has_audio else ", без звука"))
        self.go_btn.config(state="normal")
        self.status.config(text="")
        self.prog["value"] = 0
        self.on_style()

    def on_style(self):
        if not self.src or self.rendering:
            return
        self.preview_token += 1
        token = self.preview_token
        self.canvas.config(text="Готовим предпросмотр…", image="")
        W, H = self.cur_res()
        style = self.style_var.get()
        threading.Thread(target=self._preview_worker, args=(token, style, W, H),
                         daemon=True).start()

    def _preview_worker(self, token, style, W, H):
        try:
            out = os.path.join(self.tmpdir, "prev_%d.png" % token)
            at = min(3.0, max(0.0, self.info.duration / 3.0))
            args = preview_args(self.src, style, W, H, self.info,
                                self.tmpdir, out, at)
            r = run_quiet(args)
            if r.returncode != 0 or not os.path.isfile(out):
                raise RuntimeError(r.stderr or "ffmpeg error")
            small = os.path.join(self.tmpdir, "prev_small_%d.png" % token)
            run_quiet([FFMPEG, "-v", "error", "-y", "-i", out,
                       "-vf", "scale=480:-2", "-update", "1", small])
            self.post(lambda: self._show_preview(token, small))
        except Exception as e:
            msg = str(e)[:200]
            self.post(lambda: self.canvas.config(
                text="Не удалось сделать предпросмотр\n%s" % msg, image=""))

    def _show_preview(self, token, path):
        if token != self.preview_token or not os.path.isfile(path):
            return
        try:
            img = tk.PhotoImage(file=path)
        except tk.TclError:
            return
        self.preview_img = img
        self.canvas.config(image=img, text="", width=480, height=270)

    # ---------------- рендер

    def out_path(self):
        base = os.path.splitext(os.path.basename(self.src))[0]
        W, H = self.cur_res()
        name = "%s_TV_%s_%dp.mp4" % (base, self.style_var.get(), H)
        return os.path.join(self.outdir_var.get() or os.path.dirname(self.src), name)

    def start_render(self):
        if self.rendering or not self.src:
            return
        out = self.out_path()
        if os.path.exists(out):
            if not messagebox.askyesno(APP_NAME,
                                       "Файл уже существует:\n%s\n\nПерезаписать?"
                                       % os.path.basename(out)):
                return
        self.rendering = True
        self.go_btn.config(state="disabled", text="Делаем…")
        self.open_btn.config(state="disabled")
        self.prog["value"] = 0
        self.status.config(text="Обработка… это занимает примерно столько же, "
                                "сколько длится само видео.", fg="#9aa0ad")
        W, H = self.cur_res()
        style = self.style_var.get()
        threading.Thread(target=self._render_worker, args=(out, style, W, H),
                         daemon=True).start()

    def _render_worker(self, out, style, W, H):
        prog_file = os.path.join(self.tmpdir, "progress.txt")
        try:
            if os.path.exists(prog_file):
                os.remove(prog_file)
        except OSError:
            pass
        try:
            args = render_args(self.src, style, W, H, self.info,
                               self.tmpdir, out, prog_file)
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE,
                                         creationflags=NO_WINDOW)
            stop = threading.Event()
            threading.Thread(target=self._watch_progress,
                             args=(prog_file, stop), daemon=True).start()
            _o, err = self.proc.communicate()
            stop.set()
            code = self.proc.returncode
            self.proc = None
            if code == 0 and os.path.isfile(out):
                self.last_out = out
                self.post(lambda: self._done_ok(out))
            else:
                text = (err or b"").decode("utf-8", "replace")[-600:]
                self.post(lambda: self._done_fail(text))
        except Exception as e:
            msg = str(e)
            self.post(lambda: self._done_fail(msg))

    def _watch_progress(self, prog_file, stop):
        total = max(0.1, self.info.duration)
        while not stop.wait(0.4):
            try:
                with open(prog_file, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except OSError:
                continue
            m = re.findall(r"out_time_us=(\d+)", txt)
            if not m:
                m = re.findall(r"out_time_ms=(\d+)", txt)
                if m:
                    done = int(m[-1]) / 1000000.0
                else:
                    continue
            else:
                done = int(m[-1]) / 1000000.0
            pct = max(0.0, min(99.0, done / total * 100.0))
            self.post(lambda p=pct: self.prog.config(value=p))

    def _done_ok(self, out):
        self.rendering = False
        self.prog["value"] = 100
        size = os.path.getsize(out) / (1024.0 * 1024.0)
        self.go_btn.config(state="normal", text="Сделать видео")
        self.open_btn.config(state="normal")
        self.status.config(text="Готово:  %s   (%.1f МБ)" % (os.path.basename(out), size),
                           fg="#5fcf8a")

    def _done_fail(self, text):
        self.rendering = False
        self.prog["value"] = 0
        self.go_btn.config(state="normal", text="Сделать видео")
        self.status.config(text="Ошибка обработки", fg="#e06c6c")
        messagebox.showerror(APP_NAME, "Не удалось обработать видео.\n\n" + text)

    def open_folder(self):
        target = self.last_out or self.outdir_var.get()
        if not target:
            return
        if os.name == "nt":
            if os.path.isfile(target):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
            else:
                os.startfile(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(target)])

    def on_close(self):
        if self.rendering and self.proc:
            if not messagebox.askyesno(APP_NAME, "Идёт обработка. Прервать и выйти?"):
                return
            try:
                self.proc.kill()
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.destroy()


def cli(argv):
    """Пакетный режим без окна:
    ShortsToTV.exe --cli video.mp4 [--style blur] [--height 1080] [--out папка]"""
    src = None
    style, height, outdir = "blur", 1080, None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--style" and i + 1 < len(argv):
            style = argv[i + 1]; i += 2
        elif a == "--height" and i + 1 < len(argv):
            height = int(argv[i + 1]); i += 2
        elif a == "--out" and i + 1 < len(argv):
            outdir = argv[i + 1]; i += 2
        elif a != "--cli":
            src = a; i += 1
        else:
            i += 1
    if not src or not os.path.isfile(src):
        print("Укажите видеофайл. Стили: " + ", ".join(k for k, _t, _d in STYLES))
        return 2
    if style not in [k for k, _t, _d in STYLES]:
        print("Неизвестный стиль: %s" % style); return 2
    sizes = {1080: (1920, 1080), 2160: (3840, 2160), 720: (1280, 720)}
    if height not in sizes:
        print("Высота должна быть 720, 1080 или 2160"); return 2
    W, H = sizes[height]
    if not FFMPEG:
        print("Не найден ffmpeg.exe"); return 3
    info = probe(src)
    tmp = tempfile.mkdtemp(prefix="shorts2tv_")
    base = os.path.splitext(os.path.basename(src))[0]
    out = os.path.join(outdir or os.path.dirname(os.path.abspath(src)),
                       "%s_TV_%s_%dp.mp4" % (base, style, H))
    print("Обработка: %s -> %s" % (os.path.basename(src), os.path.basename(out)))
    r = run_quiet(render_args(src, style, W, H, info, tmp,
                              out, os.path.join(tmp, "p.txt")))
    shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode != 0 or not os.path.isfile(out):
        print("Ошибка: " + (r.stderr or "")[-800:])
        return 1
    print("Готово: %s (%.1f МБ)" % (out, os.path.getsize(out) / 1048576.0))
    return 0


def main():
    argv = sys.argv[1:]
    if "--cli" in argv:
        sys.exit(cli(argv))
    initial = None
    if argv and os.path.isfile(argv[0]):
        initial = argv[0]
    app = App(initial)
    app.mainloop()


if __name__ == "__main__":
    main()
