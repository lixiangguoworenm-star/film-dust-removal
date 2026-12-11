"""输入登记与工作色阶。命令入口只需标准库；像素操作在项目 Python 中执行。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

RAW = set('arw cr2 cr3 nef nrw raf orf rw2 dng pef srw raw rwl 3fr iiq'.split())
LOSSY = {'jpg','jpeg','webp','heic','heif'}
SUPPORTED = RAW | LOSSY | {'png','bmp','tif','tiff'}
TIFF = {'tiff','tif'}


def source(im):
    return im.get('working') or im.get('decoded') or im['orig']


CAMERA = RAW | {'heic','heif'}
def camera_capture(im):
    """相机或手机翻拍：像素比例只反映传感器，不能用来猜底片画幅。"""
    return bool(im.get('camera_capture') or (im.get('input_format') or '').lower() in CAMERA)


def scan_labels(scan,im):
    if im.get('input_format'):
        scan['bits']=im['input_bits']
        scan['pages']=im.get('pages',1)
        scan['input_format']=im['input_format']
    if camera_capture(im): scan['capture']='camera'
    return scan


def native_export(im):
    return bool(im.get('input_format') and (im['input_format'].lower() not in TIFF
        or im.get('input_bits')!=16 or im.get('channels')!=3 or im.get('photometric',2)!=2))


def check_source(im):
    if im.get('source_stamp'):
        stat=Path(im['orig']).stat()
        if [stat.st_size,stat.st_mtime_ns]!=im['source_stamp']:
            raise ValueError('输入文件自登记后已改变，请用新项目重新登记：'+im['orig'])


def locked_input(im):
    return bool(im.get('settings_locked') or im.get('built_with') or im.get('scan_seconds') or im.get('rebuild'))


def confirm(im,polarity,root):
    import time
    if im.get('polarity')!=polarity:
        if locked_input(im): raise ValueError('已经开始修补，更改极性请另建项目。')
        sample=Path(root)/'示意'/'sample.json'
        if sample.is_file(): sample.rename(sample.with_name('极性变更前_'+str(time.time_ns())+'.json'))
    im.update(polarity=polarity,confirmed=True)


def environment(im):
    return dict(NF_POLARITY=im.get('polarity','positive'), NF_BASE=json.dumps(im.get('base',[1,1,1])))


def detect_values(tile):
    """每个调用只处理一个已归一化的小块。修补与写出始终读取原极性样本。"""
    if os.environ.get('NF_POLARITY') != 'negative':
        return tile
    import numpy as np
    base = np.asarray(json.loads(os.environ.get('NF_BASE','[1,1,1]')),np.float32)
    return 1 - np.clip(tile / base, 0, 1)


def detection_mean16(tile):
    import numpy as np
    tile=np.asarray(tile).astype(np.float32)
    if os.environ.get('NF_POLARITY')=='negative': return detect_values(tile/65535).mean(2)
    return tile.mean(2)/65535


def decode_raw(src, dest, tools_dir):
    import tifffile
    try:
        if sys.platform != 'darwin':
            raise OSError('需要系统 RAW 解码器')
        code = Path(__file__).with_name('raw_decode.m')
        import hashlib
        key = hashlib.sha256(code.read_bytes()).hexdigest()[:16]
        tools_dir.mkdir(parents=True,exist_ok=True)
        exe = tools_dir/('raw_decode_'+key)
        with tempfile.TemporaryDirectory(dir=tools_dir) as tmp:
            env = dict(os.environ,TMPDIR=tmp,CLANG_MODULE_CACHE_PATH=tmp,SWIFT_MODULECACHE_PATH=tmp)
            if not exe.is_file():
                binary = Path(tmp)/'decode'
                subprocess.run(['/usr/bin/clang','-fobjc-arc','-fno-modules','-fmodules-cache-path='+tmp,
                    str(code),'-framework','CoreImage','-framework','Foundation','-framework','CoreGraphics',
                    '-o',str(binary)],check=True,env=env)
                os.replace(binary,exe)
            subprocess.run([str(exe),str(src),str(dest)],check=True,env=env)
        with tifffile.TiffFile(dest) as t:
            if t.pages[0].dtype.name!='uint16' or t.pages[0].samplesperpixel<3:
                raise ValueError('解码器未给出 16 位 RGB')
    except (OSError,ValueError,subprocess.CalledProcessError) as err:
        raise ValueError('这台电脑解不了 RAW，请先导出 TIFF。'+str(err)) from err


def image_io(src,dest,kind):
    if sys.platform!='darwin':
        raise ValueError('此系统没有可用的 HEIC 编解码器，请先导出 TIFF。')
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        env=dict(os.environ,TMPDIR=tmp,CLANG_MODULE_CACHE_PATH=tmp,SWIFT_MODULECACHE_PATH=tmp)
        exe=Path(tmp)/'image_io'
        subprocess.run(['/usr/bin/clang','-fobjc-arc','-fno-modules',str(Path(__file__).with_name('image_io.m')),
            '-framework','Foundation','-framework','ImageIO','-framework','CoreGraphics','-o',str(exe)],check=True,env=env)
        subprocess.run([str(exe),str(src),str(dest),kind],check=True,env=env)


def decode_raster(src,dest):
    import numpy as np
    import tifffile
    from PIL import Image
    import imagecodecs
    ext=src.suffix.lower()[1:]
    if ext in ('heif','heic'):
        image_io(src,dest,'tiff')
        return
    with Image.open(src) as image:
        info=image.info
        if ext=='png':
            import mmap
            with src.open('rb') as stream, mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as mapped:
                data=imagecodecs.png_decode(mapped)
        elif image.mode in ('RGB','RGBA','L','LA'):
            data=np.asarray(image)
        else:
            data=np.asarray(image.convert('RGBA' if 'transparency' in info else 'RGB'))
        opts={}
        if info.get('icc_profile'): opts['iccprofile']=info['icc_profile']
        if info.get('dpi'): opts.update(resolution=info['dpi'],resolutionunit='inch')
        opts['extratags']=exif_tags(image)
        tifffile.imwrite(dest,data,photometric='rgb' if data.ndim==3 and data.shape[-1]>=3 else 'minisblack',
                         metadata=None,**opts)


def exif_tags(image):
    """JPG/WebP 等的 EXIF：方向写成 TIFF 方向标签（274），像素不旋转，证明坐标不变；
    机型、拍摄时间、作者、版权等基本文字标签一并带到工作 TIFF，成片由 native_output.tags() 原样带过去。
    曝光参数等 EXIF 子目录内容不复制（原格式再压缩时整段 EXIF 原样带回）。"""
    tags=[]
    try: exif=image.getexif()
    except Exception: return tags
    orientation=exif.get(274)
    if isinstance(orientation,int) and 1<orientation<=8: tags.append((274,'H',1,orientation,True))
    try: sub=exif.get_ifd(0x8769)
    except Exception: sub={}
    values={code:exif.get(code) for code in (271,272,306,315,33432)}
    if not values.get(306) and sub.get(36867): values[306]=sub.get(36867)
    for code,value in values.items():
        if isinstance(value,bytes): value=value.decode('ascii','ignore')
        if isinstance(value,str):
            value=value.strip('\x00').strip()
            if value and value.isascii(): tags.append((code,'s',0,value,True))
    return tags


def guess(rgb,raw):
    import numpy as np
    med=np.median(rgb.reshape(-1,3),axis=0)
    # 灯箱裸露和齿孔会把全幅高分位拉向白色。只用有一致橙色比例的透光像素估片基。
    amber=(rgb[...,0]>1.35*rgb[...,1])&(rgb[...,1]>1.25*rgb[...,2])&(rgb[...,1]>.005)
    fraction=float(amber.mean())
    orange=med[0]>1.35*med[1] and med[1]>1.25*med[2] and fraction>.55
    orange_base=np.percentile(rgb[amber],98,axis=0) if fraction>.18 else None
    lum=rgb.mean(2)
    edge=np.concatenate([lum[0],lum[-1],lum[:,0],lum[:,-1]])
    neutral=np.median(rgb.max(2)-rgb.min(2)) < .035
    # 把握度只描述这条线索有多强：偏暖的正片也会整幅偏橙，带白边的黑白正片也会片边亮于画心，所以负片线索一律要用户确认。
    if orange:
        return 'negative','中等' if fraction>.8 else '低','大部分画幅呈一致的橙色比例，像彩色负片的片基；偏暖的正片（夕阳、钨丝灯）也会这样',np.maximum(orange_base,1/65535).tolist()
    if neutral and np.median(edge)>np.median(lum)+.22 and np.percentile(edge,75)>.8:
        return 'negative','低','近中性色，片边持续明显亮于画心，像黑白负片的透明片边；带白边的黑白正片也会这样',[1,1,1]
    if raw or neutral:
        return 'unknown','低','单凭这张图的亮度分布不足以确认正负片',(
            np.maximum(orange_base,1/65535).tolist() if raw and orange_base is not None else [1,1,1])
    return 'positive','低','未见片基或透亮片边等负片特征',[1,1,1]


def initial_polarity(guessed,raw):
    """登记时实际采用的极性。负片只在用户确认后才用：自动判为负片记为待确认（unknown）。
    RAW 一律待确认。其他格式没有负片线索时直接按正片处理，①上仍可改。"""
    if raw or guessed=='negative': return 'unknown'
    return 'positive'


def pending_polarity(im):
    """需要用户在①确认后才能取样或处理。已开工的旧图不再拦（更改极性须另建项目）。"""
    if im.get('confirmed') or locked_input(im): return False
    return im.get('polarity')=='unknown' or im.get('polarity')=='negative'


def legacy_negative(im):
    """旧版本自动判为负片、从未经用户确认、但已经开工的图：续跑照旧按负片处理（不拦），但每次都要如实说明。"""
    return im.get('polarity')=='negative' and not im.get('confirmed') and locked_input(im)


def register(src,folder,tools_dir=None):
    import numpy as np
    import tifffile
    from overview import pixels,to16
    src=Path(src)
    ext=src.suffix.lower()[1:]
    stat=src.stat()
    meta=dict(source_stamp=[stat.st_size,stat.st_mtime_ns],input_format=ext.upper(),output_ext=('.'+ext if ext in ('png','bmp') else '.tiff'))
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        native=src
        if ext not in TIFF:
            native=Path(tmp)/'解码.tiff'
            if ext in RAW: decode_raw(src,native,tools_dir or Path(tmp)/'解码工具')
            else: decode_raster(src,native)
        with tifffile.TiffFile(native) as t:
            page=t.pages[0]
            meta.update(input_bits=int(page.bitspersample),pages=len(t.pages),
                        sample_dtype=page.dtype.name,channels=page.samplesperpixel,photometric=int(page.photometric))
            if 274 in page.tags and int(page.tags[274].value) in range(2,9): meta['orientation']=int(page.tags[274].value)
            # 手机、相机直出的 JPG/WebP：EXIF 有机型，且没有扫描仪那样的高分辨率标记（扫描件通常 ≥300 dpi）。
            dpi=page.tags[282].value if 282 in page.tags else None
            dpi=dpi[0]/dpi[1] if isinstance(dpi,tuple) and len(dpi)==2 and dpi[1] else None
            if ext in CAMERA or (ext in LOSSY and (271 in page.tags or 272 in page.tags) and not (dpi and dpi>=300)):
                meta['camera_capture']=True
            if page.dtype.name not in ('uint8','uint16','uint32','int32','float32'):
                raise ValueError('不支持的样本类型 '+page.dtype.name)
            if page.axes not in ('YX','YXS','SYX') or int(page.photometric) not in (0,1,2,6):
                raise ValueError('此 TIFF 的通道排列或颜色模型无法解码')
        working=native
        if meta['input_bits']==32:
            from native_output import make_proxy
            working=Path(tmp)/'检测工作图.tiff'
            meta['scale']=make_proxy(native,working)
        with pixels(working,tmp) as (a,inv):
            step=max(1,max(a.shape[:2])//256)
            sample=to16(a[::step,::step],inv).astype(np.float32)/65535
            if ext in RAW|{'heic','heif'} and not sample.any():
                if all(not np.any(a[y:y+128]) for y in range(0,len(a),128)):
                    raise ValueError('系统解码只返回全黑样本，请检查解码权限或先导出 TIFF。')
            polarity,confidence,reason,base=guess(sample,ext in RAW)
            meta.update(polarity=initial_polarity(polarity,ext in RAW),detected_polarity=polarity,confidence=confidence,reason=reason,base=base)
        if ext in ('png','bmp'):
            with src.open('rb') as reader: head=reader.read(54)
            if ext=='png':
                meta['storage_bits']=head[24]
                if head[25]==3 or head[24]<8: meta['index_bits']=head[24]
            else:
                import struct
                depth=struct.unpack_from('<H',head,24 if int.from_bytes(head[14:18],'little')==12 else 28)[0]
                meta['storage_bits']=depth
                if depth in (1,4,8): meta['index_bits']=depth
        meta['output_bits']=16 if ext in LOSSY|RAW else meta.get('storage_bits',meta['input_bits'])
        for key,item in [('decoded',native),('working',working)]:
            if item==src or (key=='working' and working==native): continue
            target=folder/item.name
            if target.exists() or target.is_symlink(): raise ValueError('工作文件已存在，请恢复项目或另选项目目录：'+str(target))
            os.replace(item,target)
            meta[key]=str(target)
    check_source(dict(meta,orig=str(src)))
    return meta


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    print(json.dumps(register(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None),ensure_ascii=False))
