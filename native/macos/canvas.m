// Logical points, flipped once at the root transform. Core Text is flipped
// back only for glyph drawing. Both font metrics and final runs use Core Text.
#import "bridge.h"
#import <CoreText/CoreText.h>
#include <math.h>

struct RZCanvas {
    CGContextRef ctx;
    CGColorSpaceRef colors;
    int32_t w,h;
    CGFloat scale;
    bool clipping;
};

static CGRect box(RZRect r) { return CGRectMake(r.x, r.y, r.w, r.h); }
static CGFloat channel(uint32_t argb, unsigned shift) { return ((argb >> shift) & 255) / 255.; }
static void fill(CGContextRef g, uint32_t argb) {
    CGContextSetRGBFillColor(g, channel(argb,16), channel(argb,8), channel(argb,0), channel(argb,24));
}
static void stroke(CGContextRef g, uint32_t argb, CGFloat width) {
    CGContextSetRGBStrokeColor(g, channel(argb,16), channel(argb,8), channel(argb,0), channel(argb,24));
    CGContextSetLineWidth(g,width);
}

RZCanvas *rz_canvas_new(int32_t w,int32_t h) {
    CGFloat scale=1;
    for (NSScreen *screen in NSScreen.screens) scale=MAX(scale,screen.backingScaleFactor);
    scale=MIN(scale,2.);
#ifdef RZ_UI_TEST
    if (NSProcessInfo.processInfo.environment[@"RU_ZH_MAC_SMOKE"]) scale=2;
#endif
    if (w<=0 || h<=0 || (double)w*h*scale*scale>64000000) return NULL;
    RZCanvas *c=calloc(1,sizeof(*c));
    if (!c) return NULL;
    c->w=w; c->h=h; c->scale=scale;
    c->colors=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    c->ctx=CGBitmapContextCreate(NULL,ceil(w*scale),ceil(h*scale),8,0,c->colors,
                                kCGBitmapByteOrder32Little | kCGImageAlphaPremultipliedFirst);
    if (!c->ctx) { CGColorSpaceRelease(c->colors); free(c); return NULL; }
    CGContextTranslateCTM(c->ctx,0,h*scale);
    CGContextScaleCTM(c->ctx,scale,-scale);
    CGContextSetLineCap(c->ctx,kCGLineCapRound);
    CGContextSetLineJoin(c->ctx,kCGLineJoinRound);
    CGContextSetShouldAntialias(c->ctx,true);
    CGContextSaveGState(c->ctx);
    return c;
}
void rz_canvas_release(RZCanvas *c) {
    if (!c) return;
    CGContextRelease(c->ctx);
    CGColorSpaceRelease(c->colors);
    free(c);
}

static CGPoint place(RZRect b,float radius,int corner,RZCorner p,float k) {
    const float x=p.x+k*p.dx, y=p.y+k*p.dy;
    switch (corner) {
        case 0: return CGPointMake(b.x+b.w-radius+x,b.y+radius-y);
        case 1: return CGPointMake(b.x+b.w-radius+y,b.y+b.h-radius+x);
        case 2: return CGPointMake(b.x+radius-x,b.y+b.h-radius+y);
        default:return CGPointMake(b.x+radius-y,b.y+radius-x);
    }
}
static void contour(CGContextRef g,RZRect b,float r,bool pill) {
    r=MIN(r,MIN(b.w,b.h)/2);
    CGContextBeginPath(g);
    if (r<=0) { CGContextAddRect(g,box(b)); return; }
    if (pill || r<4) {
        CGPathRef path=CGPathCreateWithRoundedRect(box(b),r,r,NULL);
        CGContextAddPath(g,path); CGPathRelease(path); return;
    }
    // Twelve cubic spans per corner, sharing the exact offsets used by Direct2D.
    enum { count=12 };
    RZCorner p[count+1];
    for (int i=0;i<=count;i++) p[i]=rz_corner((float)i/count,r);
    CGContextMoveToPoint(g,b.x+r,b.y);
    for (int n=0;n<4;n++) {
        CGPoint start=place(b,r,n,p[0],0);
        CGContextAddLineToPoint(g,start.x,start.y);
        for (int i=0;i<count;i++) {
            CGPoint a=place(b,r,n,p[i],1.f/(3*count));
            CGPoint z=place(b,r,n,p[i+1],-1.f/(3*count));
            CGPoint t=place(b,r,n,p[i+1],0);
            CGContextAddCurveToPoint(g,a.x,a.y,z.x,z.y,t.x,t.y);
        }
    }
    CGContextClosePath(g);
}
void rz_unclip(RZCanvas *c) {
    if (c->clipping) { CGContextRestoreGState(c->ctx); c->clipping=false; }
}
void rz_clear(RZCanvas *c,uint32_t color,float radius) {
    rz_unclip(c);
    CGContextRef g=c->ctx;
    CGContextRestoreGState(g);
    CGContextSaveGState(g);
    RZRect area={0,0,c->w,c->h};
    CGContextClearRect(g,box(area));
    if (radius>0) { contour(g,area,radius,false); CGContextClip(g); }
    fill(g,color);
    CGContextFillRect(g,box(area));
}
void rz_clip(RZCanvas *c,RZRect area) {
    rz_unclip(c); CGContextSaveGState(c->ctx);
    CGContextClipToRect(c->ctx,box(area)); c->clipping=true;
}
void rz_shape(RZCanvas *c,RZRect area,float radius,uint32_t color,int32_t mode,float width,uint32_t second) {
    if (area.w<=0 || area.h<=0) return;
    CGContextRef g=c->ctx;
    contour(g,area,radius,mode==1);
    if (mode==2) {
        stroke(g,color,width);
        CGContextStrokePath(g);
    } else if (mode==3) {
        CGFloat stops[]={channel(color,16),channel(color,8),channel(color,0),channel(color,24),
                         channel(second,16),channel(second,8),channel(second,0),channel(second,24)};
        CGGradientRef grad=CGGradientCreateWithColorComponents(c->colors,stops,NULL,2);
        CGContextSaveGState(g);
        CGContextClip(g);
        CGContextDrawLinearGradient(g,grad,CGPointMake(area.x,area.y),
                                    CGPointMake(area.x+area.w,area.y+area.h),0);
        CGContextRestoreGState(g);
        CGGradientRelease(grad);
    } else {
        fill(g,color); CGContextFillPath(g);
    }
}
void rz_dot(RZCanvas *c,float x,float y,float r,uint32_t color) {
    fill(c->ctx,color); CGContextFillEllipseInRect(c->ctx,CGRectMake(x-r,y-r,r*2,r*2));
}
void rz_line(RZCanvas *c,float x,float y,float u,float v,float width,uint32_t color) {
    stroke(c->ctx,color,width);
    CGContextBeginPath(c->ctx); CGContextMoveToPoint(c->ctx,x,y);
    CGContextAddLineToPoint(c->ctx,u,v); CGContextStrokePath(c->ctx);
}

void rz_icon_begin(RZCanvas *c,RZRect rect,int32_t size) {
    CGContextSaveGState(c->ctx);
    CGContextTranslateCTM(c->ctx,rect.x+(rect.w-size)/2,rect.y+(rect.h-size)/2);
    CGContextScaleCTM(c->ctx,size/24.,size/24.); CGContextBeginPath(c->ctx);
}
void rz_icon_point(RZCanvas *c,int32_t kind,float x,float y) {
    if(kind==0) CGContextMoveToPoint(c->ctx,x,y);
    else if(kind==1) CGContextAddLineToPoint(c->ctx,x,y);
    else CGContextClosePath(c->ctx);
}
void rz_icon_curve(RZCanvas *c,const float *coords) {
    CGContextAddCurveToPoint(c->ctx,coords[0],coords[1],coords[2],coords[3],coords[4],coords[5]);
}
void rz_icon_end(RZCanvas *c,uint32_t color,int32_t solid,float width) {
    if (solid) {fill(c->ctx,color); CGContextFillPath(c->ctx);}
    else {stroke(c->ctx,color,width); CGContextStrokePath(c->ctx);}
    CGContextRestoreGState(c->ctx);
}

static NSFont *fontFor(RZFont f) {
    CGFloat size=MAX(1,f.size);
    if (f.chinese) {
        NSString *face=f.weight>=600?@"PingFangSC-Semibold":f.weight>=500?@"PingFangSC-Medium":@"PingFangSC-Regular";
        NSFont *font=[NSFont fontWithName:face size:size];
        if (font) return font;
    }
    CGFloat weight=f.weight>=700?NSFontWeightBold:f.weight>=560?NSFontWeightSemibold:
        f.weight>=500?NSFontWeightMedium:NSFontWeightRegular;
    return [NSFont systemFontOfSize:size weight:weight];
}
static CTLineRef makeLine(NSString *s,NSFont *font) CF_RETURNS_RETAINED {
    NSDictionary *attrs=@{ NSFontAttributeName:font,
                           (__bridge NSString *)kCTForegroundColorFromContextAttributeName:@YES };
    NSAttributedString *text=[[NSAttributedString alloc] initWithString:s attributes:attrs];
    return CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)text);
}
static NSString *decode(const uint8_t *s,size_t n) {
    return [[NSString alloc] initWithBytes:s length:n encoding:NSUTF8StringEncoding] ?: @"";
}
float rz_font_height(RZFont f) {
    NSFont *font=fontFor(f);
    return ceil(font.ascender-font.descender+MAX(0.,font.leading));
}
float rz_width(RZFont f,const uint8_t *s,size_t n) {
    if (n==0) return 0;
    @autoreleasepool {
        CTLineRef line=makeLine(decode(s,n),fontFor(f));
        CGFloat w=CTLineGetTypographicBounds(line,NULL,NULL,NULL);
        CFRelease(line);
        return w;
    }
}
void rz_label(RZCanvas *c,RZRect b,RZFont f,const uint8_t *s,size_t n,uint32_t color,int32_t align,float edge,uint32_t outline) {
    if (n==0 || b.w<=0 || b.h<=0 || !(color>>24)) return;
    @autoreleasepool {
        NSFont *font=fontFor(f);
        CTLineRef line=makeLine(decode(s,n),font);
        CGFloat up,down;
        CGFloat width=CTLineGetTypographicBounds(line,&up,&down,NULL);
        if (align>=0 && width>b.w) {
            CTLineRef ellipsis=makeLine(@"…",font);
            CTLineRef shortLine=CTLineCreateTruncatedLine(line,b.w,kCTLineTruncationEnd,ellipsis);
            CFRelease(ellipsis);
            if (shortLine) {
                CFRelease(line); line=shortLine;
                width=CTLineGetTypographicBounds(line,&up,&down,NULL);
            }
        }
        CGFloat x=b.x+(align==1?(b.w-width)*.5:align==2?b.w-width:0);
        CGFloat y=b.y+(b.h+up-down)*.5;
        CGContextRef g=c->ctx;
        CGContextSaveGState(g);
        // Scrolling captions are already clipped to their viewport, not to the
        // partially visible line's bounds. Never cut off the exterior stroke.
        if (align>=0) CGContextClipToRect(g,box(b));
        CGContextTranslateCTM(g,round(x*c->scale)/c->scale,round(y*c->scale)/c->scale);
        CGContextScaleCTM(g,1,-1);
        CGContextSetTextMatrix(g,CGAffineTransformIdentity);
        bool outlined=(outline>>24)!=0 && edge>0;
        if (outlined) {
            CGContextSetAlpha(g,channel(color,24));
            CGContextBeginTransparencyLayer(g,NULL);
            stroke(g,outline|0xff000000,edge*2);
            CGContextSetTextDrawingMode(g,kCGTextStroke);
            CGContextSetTextPosition(g,0,0);
            CTLineDraw(line,g);
            color|=0xff000000;
        }
        fill(g,color);
        CGContextSetTextDrawingMode(g,kCGTextFill);
        CGContextSetTextPosition(g,0,0);
        CTLineDraw(line,g);
        if (outlined) CGContextEndTransparencyLayer(g);
        CGContextRestoreGState(g);
        CFRelease(line);
    }
}

int32_t rz_publish(RZCanvas *c,void *window,int32_t position,int32_t x,int32_t y) {
    CGImageRef image=CGBitmapContextCreateImage(c->ctx);
    if (!image) return 0;
    rz_present_image(window,image,position,x,y,c->w,c->h);
    CGImageRelease(image);
    return 1;
}
