"""Rebuild demo.cast in an isolated temporary Git repo. Requires git and lazygit."""
import fcntl, json, os, pty, select, struct, subprocess, tempfile, termios, time
from pathlib import Path

COLS, ROWS = 92, 26
BEFORE = """[camera]
lens = "50mm"
focus = "window"
aperture = 8.0
duration = 2.5
"""
AFTER = BEFORE.replace('window', 'cursor').replace('8.0', '2.8')
# (display duration of the preceding state in seconds, key to send)
ACTIONS = [(5.2, b" "), (1.15, b"c")]  # stage camera.toml, open the commit dialog
for i, char in enumerate("Focus on the cursor"):
    ACTIONS.append((0.93 if not i else (0.135 if char == " " else 0.074), char.encode()))

def record(repo):
    root = repo.parent
    env = dict(PATH=os.environ['PATH'], HOME=str(root), XDG_CONFIG_HOME=str(root/'config'),
               XDG_STATE_HOME=str(root/'state'), XDG_CACHE_HOME=str(root/'cache'),
               GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               LANG='C.UTF-8', TERM='xterm-ghostty', COLORTERM='truecolor',
               GIT_AUTHOR_DATE='2000-01-01T10:00:00Z', GIT_COMMITTER_DATE='2000-01-01T10:00:00Z')
    def git(*args):
        subprocess.run(['git', *args], cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL)
    git('init','-q','-b','main')
    git('config','user.name','Studio')
    git('config','user.email','studio@example.invalid')
    for path, content, summary in [('README.md','# Screencasts\n','Start the series'),
                                   ('camera.toml', BEFORE,'Set up the camera')]:
        (repo/path).write_text(content)
        git('add',path)
        git('commit','-qm',summary)
    (repo/'camera.toml').write_text(AFTER)
    config = root/'demo.yml'
    config.write_text("""disableStartupPopups: true
gui:
  showRandomTip: false
  showBottomLine: false
  showCommandLog: false
  showListFooter: false
  border: rounded
  sidePanelWidth: 0.34
  theme:
    activeBorderColor: ["#6ce0cc", bold]
    inactiveBorderColor: ["#536477"]
    selectedLineBgColor: ["#20384b"]
    optionsTextColor: ["#8fbaf2"]
    defaultFgColor: ["#d0deec"]
git:
  autoFetch: false
  autoRefresh: false
update:
  method: never
""")
    fd, slave = pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",ROWS,COLS,0,0))
    def session():
        os.setsid()
        fcntl.ioctl(0,termios.TIOCSCTTY,0)
    proc = subprocess.Popen(['lazygit','--use-config-file',str(config)],cwd=repo,env=env,
                            stdin=slave,stdout=slave,stderr=slave,preexec_fn=session)
    os.close(slave)
    def read_until_quiet(typing=False):
        buf = bytearray()
        end = time.monotonic()+3
        while time.monotonic()<end and select.select([fd],[],[],(0.06 if typing else 0.55) if buf and (typing or len(buf)>120) else 1.7)[0]:
            try: buf.extend(os.read(fd,65536))
            except OSError: break
        if proc.poll() is not None or not buf:
            raise RuntimeError('No live TUI output: '+repr(buf[-500:]))
        return buf.decode('utf-8')
    try:
        # Keep actual PTY output, coalescing repaints during each edit.
        events=[{"version":3,"term":{"cols":COLS,"rows":ROWS,"type":"xterm-ghostty"}},
                [0,"o",read_until_quiet()]]
        for i, (delay, key) in enumerate(ACTIONS):
            os.write(fd,key)
            events.append([delay,"o",read_until_quiet(i>=2)])
        git('diff','--quiet')
        return events
    finally:
        if proc.poll() is None:
            os.write(fd,b'q')
            try: proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=2)
        os.close(fd)

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)/'screencasts'
        repo.mkdir()
        events = record(repo)
    Path('demo.cast').write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events))
