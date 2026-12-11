"""使用原始样本合成发布文件，并读回核对。32 位和 alpha 的原始字节保留到发布边界。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import numpy as np
import tifffile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from film_formats import RAW, LOSSY, TIFF


@contextmanager
def native(path,scratch):
    with tifffile.TiffFile(path) as tif, tempfile.TemporaryDirectory(dir=scratch) as tmp:
        page=tif.pages[0]
        if page.is_memmappable:
            data=tifffile.memmap(path,page=0,mode='r')
        else:
            data=np.memmap(Path(tmp)/'pixels',mode='w+',shape=page.shape,dtype=page.dtype)
            page.asarray(out=data,maxworkers=1,buffersize=8<<20)
        yield (np.moveaxis(data,0,-1) if page.axes=='SYX' else data),page


def tags(page):
    opts={}
    ext=[]
    for code in (271,272,274,306,315,700,33432,33723):
        if code in page.tags:
            t=page.tags[code]
            # ASCII 类标签（厂商、机型、时间、作者、版权）：TIFF 只能写 7 位 ASCII，含“©”“é”等字符的值不带（与 finalize.py 相同）
            if int(t.dtype)==2 and not (isinstance(t.value,(str,bytes)) and t.value.isascii()): continue
            ext.append((code,t.dtype,t.count,t.value,True))
    if 34675 in page.tags: opts['iccprofile']=page.tags[34675].value
    if 282 in page.tags and 283 in page.tags:
        opts.update(resolution=tuple(page.tags[c].value for c in (282,283)),
                    resolutionunit=int(page.tags[296].value) if 296 in page.tags else 1)
    opts['extratags']=ext
    return opts


def make_proxy(src,dest,scale=None):
    with native(src,dest.parent) as (data,page):
        colors=3 if page.photometric==2 else 1
        values=data if data.ndim==2 else data[...,:colors]
        if scale is not None:
            lo,hi=scale
        elif data.dtype.kind=='f':
            lo,hi=0.,1.
            for y in range(0,len(data),128):
                a=values[y:y+128]
                finite=a[np.isfinite(a)]
                if finite.size: lo,hi=min(lo,float(finite.min())),max(hi,float(finite.max()))
        else:
            t=np.iinfo(data.dtype)
            lo,hi=float(t.min),float(t.max)
        shape=data.shape[:2]+((3,) if colors==3 else ())
        w=tifffile.memmap(dest,dtype='uint16',shape=shape,photometric=page.photometric,metadata=None,**tags(page))
        for y in range(0,len(data),128):
            a=values[y:y+128].reshape(w[y:y+128].shape)
            w[y:y+128]=np.nan_to_num(((a.astype(np.float64)-lo)/(hi-lo)).clip(0,1)*65535).round().astype(np.uint16)
        w.flush()
        return [lo,hi]


@contextmanager
def preview_pixels(src,scratch):
    from film_formats import decode_raster
    from overview import pixels
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        path=Path(src)
        if path.suffix.lower()[1:] not in TIFF:
            raw=Path(tmp)/'读回.tiff'
            decode_raster(path,raw)
            path=raw
        with tifffile.TiffFile(path) as t: bits=t.pages[0].dtype.itemsize
        if bits==4:
            proxy=Path(tmp)/'预览.tiff'
            make_proxy(path,proxy,json.loads(os.environ.get('NF_SCALE','null')))
            path=proxy
        with pixels(path,tmp) as result: yield result


def png_chunks(data):
    data=memoryview(data)
    at=8
    while at<len(data):
        size=int.from_bytes(data[at:at+4],'big')
        yield bytes(data[at+4:at+8]),data[at:at+12+size]
        at+=12+size


def write_raster(path,data,src):
    from PIL import Image
    import imagecodecs
    ext=path.suffix.lower()
    if ext=='.png':
        chunks=list(png_chunks(imagecodecs.png_encode(data)))
        preserve={b'pHYs',b'iCCP',b'cHRM',b'gAMA',b'sRGB'}
        with path.open('wb') as out:
            out.write(b'\x89PNG\r\n\x1a\n')
            out.write(chunks[0][1])
            import mmap
            with src.open('rb') as stream, mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as mapped:
                for k,c in png_chunks(mapped):
                    if k in preserve: out.write(c)
                    del c
            for k,c in chunks[1:]:
                if k not in preserve: out.write(c)
    elif ext in ('.heic','.heif'):
        from film_formats import image_io
        image_io(data.filename,path,'heic')
    else:
        opts={}
        with Image.open(src) as orig:
            for k in ('icc_profile','dpi','exif'):
                if orig.info.get(k): opts[k]=orig.info[k]
        Image.fromarray(np.asarray(data)).save(path,quality=95,**opts)


@contextmanager
def stored(path,scratch):
    from film_formats import decode_raster
    path=Path(path)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        if path.suffix.lower()[1:] not in TIFF:
            dest=Path(tmp)/'stored.tiff'
            decode_raster(path,dest)
            path=dest
        with native(path,tmp) as (data,_): yield data


def box_proof(folder,a,b,im):
    # 在最终原生位深比较局部返工，包含所有存储通道及浮点数的位模式。
    file=Path(folder)/'report.json'
    report=json.loads(file.read_text())
    src=im.get('decoded') or im['orig']
    with stored(a,folder) as before, stored(b,folder) as after, native(src,folder) as (base,_):
        if before.shape!=after.shape or before.dtype!=after.dtype: raise ValueError('返工前后像素布局改变')
        h,w=after.shape[:2]
        changed=redrawn=0
        for y in range(0,h,128):
            old=before[y:y+128]; new=after[y:y+128]; orig=base[y:y+128]
            if im['input_format'].lower() in RAW: orig=orig[...,:3]
            if old.dtype==np.uint16 and orig.dtype==np.uint8: orig=orig.astype(np.uint16)*257
            def bytes_at(tile): return np.ascontiguousarray(tile).view(np.uint8).reshape(len(old),w,-1)
            old,new,orig=map(bytes_at,(old,new,orig))
            outside=np.ones(old.shape[:2],bool)
            for f in report['findings']:
                lo=max(0,f['y']-y); hi=min(len(old),f['y']+f['h']-y)
                if lo<hi: outside[lo:hi,max(0,f['x']):min(w,f['x']+f['w'])]=False
            was=(old!=orig).any(2); now=(new!=orig).any(2)
            changed+=int(((was!=now)&outside).sum())
            redrawn+=int((was&now&(old!=new).any(2)&outside).sum())
        report.update(outside_boxes_changed=changed,outside_boxes_redrawn=redrawn)
        file.write_text(json.dumps(report,ensure_ascii=False,indent=1))
        print('REWORK_CHECK outside the boxes: newly repaired or newly restored px',changed,'| already-repaired px redrawn',redrawn,
              '（比较的是编码前母版；交付文件按原格式再压缩，框外也有细微的压缩误差）' if str(im.get('output_ext','')).lower()[1:] in LOSSY else '')


def same_bytes(a,b):
    return a.shape==b.shape and a.dtype==b.dtype and np.ascontiguousarray(a).tobytes()==np.ascontiguousarray(b).tobytes()


def repair32(im,base,page,wk,directory,smooth,fine):
    """检测用代理只提供位置。用原始 32 位输入，在同一瓦片和遮罩上重新计算修补值。"""
    import rep
    gate=np.load(wk/'gate_full.npy',mmap_mode='r')
    phantom=wk/'mask_phantom.npy'
    ghost=np.load(phantom,mmap_mode='r') if (wk/'user_restore.npy').exists() and phantom.exists() else None
    stable=os.environ.get('DUST_STABLE_SOURCES')=='1'
    if stable:   # 与 apply2 相同：天空取样只看原始天空蒙版和候选蒙版
        sky0=np.load(wk/'mask_smooth.npy',mmap_mode='r')
        block=np.load(wk/'mask_t2_cand.npy',mmap_mode='r') if (wk/'mask_t2_cand.npy').exists() else fine
    colors=3 if int(page.photometric)==2 else 1
    lo,hi=im['scale']
    h,w=base.shape[:2]
    result=np.memmap(directory/'修补32.bin',mode='w+',shape=(h,w,colors),dtype=base.dtype)
    for y in range(0,h,1536):
        for x in range(0,w,1536):
            ya,xa=max(0,y-192),max(0,x-192)
            area=np.s_[ya:min(h,y+1728),xa:min(w,x+1728)]
            core=np.s_[y-ya:min(h,y+1536)-ya,x-xa:min(w,x+1536)-xa]
            ms=smooth[area]!=0
            mg=(fine[area]!=0)&~ms
            if not (ms[core].any() or mg[core].any()): continue
            a=base[area]
            vals=a[...,None] if a.ndim==2 else a[...,:colors]
            tile=np.nan_to_num(((vals.astype(np.float64)-lo)/(hi-lo)).clip(0,1)).astype(np.float32)
            if colors==1: tile=np.repeat(tile,3,axis=2)
            if int(page.photometric)==0: tile=1-tile
            ph=(ghost[area]!=0)&~ms&~mg if ghost is not None else None
            if ms.any() and stable: tile=rep.repair(tile,ms,src_valid=(gate[area]!=0)&~(block[area]!=0),phantom=(sky0[area]!=0)&~ms,
                key=os.environ.get('DUST_GRAIN_KEY') or None,origin=(ya,xa))
            elif ms.any(): tile=rep.repair(tile,ms,src_valid=(gate[area]!=0)&~mg,phantom=ph,
                key=os.environ.get('DUST_GRAIN_KEY') or None,origin=(ya,xa))
            if mg.any(): tile=rep.repair_generic(tile,mg,block=ms if ph is None else ms|ph)
            val=tile[core][...,:colors].astype(np.float64).clip(0,1)
            if int(page.photometric)==0: val=1-val
            val=lo+val*(hi-lo)
            if base.dtype.kind!='f': val=np.rint(val)
            result[y:y+1536,x:x+1536]=val.astype(base.dtype)
    result.flush()
    return result


def finish(im,wk,stage,dest):
    from film_formats import decode_raster
    src=Path(im['orig'])
    ext=src.suffix.lower()[1:]
    decoded=Path(im.get('decoded',src))
    # RGB16 的已有写出已经逐位核过。RAW 解码器的第四通道为恒定不透明填充。
    raw=ext in RAW
    corrected=tifffile.memmap(stage,mode='r')
    smooth=np.load(wk/('mask_sky_eff.npy' if (wk/'mask_sky_eff.npy').is_file() else 'mask_smooth.npy'),mmap_mode='r')
    fine=np.load(wk/'mask_t2.npy',mmap_mode='r')
    with native(decoded,dest.parent) as (base,page):
        channels=page.samplesperpixel
        colors=3 if int(page.photometric) in (2,6) else 1
        full=(ext in LOSSY and dest.suffix=='.tiff')
        dtype=np.dtype('uint16') if full or raw else base.dtype
        shape=base.shape[:2]+((3,) if raw else base.shape[2:])
        opts=tags(page)
        if channels>colors and not raw: opts['extrasamples']=page.extrasamples
        path=dest if dest.suffix=='.tiff' else dest.with_name('编码前.tiff')
        out=tifffile.memmap(path,shape=shape,dtype=dtype,photometric=page.photometric if int(page.photometric)!=6 else 'rgb',metadata=None,**opts)
        bitmap=None
        indexed=None
        if im.get('index_bits'):
            from indexed_output import Indexed
            indexed=Indexed(src,im['index_bits'],channels)
        elif ext=='bmp':
            from bmp_output import Bitmap
            bitmap=Bitmap(src)
        high_precision=repair32(im,base,page,wk,dest.parent,smooth,fine) if im.get('scale') else None
        def band(y):
            sl=slice(y,y+128)
            a=base[sl,...,:3] if raw else base[sl]
            expected=a.astype(dtype)
            if full and base.dtype==np.uint8: expected*=257
            mask=(smooth[sl]!=0)|(fine[sl]!=0)
            corr=corrected[sl]
            if colors==1: corr=corr[...,:1]
            vals=corr[mask].astype(np.float64)
            if int(page.photometric)==0: vals=65535-vals
            if high_precision is not None:
                vals=high_precision[sl][mask]
            elif dtype==np.uint8: vals/=257
            if dtype.kind!='f': vals=np.rint(vals)
            dest_colors=expected[...,None] if expected.ndim==2 else expected[...,:colors]
            dest_colors[mask]=vals.astype(dtype)
            if indexed is not None: indexed.quantize(y,expected,mask)
            elif bitmap is not None: bitmap.quantize(expected,mask)
            return expected,mask
        for y in range(0,len(base),128):
            out[y:y+128]=band(y)[0]
        out.flush()
        if indexed is not None: indexed.write(src,dest)
        elif bitmap is not None: bitmap.write(dest,out)
        elif path!=dest: write_raster(dest,out,src)
        lossy=dest.suffix.lower()[1:] in LOSSY
        if path!=dest and not lossy:
            readback=dest.with_name('编码后读回.tiff')
            decode_raster(dest,readback)
        else: readback=path
        changed=outside=0
        with native(readback,dest.parent) as (check,_):
            if check.shape!=out.shape: raise ValueError('写出尺寸或通道数改变')
            for y in range(0,len(base),128):
                expected,mask=band(y)
                orig=base[y:y+128]
                if raw:
                    if orig.shape[-1]>3 and np.any(orig[...,3]!=65535): raise ValueError('RAW 解码含非恒定透明通道')
                    orig=orig[...,:3]
                if full and orig.dtype==np.uint8: orig=orig.astype(np.uint16)*257
                read=check[y:y+128]
                # 按位比较能区分浮点 NaN 载荷、有符号零等原始字节。
                def bits(a): return np.ascontiguousarray(a).view(np.uint8).reshape(len(a),a.shape[1],-1)
                diff=(bits(read)!=bits(orig)).any(2)
                changed+=int(diff.sum()); outside+=int((diff & ~mask).sum())
                if not same_bytes(expected,read):
                    raise ValueError('成片逐位核对失败，起始行 '+str(y))
        if lossy:
            checkfile=dest.with_name('再压缩读回.tiff')
            decode_raster(dest,checkfile)
            with native(checkfile,dest.parent) as (decoded_output,_):
                if decoded_output.shape[:2]!=base.shape[:2]: raise ValueError('再压缩文件尺寸不一致')
                step=max(1,max(shape[:2])//256)
                sample=decoded_output[::step,::step]
                expected=out[::step,::step]
                if sample.ndim==3: sample=sample[...,:3]
                if expected.ndim==3: expected=expected[...,:3]
                if not np.any(sample) and np.max(expected)>np.iinfo(expected.dtype).max*.03:
                    raise ValueError('再压缩读回全黑，编码器未保留可见图像')
        if outside: raise ValueError('原始像素遮罩外发生变化：'+str(outside))
        print('changed px',changed,'(%.3f%%)'%(100*changed/(shape[0]*shape[1])),'| outside masks',outside,'| 原始样本')
        print('written',dest.name,'原始样本 outside masks 0 | verified identical: True',
              '（用户选了原格式再压缩：逐像素证明只到编码前母版；交付文件整幅有细微改变，已读回检查尺寸和可见图像）' if lossy else '')


if __name__=='__main__':
    if sys.argv[1]=='check':
        box_proof(*map(Path,sys.argv[2:5]),json.loads(sys.argv[5]))
    else:
        im=json.loads(sys.argv[1])
        finish(im,*map(Path,sys.argv[2:5]))
