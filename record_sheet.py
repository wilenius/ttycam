"""Record preview.py drawing a contact sheet with Kitty graphics, as sheet.cast.

Writes sheet.cast, the reference sheet.png and sheet.toml, a flat whole-screen shot
of the cast. Needs libghostty-vt, like rendering any cast. Used to test image replay.
"""
import codecs, fcntl, json, os, pty, select, shutil, struct, subprocess, sys, tempfile, termios, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLS, ROWS = 100, 30
CELL_W, CELL_H = 21, 38   # pixels per cell; the aspect ratio of ttycam's 42 x 76 cells
COMMAND = ['--sheet', '--view', 'term', '--once', '--width', '320', '--cols', '2', '--times', '0,2.2,4.4,7.3']
SHOW_AT, HOLD = 1.0, 2.5   # when the output appears, and how long the final screen is held
SHOT = f"""# A flat, sharp shot of the whole screen, for checking image replay. Made by record_sheet.py.
source = "sheet.cast"
duration = {SHOW_AT + HOLD}
fps = 24
width = 1920
font = "IBM Plex Mono"
background = "0c131d"
foreground = "e2ecf6"
cursor = "ffce77"
grain = 0
vignette = 0
cell_px = [{CELL_W}, {CELL_H}]   # the recording terminal's cell size in pixels
camera = [{{t = 0}}]
"""

def record(out_png):
    env = {k: v for k, v in os.environ.items()
           if k in ('PATH', 'HOME', 'CPATH', 'LIBRARY_PATH', 'LD_LIBRARY_PATH', 'PKG_CONFIG_PATH')}
    env.update(LANG='C.UTF-8', TERM='xterm-ghostty', TERM_PROGRAM='ghostty', COLORTERM='truecolor')
    fd, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', ROWS, COLS, COLS*CELL_W, ROWS*CELL_H))
    def session():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    proc = subprocess.Popen([sys.executable, str(HERE/'preview.py'), str(HERE/'shot.toml'), *COMMAND,
                             '--out', str(out_png)], cwd=HERE, env=env,
                            stdin=slave, stdout=slave, stderr=slave, preexec_fn=session)
    os.close(slave)
    decode = codecs.getincrementaldecoder('utf-8')()
    chunks = []
    try:
        while True:
            if select.select([fd], [], [], 120)[0]:
                try: part = os.read(fd, 65536)
                except OSError: part = b''   # the child closed the terminal
                if part:
                    chunks.append(decode.decode(part))
                    continue
            break
    finally:
        if proc.poll() is None: proc.terminate()
        proc.wait()
        os.close(fd)
    if proc.returncode or not out_png.exists():
        raise RuntimeError('preview.py failed: ' + ''.join(chunks)[-800:])
    # Keep the actual read chunks, so an image command can span several events.
    events = [{"version": 3, "term": {"cols": COLS, "rows": ROWS, "type": "xterm-ghostty"}},
              [0, "o", "$ python3 preview.py shot.toml --sheet\r\n"]]
    for n, text in enumerate(c for c in chunks if c):
        events.append([SHOW_AT if n == 0 else 0.002, "o", text])
    return events

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp)/'sheet.png'
        events = record(png)
        shutil.move(png, HERE/"sheet.png")
    (HERE/'sheet.cast').write_text(''.join(json.dumps(e, ensure_ascii=False)+'\n' for e in events))
    (HERE/'sheet.toml').write_text(SHOT)
