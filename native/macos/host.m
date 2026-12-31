// The application owns two unrelated top-level windows. Only the controller
// can become key. The caption panel never steals focus from a presentation.
#import "bridge.h"
#import <AVFoundation/AVFoundation.h>
#import <QuartzCore/QuartzCore.h>
#include <signal.h>

static NSWindow *controller;
static NSPanel *captions;
static BOOL requestingMicrophone;
static BOOL terminating;
static BOOL finished;
static NSTimer *timer;
static volatile sig_atomic_t quitRequested;

// Signal handlers cannot enter Rust, AppKit, libdispatch or the allocator.
// The main-thread timer services the request and drains the normal close path.
static void requestQuit(int unused) { quitRequested=1; }

static NSString *string(const char *s) { return [NSString stringWithUTF8String:s] ?: @""; }
static NSColor *color(uint32_t c) {
    return [NSColor colorWithSRGBRed:((c>>16)&255)/255. green:((c>>8)&255)/255. blue:(c&255)/255. alpha:1];
}
static CGFloat desktopTop(void) { return NSMaxY(NSScreen.screens.firstObject.frame); }
static NSRect convert(const int32_t *a) {
    return NSMakeRect(a[0], desktopTop()-a[1]-a[3], a[2], a[3]);
}
static void store(NSRect r,int32_t *out) {
    out[0]=round(NSMinX(r)); out[1]=round(desktopTop()-NSMaxY(r));
    out[2]=round(NSWidth(r)); out[3]=round(NSHeight(r));
}
static NSWindow *window(void *handle) { return (__bridge NSWindow *)handle; }

@interface RZPanel : NSPanel
@end
@implementation RZPanel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
@end

@interface RZView : NSView
@property(nonatomic) BOOL overlay;
@property(nonatomic,strong) id frameImage;
@property(nonatomic,strong) NSTrackingArea *tracking;
@property(nonatomic) BOOL dragging;
@end

@implementation RZView
- (BOOL)isFlipped { return YES; }
- (BOOL)acceptsFirstResponder { return !self.overlay; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (BOOL)isOpaque { return !self.overlay; }
- (void)drawRect:(NSRect)dirty {
    CGContextRef g=NSGraphicsContext.currentContext.CGContext;
    CGContextSaveGState(g);
    CGContextClearRect(g,self.bounds);
    if (self.frameImage) {
        CGContextTranslateCTM(g,0,NSHeight(self.bounds));
        CGContextScaleCTM(g,1,-1);
        CGContextSetBlendMode(g,kCGBlendModeCopy);
        CGContextDrawImage(g,self.bounds,(__bridge CGImageRef)self.frameImage);
    }
    CGContextRestoreGState(g);
}
- (void)updateTrackingAreas {
    if (self.tracking) [self removeTrackingArea:self.tracking];
    [super updateTrackingAreas];
    self.tracking=[[NSTrackingArea alloc] initWithRect:NSZeroRect
        options:NSTrackingInVisibleRect|NSTrackingMouseMoved|NSTrackingMouseEnteredAndExited|NSTrackingActiveAlways
        owner:self userInfo:nil];
    [self addTrackingArea:self.tracking];
}
- (void)captionCursor:(NSPoint)p {
    CGFloat dx=MIN(p.x,NSWidth(self.bounds)-p.x),dy=MIN(p.y,NSHeight(self.bounds)-p.y);
    NSCursor *cursor=dx<22 && dy<22 ? NSCursor.crosshairCursor :
            dx<8 ? NSCursor.resizeLeftRightCursor : dy<8 ? NSCursor.resizeUpDownCursor : NSCursor.openHandCursor;
    [cursor set];
}
- (void)pointer:(NSEvent *)e kind:(uint32_t)kind {
    NSPoint p=[self convertPoint:e.locationInWindow fromView:nil];
    if (self.overlay) {
        if (kind==1 && !self.dragging) { [self captionCursor:p]; return; }
        NSPoint global=[self.window convertPointToScreen:e.locationInWindow];
        self.dragging=kind!=2;
        rz_drag(kind,round(global.x),round(desktopTop()-global.y));
        if (self.dragging) [NSCursor.closedHandCursor set]; else [self captionCursor:p];
    } else {
        int32_t hit=rz_pointer(kind,floor(p.x),floor(p.y));
        if (hit==1 && kind==0) {
            [self.window performWindowDragWithEvent:e];
        } else {
            [(hit==2 ? NSCursor.pointingHandCursor:NSCursor.arrowCursor) set];
        }
    }
}
- (void)mouseDown:(NSEvent *)e { [self pointer:e kind:0]; }
- (void)mouseDragged:(NSEvent *)e { [self pointer:e kind:1]; }
- (void)mouseMoved:(NSEvent *)e { [self pointer:e kind:1]; }
- (void)mouseUp:(NSEvent *)e { [self pointer:e kind:2]; }
- (void)mouseExited:(NSEvent *)e {
    if (!self.overlay) rz_pointer(3,0,0);
    if (!self.dragging) [NSCursor.arrowCursor set];
}
- (void)scrollWheel:(NSEvent *)e {
    if (self.overlay) return;
    CGFloat dy=e.scrollingDeltaY*(e.hasPreciseScrollingDeltas ? 120./52. : 120.);
    if (dy) rz_scroll((int32_t)round(dy));
}
- (void)keyDown:(NSEvent *)e {
    NSEventModifierFlags flags=e.modifierFlags;
    if (e.isARepeat && !(e.keyCode>=123 || e.keyCode==48 || e.keyCode==116 || e.keyCode==121)) return;
    rz_key(e.keyCode,(flags & (NSEventModifierFlagControl|NSEventModifierFlagCommand))!=0,
           (flags & NSEventModifierFlagShift)!=0);
}
- (BOOL)performKeyEquivalent:(NSEvent *)e {
    if (self.overlay || self.window.attachedSheet) return NO;
    NSEventModifierFlags mask=e.modifierFlags;
    if ((mask&NSEventModifierFlagControl) && e.keyCode==48) {
        [self keyDown:e]; return YES;
    }
    if (!(mask&NSEventModifierFlagCommand)) return NO;
    switch (e.keyCode) {
        case 4: if (!(mask&NSEventModifierFlagShift)) return NO; break;
        case 36: case 37: case 43: case 44: break;
        default: return NO;
    }
    [self keyDown:e]; return YES;
}
@end

@interface RZDelegate : NSObject<NSApplicationDelegate, NSWindowDelegate>
@end
static RZDelegate *delegate;
@implementation RZDelegate
- (BOOL)windowShouldClose:(NSWindow *)sender {
    if (sender==controller) { rz_quit(); return NO; }
    return sender!=captions;
}
- (void)windowDidMove:(NSNotification *)n { if (n.object==controller) rz_resize(0); }
- (void)windowDidResize:(NSNotification *)n { if (n.object==controller) rz_resize(0); }
- (void)windowDidDeminiaturize:(NSNotification *)n { rz_resize(0); }
- (void)windowDidResignKey:(NSNotification *)n { if (n.object==controller) rz_pointer(4,0,0); }
- (void)applicationDidChangeScreenParameters:(NSNotification *)n { rz_resize(1); }
- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)flag {
    if (controller.miniaturized) [controller deminiaturize:nil];
    [controller makeKeyAndOrderFront:nil]; return YES;
}
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    if (finished) return NSTerminateNow;
    terminating=YES;
    rz_quit();
    return NSTerminateLater;
}
@end

int32_t rz_locale(void) {
    @autoreleasepool {
        NSString *code=NSLocale.preferredLanguages.firstObject;
        if ([code hasPrefix:@"zh"]) return 4;
        if ([code hasPrefix:@"ru"]) return 25;
        return 9;
    }
}
static NSString *localized(NSString *zh,NSString *en,NSString *ru) {
    switch (rz_locale()) { case 4:return zh; case 25:return ru; default:return en; }
}
void rz_prepare(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        delegate=[RZDelegate new];
        NSApp.delegate=delegate;
        NSMenu *bar=[NSMenu new];
        NSMenuItem *item=[bar addItemWithTitle:@"" action:nil keyEquivalent:@""];
        NSMenu *menu=[NSMenu new];
        [menu addItemWithTitle:localized(@"关于俄中实时字幕",@"About Live Subtitles",@"О программе")
                        action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
        [menu addItem:NSMenuItem.separatorItem];
        [menu addItemWithTitle:localized(@"隐藏应用",@"Hide Live Subtitles",@"Скрыть приложение")
                        action:@selector(hide:) keyEquivalent:@"h"];
        [menu addItemWithTitle:localized(@"退出俄中实时字幕",@"Quit Live Subtitles",@"Завершить работу")
                        action:@selector(terminate:) keyEquivalent:@"q"];
        item.submenu=menu;
        NSString *windowMenu=localized(@"窗口",@"Window",@"Окно");
        NSMenuItem *w=[bar addItemWithTitle:windowMenu action:nil keyEquivalent:@""];
        w.submenu=[[NSMenu alloc] initWithTitle:windowMenu];
        [w.submenu addItemWithTitle:localized(@"最小化",@"Minimize",@"Свернуть")
                             action:@selector(performMiniaturize:) keyEquivalent:@"m"];
        [w.submenu addItemWithTitle:localized(@"关闭",@"Close",@"Закрыть")
                             action:@selector(performClose:) keyEquivalent:@"w"];
        NSApp.mainMenu=bar;
        NSApp.windowsMenu=w.submenu;
    }
}
void rz_create(const int32_t *area,void **mainHandle,void **captionHandle) {
    @autoreleasepool {
#ifdef RZ_UI_TEST
        if (NSProcessInfo.processInfo.environment[@"RU_ZH_FRAME_CHECK"]) {
            int32_t s[4]={0}; rz_screens(s,1);
            printf("screen=[%d,%d,%d,%d] requested=[%d,%d,%d,%d]\n",
                   s[0],s[1],s[2],s[3],area[0],area[1],area[2],area[3]);
        }
#endif
        NSUInteger style=NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|
                         NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable;
        NSRect frame=convert(area);
        NSRect content=[NSWindow contentRectForFrameRect:frame styleMask:style];
        controller=[[NSWindow alloc] initWithContentRect:content styleMask:style backing:NSBackingStoreBuffered defer:NO];
        controller.releasedWhenClosed=NO;
        controller.titlebarAppearsTransparent=YES;
        controller.minSize=NSMakeSize(MIN(675,frame.size.width),MIN(444,frame.size.height));
        controller.restorable=NO;
        controller.acceptsMouseMovedEvents=YES;
        RZView *controls=[[RZView alloc] initWithFrame:NSMakeRect(0,0,content.size.width,content.size.height)];
        controller.contentView=controls;
        [controller makeFirstResponder:controls];
        controller.delegate=delegate;
        captions=[[RZPanel alloc] initWithContentRect:NSMakeRect(0,0,600,128)
                  styleMask:NSWindowStyleMaskBorderless|NSWindowStyleMaskNonactivatingPanel
                  backing:NSBackingStoreBuffered defer:NO];
        captions.releasedWhenClosed=NO;
        captions.opaque=NO;
        captions.hasShadow=NO;
        captions.backgroundColor=NSColor.clearColor;
        captions.hidesOnDeactivate=NO;
        captions.floatingPanel=YES;
        captions.becomesKeyOnlyIfNeeded=YES;
        captions.excludedFromWindowsMenu=YES;
        captions.acceptsMouseMovedEvents=YES;
        captions.level=NSStatusWindowLevel;
        captions.animationBehavior=NSWindowAnimationBehaviorNone;
        captions.collectionBehavior=NSWindowCollectionBehaviorCanJoinAllSpaces|
            NSWindowCollectionBehaviorFullScreenAuxiliary|NSWindowCollectionBehaviorIgnoresCycle;
        RZView *overlay=[[RZView alloc] initWithFrame:captions.contentView.bounds];
        overlay.overlay=YES;
        captions.contentView=overlay;
        *mainHandle=(__bridge void *)controller;
        *captionHandle=(__bridge void *)captions;
    }
}
#ifdef RZ_UI_TEST
#import "smoke.h"
#endif
void rz_run(uint32_t interval) {
    @autoreleasepool {
        signal(SIGINT,requestQuit);
        signal(SIGTERM,requestQuit);
        [controller makeKeyAndOrderFront:nil];
        [NSApp activateIgnoringOtherApps:YES];
        timer=[NSTimer timerWithTimeInterval:interval/1000. repeats:YES block:^(NSTimer *t) {
            if (quitRequested) { quitRequested=0; rz_quit(); }
            if (rz_tick()) {
                [t invalidate]; finished=YES;
                if (terminating) [NSApp replyToApplicationShouldTerminate:YES];
                [NSApp stop:nil];
                [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
                       location:NSZeroPoint modifierFlags:0 timestamp:0 windowNumber:0 context:nil
                       subtype:0 data1:0 data2:0] atStart:NO];
            }
        }];
        [NSRunLoop.mainRunLoop addTimer:timer forMode:NSRunLoopCommonModes];
#ifdef RZ_UI_TEST
        runSmoke();
#endif
        [NSApp run];
        [timer invalidate];timer=nil;
        signal(SIGINT,SIG_DFL);
        signal(SIGTERM,SIG_DFL);
    }
}

void rz_activate_existing(void) {
    @autoreleasepool {
        NSString *bundle=NSBundle.mainBundle.bundleIdentifier;
        if (!bundle) return;
        for (NSRunningApplication *app in [NSRunningApplication runningApplicationsWithBundleIdentifier:bundle]) {
            if (app.processIdentifier!=NSProcessInfo.processInfo.processIdentifier) {
                [app activateWithOptions:NSApplicationActivateAllWindows]; break;
            }
        }
    }
}
void rz_error(const char *message) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        NSAlert *alert=[NSAlert new];
        alert.messageText=@"Live Subtitles";
        alert.informativeText=string(message);
        [alert runModal];
    }
}
int32_t rz_screens(int32_t *out,int32_t capacity) {
    int32_t n=0;
    for (NSScreen *display in NSScreen.screens) {
        if (n>=capacity) break;
        store(display.visibleFrame,out+n*4); n++;
    }
    return n;
}
int32_t rz_animation(void) { return !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion; }
int32_t rz_mic(int32_t request) {
    switch ([AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio]) {
        case AVAuthorizationStatusAuthorized:return 1;
        case AVAuthorizationStatusNotDetermined:
            if (request && !requestingMicrophone) {
                requestingMicrophone=YES;
                // Prompt only for an actual listening session and after the
                // controller is on screen. Enumeration and replay stay silent.
                dispatch_async(dispatch_get_main_queue(),^{
                    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted){
                        dispatch_async(dispatch_get_main_queue(),^{
                            requestingMicrophone=NO;
                            rz_permission(granted);
                        });
                    }];
                });
            }
            return 0;
        default:return -1;
    }
}
int32_t rz_frame(void *handle,int32_t *area) {
    NSWindow *w=window(handle);
    if (w.miniaturized || w.zoomed || (w.styleMask&NSWindowStyleMaskFullScreen)) return 0;
    store(w.frame,area); return 1;
}
int32_t rz_size(void *handle,int32_t *size) {
    NSWindow *w=window(handle);
    if (w.miniaturized) return 0;
    size[0]=round(NSWidth(w.contentView.bounds));size[1]=round(NSHeight(w.contentView.bounds));
    return 1;
}
void rz_move(void *handle,const int32_t *area) {
    [window(handle) setFrame:convert(area) display:NO animate:NO];
}
void rz_title(void *handle,const char *s) { window(handle).title=string(s); }
void rz_mode(void *handle,int32_t dark,uint32_t base) {
    NSWindow *w=window(handle);
    w.appearance=[NSAppearance appearanceNamed:dark?NSAppearanceNameDarkAqua:NSAppearanceNameAqua];
    w.backgroundColor=color(base);
}
void rz_visibility(void *handle,int32_t op) {
    NSWindow *w=window(handle);
    if (op==1) [w orderFrontRegardless];
    else if (op==2) [w miniaturize:nil];
    else [w orderOut:nil];
}
void rz_present_image(void *handle,CGImageRef image,int32_t position,int32_t x,int32_t y,int32_t w,int32_t h) {
    NSWindow *target=window(handle);
    if (position) {
        int32_t area[]={x,y,w,h};
        NSRect rect=convert(area);
        if (!NSEqualRects(rect,target.frame)) [target setFrame:rect display:NO animate:NO];
    }
    RZView *view=(RZView *)target.contentView;
    view.frameImage=(__bridge id)image;
    [view setNeedsDisplay:YES];
}
int32_t rz_open(const char *path,int32_t reveal) {
    NSURL *url=[NSURL fileURLWithFileSystemRepresentation:path isDirectory:NO relativeToURL:nil];
    if (reveal) {
        [NSWorkspace.sharedWorkspace activateFileViewerSelectingURLs:@[url]];
        return 1;
    }
    return [NSWorkspace.sharedWorkspace openURL:url];
}

void rz_prompt(int32_t reset,uint32_t rgb,const char *title,const char *question,const char *ok,const char *cancel) {
    NSAlert *alert=[NSAlert new];
    alert.window.title=string(title);
    alert.messageText=string(question);
    [alert addButtonWithTitle:string(ok)];
    [alert addButtonWithTitle:string(cancel)];
    NSColorWell *well=nil;
    if (reset) {
        alert.buttons[0].keyEquivalent=@"";
        alert.buttons[1].keyEquivalent=@"\r";
    } else {
        well=[[NSColorWell alloc] initWithFrame:NSMakeRect(0,0,224,36)];
        well.color=color(rgb);
        alert.accessoryView=well;
    }
    [alert beginSheetModalForWindow:controller completionHandler:^(NSModalResponse response) {
        uint32_t value=rgb;
        if (well) {
            NSColor *picked=[well.color colorUsingColorSpace:NSColorSpace.sRGBColorSpace];
            if (picked) {
                value=((uint32_t)lround(picked.redComponent*255)<<16)|
                      ((uint32_t)lround(picked.greenComponent*255)<<8)|
                       (uint32_t)lround(picked.blueComponent*255);
            }
            [well deactivate];
            [NSColorPanel.sharedColorPanel orderOut:nil];
        }
        rz_response(response==NSAlertFirstButtonReturn,value);
    }];
    if (well) [well activate:YES];
}
