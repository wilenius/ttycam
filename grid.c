// Feed a fixed-size PTY recording into Ghostty's real terminal state machine.
// Targets the libghostty-vt C API shipped with Ghostty 1.4.0 (Arch).
#include <ghostty/vt.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define TRY(x) do { if ((x) != GHOSTTY_SUCCESS) return __LINE__; } while (0)
typedef GhosttyColorRgb RGB;
typedef struct { char text[48]; RGB fg,bg; uint8_t attrs; } Cell;
// One Kitty graphics placement on screen, in the recording terminal's pixels.
typedef struct {
    uint64_t generation;
    uint32_t id; int32_t layer, z, col, row;
    uint32_t offset_x, offset_y, pixel_w, pixel_h, src_x, src_y, src_w, src_h, pad;
} Placement;
typedef struct { uint64_t generation, len; uint32_t width, height, format, pad; } ImageInfo;
// Decodes a PNG in Python. With out NULL it decodes and reports the size; then it copies RGBA into out.
typedef int (*Decode)(const uint8_t *data, size_t n, uint8_t *out, uint32_t *w, uint32_t *h);
static GhosttyTerminal term;
static GhosttyRenderState view;
static GhosttyRenderStateRowIterator rows;
static GhosttyRenderStateRowCells cells;
static GhosttyRenderStateImageIterator images;
static Decode decode;
static RGB bg,fg;
static int count;

static bool decode_png(void *user, const GhosttyAllocator *alloc, const uint8_t *data, size_t n,
                       GhosttySysImage *out) {
    (void)user;
    uint32_t w=0,h=0;
    if (!decode || !decode(data,n,NULL,&w,&h) || !w || !h) return false;
    size_t len=(size_t)w*h*4;
    uint8_t *pixels=ghostty_alloc(alloc,len);
    if (!pixels) return false;
    if (!decode(data,n,pixels,&w,&h)) { ghostty_free(alloc,pixels,len); return false; }
    *out=(GhosttySysImage){.width=w,.height=h,.data=pixels,.data_len=len};
    return true;
}

// Show why an image was rejected, but not Ghostty's other chatter.
static void log_warnings(void *user, GhosttySysLogLevel level, const uint8_t *scope, size_t scope_len,
                         const uint8_t *msg, size_t msg_len) {
    (void)user;
    bool images=(scope_len>=5 && !memcmp(scope,"kitty",5)) || (scope_len>=5 && !memcmp(scope,"wuffs",5));
    if (level==GHOSTTY_SYS_LOG_LEVEL_ERROR || (images && level<=GHOSTTY_SYS_LOG_LEVEL_WARNING))
        fprintf(stderr,"ghostty %.*s: %.*s\n",(int)scope_len,scope,(int)msg_len,msg);
}

int start(int w, int h, const RGB *colors, int cell_w, int cell_h, Decode png) {
    decode=png;
    TRY(ghostty_sys_set(GHOSTTY_SYS_OPT_DECODE_PNG,(const void*)decode_png));
    TRY(ghostty_sys_set(GHOSTTY_SYS_OPT_LOG,(const void*)log_warnings));
    TRY(ghostty_terminal_new(NULL, &term, w, h));
    TRY(ghostty_terminal_resize(term, w, h, cell_w, cell_h));   // image sizes depend on the cell size
    TRY(ghostty_render_state_new(NULL, &view));
    TRY(ghostty_render_state_row_iterator_new(NULL, &rows));
    TRY(ghostty_render_state_row_cells_new(NULL, &cells));
    TRY(ghostty_render_state_image_iterator_new(NULL, &images));
    count=w*h;
    RGB palette[256];
    ghostty_color_palette_default(palette);
    memcpy(palette, colors, 16*sizeof(RGB));
    fg=colors[16]; bg=colors[17];
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_FOREGROUND,&fg));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_BACKGROUND,&bg));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_PALETTE,palette));
    // Kitty graphics: images sent inline only. A replay must never read local files.
    uint64_t limit=256u<<20;
    bool off=false;
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_KITTY_IMAGE_STORAGE_LIMIT,&limit));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_KITTY_IMAGE_MEDIUM_FILE,&off));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_KITTY_IMAGE_MEDIUM_TEMP_FILE,NULL));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_KITTY_IMAGE_MEDIUM_SHARED_MEM,&off));
    return sizeof(Cell)==55 && sizeof(Placement)==64 && sizeof(ImageInfo)==32 ? 0 : -1;
}

int screen(const uint8_t *bytes, size_t n, Cell *out) {
    if(n) ghostty_terminal_vt_write(term,bytes,n);
    TRY(ghostty_render_state_update(view,term));
    TRY(ghostty_render_state_get(view,GHOSTTY_RENDER_STATE_DATA_ROW_ITERATOR,&rows));
    GhosttyRenderStateCursor cur={.size=sizeof(cur)};
    TRY(ghostty_render_state_get(view,GHOSTTY_RENDER_STATE_DATA_CURSOR,&cur));
    int i=0,y=0;
    while(ghostty_render_state_row_iterator_next(rows)) {
        TRY(ghostty_render_state_row_get(rows,GHOSTTY_RENDER_STATE_ROW_DATA_CELLS,&cells));
        int x=0;
        while(ghostty_render_state_row_cells_next(cells)) {
            if (i>=count) return -1;
            Cell *c=&out[i++];
            memset(c,0,sizeof(Cell));
            GhosttyBuffer grapheme={.ptr=(uint8_t*)c->text,.cap=sizeof(c->text)-1};
            GhosttyStyle s={.size=sizeof(s)};
            #define GET(name,p) ghostty_render_state_row_cells_get(cells,GHOSTTY_RENDER_STATE_ROW_CELLS_DATA_##name,p)
            if (GET(GRAPHEMES_UTF8,&grapheme)) strcpy(c->text,"?");
            TRY(GET(STYLE,&s));
            if (GET(FG_COLOR,&c->fg)) c->fg=fg;
            if (GET(BG_COLOR,&c->bg)) c->bg=bg;
            if (s.inverse) { RGB tmp=c->fg; c->fg=c->bg; c->bg=tmp; }
            if (s.invisible) c->fg=c->bg;
            c->attrs=s.bold | (s.italic<<1) | ((s.underline!=0)<<2) | (s.faint<<3);
            if(cur.visible && cur.viewport_has_value && x==cur.viewport_x && y==cur.viewport_y)
                c->attrs |= (cur.visual_style+1)<<4;
            if (!memcmp(c->text,"\xf4\x8e\xbb\xae",4)) c->attrs |= 128;   // Kitty placeholder U+10EEEE
            ++x;
        }
        ++y;
    }
    return i==count ? 0 : -2;
}

// The Kitty placements on screen after the last screen() call: their number, or a negative error.
int placements(Placement *out, int max) {
    if (ghostty_render_state_get(view,GHOSTTY_RENDER_STATE_DATA_IMAGE_ITERATOR,&images)) return -1;
    int n=0;
    while (ghostty_render_state_image_iterator_next(images)) {
        GhosttyImageProtocol protocol;
        if (ghostty_render_state_image_get(images,GHOSTTY_RENDER_STATE_IMAGE_DATA_PROTOCOL,&protocol)
            || protocol!=GHOSTTY_IMAGE_PROTOCOL_KITTY) continue;
        if (n>=max) return -2;
        Placement *p=&out[n++];
        memset(p,0,sizeof(*p));
        GhosttyRenderStateImageLayer layer;
        #define K(name) GHOSTTY_RENDER_STATE_IMAGE_DATA_##name
        GhosttyRenderStateImageData keys[]={K(IMAGE_ID),K(IMAGE_GENERATION),K(LAYER),K(Z),K(VIEWPORT_COL),
            K(VIEWPORT_ROW),K(CELL_OFFSET_X),K(CELL_OFFSET_Y),K(PIXEL_WIDTH),K(PIXEL_HEIGHT),
            K(SOURCE_X),K(SOURCE_Y),K(SOURCE_WIDTH),K(SOURCE_HEIGHT)};
        void *values[]={&p->id,&p->generation,&layer,&p->z,&p->col,&p->row,&p->offset_x,&p->offset_y,
            &p->pixel_w,&p->pixel_h,&p->src_x,&p->src_y,&p->src_w,&p->src_h};
        if (ghostty_render_state_image_get_multi(images,sizeof(keys)/sizeof(keys[0]),keys,values,NULL))
            return -3;
        p->layer=layer;
    }
    return n;
}

// Describe a Kitty image, and copy its pixels into buf when buf is given and large enough.
int image(uint32_t id, ImageInfo *info, uint8_t *buf, size_t cap) {
    GhosttyKittyGraphics graphics=NULL;
    TRY(ghostty_terminal_get(term,GHOSTTY_TERMINAL_DATA_KITTY_GRAPHICS,&graphics));
    GhosttyKittyGraphicsImage im=graphics ? ghostty_kitty_graphics_image(graphics,id) : NULL;
    if (!im) return -1;
    GhosttyKittyImageFormat format;
    const uint8_t *pixels=NULL;
    size_t len=0;
    #define I(name) GHOSTTY_KITTY_IMAGE_DATA_##name
    TRY(ghostty_kitty_graphics_image_get_multi(im,5,
        (GhosttyKittyGraphicsImageData[]){I(WIDTH),I(HEIGHT),I(FORMAT),I(DATA_PTR),I(DATA_LEN)},
        (void*[]){&info->width,&info->height,&format,&pixels,&len},NULL));
    TRY(ghostty_kitty_graphics_image_get(im,I(GENERATION),&info->generation));
    info->format=format;
    info->len=len;
    if (buf) {
        if (cap<len || !pixels) return -2;
        memcpy(buf,pixels,len);
    }
    return 0;
}

void finish(void) {
    ghostty_render_state_image_iterator_free(images);
    ghostty_render_state_row_cells_free(cells);
    ghostty_render_state_row_iterator_free(rows);
    ghostty_render_state_free(view);
    ghostty_terminal_free(term);
    ghostty_sys_set(GHOSTTY_SYS_OPT_DECODE_PNG,NULL);
    decode=NULL;
}
