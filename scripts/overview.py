"""读取 TIFF 原图并分条生成 sRGB 总览；命令行兼容 overview.py IMAGE OUT [FACTOR]。"""
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import tifffile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cms


@contextmanager
def pixels(src, scratch):
    """原片只读。无法直接映射的 TIFF 按条带/瓦片解码到项目盘的临时映射。"""
    with tifffile.TiffFile(src) as tif, TemporaryDirectory(dir=scratch) as temp:
        page = tif.pages[0]
        if page.dtype.kind != 'u' or page.dtype.itemsize not in (1, 2):
            raise ValueError('仅支持 8 位或 16 位 TIFF')
        axes = page.axes
        if axes not in ('YX', 'SYX', 'YXS'):
            raise ValueError('不支持的 TIFF 样本排列 ' + axes)
        if int(page.photometric) not in (0, 1, 2, 6):
            raise ValueError('请将扫描件导出为灰度或 RGB TIFF')
        if page.is_memmappable:
            raw = tifffile.memmap(src, page=0, mode='r')
        else:
            raw = np.memmap(Path(temp) / 'decode.bin', dtype=page.dtype, mode='w+', shape=page.shape)
            page.asarray(out=raw, maxworkers=1, buffersize=8 * 1024 * 1024)
        rgb = np.moveaxis(raw, 0, -1) if axes == 'SYX' else raw
        if axes == 'YX':
            rgb = rgb[..., None]
        if int(page.photometric) in (0,1) or rgb.shape[2] < 3:
            rgb = np.broadcast_to(rgb[..., :1], (*rgb.shape[:2], 3))
        try:
            yield rgb[..., :3], int(page.photometric) == 0
        finally:
            raw._mmap.close()


def to16(a, invert):
    rgb = a.astype(np.uint16, copy=False)
    if a.dtype.itemsize == 1:
        rgb = rgb * 257
    return 65535 - rgb if invert else rgb


def to8(a, invert):
    rgb = (a >> 8).astype(np.uint8) if a.dtype.itemsize == 2 else np.asarray(a)
    return 255 - rgb if invert else rgb


def overview(a, invert, size, convert):
    h, w = a.shape[:2]
    ow, oh = size
    out = np.empty((oh, ow, 3), np.uint8)
    # 每条最多约 150 万个源像素；等比例覆盖全幅，包括最后不足一整块的边缘。
    step = max(1, int(1500000 / (w * h / oh)))
    for y in range(0, oh, step):
        end = min(y + step, oh)
        band = a[y*h//oh:end*h//oh]
        out[y:end] = cv2.resize(to8(band, invert), (ow, end - y), interpolation=cv2.INTER_AREA)
    return convert(out)


def jpeg(path, rgb):
    ok = cv2.imwrite(os.fspath(path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 94])
    if not ok:
        raise OSError('无法写入示意图 ' + os.fspath(path))


if __name__ == '__main__':
    src, out = sys.argv[1:3]
    factor = max(1, int(sys.argv[3]) if len(sys.argv) > 3 else 8)
    with pixels(src, Path(out).parent) as (a, invert):
        h, w = a.shape[:2]
        res = overview(a, invert, (max(1, w//factor), max(1, h//factor)), cms.to_srgb(cms.icc_of(src)))
        jpeg(out, res)
        print("overview", res.shape, "from", (h, w), "->", out)
    import json
    from scan_plan import inspect_tiff
    print('SCAN_INFO ' + json.dumps(inspect_tiff(src),ensure_ascii=False))
