"""cms.py - colour management for every 8-bit preview a person looks at (review tiles, start-page thumbnails, rework
three-ups, before/after crops). Film scans usually carry a wide-gamut ICC profile (ProPhoto/ROMM, Adobe RGB); a browser
shows an untagged JPEG as sRGB, so without this step every preview looks washed out and the user judges the wrong colour.
The finished TIFF is never converted: it keeps the original's numbers and profile."""
import io, os
_cache = {}
def icc_of(path):
    """the embedded ICC profile of a TIFF (bytes), or None"""
    try:
        import tifffile
        with tifffile.TiffFile(path) as t:
            tg = t.pages[0].tags
            return bytes(tg[34675].value) if 34675 in tg else None
    except Exception: return None
def to_srgb(icc):
    """f(rgb uint8 HxWx3) -> the same pixels converted to sRGB. Identity when there is no profile, it is already sRGB,
    or it cannot be read (then the preview is the old, unconverted kind, which is no worse than before)."""
    if not icc: return lambda a: a
    if icc in _cache: return _cache[icc]
    f = lambda a: a
    try:
        import numpy as np
        from PIL import Image, ImageCms
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        description=(ImageCms.getProfileDescription(src) or '').strip().lower()
        if description not in ('srgb iec61966-2.1','srgb built-in','srgb'):
            tf = ImageCms.buildTransform(src, ImageCms.createProfile('sRGB'), 'RGB', 'RGB', renderingIntent=1)   # relative colorimetric
            def f(a):
                return np.asarray(ImageCms.applyTransform(Image.fromarray(np.ascontiguousarray(a), 'RGB'), tf))
    except Exception: f = lambda a: a
    _cache[icc] = f; return f
def for_orig():
    """converter for the original named in NF_ORIG (scripts that work on one image)"""
    return to_srgb(icc_of(os.environ.get('NF_ORIG', '')))
