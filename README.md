# ttycam

**A camera for terminal cinema.**

![A Lazygit diff, shot at an angle with shallow depth of field](docs/still.jpg)

ttycam takes a terminal recording and films it. You can push into a single line, hold on a blinking cursor, or tilt the screen away from the viewer. Every move is a keyframe in a TOML file, so the performance is recorded once and directed as many times as necessary.

It is built with art-house terminal movies in mind, but perhaps useful for any director's cuts of asciinema recordings.

## The apparatus

- **The source.** An [asciinema](https://asciinema.org) recording, replayed through Ghostty's terminal engine (libghostty-vt) and painted cell by cell at high resolution, so the camera can come close without the image turning to mush. Images drawn with the Kitty graphics protocol appear where the terminal showed them (see [Images in the terminal](#images-in-the-terminal)). Ordinary video works too, for GUIs and anything else a cell grid cannot hold.
- **The lens.** A small simulated camera, written in C. It moves across a tilted screen plane and integrates a circular aperture in linear light. It does perspective, pitch, roll, defocus (along a fixed gradient, or following the depth of the tilted screen), vignetting and grain. The screen it films can be a CRT (see [The CRT](#the-crt)). It is not a physical model and makes no attempt at calibration.
- **The edit.** A TOML file holds the camera track, an optional time map (freeze, skip, slow down) and key captions.
- **The monitor.** A preview tool re-renders the shot each time you save the file.

![A medium close-up on the commit summary](docs/wide.jpg)

## First render

You need Linux, Python 3.11 or newer, Pillow, GCC with OpenMP, FFmpeg with libx264, ffprobe and Fontconfig. The example uses IBM Plex Mono. Cast input also needs the **libghostty-vt** headers and shared library. It was tested against Ghostty 1.4.0-arch1. Ghostty's C interface is still evolving, so a different version may need changes in grid.c. Check yours with `pkg-config --modversion libghostty-vt`. Video input does not need it. The small C helpers are compiled into a temporary directory on each run.

```sh
python3 render.py shot.toml preview.mp4 --width 960   # a quick look
python3 render.py shot.toml film.mp4                  # the release print
python3 render.py shot.toml still.png --still 1.8     # one frame, for the poster
```

The included demo.cast is a real Lazygit session: a file is staged and a commit summary is typed. Rendering only replays the recorded output. It does not run any commands or touch a Git repository.

### Ubuntu 24.04

Ubuntu 24.04 ships Python 3.12, Pillow 10.2, GCC 13 and FFmpeg 6.1, which are all recent enough. Install them, along with the font, from the archive:

```sh
sudo apt install python3 python3-pil python3-pil.imagetk python3-tk \
                 build-essential ffmpeg fontconfig fonts-ibm-plex pkg-config git
```

`ffmpeg` provides ffprobe and ffplay too. `python3-tk` and `python3-pil.imagetk` are only needed for the preview window (`--view window`). This is enough for video input.

**libghostty-vt.** The Ubuntu archive has no Ghostty package. The community PPA (`ghostty 1.3.1-0~ppa2`) installs a `libghostty-vt` that reports version 0.1.0. It only contains the key, SGR and OSC parsers, without the terminal and render-state API that grid.c uses, so cast rendering fails with errors such as:

```
grid.c:9:8: error: unknown type name 'GhosttyTerminal'
```

Build libghostty-vt from the Ghostty 1.4.0 source instead. This needs Zig 0.17, which is not in the Ubuntu archive, so take the official build from ziglang.org. The commands below install it into your home directory and leave the Ghostty application alone, if you have one:

```sh
mkdir -p ~/.local/opt
curl -L https://ziglang.org/download/0.17.1/zig-x86_64-linux-0.17.1.tar.xz | tar xJ -C ~/.local/opt
git clone --depth 1 --branch v1.4.0 https://github.com/ghostty-org/ghostty
cd ghostty
~/.local/opt/zig-x86_64-linux-0.17.1/zig build -Demit-lib-vt -Doptimize=ReleaseFast --prefix ~/.local/ghostty-vt
```

The first build downloads a few of Ghostty's dependencies. render.py compiles grid.c with plain `cc … -lghostty-vt`, so point the compiler and the loader at the new copy. These paths are searched before the system ones:

```sh
export CPATH=$HOME/.local/ghostty-vt/include
export LIBRARY_PATH=$HOME/.local/ghostty-vt/lib
export LD_LIBRARY_PATH=$HOME/.local/ghostty-vt/lib
export PKG_CONFIG_PATH=$HOME/.local/ghostty-vt/share/pkgconfig
pkg-config --modversion libghostty-vt   # 0.1.0-dev; the PPA's library says 0.1.0
```

`LD_LIBRARY_PATH` matters if the Ghostty PPA is installed. Both libraries are named `libghostty-vt.so.0`, so without it Python loads the PPA's copy and stops with `undefined symbol: ghostty_render_state_row_iterator_next`. Add the exports to your shell profile to keep them. Then the commands above work with demo.cast.

All of this was tested on Ubuntu 24.04.5 with the Ghostty 1.3.1 PPA package installed: demo.cast and video input, `--still`, and `preview.py --sheet`.

## Preview while editing

Keep preview.py running next to your editor. It renders again each time you save the TOML.

```sh
python3 preview.py shot.toml                      # loop a 640 px video in an ffplay window
python3 preview.py shot.toml --sheet              # contact sheet, inline in Ghostty, kitty or WezTerm
python3 preview.py shot.toml --from 1.5 --to 4.5  # work on one move only
```

![Contact sheet: keyframes and the quarter points of each move, each with a HUD](docs/sheet.jpg)

The contact sheet shows every camera keyframe, plus the frames at a quarter, a half and three quarters of the way through each move. Each frame has a heads-up display with the following:

- the movie time and the source time
- which keyframe or move is active, counted from 1 like the rows in the TOML
- the interpolated camera values
- a timeline with the keyframe ticks and the key captions
- a minimap of the source, showing the camera's path and its current footprint, so you can read pans and zooms at a glance

The quarter points are evenly spaced in time, but the camera eases in and out of every move. So the ¼ frame shows only about 10% of the change, and the ¾ frame about 90%.

In Ghostty, kitty or WezTerm the sheet is drawn in the terminal, scaled to fit, and drawn again when the pane is resized. Elsewhere, such as in tmux, it opens a small window that does the same. Choose with `--view term|window|file`.

`--no-hud` shows the frames exactly as the final render will look. `--times 0.5,2,6` picks the sheet times yourself. `--out file` also keeps the latest preview on disk, and `--once` renders a single time and exits. If the TOML has an error, the preview prints it and keeps watching.

## Directing

Each camera row is a keyframe: a time in seconds and the camera settings at that time. The camera eases smoothly between keyframes. A row is a table of named fields. Any field a row leaves out is copied from the row before, so a row with only `t` holds the shot. The first row starts from the whole screen, flat and sharp.

```toml
camera = [
  {t = 0, x = 0.55, y = 0.36, mag = 3.5, pitch = 0.4, blur = 20, grad = 25},
  {t = 1.75, pitch = 0, blur = 0},   # level out and sharpen; x, y, mag stay the same
  {t = 2.7},                         # hold
  {t = 4.4, x = 0.5, y = 0.5, mag = 0.92},
]
```

| Field | Meaning |
| --- | --- |
| t | Time of the row in movie seconds. |
| x, y | Centre of the shot on the terminal, from 0 to 1. Top left is 0, 0. |
| mag | Magnification. 1 fits the entire source. Higher values move closer. |
| persp | Turns the screen away along a fixed, mostly horizontal diagonal. |
| pitch | Turns the screen up or down. Positive looks from above, so the bottom edge recedes. Negative looks from below. Around ±0.6 is already strong. |
| roll | Rotation in degrees. |
| blur | Approximate blur radius at the centre, in 1080p pixels. |
| grad | How much the blur changes across the frame. With blur and grad both at 0, the frame is sharp. |

Because fields carry over, a change in one row also affects the rows after it that don't set that field. Adding `pitch = 0.3` to one keyframe keeps the tilt until a later row sets pitch again.

Rows can also be plain lists, `[t, x, y, mag, persp, roll, blur, grad]`, optionally followed by pitch as a 9th number. Both styles can be mixed in one track.

**Depth of field.** The blur normally changes along a fixed diagonal, whatever the tilt. Set `focus_follows_tilt = true` at the top level of the TOML to tie it to the tilt instead. The centre stays in focus, and the blur grows with each point's distance from the camera, so `grad` works like the aperture. A pitch with focus following the tilt gives the tilt-shift look: one sharp band, with blur above and below it. When focus follows the tilt, a flat shot has no blur gradient.

**Time.** The optional time_map pairs movie seconds with source seconds. For a two-second freeze at second 3, use `time_map = [[0,0], [3,3], [5,3], [10,8]]` and set duration to 10. Source time can hold or move forward, never back. Terminal output that is skipped still updates the screen.

**Cell size.** `cell_px = [w, h]` at the top level gives the recording terminal's cell size in pixels. It only matters for casts with images. See below.

**Captions.** Each keys entry, `[start, end, key, caption, x, y]`, shows a key label and a short caption during that interval of the movie, centred at x, y as fractions of the final frame.

## Images in the terminal

Programs can draw images in Ghostty, kitty and WezTerm with the Kitty graphics protocol, as `preview.py --sheet` and `kitten icat` do. ttycam replays these through Ghostty's engine too. Each image is drawn at its place on the grid, over or under the text as the program asked, and it scrolls and disappears as it did in the terminal. PNG, raw RGB or RGBA and zlib-compressed data all work, and so do Unicode placeholders.

The terminal sizes an image by its cell size in pixels, so the shot has to give it. Measure it once in the window you record in. Ghostty reports the size of its grid, without padding:

```sh
python3 -c "import preview; c, r, x, y = preview.term_size(); print(x/c, y/r)"
```

Put the result in the TOML as `cell_px = [10, 21]` (whole pixels). ttycam paints cells at 42 × 76 pixels and scales the images to match. If the recording terminal's cells have a different shape, the images are scaled by height and keep their aspect ratio, so they cover the same rows as in the recording, but may be slightly wider or narrower than the columns they had. Without `cell_px`, images are sized as if the cells were 42 × 76 pixels, and the render warns. This matters most for images sent at their own pixel size, as `kitten icat` does: their width in columns is their width in pixels divided by the cell width. An image placed by a column or row count (`c=` or `r=`) depends only on the shape of the cells, so `cell_px` changes it much less. `asciinema rec` reports no pixel size to the program it records, so `preview.py --sheet` places the sheet that way inside it.

Limits:

- Only images sent inside the recording can be shown. Programs may instead pass a file name or shared memory (`t=f`, `t=t`, `t=s`). The pixels are then not in the cast, and ttycam never reads local files while replaying, so these images are left out with a warning. `kitten icat --transfer-mode=stream` sends the data inline.
- Animated images show their current frame only. Animation is not played.
- Sixel and iTerm2 images are not supported. Ghostty draws neither.

**record_sheet.py** records `preview.py --sheet` in a pseudoterminal as sheet.cast, with the sheet it drew as sheet.png and a flat shot, sheet.toml. It is a test: a still of sheet.toml should show sheet.png at the top left of the screen.

## The CRT

The camera can film a cathode-ray tube instead of a modern panel. The tube belongs to the set, not to the film. Its scanlines, phosphor and curved glass sit on the screen, so they come closer in a push-in, recede with a tilt, go soft with the focus and melt into an even glow in a wide shot. Captions stay sharp in front of it.

![The Lazygit diff on a green phosphor tube, close enough to see the scanlines](docs/crt.jpg)

```toml
crt = "green"                  # a preset alone

[crt]                          # or a preset with changes
preset = "c64"
curvature = 0.08
```

Put a `[crt]` table at the end of the file, since TOML adds every key below it to the table. The presets are `green` (P1, the classic green screen), `amber` (P3), `white` (P4) and `c64` (a colour monitor on a composite cable). Without `preset`, a table starts from `green`. Any of these keys overrides the preset:

| Key | Meaning |
| --- | --- |
| phosphor | `green`, `amber`, `white`, six hex digits for another monochrome tint, or `rgb` for a colour tube. |
| lines_per_row, dots_per_col | The tube's resolution, in scanlines per text row and dots per text column. The source is reduced to this before it is drawn, so the text goes soft as it did then. The monochrome presets use 10 × 10, like a VT100 character cell, and `c64` uses 8 × 8. |
| lines, dots | The resolution as totals instead. Video sources use these, with 240 lines and square dots by default. |
| scanlines | Depth of the dark gaps between scanlines, from 0 to 1. Bright lines are wider, so the gaps show most in dim parts. |
| halation | Glow of light scattered in the glass. |
| persistence | Afterglow half-life in seconds. Text that disappears fades instead of vanishing. Bright, sudden changes leave a short trail. |
| curvature | Bulge of the glass, from 0 for a flat tube to 0.5. Curved tubes also get rounded corners. |
| mask | Colour tubes only: `grille` (vertical stripes), `shadow` (dots), `slot` or `none`. |
| mask_strength | How strongly the mask shows, from 0 to 1. |
| bleed | Colour smear along the lines, in dots, as composite video gave it. |
| hum | A slow, faint bar rolling down the screen, and a little flicker. |
| bezel | Colour around the picture, six hex digits. |

The tube settings are fixed for the whole shot. The camera does the moving.

Reducing the source to a period resolution makes modern fonts soft, which is part of the look. For a sharper period look, record with a bitmap-style font that fits the cell, such as a VT220 or C64 lookalike. A 640 px preview of a wide shot has fewer than two pixels per scanline, so scanlines can show faint banding there that the full-size render does not have. The contact sheet's minimap ignores the curvature. A tube costs about half as much render time again, a little more while afterglow is fading.

## Shooting your own footage

1. Copy simple.toml and change its source and duration. Source paths are relative to the TOML file.
2. For a terminal session, run `asciinema rec take.cast` inside Ghostty. If it shows images, set `cell_px` as described in [Images in the terminal](#images-in-the-terminal). Use an ordinary uncompressed v2 or v3 cast. Keep the window at one size, perform the steps and exit the recording shell. Hold the final view for a moment before closing a full-screen application. Trim with the movie duration or with time_map.
3. For a GUI, special glyphs or an exact Ghostty appearance, record only the application window at high resolution, then set the source to that MP4 or MKV. The film will be silent. Narration can be added later in your editor.
4. Frame with the preview, then render. The camera and the timing can be changed endlessly without repeating the performance. Actors have been known to appreciate this.

For longer productions, keep takes short and keep the original recordings alongside the TOML edits. Check every recording for private text before sharing it: a terminal remembers everything.

## What's in the box

- **render.py** loads the shot, replays the source and drives the lens. It also paints the terminal cells with Pillow, drawing box-drawing characters itself so borders join up.
- **preview.py** is the monitor: the looping video, the contact sheet, the HUD and the viewer window.
- **grid.c** asks Ghostty's terminal engine for characters, styling and cursor state. It produces a grid of cells, so it knows nothing about an application's own widgets. It also lists the Kitty graphics placements and hands their pixels to render.py, which decodes PNG with Pillow. It does not reproduce Ghostty's native renderer, Sixel or iTerm2 images, Kitty animation, font fallback, ligatures, or every cursor and text attribute. Terminal resizes are not supported. For a demanding application, compare a sample frame with the original before recording a whole episode.
- **lens.c** is the camera. It treats cast and video input the same way. For video input, only the timing, framing, effects and overlays can be changed, and the source resolution is fixed.
- **shot.toml** is the demo's edit, and **simple.toml** a minimal starting point.
- **demo.cast** is real output from Lazygit 0.66.3 in a temporary Git repository. The recorder groups repaints into single actions and assigns presentation times. The take stops before the commit is submitted, for dramatic reasons.
- **record_sheet.py** records a contact sheet drawn with Kitty graphics, to test image replay. See [Images in the terminal](#images-in-the-terminal).
- **record_demo.py** re-stages the performance with Git and Lazygit and replaces demo.cast. It uses a private temporary repository, an isolated configuration and a pseudoterminal. To change the performance, edit ACTIONS or the sample file.

## License

MIT. See [LICENSE](LICENSE).
