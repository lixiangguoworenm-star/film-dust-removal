import numpy as np, tifffile, cv2
import os
O=os.environ["NF_ORIG"]
_o=_e=None
def orig():
    """The original as a read-only (H, W, 3) uint16 array. Uncompressed RGB TIFFs are memory-mapped directly;
    anything else (LZW/ZIP compression, tiles, alpha channel, grey, 8-bit) is converted once to a cache file
    ($NF_CACHE, default <original>.dustcache.npy next to the work files) and mapped from there."""
    global _o
    if _o is not None: return _o
    try:
        m = tifffile.memmap(O,page=0,mode='r')
        with tifffile.TiffFile(O) as tif:
            page=tif.pages[0]
            if page.axes=='YXS' and int(page.photometric)==2 and m.shape[2]==3 and m.dtype==np.uint16:
                _o=m; return _o
    except Exception: pass
    from pathlib import Path
    from overview import pixels, to16
    import tempfile
    cache=Path(os.environ.get('NF_CACHE') or (O+'.dustcache.npy')).with_suffix('.rgb16.npy')
    if not cache.is_file():
        with pixels(O,cache.parent) as (raw,invert), tempfile.TemporaryDirectory(dir=cache.parent) as temp:
            tmp=Path(temp)/'rgb.npy'
            mapped=np.lib.format.open_memmap(tmp,mode='w+',dtype=np.uint16,shape=raw.shape)
            for y in range(0,raw.shape[0],256):
                mapped[y:y+256]=to16(raw[y:y+256],invert)
            mapped.flush(); del mapped
            os.replace(tmp,cache)
    _o=np.load(cache,mmap_mode='r')
    return _o
def exp():
    global _e
    if _e is None: _e = tifffile.memmap(os.environ["NF_EXP"], mode='r')
    return _e
def crop8(src, x, y, w, h):
    a = (orig() if src=='o' else exp())[y:y+h, x:x+w, :3]
    return (np.asarray(a).astype(np.uint16) >> 8).astype(np.uint8)
def save(path, rgb, q=92):
    """8-bit RGB preview to JPEG, converted from the original's ICC profile to sRGB so it shows the right colour (cms.py)"""
    import cms
    if rgb.ndim == 3 and rgb.shape[2] == 3: rgb = cms.for_orig()(rgb)
    cv2.imwrite(path, cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, q])
