#import <CoreImage/CoreImage.h>
#import <Foundation/Foundation.h>

// 禁用提亮和局部色调映射，使用线性 sRGB 输出完整传感器解码图像。
int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 3) return 2;
        CIRAWFilter *raw = [CIRAWFilter filterWithImageURL:[NSURL fileURLWithPath:@(argv[1])]];
        if (!raw || !raw.supportedDecoderVersions.count) return 3;
        raw.draftModeEnabled = NO;
        raw.scaleFactor = 1;
        raw.boostAmount = 0;
        raw.baselineExposure = 0;
        raw.exposure = 0;
        raw.shadowBias = 0;
        raw.gamutMappingEnabled = NO;
        if (raw.localToneMapSupported) raw.localToneMapAmount = 0;
        CIImage *image = raw.outputImage;
        if (!image || CGRectIsEmpty(image.extent)) return 4;
        CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceLinearSRGB);
        CIContext *ctx = [CIContext contextWithOptions:@{kCIContextCacheIntermediates:@NO}];
        NSError *error = nil;
        BOOL ok = [ctx writeTIFFRepresentationOfImage:image toURL:[NSURL fileURLWithPath:@(argv[2])]
                    format:kCIFormatRGBA16 colorSpace:cs options:@{} error:&error];
        CGColorSpaceRelease(cs);
        if (!ok) NSLog(@"%@", error);
        return ok ? 0 : 5;
    }
}
