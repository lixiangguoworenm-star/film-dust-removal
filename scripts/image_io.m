#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>

// ImageIO 直接读写给定的工作路径，避免 sips 命令行在系统临时目录转存。
int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 4) return 2;
        NSURL *src = [NSURL fileURLWithPath:@(argv[1])];
        NSURL *dst = [NSURL fileURLWithPath:@(argv[2])];
        CGImageSourceRef input = CGImageSourceCreateWithURL((__bridge CFURLRef)src, NULL);
        if (!input) return 3;
        CGImageDestinationRef out = CGImageDestinationCreateWithURL((__bridge CFURLRef)dst,
            [@(argv[3]) isEqualToString:@"heic"] ? CFSTR("public.heic") : CFSTR("public.tiff"), 1, NULL);
        if (!out) { CFRelease(input); return 4; }
        CGImageDestinationAddImageFromSource(out, input, 0, NULL);
        BOOL ok = CGImageDestinationFinalize(out);
        CFRelease(out);
        CFRelease(input);
        return ok ? 0 : 5;
    }
}
