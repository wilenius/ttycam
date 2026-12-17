// A small CPU camera. Downsample and integrate the aperture in linear light.
// Keyframes control perspective, the focus plane and its circle of confusion.
// Optionally the screen it films is a CRT: the source is reduced to a coarse signal,
// redrawn as glowing scanlines through a phosphor mask, and seen through curved glass.
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <omp.h>
typedef struct {float r,g,b;} Pixel;
typedef struct {int w,h; Pixel *p;} Level;
static Level levels[9];
static Pixel edge;
static inline Pixel blend(Pixel a, Pixel b, float t) {
    return (Pixel){a.r+t*(b.r-a.r), a.g+t*(b.g-a.g), a.b+t*(b.b-a.b)};
}
static inline Pixel linear(const uint8_t *p) {
    return (Pixel){p[0]*p[0],p[1]*p[1],p[2]*p[2]};
}
static int last;

static int allocate(int w,int h){
    for(int i=0;i<9;i++){
        Level *l=&levels[i];
        if(l->w!=w || l->h!=h){
            free(l->p);
            *l=(Level){w,h,malloc(sizeof(Pixel)*(size_t)w*h)};
            if(!l->p){ l->w=l->h=0; return 1; }
        }
        last=i;
        w/=2;h/=2;
        if(w<2||h<2) break;
    }
    return 0;
}
static void mips(void){
    for(int i=1;i<=last;i++){
        Level *l=&levels[i], prev=levels[i-1];
        #pragma omp parallel for
        for(int y=0;y<l->h;y++) for(int x=0;x<l->w;x++){
            Pixel *a=prev.p+2*(y*prev.w+x),*b=a+prev.w;
            l->p[y*l->w+x]=blend(blend(a[0],a[1],.5f),blend(b[0],b[1],.5f),.5f);
        }
    }
}

// The CRT. Set once per shot by crt(); off unless called.
enum {MASK_NONE, MASK_GRILLE, MASK_SHADOW, MASK_SLOT};
static struct {
    int on, sw, sh, mono, mask;
    float tint[3], scan, halo, halflife, curve, bleed, hum, depth;
    Pixel bezel;
} tube;
static Pixel *fresh, *shown, *rows;   // the signal as sent, as the phosphor shows it, and widened
static int *taps; static float *weights; static int taps_w;
static int dirty, fading, primed;

// params: sw, sh, mono, tint r g b (linear, 0-1), scanlines, halation, persistence half-life (s),
// curvature, bleed (dots), hum, mask (0-3), mask strength, bezel r g b (0-255)
int crt(const float *p){
    tube.on=1; tube.sw=(int)p[0]; tube.sh=(int)p[1]; tube.mono=p[2]>0;
    for(int i=0;i<3;i++) tube.tint[i]=p[3+i];
    tube.scan=p[6]; tube.halo=p[7]; tube.halflife=p[8]; tube.curve=p[9];
    tube.bleed=p[10]; tube.hum=p[11]; tube.mask=(int)p[12]; tube.depth=p[13];
    uint8_t bz[3]={(uint8_t)p[14],(uint8_t)p[15],(uint8_t)p[16]};
    tube.bezel=linear(bz);
    size_t n=(size_t)tube.sw*tube.sh;
    free(fresh); free(shown);
    fresh=malloc(sizeof(Pixel)*n); shown=malloc(sizeof(Pixel)*n);
    primed=dirty=fading=0;
    return !fresh || !shown;
}

// Reduce the sharp source to the tube's signal: box averages in linear light,
// then a phosphor tint, or for colour a composite-style chroma smear.
static void signal(const uint8_t *data,int w,int h){
    int sw=tube.sw, sh=tube.sh;
    #pragma omp parallel for
    for(int j=0;j<sh;j++){
        int y0=j*h/sh, y1=(j+1)*h/sh; if(y1<=y0) y1=y0+1;
        for(int i=0;i<sw;i++){
            int x0=i*w/sw, x1=(i+1)*w/sw; if(x1<=x0) x1=x0+1;
            Pixel s={0};
            for(int y=y0;y<y1;y++) for(int x=x0;x<x1;x++){
                Pixel q=linear(data+3*((size_t)y*w+x));
                s.r+=q.r; s.g+=q.g; s.b+=q.b;
            }
            float k=1.f/((x1-x0)*(y1-y0));
            s.r*=k; s.g*=k; s.b*=k;
            if(tube.mono){
                float l=.2126f*s.r+.7152f*s.g+.0722f*s.b;
                s=(Pixel){l*tube.tint[0],l*tube.tint[1],l*tube.tint[2]};
            }
            fresh[j*sw+i]=s;
        }
    }
    if(tube.mono || tube.bleed<=0) return;
    int r=(int)ceilf(2*tube.bleed);
    #pragma omp parallel for
    for(int j=0;j<sh;j++){
        Pixel *row=fresh+j*sw, *c=malloc(sizeof(Pixel)*sw), *out=malloc(sizeof(Pixel)*sw);
        if(!c || !out){ free(c); free(out); continue; }
        for(int i=0;i<sw;i++){
            float l=.2126f*row[i].r+.7152f*row[i].g+.0722f*row[i].b;
            c[i]=(Pixel){row[i].r-l,row[i].g-l,row[i].b-l};
        }
        for(int i=0;i<sw;i++){
            Pixel s={0}; float t=0;
            for(int k=-r;k<=r;k++){
                int x=i+k; if(x<0||x>=sw) continue;
                float g=expf(-.5f*k*k/(tube.bleed*tube.bleed));
                s.r+=g*c[x].r; s.g+=g*c[x].g; s.b+=g*c[x].b; t+=g;
            }
            float l=.2126f*row[i].r+.7152f*row[i].g+.0722f*row[i].b;
            out[i]=(Pixel){fmaxf(0,l+s.r/t),fmaxf(0,l+s.g/t),fmaxf(0,l+s.b/t)};
        }
        memcpy(row,out,sizeof(Pixel)*sw);
        free(c); free(out);
    }
}

// The mask in front of the phosphor: a gain per channel, averaging to one.
static inline Pixel mask(Pixel p,float x,float y,float triad){
    if(tube.mask==MASK_NONE || tube.depth<=0) return p;
    float u=x/triad, v=y/triad, row=1, mean=.5f;
    if(tube.mask==MASK_SHADOW){
        int n=(int)floorf(v);
        if(n&1) u+=.5f;
        row=.5f-.5f*cosf(6.2831853f*v); mean=.25f;
    } else if(tube.mask==MASK_SLOT){
        int n=(int)floorf(u);
        float s=v/3+(n&1)*.5f, c=.5f+.5f*cosf(6.2831853f*s);
        row=1-c*c*c*c*c*c*c*c; mean=.41f;
    }
    float g[3];
    for(int c=0;c<3;c++){
        float s=(.5f+.5f*cosf(6.2831853f*(u-c/3.f)))*row;
        g[c]=(1-tube.depth*(1-s))/(1-tube.depth*(1-mean));
    }
    return (Pixel){p.r*g[0],p.g*g[1],p.b*g[2]};
}

// Redraw the phosphor's signal at source resolution as Gaussian beams, one per scanline.
// Bright lines are wider, so dim parts show the dark gaps between lines.
static void beam(void){
    Level *l=levels;
    int W=l->w, H=l->h, sw=tube.sw, sh=tube.sh;
    if(taps_w!=W){
        free(taps); free(weights);
        taps=malloc(sizeof(int)*4*W); weights=malloc(sizeof(float)*4*W);
        free(rows); rows=NULL;
        taps_w=W;
        for(int x=0;x<W;x++){
            float fx=(x+.5f)*sw/W-.5f, t=0;
            int base=(int)floorf(fx);
            for(int k=0;k<4;k++){
                int i=base-1+k;
                float d=fx-i, g=expf(-.5f*d*d/(.45f*.45f));
                taps[4*x+k]=i<0 ? 0 : (i>=sw ? sw-1 : i);
                weights[4*x+k]=g; t+=g;
            }
            for(int k=0;k<4;k++) weights[4*x+k]/=t;
        }
    }
    if(!rows) rows=malloc(sizeof(Pixel)*(size_t)W*sh);
    #pragma omp parallel for
    for(int j=0;j<sh;j++) for(int x=0;x<W;x++){
        Pixel s={0};
        for(int k=0;k<4;k++){
            Pixel q=shown[j*sw+taps[4*x+k]]; float g=weights[4*x+k];
            s.r+=g*q.r; s.g+=g*q.g; s.b+=g*q.b;
        }
        rows[(size_t)j*W+x]=s;
    }
    float hi=.5f-.22f*tube.scan, lo=.5f-.34f*tube.scan, norm=1.f/(hi*2.5066283f);
    float triad=(float)W/sw;
    #pragma omp parallel for
    for(int y=0;y<H;y++){
        float fy=(y+.5f)*sh/H-.5f;
        int j0=(int)floorf(fy);
        for(int x=0;x<W;x++){
            Pixel s={0};
            for(int j=j0-1;j<=j0+2;j++){
                if(j<0||j>=sh) continue;
                Pixel q=rows[(size_t)j*W+x];
                float bright=sqrtf(fminf(1,fmaxf(q.r,fmaxf(q.g,q.b))/65025.f));
                float sigma=lo+(hi-lo)*bright, d=fy-j;
                float g=expf(-.5f*d*d/(sigma*sigma))*norm;
                s.r+=g*q.r; s.g+=g*q.g; s.b+=g*q.b;
            }
            l->p[(size_t)y*W+x]=mask(s,x,y,triad);
        }
    }
}

static inline Pixel texel(int i,float u,float v);

// Light scattered in the glass: a wide, soft copy of the picture added back.
static void halation(void){
    if(tube.halo<=0) return;
    int a=last<3 ? last : 3, b=last<5 ? last : 5;
    Level *l=levels;
    #pragma omp parallel for
    for(int y=0;y<l->h;y++) for(int x=0;x<l->w;x++){
        Pixel g=blend(texel(a,x+.5f,y+.5f),texel(b,x+.5f,y+.5f),.4f), *p=l->p+(size_t)y*l->w+x;
        p->r+=tube.halo*g.r; p->g+=tube.halo*g.g; p->b+=tube.halo*g.b;
    }
}

int texture(const uint8_t *data, int w, int h, const uint8_t *bg){
    omp_set_num_threads(omp_get_max_threads()>8 ? 8 : omp_get_max_threads());
    if(allocate(w,h)) return 1;
    if(tube.on){
        edge=tube.bezel;
        signal(data,w,h);
        dirty=1;
        return 0;   // advance() lights the phosphor
    }
    edge=linear(bg);
    Level *l=levels;
    #pragma omp parallel for
    for(int j=0;j<w*h;j++) l->p[j]=linear(data+3*j);
    mips();
    return 0;
}

// Let dt seconds pass on the tube: new light appears at once, old light fades with the
// phosphor's half-life. Redraws the screen when anything changed. Returns 1 while fading.
int advance(float dt){
    if(!tube.on || !levels[0].p || !(dirty || fading)) return 0;
    float decay=primed && tube.halflife>0 ? exp2f(-fmaxf(dt,0)/tube.halflife) : 0;
    int still=0;
    size_t n=(size_t)tube.sw*tube.sh;
    #pragma omp parallel for reduction(|:still)
    for(size_t i=0;i<n;i++){
        float *s=&shown[i].r, *f=&fresh[i].r;
        for(int c=0;c<3;c++){
            float v=fmaxf(f[c],s[c]*decay);
            if(sqrtf(v)-sqrtf(f[c])>.5f) still=1; else v=f[c];
            s[c]=v;
        }
    }
    primed=1; dirty=0; fading=still;
    beam();
    mips();
    if(tube.halo>0){ halation(); mips(); }
    return fading;
}

static inline Pixel texel(int i,float u,float v){
    Level l=levels[i];
    float scale=1.f/(1<<i);
    u=u*scale-.5f; v=v*scale-.5f;
    if(u<0 || v<0 || u>=l.w-1 || v>=l.h-1) return edge;
    int x=(int)u,y=(int)v;
    Pixel *a=l.p+y*l.w+x, *b=a+l.w;
    return blend(blend(a[0],a[1],u-x),blend(b[0],b[1],u-x),v-y);
}
// Curved glass: a point on the glass shows a point of the raster further from the centre.
static inline void warp(float *u,float *v){
    float W=levels[0].w, H=levels[0].h, k=tube.curve;
    float x=*u/W*2-1, y=*v/H*2-1;
    *u=(x*(1+k*y*y)+1)*.5f*W; *v=(y*(1+k*x*x)+1)*.5f*H;
}
static inline Pixel sample(int i, float t,float x,float y) {
    if(tube.curve>0) warp(&x,&y);
    Pixel p=texel(i,x,y);
    return t<.02f || i==last ? p : blend(p,texel(i+1,x,y),t);
}
static inline float noise(int x,int y,int k) {
    uint32_t n=374761393u*x+668265263u*y+2246822519u*k;
    n=(n^(n>>13))*1274126177u;
    return (n^(n>>16))*(1.f/4294967296.f)-.5f;
}
static inline uint8_t expose(float a,float gain,float grain){
    float x=sqrtf(fmaxf(a,0))*gain+grain+.5f;
    return x>255 ? 255 : (x<0 ? 0 : (uint8_t)x);
}
#define N 32
void photograph(uint8_t *out, int w, int h, int k, const float *params){
    float cx=params[0]*levels[0].w, cy=params[1]*levels[0].h;
    float scale=fmaxf(levels[0].w/(float)w,levels[0].h/(float)h)/params[2];
    float tilt=params[3], angle=params[4]*.017453293f;
    float pitch=params[9], follow=params[10], time=params[11];   // vertical tilt; focus gradient follows the tilt
    float c=cosf(angle),s=sinf(angle),dx[N],dy[N];
    for(int i=0;i<N;i++){
        float r=sqrtf((i+.5f)/N);
        dx[i]=r*cosf(2.39996323f*i); dy[i]=r*sinf(2.39996323f*i);
    }
    // The tube flickers a little and a faint hum bar rolls down it.
    float flicker=1+tube.hum*.5f*noise(k,7,31);
    float W=levels[0].w, H=levels[0].h, corner=.35f*tube.curve*H;
    #pragma omp parallel for schedule(dynamic,8)
    for(int y=0;y<h;y++) for(int x=0;x<w;x++){
        float a=(x+.5f-w*.5f)/w, b=(y+.5f-h*.5f)/w;
        float z=1.f/(1-tilt*(a+.62f*b)-pitch*b),d=scale*z;
        float u=cx+(a*c-b*s)*d*w,v=cy+(b*c+a*s)*d*w;
        // Either a fixed diagonal gradient, or blur growing with distance from the focus plane.
        float spread=follow>0 ? 5.f*(z-1) : a*.68f+b*1.6f;
        float coc=fabsf(params[5]+params[6]*spread)*w/1920.f;
        float radius=coc*d;
        float lod=fminf(last,log2f(fmaxf(1.f,fmaxf(d*.85f,radius*.32f))));
        int id=(int)lod;
        float mix=lod-id;
        Pixel p={0};
        if(coc<.38f) p=sample(id,mix,u,v);
        else {
            for(int j=0;j<N;j++) {
                Pixel q=sample(id,mix,u+dx[j]*radius,v+dy[j]*radius);
                p.r+=q.r; p.g+=q.g; p.b+=q.b;
            }
            p.r/=N; p.g/=N; p.b/=N;
            if(coc<.85f) p=blend(sample(id,mix,u,v),p,(coc-.38f)/.47f);
        }
        if(tube.on){
            float wu=u, wv=v;
            if(tube.curve>0) warp(&wu,&wv);
            float f=flicker*(1-tube.hum*(.5f+.5f*sinf(6.2831853f*(wv/H*.7f-time*.23f))));
            p.r*=f*f; p.g*=f*f; p.b*=f*f;
            // Antialiased edge of the raster, with rounded corners: outside it is the bezel.
            float qx=fabsf(wu-W*.5f)-(W*.5f-corner), qy=fabsf(wv-H*.5f)-(H*.5f-corner);
            float sd=hypotf(fmaxf(qx,0),fmaxf(qy,0))+fminf(fmaxf(qx,qy),0)-corner;
            float inside=fminf(1,fmaxf(0,.5f-sd/fmaxf(d,radius)));
            p=blend(tube.bezel,p,inside);
        }
        float light=1.f-params[7]*(a*a+b*b);
        float grain=params[8]*(noise(x,y,k)+noise(y,x,k+193));
        uint8_t *rgb=out+3*(y*w+x);
        rgb[0]=expose(p.r,light,grain);
        rgb[1]=expose(p.g,light,grain);
        rgb[2]=expose(p.b,light,grain);
    }
}
