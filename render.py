"""Render a fixed-size asciicast or video using a TOML camera track. Python 3.11+."""
from pathlib import Path
import argparse, ctypes as C, io, json, os, re, struct, subprocess as sp, sys, tempfile, tomllib
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
CW, CH = 42, 76   # cell size at source resolution
CELL = struct.Struct("48s3B3BB")
PALETTE = ("101924 ff877c 66e3bd ffc376 7bb5ff cda2ff 6cdeed c8d5e0 "
           "61768b ff998c 87f1ce ffdb96 98caff e2c2ff 96eaf6 f7faff")

def build(name, deps, temp):
    dest = Path(temp)/(name+'.so')
    sp.run(['cc','-shared','-fPIC','-O3','-ffast-math',str(HERE/(name+'.c')),
            *deps,'-o',str(dest)], check=True)
    return C.CDLL(str(dest))

def check(code):
    if code: raise RuntimeError(f'Native renderer error {code}')

@lru_cache(None)
def font(family, size, style='Regular'):
    path = sp.check_output(['fc-match','-f','%{file}',f'{family}:style={style}'],text=True)
    return ImageFont.truetype(path,size)

# Draw continuous borders even if the font has short box-drawing glyphs.
BOX = dict(zip("─│╭╮╯╰┌┐┘└├┤┬┴┼",["lr","ud","rd","ld","lu","ru","rd","ld","lu","ru","urd","uld","lrd","lru","lrud"]))

def paint(raw,cols,rows,cfg,images=()):
    """Paint the cells. images holds (layer, z, RGBA image, x, y) in canvas pixels, drawn in
    Ghostty's order: below the cell backgrounds, below the text, or above the text."""
    image = Image.new('RGB',(CW*cols,CH*rows),'#'+cfg['background'])
    layers = [sorted((p for p in images if p[0]==n),key=lambda p:p[1]) for n in range(3)]
    def draw(layer):
        for _,_,pixels,x,y in layer: image.paste(pixels,(x,y),pixels)
    draw(layers[0])
    g = ImageDraw.Draw(image)
    default = bytes.fromhex(cfg['background'])
    marks, text = [], []
    for i, (s,r,v,b,e,f,h,attr) in enumerate(CELL.iter_unpack(raw)):
        x,y = i%cols*CW, i//cols*CH
        fg,bg = (r,v,b),(e,f,h)
        if attr & 8: fg=tuple((a+z)//2 for a,z in zip(fg,bg))
        cursor=attr>>4&7
        if cursor==2: fg,bg=bg,'#'+cfg['cursor']
        if bg!=tuple(default): g.rectangle((x,y,x+CW-1,y+CH-1),bg)   # default cells show the images below
        if cursor or attr&4: marks.append((x,y,fg,cursor,attr))
        ch = '' if attr&128 else s.split(b'\0')[0].decode('utf8','replace')   # 128: an image placeholder
        if ch and ch!=' ': text.append((ch,x,y,fg,attr))
    draw(layers[1])
    for x,y,fg,cursor,attr in marks:
        if cursor==1: g.rectangle((x,y,x+4,y+CH-1),'#'+cfg['cursor'])
        if cursor==3 or attr&4: g.rectangle((x,y+CH-4,x+CW-1,y+CH-1),fg)
        if cursor==4: g.rectangle((x,y,x+CW-1,y+CH-1),outline=fg,width=3)
    for ch,x,y,fg,attr in text:
        if ch in BOX:
            mid=(x+CW//2,y+CH//2)
            if ch=='─': g.rectangle((x,mid[1]-2,x+CW-1,mid[1]+1),fg)
            elif ch=='│': g.rectangle((mid[0]-2,y,mid[0]+1,y+CH-1),fg)
            elif ch in '╭╮╯╰':
                i='╭╮╯╰'.index(ch)
                a=x+CW*(i in [0,3]); b=y+CH*(i<2)
                g.arc((a-CW//2-2,b-CH//2-2,a+CW//2+2,b+CH//2+2),180+90*i,270+90*i,fg,4)
            else:
                for d in BOX[ch]:
                    dx,dy={'u':(0,-CH//2),'d':(0,CH//2),'l':(-CW//2,0),'r':(CW//2,0)}[d]
                    g.line([mid,(mid[0]+dx,mid[1]+dy)],fg,4)
        elif ch in '○●':
            mx,my=x+CW//2,y+CH//2
            g.ellipse((mx-14,my-14,mx+14,my+14),outline=fg,width=4,fill=fg if ch=='●' else None)
        elif ch=='▐': g.rectangle((x+CW//2,y,x+CW-1,y+CH-1),fg)
        else:
            style=('Medium','Bold','Medium Italic','Bold Italic')[attr&3]
            g.text((x+CW//2,y+CH//2-2),ch,font=font(cfg['font'],66,style),fill=fg,anchor='mm')
    draw(layers[2])
    return image

class Placement(C.Structure):
    _fields_=[('generation',C.c_uint64),('id',C.c_uint32),('layer',C.c_int32),('z',C.c_int32),
              ('col',C.c_int32),('row',C.c_int32),('offset_x',C.c_uint32),('offset_y',C.c_uint32),
              ('pixel_w',C.c_uint32),('pixel_h',C.c_uint32),('src_x',C.c_uint32),('src_y',C.c_uint32),
              ('src_w',C.c_uint32),('src_h',C.c_uint32),('pad',C.c_uint32)]

class ImageInfo(C.Structure):
    _fields_=[('generation',C.c_uint64),('len',C.c_uint64),('width',C.c_uint32),('height',C.c_uint32),
              ('format',C.c_uint32),('pad',C.c_uint32)]

DECODE=C.CFUNCTYPE(C.c_int,C.c_void_p,C.c_size_t,C.c_void_p,C.POINTER(C.c_uint32),C.POINTER(C.c_uint32))
MODES={0:'RGB',1:'RGBA',3:'LA',4:'L'}   # Ghostty's Kitty image formats; PNG (2) is decoded on arrival

def png_decoder():
    """A PNG decoder for Ghostty, with Pillow. Called twice per image: first to decode and
    report the size, then to copy the RGBA pixels into memory Ghostty owns."""
    last=[b'']
    def decode(data,n,out,w,h):
        try:
            if not out:
                with Image.open(io.BytesIO(C.string_at(data,n))) as im: rgba=im.convert('RGBA')
                last[0]=rgba.tobytes()
                w[0],h[0]=rgba.size
            else: C.memmove(out,last[0],len(last[0]))
            return 1
        except Exception as e:
            print(f'Could not decode a PNG image in the recording: {e}',file=sys.stderr)
            return 0
    return DECODE(decode)

class Images:
    """Turns Ghostty's image placements into images for paint(), scaled to the painted cells."""
    def __init__(self,grid,scale):
        self.grid,self.scale=grid,scale
        self.pixels,self.placed={},{}
        self.buf=(Placement*64)()

    def __call__(self):
        n=self.grid.placements(self.buf,len(self.buf))
        if n==-2:
            self.buf=(Placement*(len(self.buf)*4))()
            return self()
        if n<0: raise RuntimeError(f'Native renderer error {n} reading images')
        sx,sy=self.scale
        out,pixels,placed=[],{},{}
        for p in self.buf[:n]:
            key=(p.id,p.generation)
            if key not in pixels: pixels[key]=self.pixels[key] if key in self.pixels else self.read(p.id)
            if pixels[key] is None: continue
            w,h=round(p.pixel_w*sx),round(p.pixel_h*sy)
            if w<=0 or h<=0 or p.src_w<=0 or p.src_h<=0: continue
            look=key+(p.src_x,p.src_y,p.src_w,p.src_h,w,h)
            if look not in placed:
                placed[look]=self.placed[look] if look in self.placed else pixels[key].crop(
                    (p.src_x,p.src_y,p.src_x+p.src_w,p.src_y+p.src_h)).resize((w,h),Image.Resampling.LANCZOS)
            out.append((p.layer,p.z,placed[look],p.col*CW+round(p.offset_x*sx),p.row*CH+round(p.offset_y*sy)))
        self.pixels,self.placed=pixels,placed   # forget images that left the screen
        return out

    def read(self,id):
        info=ImageInfo()
        if self.grid.image(id,C.byref(info),None,0) or info.format not in MODES: return None
        buf=C.create_string_buffer(info.len)
        check(self.grid.image(id,C.byref(info),buf,info.len))
        return Image.frombytes(MODES[info.format],(info.width,info.height),buf.raw).convert('RGBA')

def image_scale(cfg):
    """Canvas pixels per recording-terminal pixel. Keep the image's aspect ratio when the
    cells are shaped differently, so images cover the same rows as in the recording."""
    w,h=cfg.get('cell_px',(CW,CH))
    sx,sy=CW/w,CH/h
    return (sy,sy) if abs(sx/sy-1)>.02 else (sx,sy)

KITTY=re.compile(r'\x1b_G([^;\x1b]*)')

def image_warnings(updates,cfg):
    """Warn about Kitty graphics that a replay cannot show as they were."""
    keys=[dict(kv.split('=',1) for kv in m.group(1).split(',') if '=' in kv)
          for m in KITTY.finditer(b''.join(data for _,data in updates).decode('utf8','replace'))]
    if not keys: return
    if any(k.get('t') in ('f','t','s') for k in keys):
        print('Warning: the recording sends images as local files, which are not in the recording '
              'and are not drawn. Record with inline transfer, e.g. kitten icat --transfer-mode=stream.',
              file=sys.stderr)
    if 'cell_px' not in cfg:
        print('Warning: the recording has Kitty graphics but the shot has no cell_px. Set it to the '
              "recording terminal's cell size in pixels, or images are sized for 42 x 76 px cells.",
              file=sys.stderr)

def feed_cast(path,cfg,temp):
    events = [json.loads(line) for line in path.read_text().splitlines()
              if line.strip() and not line.startswith('#')]
    head=events.pop(0)
    version=head.get('version')
    if version not in (2,3): raise ValueError('Expected an uncompressed asciicast v2 or v3')
    w,h=(head['width'],head['height']) if version==2 else (head['term']['cols'],head['term']['rows'])
    if not (0 < w <= 240 and 0 < h <= 90): raise ValueError('Use a smaller terminal grid')
    grid=build('grid',['-lghostty-vt'],temp)
    colors=bytes.fromhex(PALETTE+cfg['foreground']+cfg['background'])
    decode=png_decoder()   # keep a reference while Ghostty may call it
    cell_w,cell_h=cfg.get('cell_px',(CW,CH))
    check(grid.start(w,h,colors,cell_w,cell_h,decode))
    images=Images(grid,image_scale(cfg))
    buf=C.create_string_buffer(w*h*CELL.size)
    try:
        time=0
        updates=[]
        for t,kind,value in events:
            time=time+t if version==3 else t
            if kind=='r' and value!=f'{w}x{h}': raise ValueError('Record at a fixed terminal size')
            if kind=='o': updates.append((time,value.encode()))
        image_warnings(updates,cfg)
        events=iter(updates)
        event=next(events,None)
        if event is None: raise ValueError('No terminal output')
        initial=True
        while True:
            time=yield
            parts=[]
            while event and event[0]<=time+1e-7:
                parts.append(event[1])
                event=next(events,None)
            if parts or initial:
                initial=False
                data=b''.join(parts)
                check(grid.screen(data,len(data),buf))
                yield paint(buf.raw,w,h,cfg,images())
            else: yield None
    finally: grid.finish()

def feed_video(path,cfg,temp):
    info=sp.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
                          'stream=width,height','-of','json',str(path)])
    stream=json.loads(info)['streams'][0]
    w,h=stream['width'],stream['height']
    fps=cfg['fps']
    proc=sp.Popen(['ffmpeg','-loglevel','error','-nostdin','-noautorotate','-i',str(path),
                   '-map','0:v:0','-vf',f'fps={fps}','-pix_fmt','rgb24','-f','rawvideo','-'],stdout=sp.PIPE)
    i=-1
    try:
        while True:
            goal=int((yield)*fps+1e-6)
            data=None
            while i<goal:
                part=proc.stdout.read(w*h*3)
                if not part:
                    if proc.wait()!=0 or i<0: raise ValueError('Video decode failed')
                    break
                data=part
                i+=1
            yield Image.frombytes('RGB',(w,h),data) if data else None
    finally:
        if proc.poll() is None: proc.kill()
        proc.stdout.close()
        proc.wait()

def at(track,t,ease=False):
    if t<=track[0][0]: return track[0][1:]
    for a,b in zip(track,track[1:]):
        if t<=b[0]:
            f=(t-a[0])/(b[0]-a[0])
            if ease: f=f*f*f*(10+f*(-15+6*f))
            return [x+f*(y-x) for x,y in zip(a[1:],b[1:])]
    return track[-1][1:]

def captions(image,t,cfg):
    w,h=image.size
    for start,end,key,action,x,y in cfg.get('keys',[]):
        if not start<=t<end: continue
        alpha=min(1,(t-start)/.1,(end-t)/.11)
        s=w/1920
        f=font(cfg['font'],round(s*34),'Bold')
        g=ImageDraw.Draw(image,'RGBA')
        kw=round(f.getlength(key)+s*38)
        aw=round(f.getlength(action)+s*48)
        left=round(w*x-(kw+aw)/2)
        top=round(h*y+s*(1-alpha)*12)
        a=round(alpha*255)
        g.rounded_rectangle((left,top-34*s,left+kw,top+34*s),radius=11*s,fill=(122,230,208,a))
        g.text((left+kw/2,top),key,font=f,anchor='mm',fill=(12,19,29,a))
        g.text((left+kw+25*s,top),action,font=f,anchor='lm',fill=(232,241,247,a))

# Camera row fields. Rows are lists in this order or tables with these names.
FIELDS=('t','x','y','mag','persp','roll','blur','grad','pitch')
START=dict(x=.5,y=.5,mag=1,persp=0,roll=0,blur=0,grad=0,pitch=0)   # whole screen, flat, sharp

def camera(rows):
    """Normalise camera rows to lists of all fields. A row may be 8 or 9 numbers, or a table
    of named fields; whatever a row leaves out is carried over from the row before."""
    out,prev=[],START
    for n,row in enumerate(rows,1):
        if isinstance(row,dict):
            if bad:=set(row)-set(FIELDS):
                raise ValueError(f'Camera row {n}: unknown {", ".join(sorted(bad))}; use {", ".join(FIELDS)}')
            if 't' not in row: raise ValueError(f'Camera row {n} needs a time t')
            given=row
        elif isinstance(row,list) and len(row) in (8,9): given=dict(zip(FIELDS,row))
        else: raise ValueError(f'Camera row {n}: give 8 or 9 numbers, or named fields like {{t = 1, x = 0.5}}')
        prev={**prev,**given}
        values=[float(prev[k]) for k in FIELDS]
        _,_,_,mag,persp,_,_,_,pitch=values
        if mag<=0: raise ValueError(f'Camera row {n}: mag must be above 0')
        # Every corner of the frame must stay in front of the camera.
        if min(1-persp*(a+.62*b)-pitch*b for a in (-.5,.5) for b in (-.29,.29))<.1:
            raise ValueError(f'Camera row {n}: persp {persp:g} with pitch {pitch:g} tilts the screen too far')
        out.append(values)
    return out

def load(shot):
    """Read and validate a shot file. Returns the config with 'path' set to the source."""
    cfg=tomllib.loads(shot.read_text())
    cfg['path']=(shot.resolve().parent/cfg['source']).resolve()
    track=cfg['camera']=camera(cfg['camera'])
    duration=cfg['duration']
    timeline=cfg.setdefault('time_map',[[0,0],[duration,duration]])
    if cfg['fps']<=0: raise ValueError('Need a positive frame rate')
    if any(a[0]>=b[0] for tr in (timeline,track) for a,b in zip(tr,tr[1:])) or any(
        a[1]>b[1] for a,b in zip(timeline,timeline[1:])):
        raise ValueError('Use increasing timeline points and nondecreasing source times')
    if any(len(bytes.fromhex(cfg[key]))!=3 for key in ['foreground','background','cursor']):
        raise ValueError('Colours must be six hex digits')
    if 'cell_px' in cfg:
        cell=cfg['cell_px']
        if not (isinstance(cell,list) and len(cell)==2 and all(isinstance(v,int) and 0<v<=1000 for v in cell)):
            raise ValueError('cell_px must be two whole numbers of pixels, [width, height]')
    return cfg

def frame_size(w):
    if w<320 or w%2: raise ValueError('Need an even width >= 320')
    return w,2*round(w*9/32)

def shoot(cfg,w,times,temp):
    """Yield (time, frame, source) for nondecreasing movie times, without captions.
    source is the unfiltered source image last sent to the lens."""
    w,h=frame_size(w)
    lens=build('lens',['-fopenmp','-lm'],temp)
    lens.photograph.restype=None
    path=cfg['path']
    frames=(feed_cast if path.suffix=='.cast' else feed_video)(path,cfg,temp)
    next(frames)
    buf=C.create_string_buffer(w*h*3)
    bg=bytes.fromhex(cfg['background'])
    source=None
    try:
        for i,t in enumerate(times):
            image=frames.send(at(cfg['time_map'],t)[0])
            next(frames)
            if image is not None:
                source=image
                check(lens.texture(image.tobytes(),*image.size,bg))
            row=at(cfg['camera'],t,True)
            params=row[:7]+[cfg['vignette'],cfg['grain'],row[7],float(cfg.get('focus_follows_tilt',False))]
            lens.photograph(buf,w,h,i,(C.c_float*11)(*params))
            yield t,Image.frombytes('RGB',(w,h),buf.raw),source
    finally: frames.close()

def run(args,temp):
    cfg=load(args.shot)
    fps=cfg['fps']
    w,h=frame_size(args.width or cfg['width'])
    output=args.output.resolve()
    if output.exists(): raise FileExistsError(f'Choose a new output filename: {output}')
    # Write beside the output and rename on success, so a failed render leaves nothing behind.
    partial=output.with_name(f'.{output.stem}.partial{output.suffix}')
    proc=None
    try:
        if args.still is None:
            proc=sp.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24',
                '-s',f'{w}x{h}','-r',str(fps),'-i','-','-an','-c:v','libx264','-threads','6',
                '-vf','scale=out_color_matrix=bt709','-colorspace','bt709','-color_primaries','bt709',
                '-color_trc','bt709','-crf','15','-preset','fast','-pix_fmt','yuv420p',
                '-movflags','+faststart',str(partial)],stdin=sp.PIPE)
        times=[args.still] if args.still is not None else (i/fps for i in range(round(cfg['duration']*fps)))
        for t,frame,_ in shoot(cfg,w,times,temp):
            captions(frame,t,cfg)
            if proc: proc.stdin.write(frame.tobytes())
            else: frame.save(partial)
        if proc:
            proc.stdin.close()
            if proc.wait(): raise RuntimeError('Encoding failed')
        os.replace(partial,output)
    finally:
        if proc:
            if not proc.stdin.closed: proc.stdin.close()
            proc.wait()
        partial.unlink(missing_ok=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('shot',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--width',type=int)
    p.add_argument('--still',type=float,help='render only this movie time in seconds to a PNG')
    with tempfile.TemporaryDirectory() as temp:
        run(p.parse_args(),temp)
