"""Preview a shot while editing its TOML. Re-renders on every save. Python 3.11+.

  python3 preview.py shot.toml              loop a low-res video in an ffplay window
  python3 preview.py shot.toml --sheet      contact sheet of keyframes, in the terminal or a window

Every frame carries a HUD: movie and source time, the interpolated camera row,
a timeline with keyframe ticks, and a minimap of the source with the camera's
footprint. Use --from/--to to work on one move only.
"""
from pathlib import Path
import argparse, base64, io, math, os, subprocess as sp, sys, tempfile, time
from PIL import Image, ImageDraw
import render

LABELS = (('x', '.3f'), ('y', '.3f'), ('mag', '.2f'), ('persp', '.3f'), ('roll', '.1f'), ('blur', '.1f'), ('grad', '.1f'), ('pitch', '.3f'))
HUD_FG, HUD_BG, ACCENT, PATH = (235, 242, 248), (8, 12, 18, 190), (255, 206, 119), (122, 230, 208)

def footprint(row, sw, sh, w, h):
    """Corners of the output frame on the source, in source pixels (mirrors lens.c)."""
    x, y, mag, tilt, roll = row[:5]
    pitch = row[7]
    k = max(sw/w, sh/h)/mag*w
    c, s = math.cos(math.radians(roll)), math.sin(math.radians(roll))
    hb = h/w/2
    pts = []
    for a, b in ((-.5, -hb), (.5, -hb), (.5, hb), (-.5, hb)):
        d = k/(1 - tilt*(a + .62*b) - pitch*b)
        pts.append((x*sw + (a*c - b*s)*d, y*sh + (b*c + a*s)*d))
    return pts

def segment(track, t):
    """Index of the keyframe at or before t, and whether t sits inside a move or a hold."""
    i = max((n for n, row in enumerate(track) if row[0] <= t + 1e-9), default=0)
    if i + 1 < len(track) and track[i][1:] != track[i+1][1:] and t > track[i][0] + 1e-9:
        return i, 'move'
    return i, 'hold' if i + 1 < len(track) else 'end'

class Minimap:
    def __init__(self, cfg, width):
        self.cfg, self.width, self.cache = cfg, width, (None, None)
        track = cfg['camera']
        t0, t1 = track[0][0], track[-1][0]
        self.path = [render.at(track, t0 + (t1 - t0)*n/120, True) for n in range(121)] if t1 > t0 else []

    def draw(self, frame, t, source):
        if source is None: return
        w, h = frame.size
        mw = round(w*self.width)
        if self.cache[0] is not source:
            mh = round(mw*source.height/source.width)
            self.cache = (source, source.resize((mw, mh), Image.Resampling.BILINEAR))
        thumb = self.cache[1]
        mh = thumb.height
        sx = mw/source.width
        x0, y0 = w - mw - 10, h - mh - 26
        frame.paste(thumb, (x0, y0))
        g = ImageDraw.Draw(frame, 'RGBA')
        g.rectangle((x0-1, y0-1, x0+mw, y0+mh), outline=(255, 255, 255, 120))
        sw, sh = source.size
        def place(p): return [(x0 + u*sx, y0 + v*sx) for u, v in p]
        if self.path:
            g.line(place([(r[0]*sw, r[1]*sh) for r in self.path]), fill=PATH + (150,), width=1)
        for row in self.cfg['camera']:
            cx, cy = place([(row[1]*sw, row[2]*sh)])[0]
            g.ellipse((cx-2, cy-2, cx+2, cy+2), fill=PATH + (220,))
        quad = place(footprint(render.at(self.cfg['camera'], t, True), sw, sh, w, h))
        g.polygon(quad, outline=ACCENT + (255,), width=2)

def hud(frame, t, cfg, minimap, source, start, end):
    w, h = frame.size
    g = ImageDraw.Draw(frame, 'RGBA')
    f = render.font(cfg['font'], max(11, round(w/52)), 'Medium')
    track = cfg['camera']
    row = render.at(track, t, True)
    i, kind = segment(track, t)
    src = render.at(cfg['time_map'], t)[0]
    where = f'key {i+1}' if kind != 'move' else f'key {i+1}→{i+2}'   # 1-based, like counting TOML rows
    focus = '  focus follows tilt' if cfg.get('focus_follows_tilt') else ''
    lines = [f't {t:6.2f}  src {src:6.2f}  {where} ({kind}){focus}', '']
    for k, fmt in LABELS:   # wrap the camera values to fit the frame
        v = f'{k} {row[[n for n, _ in LABELS].index(k)]:{fmt}}'
        if lines[-1] and f.getlength(lines[-1] + '  ' + v) > w - 16: lines.append('')
        lines[-1] += ('  ' if lines[-1] else '') + v
    lh = f.size + 4
    g.rectangle((0, 0, max(f.getlength(s) for s in lines) + 16, lh*len(lines) + 8), fill=HUD_BG)
    for n, s in enumerate(lines): g.text((8, 4 + n*lh), s, font=f, fill=HUD_FG)
    # Timeline over the whole movie: keyframe ticks, preview range, playhead.
    d = cfg['duration']
    ty = h - 10
    def tx(v): return 10 + (w - 20)*min(max(v/d, 0), 1)
    g.rectangle((0, ty - 9, w, h), fill=HUD_BG)
    g.line((tx(0), ty, tx(d), ty), fill=(255, 255, 255, 70), width=1)
    g.line((tx(start), ty, tx(end), ty), fill=(255, 255, 255, 180), width=3)
    for r in track: g.line((tx(r[0]), ty - 6, tx(r[0]), ty + 6), fill=PATH + (230,), width=2)
    for a, b, *_ in cfg.get('keys', []): g.line((tx(a), ty + 4, tx(b), ty + 4), fill=(205, 162, 255, 220), width=2)
    g.ellipse((tx(t) - 5, ty - 5, tx(t) + 5, ty + 5), fill=ACCENT + (255,))
    if minimap: minimap.draw(frame, t, source)

def frames(cfg, args, times, temp):
    minimap = None if args.no_map else Minimap(cfg, .24)
    start, end = times[0], times[-1]
    for t, frame, source in render.shoot(cfg, args.width, times, temp):
        render.captions(frame, t, cfg)
        if not args.no_hud: hud(frame, t, cfg, minimap, source, start, end)
        yield t, frame

def span(cfg, args):
    start = max(0.0, args.start or 0.0)
    end = min(cfg['duration'], args.end if args.end is not None else cfg['duration'])
    if end <= start: raise ValueError(f'Empty preview range {start}..{end}')
    return start, end

def video(cfg, args, temp, out):
    fps = args.fps or cfg['fps']
    start, end = span(cfg, args)
    times = [start + n/fps for n in range(max(1, round((end - start)*fps)))]
    w, h = render.frame_size(args.width)
    enc = sp.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}',
                    '-r', str(fps), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '20',
                    '-pix_fmt', 'yuv420p', str(out)], stdin=sp.PIPE)
    try:
        for _, frame in frames(cfg, args, times, temp): enc.stdin.write(frame.tobytes())
    finally:
        enc.stdin.close()
        if enc.wait(): raise RuntimeError('Encoding failed')

def sheet_times(cfg, args):
    if args.times: return sorted(float(v) for v in args.times.split(','))
    start, end = span(cfg, args)
    track = cfg['camera']
    ts = {start, end}
    for a, b in zip(track, track[1:]):
        ts.add(a[0])
        if a[1:] != b[1:]:   # a move: show its quarter points too
            ts.update(a[0] + (b[0] - a[0])*q for q in (.25, .5, .75))
    ts.add(track[-1][0])
    out = []
    for t in sorted(t for t in ts if start <= t <= end):
        if not out or t - out[-1] > .02: out.append(t)
    return out

def sheet(cfg, args, temp):
    times = sheet_times(cfg, args)
    tiles = [frame for _, frame in frames(cfg, args, times, temp)]
    tw, th = tiles[0].size
    cols = min(args.cols, len(tiles))
    rows = -(-len(tiles)//cols)
    out = Image.new('RGB', (cols*tw + (cols + 1)*6, rows*th + (rows + 1)*6), (40, 44, 52))
    for n, tile in enumerate(tiles):
        out.paste(tile, (6 + n % cols*(tw + 6), 6 + n//cols*(th + 6)))
    return out

def term_size():
    """Columns, rows and pixel size of the terminal (pixels are 0 if unknown)."""
    import fcntl, struct, termios
    rows, cols, xp, yp = struct.unpack('HHHH', fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, bytes(8)))
    return cols, rows, xp, yp

def kitty(image, reserve=2):
    """Draw an image inline with the kitty graphics protocol (Ghostty, kitty, WezTerm),
    scaled down to fit the terminal, leaving `reserve` rows for text."""
    cols, rows, xp, yp = term_size()
    place = ''
    if xp and yp:
        s = min(1, xp/image.width, yp*(rows - reserve)/rows/image.height)
        if s < 1: image = image.resize((max(1, round(image.width*s)), max(1, round(image.height*s))),
                                       Image.Resampling.LANCZOS)
    else: place = f'c={cols},'   # pixel size unknown: let the terminal scale to the width
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    data = base64.standard_b64encode(buf.getvalue())
    sys.stdout.flush()   # text already written must reach the terminal before the image
    out = sys.stdout.buffer
    out.write(b'\033_Ga=d,q=2\033\\')   # drop the previous sheet
    for n in range(0, len(data), 4096):
        head = f'a=T,f=100,q=2,{place}' if n == 0 else ''
        out.write(b'\033_G' + f'{head}m={int(n + 4096 < len(data))}'.encode() + b';' + data[n:n+4096] + b'\033\\')
    out.write(b'\n')
    out.flush()

def why_not_inline():
    """None if the terminal can draw images inline, otherwise the reason."""
    if not sys.stdout.isatty(): return 'output is not a terminal'
    if os.environ.get('TMUX'): return 'tmux does not pass images through'
    term = os.environ.get('TERM', '') + ' ' + os.environ.get('TERM_PROGRAM', '')
    if not any(k in term.lower() for k in ('ghostty', 'kitty', 'wezterm')):
        return f'TERM={os.environ.get("TERM", "")} is not known to draw images'
    return None

def save(image, path):
    """Replace the file in one step, so a watching viewer never reads half a PNG."""
    tmp = path.with_name(f'.{path.name}.tmp.png')
    image.save(tmp)
    os.replace(tmp, path)

class SheetView:
    """Show each new sheet in the terminal, in a viewer window, or only as a file."""
    def __init__(self, args, temp):
        self.file = (args.out or Path(temp)/'sheet.png').resolve()
        self.title = f'sheet {args.shot.name}'
        self.mode, reason = args.view, why_not_inline()
        if self.mode == 'auto':
            gui = os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')
            self.mode = 'term' if reason is None else 'window' if gui else 'file'
            if reason: print(f'Not drawing in the terminal: {reason}. Using a {self.mode}.', file=sys.stderr)
        self.image = self.size = self.viewer = None
        self.status = ''

    def show(self, image, status):
        save(image, self.file)
        self.image, self.status = image, status
        if self.mode == 'term': self.draw()
        else:
            print(status, flush=True)
            if self.mode == 'window' and (self.viewer is None or self.viewer.poll() is not None):
                self.viewer = sp.Popen([sys.executable, __file__, '--viewer', str(self.file), self.title])

    def draw(self):
        self.size = term_size()
        sys.stdout.write('\033[2J\033[H')
        kitty(self.image)   # flushes the clear first, so it cannot wipe the image afterwards
        print(self.status, flush=True)

    def tick(self):
        """Redraw after the terminal pane is resized."""
        if self.mode == 'term' and self.image and term_size() != self.size: self.draw()

    def close(self):
        if self.viewer and self.viewer.poll() is None: self.viewer.terminate()

def viewer(path, title):
    """A window that shows an image scaled to fit and reloads it when the file changes."""
    import tkinter as tk
    from PIL import ImageTk
    path = Path(path)
    root = tk.Tk()
    root.title(title)
    canvas = tk.Canvas(root, bg='#282c34', highlightthickness=0)
    canvas.pack(fill='both', expand=True)
    state = {'stamp': None, 'image': None, 'photo': None}
    def fit(*_):
        image = state['image']
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if image is None or w < 2 or h < 2: return
        s = min(w/image.width, h/image.height)
        shown = image.resize((max(1, round(image.width*s)), max(1, round(image.height*s))), Image.Resampling.LANCZOS)
        state['photo'] = ImageTk.PhotoImage(shown)
        canvas.delete('all')
        canvas.create_image(w//2, h//2, image=state['photo'])
    def poll():
        try: stamp = path.stat().st_mtime_ns
        except FileNotFoundError: stamp = None
        if stamp and stamp != state['stamp']:
            state['stamp'] = stamp
            first = state['image'] is None
            with Image.open(path) as im: state['image'] = im.convert('RGB')
            if first:
                sw, sh = root.winfo_screenwidth()*.9, root.winfo_screenheight()*.85
                s = min(1, sw/state['image'].width, sh/state['image'].height)
                root.geometry(f'{round(state["image"].width*s)}x{round(state["image"].height*s)}')
            fit()
        root.after(300, poll)
    canvas.bind('<Configure>', fit)
    root.bind('q', lambda _: root.destroy())
    poll()
    root.mainloop()

def once(args, temp, player, view):
    t0 = time.monotonic()
    cfg = render.load(args.shot)
    if args.sheet:
        image = sheet(cfg, args, temp)
        view.show(image, f'{args.shot.name}: {len(sheet_times(cfg, args))} frames, '
                         f'{time.monotonic() - t0:.1f}s → {view.file}')
        return player
    out = args.out or Path(temp)/f'preview-{time.monotonic_ns()}.mp4'
    video(cfg, args, temp, out)
    print(f'{args.shot.name}: rendered in {time.monotonic() - t0:.1f}s → {out}', flush=True)
    if args.out: return player
    if player and player.poll() is None: player.terminate()
    return sp.Popen(['ffplay', '-v', 'error', '-loop', '0', '-window_title', f'preview {args.shot.name}',
                     '-x', str(args.width), str(out)], stdin=sp.DEVNULL)

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('shot', type=Path)
    p.add_argument('--sheet', action='store_true', help='contact sheet of keyframes and moves instead of video')
    p.add_argument('--from', dest='start', type=float, help='first movie second to preview')
    p.add_argument('--to', dest='end', type=float, help='last movie second to preview')
    p.add_argument('--times', help='sheet: comma-separated movie times instead of keyframes')
    p.add_argument('--cols', type=int, default=4, help='sheet: tiles per row (default 4)')
    p.add_argument('--width', type=int, help='frame width (default 640 video, 480 sheet tiles)')
    p.add_argument('--fps', type=float, help='video: preview frame rate (default: the shot\'s)')
    p.add_argument('--no-hud', action='store_true', help='plain frames, as in the final render')
    p.add_argument('--no-map', action='store_true', help='hide the source minimap')
    p.add_argument('--once', dest='watch', action='store_false', help='render once, do not watch the file')
    p.add_argument('--out', type=Path, help='also write the preview to this file (video: instead of playing it)')
    p.add_argument('--view', choices=('auto', 'term', 'window', 'file'), default='auto',
                   help='sheet: draw in this terminal, in a window, or only write the file (default: auto)')
    if sys.argv[1:2] == ['--viewer']: return viewer(*sys.argv[2:4])
    args = p.parse_args()
    args.width = args.width or (480 if args.sheet else 640)
    with tempfile.TemporaryDirectory() as temp:
        player, seen = None, None
        view = SheetView(args, temp) if args.sheet else None
        try:
            while True:
                stamp = args.shot.stat().st_mtime_ns
                if stamp != seen:
                    seen = stamp
                    try: player = once(args, temp, player, view)
                    except Exception as e: print(f'\033[31m{type(e).__name__}: {e}\033[0m', file=sys.stderr)
                    if not args.watch: break
                    print('watching for changes, Ctrl-C to stop', file=sys.stderr)
                elif view: view.tick()
                time.sleep(.3)
        except KeyboardInterrupt: pass
        finally:
            if view: view.close()
            if player and args.watch and player.poll() is None: player.terminate()
        if player and not args.watch: player.wait()

if __name__ == '__main__': main()
