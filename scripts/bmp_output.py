"""修改 BMP 像素区，保留原 DIB 头、通道位掩码、分辨率、色彩配置和行填充。"""
import shutil
import struct
import numpy as np


class Bitmap:
    def __init__(self,src):
        with src.open('rb') as f: h=f.read(138)
        self.src=src
        self.start=struct.unpack_from('<I',h,10)[0]
        core=int.from_bytes(h[14:18],'little')==12
        self.w,self.h=struct.unpack_from('<HH' if core else '<ii',h,18)
        self.bits=struct.unpack_from('<H',h,24 if core else 28)[0]
        comp=0 if core else struct.unpack_from('<I',h,30)[0]
        self.stride=((self.w*self.bits+31)//32)*4
        self.masks=[]
        if self.bits==16 and comp==0: self.masks=[0x7c00,0x3e0,0x1f]
        elif comp in (3,6) and self.bits in (16,32): self.masks=list(struct.unpack_from('<III',h,54))
        elif comp!=0 or self.bits not in (24,32): raise ValueError('此 BMP 像素编码无法原位重写')
        self.fields=[]
        for m in self.masks:
            if not m: raise ValueError('BMP 通道掩码为空')
            shift=(m&-m).bit_length()-1
            maximum=m>>shift
            if maximum&(maximum+1) or maximum>255: raise ValueError('此 BMP 通道精度需要独立解码器')
            # Pillow 的 BGR;15 / BGR;16 解码器按截断展开到 8 位。
            table=(np.arange(maximum+1,dtype=np.uint32)*255//maximum).astype(np.uint8)
            self.fields.append((m,shift,table))

    def quantize(self,expected,mask):
        for c,(_,_,table) in enumerate(self.fields):
            channel=expected[...,c]
            code=np.rint(channel[mask].astype(np.float32)*(len(table)-1)/255).astype(np.uint16)
            channel[mask]=table[code]

    def write(self,dest,data):
        shutil.copyfile(self.src,dest)
        with dest.open('r+b') as out:
            for y in range(abs(self.h)):
                offset=self.start+(abs(self.h)-1-y if self.h>0 else y)*self.stride
                out.seek(offset)
                raw=bytearray(out.read(self.stride))
                if self.fields:
                    dtype='<u2' if self.bits==16 else '<u4'
                    values=np.frombuffer(raw,dtype,count=self.w)
                    for c,(m,shift,table) in enumerate(self.fields):
                        codes=np.rint(data[y,:,c].astype(np.float32)*(len(table)-1)/255).astype(values.dtype)
                        values[:]=(values & np.array(np.iinfo(values.dtype).max^m,dtype=values.dtype)) | (codes<<shift)
                else:
                    rows=np.frombuffer(raw,np.uint8,count=self.w*(self.bits//8)).reshape(self.w,-1)
                    rows[:,:3]=data[y,:,:3][:,::-1]
                out.seek(offset);out.write(raw)
