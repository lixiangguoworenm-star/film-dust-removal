"""按原调色板或灰阶编码低位深 PNG/BMP。未修处沿用原索引，含相同颜色的重复表项。"""
import struct
import zlib
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree


class Indexed:
    def __init__(self,src,bits,channels):
        self.bits=bits
        with Image.open(src) as im:
            if im.mode=='P':
                self.indices=np.array(im)
                lookup=Image.fromarray(np.arange(256,dtype=np.uint8)[None,:],mode='P')
                lookup.putpalette(im.getpalette())
                lookup.info.update(im.info)
                rgba=np.array(lookup.convert('RGBA'))[0,:1<<bits]
                self.table=rgba[:,:channels]
                self.alpha=rgba[:,3]
            else:
                n=(1<<bits)-1
                self.table=np.rint(np.arange(n+1)*255/n).astype(np.uint8)[:,None]
                self.indices=np.rint(np.asarray(im.convert('L')).astype(np.float32)*n/255).astype(np.uint8)
                if channels>=3: self.table=np.repeat(self.table,3,axis=1)
                self.alpha=np.full(n+1,255,np.uint8)
                if im.info.get('transparency') in range(n+1): self.alpha[im.info['transparency']]=0
                if channels in (2,4): self.table=np.column_stack((self.table,self.alpha))
        self.trees={}
        for alpha in np.unique(self.alpha):
            indices=np.where(self.alpha==alpha)[0]
            self.trees[int(alpha)]=(indices,cKDTree(self.table[indices]))
        self.result=self.indices.copy()

    def quantize(self,y,expected,mask):
        if not mask.any(): return
        part=self.result[y:y+len(mask)]
        ids=self.indices[y:y+len(mask)][mask].copy()
        values=expected[mask].reshape(len(ids),-1)
        for alpha,(indices,tree) in self.trees.items():
            subset=self.alpha[ids]==alpha
            if subset.any(): ids[subset]=indices[tree.query(values[subset])[1]]
        part[mask]=ids
        expected[mask]=self.table[ids].reshape(expected[mask].shape)

    def pack(self,row):
        bits=self.bits
        if bits==8: return row.tobytes()
        step=8//bits
        padded=np.pad(row,(0,(-len(row))%step)).reshape(-1,step)
        shifts=np.arange(step-1,-1,-1,dtype=np.uint8)*bits
        return np.bitwise_or.reduce(padded<<shifts,axis=1).tobytes()

    def write(self,src,dest):
        import shutil
        if src.suffix.lower()=='.bmp':
            shutil.copyfile(src,dest)
            with dest.open('r+b') as out:
                header=out.read(54)
                start=struct.unpack_from('<I',header,10)[0]
                core=int.from_bytes(header[14:18],'little')==12
                w,h=struct.unpack_from('<HH' if core else '<ii',header,18)
                if not core and int.from_bytes(header[30:34],'little')!=0:
                    # 将 RLE 图像重写为同位深未压缩的像素区。
                    out.seek(30);out.write(bytes(4))
                    size=((w*self.bits+31)//32)*4*abs(h)
                    out.seek(34);out.write(struct.pack('<I',size))
                    out.seek(2);out.write(struct.pack('<I',start+size))
                    out.truncate(start+size)
                stride=((w*self.bits+31)//32)*4
                for y,row in enumerate(self.result):
                    out.seek(start+(abs(h)-1-y if h>0 else y)*stride)
                    out.write(self.pack(row))
            return
        def chunk(out,k,data):
            out.write(struct.pack('>I',len(data))+k+data+struct.pack('>I',zlib.crc32(k+data)&0xffffffff))
        with src.open('rb') as orig,dest.open('wb') as out:
            out.write(orig.read(8))
            # 行数据按非交错方式生成，色表、透明度和色彩标记逐个复制。
            while True:
                size,k=struct.unpack('>I4s',orig.read(8))
                if k==b'IDAT': break
                data=orig.read(size); orig.read(4)
                if k==b'IHDR': data=data[:-1]+b'\x00'
                chunk(out,k,data)
            stream=zlib.compressobj()
            for row in self.result:
                encoded=stream.compress(b'\x00'+self.pack(row))
                if encoded: chunk(out,b'IDAT',encoded)
            chunk(out,b'IDAT',stream.flush());chunk(out,b'IEND',b'')
