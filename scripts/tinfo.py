import sys, os, json, tifffile
if len(sys.argv)>1 and sys.argv[1]=='--json':
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
    from scan_plan import inspect_tiff
    print(json.dumps([inspect_tiff(src) for src in sys.argv[2:]],ensure_ascii=False))
    sys.exit(0)
for p in sys.argv[1:]:
    print("=====", p)
    with tifffile.TiffFile(p) as t:
        print("pages:", len(t.pages), "is_bigtiff", t.is_bigtiff, "byteorder", t.byteorder)
        for i, pg in enumerate(t.pages[:6]):
            print(f" page{i}: shape={pg.shape} dtype={pg.dtype} comp={pg.compression!r} photometric={pg.photometric!r} planar={pg.planarconfig!r} predictor={pg.predictor!r} rowsperstrip={pg.rowsperstrip} is_tiled={pg.is_tiled} contiguous={pg.is_contiguous} extrasamples={pg.extrasamples} subfiletype={pg.subfiletype}")
            for tag in pg.tags.values():
                v = tag.value
                s = repr(v)
                if len(s) > 120: s = s[:120] + f"... (count={tag.count})"
                print("    ", tag.code, tag.name, tag.dtype, tag.count, s)
