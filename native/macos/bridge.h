// The AppKit adapter runs on the main thread. Windows, canvases and strings
// are borrowed for one synchronous call unless a create/release pair is named.
#pragma once
#import <AppKit/AppKit.h>
#include <stdint.h>

typedef struct { float x,y,w,h; } RZRect;
typedef struct { float x,y,dx,dy; } RZCorner;
typedef struct { int32_t size,weight,chinese; } RZFont;
typedef struct RZCanvas RZCanvas;

// Rust callbacks
int32_t rz_tick(void);
void rz_quit(void);
void rz_resize(int32_t screensChanged);
int32_t rz_pointer(uint32_t type,int32_t x,int32_t y);
void rz_scroll(int32_t delta);
void rz_key(uint16_t key,int32_t command,int32_t shift);
void rz_drag(int32_t kind,int32_t x,int32_t y);
void rz_permission(int32_t granted);
void rz_response(int32_t ok,uint32_t value);
RZCorner rz_corner(float t,float radius);

// AppKit host
void rz_prepare(void);
void rz_create(const int32_t *area,void **main,void **caption);
void rz_run(uint32_t interval);
void rz_activate_existing(void);
void rz_error(const char *message);
int32_t rz_screens(int32_t *out,int32_t capacity);
int32_t rz_locale(void);
int32_t rz_animation(void);
int32_t rz_mic(int32_t request);
int32_t rz_frame(void *window,int32_t *area);
int32_t rz_size(void *window,int32_t *size);
void rz_move(void *window,const int32_t *area);
void rz_title(void *window,const char *title);
void rz_mode(void *window,int32_t dark,uint32_t base);
void rz_visibility(void *window,int32_t op);
int32_t rz_open(const char *path,int32_t reveal);
void rz_prompt(int32_t reset,uint32_t rgb,const char *title,const char *question,const char *ok,const char *cancel);
void rz_present_image(void *window,CGImageRef image,int32_t position,int32_t x,int32_t y,int32_t w,int32_t h);

// Core Graphics and Core Text
RZCanvas *rz_canvas_new(int32_t w,int32_t h);
void rz_canvas_release(RZCanvas *c);
void rz_clear(RZCanvas *c,uint32_t color,float radius);
void rz_clip(RZCanvas *c,RZRect area);
void rz_unclip(RZCanvas *c);
void rz_shape(RZCanvas *c,RZRect area,float radius,uint32_t color,int32_t mode,float width,uint32_t second);
void rz_dot(RZCanvas *c,float x,float y,float radius,uint32_t color);
void rz_line(RZCanvas *c,float x,float y,float u,float v,float width,uint32_t color);
float rz_font_height(RZFont font);
float rz_width(RZFont font,const uint8_t *bytes,size_t length);
void rz_label(RZCanvas *c,RZRect area,RZFont font,const uint8_t *bytes,size_t length,
              uint32_t color,int32_t align,float edge,uint32_t stroke);
int32_t rz_publish(RZCanvas *c,void *window,int32_t position,int32_t x,int32_t y);
void rz_icon_begin(RZCanvas *c,RZRect rect,int32_t size);
void rz_icon_point(RZCanvas *c,int32_t kind,float x,float y);
void rz_icon_curve(RZCanvas *c,const float *coords);
void rz_icon_end(RZCanvas *c,uint32_t color,int32_t fill,float width);
