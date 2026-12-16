// Feed a fixed-size PTY recording into Ghostty's real terminal state machine.
// Targets the libghostty-vt C API shipped with Ghostty 1.4.0 (Arch).
#include <ghostty/vt.h>
#include <stdint.h>
#include <string.h>
#define TRY(x) do { if ((x) != GHOSTTY_SUCCESS) return __LINE__; } while (0)
typedef GhosttyColorRgb RGB;
typedef struct { char text[48]; RGB fg,bg; uint8_t attrs; } Cell;
static GhosttyTerminal term;
static GhosttyRenderState view;
static GhosttyRenderStateRowIterator rows;
static GhosttyRenderStateRowCells cells;
static RGB bg,fg;
static int count;

int start(int w, int h, const RGB *colors) {
    TRY(ghostty_terminal_new(NULL, &term, w, h));
    TRY(ghostty_render_state_new(NULL, &view));
    TRY(ghostty_render_state_row_iterator_new(NULL, &rows));
    TRY(ghostty_render_state_row_cells_new(NULL, &cells));
    count=w*h;
    RGB palette[256];
    ghostty_color_palette_default(palette);
    memcpy(palette, colors, 16*sizeof(RGB));
    fg=colors[16]; bg=colors[17];
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_FOREGROUND,&fg));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_BACKGROUND,&bg));
    TRY(ghostty_terminal_set(term,GHOSTTY_TERMINAL_OPT_COLOR_PALETTE,palette));
    return sizeof(Cell)==55 ? 0 : -1;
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
            ++x;
        }
        ++y;
    }
    return i==count ? 0 : -2;
}

void finish(void) {
    ghostty_render_state_row_cells_free(cells);
    ghostty_render_state_row_iterator_free(rows);
    ghostty_render_state_free(view);
    ghostty_terminal_free(term);
}
