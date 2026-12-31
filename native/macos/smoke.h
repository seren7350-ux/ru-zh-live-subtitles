// Compiled only in a development test host. No screen recording, synthetic
// system input, microphone access, or screenshots of unrelated windows.
static void check(BOOL ok,const char *context) {
    if (!ok) { fprintf(stderr,"AppKit check failed: %s\n",context); exit(12); }
}
static void clickControl(int x,int y) {
    rz_pointer(1,x,y); rz_pointer(0,x,y); rz_pointer(2,x,y); rz_pointer(3,0,0);
}
static NSData *imageOf(NSWindow *w) {
    RZView *view=(RZView *)w.contentView;
    check(view.frameImage!=nil,"window has no bitmap");
    NSBitmapImageRep *rep=[[NSBitmapImageRep alloc] initWithCGImage:(__bridge CGImageRef)view.frameImage];
    return [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}
static void snapshot(NSWindow *w,NSString *name) {
    NSString *dir=NSProcessInfo.processInfo.environment[@"RU_ZH_MAC_SMOKE"];
    check([imageOf(w) writeToFile:[dir stringByAppendingPathComponent:name] atomically:YES],"snapshot");
}
static void later(double delay,dispatch_block_t block) {
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(delay*NSEC_PER_SEC)),dispatch_get_main_queue(),block);
}
static void runSmoke(void) {
    if (NSProcessInfo.processInfo.environment[@"RU_ZH_FRAME_CHECK"]) {
        check(NSProcessInfo.processInfo.environment[@"RU_ZH_DATA"]!=nil,"use a test profile");
        check([NSProcessInfo.processInfo.arguments containsObject:@"--no-auto-start"],"no audio input");
        // Read the actual AppKit frame, without triggering a move or resize.
        later(.6,^{
            int32_t f[4];
            store(controller.frame,f);
            printf("frame=[%d,%d,%d,%d]\n",f[0],f[1],f[2],f[3]);
            fflush(stdout);
            [controller performClose:nil];
        });
        return;
    }
    if (!NSProcessInfo.processInfo.environment[@"RU_ZH_MAC_SMOKE"]) return;
    check([NSProcessInfo.processInfo.arguments containsObject:@"overlay-demo"],"use the demo");
    later(1.6,^{
        check(controller.visible && captions.visible,"two visible windows");
        check(!captions.canBecomeKeyWindow && captions.level>controller.level,"non-activating overlay");
        check(!captions.parentWindow && !captions.contentView.subviews.count,"independent display");
        NSRect initial=captions.frame;
        if (NSHeight(NSScreen.screens.firstObject.visibleFrame)>=680) {
            check(!NSIntersectsRect(controller.frame,initial),"first-run windows overlap");
        }
        // Also exercise normal desktop widths even on a small CI display.
        NSRect large=[controller frameRectForContentRect:NSMakeRect(0,0,1092,742)];
        [controller setFrame:large display:YES];
        rz_resize(0);
        snapshot(controller,@"dark.png");
        snapshot(captions,@"bilingual.png");
        NSData *dark=imageOf(controller);
        int bottom=round(NSHeight(controller.contentView.bounds));
        clickControl(36,bottom-156);
        clickControl(107,bottom-298);
        clickControl(85,bottom-217);
        snapshot(controller,@"light-menu.png");
        rz_key(53,0,0);
        check(!controller.miniaturized,"Escape closes the menu first");
        snapshot(controller,@"light.png");
        clickControl(143,bottom-108);
        check([controller.title isEqualToString:@"Живые субтитры"],"Russian title");
        snapshot(controller,@"russian.png");
        clickControl(120,bottom-108);
        check([controller.title isEqualToString:@"Live Subtitles"],"English title");
        snapshot(controller,@"english.png");
        clickControl(40,bottom-108);
        check([controller.title isEqualToString:@"俄中实时字幕"],"Chinese title");
        check(![imageOf(controller) isEqualToData:dark],"mode change");
        check(NSEqualRects(initial,captions.frame),"theme must not move the caption");
        rz_key(4,1,1); rz_tick();
        check(!captions.visible,"hide");
        rz_key(4,1,1); rz_tick();
        check(captions.visible,"show");
        [controller miniaturize:nil];
        later(.8,^{
            check(controller.miniaturized && captions.visible,"minimize without hiding captions");
            int32_t a[4];store(captions.frame,a);
            int x=a[0]+a[2]/2,y=a[1]+a[3]/2;
            rz_drag(0,x,y);rz_drag(1,x+8,y-12);rz_drag(2,x+8,y-12);
            check(!NSEqualRects(initial,captions.frame),"move");
            for (int axis=0;axis<8;axis++) {
                int32_t before[4],after[4];store(captions.frame,before);
                int dx=(int[]){1,-1,0,0,1,-1,1,-1}[axis];
                int dy=(int[]){0,0,1,-1,1,1,-1,-1}[axis];
                int sx=before[0]+(dx>0?2:dx<0?before[2]-3:before[2]/2);
                int sy=before[1]+(dy>0?2:dy<0?before[3]-3:before[3]/2);
                rz_drag(0,sx,sy);rz_drag(1,sx+dx*4,sy+dy*4);rz_drag(2,sx+dx*4,sy+dy*4);
                store(captions.frame,after);
                check(after[2]==before[2]-abs(dx)*4 && after[3]==before[3]-abs(dy)*4,"resize");
            }
            check(controller.miniaturized && !captions.keyWindow,"interaction must not steal focus");
            NSData *first=imageOf(captions);
            later(3.6,^{
                check(![first isEqualToData:imageOf(captions)],"caption clock during minimization");
                [delegate applicationShouldHandleReopen:NSApp hasVisibleWindows:YES];
                later(.7,^{
                    check(!controller.miniaturized,"restore");
                    rz_key(48,1,0);rz_key(48,1,0);
                    snapshot(controller,@"translation.png");
                    rz_key(48,1,0);
                    snapshot(controller,@"files.png");
                    clickControl(460,357); // Export using an isolated Downloads directory.
                    rz_key(44,1,0);
                    snapshot(controller,@"shortcuts.png");
                    [controller performClose:nil];
                    fprintf(stderr,"AppKit smoke test passed\n");
                });
            });
        });
    });
}
