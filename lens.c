// A small CPU camera. Downsample and integrate the aperture in linear light.
// Keyframes control perspective, the focus plane and its circle of confusion.
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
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
int texture(const uint8_t *data, int w, int h, const uint8_t *bg){
    omp_set_num_threads(omp_get_max_threads()>8 ? 8 : omp_get_max_threads());
    edge=linear(bg);
    for(int i=0;i<9;i++){
        Level *l=&levels[i];
        if(l->w!=w || l->h!=h){
            free(l->p);
            *l=(Level){w,h,malloc(sizeof(Pixel)*(size_t)w*h)};
            if(!l->p) return 1;
        }
        if(!i){
            #pragma omp parallel for
            for(int j=0;j<w*h;j++) l->p[j]=linear(data+3*j);
        } else {
            Level prev=levels[i-1];
            #pragma omp parallel for
            for(int y=0;y<h;y++) for(int x=0;x<w;x++){
                Pixel *a=prev.p+2*(y*prev.w+x),*b=a+prev.w;
                l->p[y*w+x]=blend(blend(a[0],a[1],.5f),blend(b[0],b[1],.5f),.5f);
            }
        }
        last=i;
        w/=2;h/=2;
        if(w<2||h<2) break;
    }
    return 0;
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
static inline Pixel sample(int i, float t,float x,float y) {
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
    float pitch=params[9], follow=params[10];   // vertical tilt; focus gradient follows the tilt
    float c=cosf(angle),s=sinf(angle),dx[N],dy[N];
    for(int i=0;i<N;i++){
        float r=sqrtf((i+.5f)/N);
        dx[i]=r*cosf(2.39996323f*i); dy[i]=r*sinf(2.39996323f*i);
    }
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
        float light=1.f-params[7]*(a*a+b*b);
        float grain=params[8]*(noise(x,y,k)+noise(y,x,k+193));
        uint8_t *rgb=out+3*(y*w+x);
        rgb[0]=expose(p.r,light,grain);
        rgb[1]=expose(p.g,light,grain);
        rgb[2]=expose(p.b,light,grain);
    }
}
