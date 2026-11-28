"""Run DriverEntry of the ORIGINAL x64 .sys (Unicorn x86) and the TRANSLATED ARM64 .sys (Unicorn ARM64) against identical Python mocks
of ntoskrnl/NDIS/WDF imports; compare the sequence of import calls (name + normalized args)."""
import sys,struct,re,collections
sys.path.insert(0,'.')
import pefile
from unicorn import *
from unicorn.x86_const import *
from unicorn.arm64_const import *
IB=0x140000000
HEAP=0x50000000; STK=0x30000000; STUBS=0x70000000; WDFST=0x71000000; KPCR=0x60000000; RET=0x7ff00000
SECMAP={'.gdata':'.data','.grdata':'.rdata','.gtext':'.text','.ginit':'INIT','.gpage':'PAGE'}
def load_map(path):
    ent={}
    for l in open(path,errors='ignore'):
        m=re.match(r'\s+0001:[0-9a-f]+\s+ent_F([0-9a-f]+)\s+([0-9a-f]+)',l)
        if m: ent[int(m.group(2),16)]=int(m.group(1),16)
    return ent
class Env:
    def __init__(s,path,arch,entmap=None,maxn=4000000):
        s.arch=arch; s.pe=pefile.PE(path); s.entmap=entmap or {}; s.maxn=maxn
        s.u=Uc(UC_ARCH_X86,UC_MODE_64) if arch=='x64' else Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        u=s.u; img=s.pe.get_memory_mapped_image(); size=(s.pe.OPTIONAL_HEADER.SizeOfImage+0xfff)&~0xfff
        u.mem_map(IB,size); u.mem_write(IB,bytes(img))
        s.secs=[(x.Name.rstrip(b'\0').decode(),IB+x.VirtualAddress,IB+x.VirtualAddress+x.Misc_VirtualSize) for x in s.pe.sections]
        s.x64secs=None
        u.mem_map(HEAP,0x4000000); s.hp=HEAP+0x1000
        u.mem_map(STK-0x400000,0x500000); u.mem_map(KPCR,0x10000); u.mem_map(RET&~0xfff,0x1000)
        u.mem_map(STUBS,0x20000); u.mem_map(WDFST,0x10000)
        s.stubaddr={}; s.stubname={}
        stub=b'\xc3' if arch=='x64' else struct.pack('<I',0xd65f03c0)
        s.step=8
        names=sorted({i.name.decode() for d in s.pe.DIRECTORY_ENTRY_IMPORT for i in d.imports if i.name})
        for k,n in enumerate(names):
            a=STUBS+k*16; s.stubaddr[n]=a; s.stubname[a]=n; u.mem_write(a,stub)
        for d in s.pe.DIRECTORY_ENTRY_IMPORT:
            for i in d.imports:
                if i.name: u.mem_write(i.address,struct.pack('<Q',s.stubaddr[i.name.decode()]))
        s.wdf_stub=stub
        s.trace=[]
        if arch=='x64': u.mem_write(RET,b'\x90'); u.msr_write(0xC0000101,KPCR) if hasattr(u,'msr_write') else None
        else: u.mem_write(RET,struct.pack('<I',0xd503201f)); u.reg_write(UC_ARM64_REG_CPACR_EL1,0x300000)
        u.hook_add(UC_HOOK_CODE,s.on_code,begin=STUBS,end=STUBS+0x20000)
        u.hook_add(UC_HOOK_CODE,s.on_wdf,begin=WDFST,end=WDFST+0x10000)
        s.wdfn=0
    def alloc(s,n):
        a=s.hp; s.hp=(s.hp+n+15)&~15; return a
    def args(s):
        u=s.u
        if s.arch=='x64':
            sp=u.reg_read(UC_X86_REG_RSP)
            return [u.reg_read(r) for r in (UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_R8,UC_X86_REG_R9)]
        return [u.reg_read(getattr(__import__('unicorn.arm64_const',fromlist=['x']),'UC_ARM64_REG_X%d'%k)) for k in range(4)]
    def setret(s,v):
        if s.arch=='x64': s.u.reg_write(UC_X86_REG_RAX,v&((1<<64)-1))
        else: s.u.reg_write(UC_ARM64_REG_X0,v&((1<<64)-1))
    def w64(s,a,v): s.u.mem_write(a,struct.pack('<Q',v&((1<<64)-1)))
    def norm(s,v):
        if STK-0x400000<=v<STK+0x100000: return 'STK'
        if IB<=v<IB+0x2000000:
            for n,a,b in s.secs:
                if a<=v<b:
                    if s.arch=='arm':
                        if v in s.entmap: return ('fn',s.entmap[v])
                        return ('img',SECMAP.get(n,n),v-a)
                    if n=='.text' and (v-IB) in s.fnrvas: return ('fn',v-IB)
                    return ('img',n,v-a)
            return ('img?',v-IB)
        return v
    def on_code(s,u,addr,size,ud):
        name=s.stubname.get(addr)
        if not name: return
        a=s.args(); r=0
        if name=='ExAllocatePoolWithTag': r=s.alloc(a[1])
        elif name=='ExAllocatePool2': r=s.alloc(a[1])
        elif name=='NdisAllocateMemoryWithTag': p=s.alloc(a[1]); s.w64(a[0],p); r=0
        elif name=='NdisAllocateMemoryWithTagPriority': r=s.alloc(a[1])
        elif name=='KeQueryPerformanceCounter':
            if a[0]: s.w64(a[0],10000000)
            r=123456789
        elif name=='WdfVersionBind':
            bi=a[2]; cnt=struct.unpack('<I',bytes(s.u.mem_read(bi+0x20,4)))[0] if False else None
            # WDF_BIND_INFO: Size(4) pad(4) Component(8) Version{Major,Minor,Build}(12) FuncCount(4) FuncTable(8) Module(8)
            fc=struct.unpack('<I',bytes(s.u.mem_read(bi+0x1c,4)))[0]; ft=struct.unpack('<Q',bytes(s.u.mem_read(bi+0x20,8)))[0]
            for i in range(fc): s.w64(ft+8*i,WDFST+i*16); s.u.mem_write(WDFST+i*16,s.wdf_stub)
            s.bindinfo=(ft,fc)
            if a[3]: s.w64(a[3],s.alloc(0x100))
            r=0
        elif name=='MmGetSystemRoutineAddress':
            ln=struct.unpack('<H',bytes(s.u.mem_read(a[0],2)))[0]; bp=struct.unpack('<Q',bytes(s.u.mem_read(a[0]+8,8)))[0]
            nm=bytes(s.u.mem_read(bp,ln)).decode('utf-16le','ignore')
            if nm not in s.stubaddr:
                k=len(s.stubaddr); ad=STUBS+0x10000+k*16; s.stubaddr[nm]=ad; s.stubname[ad]=nm; s.u.mem_write(ad,s.wdf_stub)
            r=s.stubaddr[nm]
        elif name in('ZwOpenKey','ZwQueryValueKey','NdisOpenConfigurationEx','NdisReadConfiguration','ZwCreateFile'): r=0xC0000034
        else: r=0
        s.trace.append((name,tuple(s.norm(x) for x in a)))
        s.setret(r)
    def on_wdf(s,u,addr,size,ud):
        i=(addr-WDFST)//16
        a=s.args(); s.trace.append(('WdfFn_%d'%i,tuple(s.norm(x) for x in a[1:]))); s.setret(0)
    def run(s,ep):
        u=s.u
        off=0x1405f4700-0x1405e2000
        base=[a for n,a,b in s.secs if n in('.data','.gdata')][0]
        u.mem_write(base+off,struct.pack('<Q',0x00001234abcd5678))
        dobj=s.alloc(0x200); reg=s.alloc(0x40); buf=s.alloc(0x100)
        u.mem_write(reg,struct.pack('<HHI',24,26,0)+struct.pack('<Q',buf)); u.mem_write(buf,'\\Registry\\Machine\\Test'.encode('utf-16le'))
        err=None
        try:
            if s.arch=='x64':
                sp=STK-0x1000; u.mem_write(sp-8,struct.pack('<Q',RET))
                u.reg_write(UC_X86_REG_RSP,sp-8); u.reg_write(UC_X86_REG_RCX,dobj); u.reg_write(UC_X86_REG_RDX,reg)
                u.emu_start(IB+ep,RET,count=s.maxn)
                s.retval=u.reg_read(UC_X86_REG_RAX)
            else:
                u.reg_write(UC_ARM64_REG_SP,STK-0x1000); u.reg_write(UC_ARM64_REG_X30,RET); u.reg_write(UC_ARM64_REG_X0,dobj); u.reg_write(UC_ARM64_REG_X1,reg)
                u.emu_start(ep,RET,count=s.maxn); s.retval=u.reg_read(UC_ARM64_REG_X0)
        except UcError as e:
            err=str(e)
            pc=u.reg_read(UC_X86_REG_RIP) if s.arch=='x64' else u.reg_read(UC_ARM64_REG_PC); s.errpc=pc
        s.err=err
if __name__=='__main__':
    entmap=load_map('build/drv.map')
    x=Env('rtwlanu.sys','x64'); 
    # function-start RVAs for normalising x64 code pointers
    import xlat
    x.fnrvas=set(xlat.pdm.keys()) if hasattr(xlat,'pdm') else {s for s,e,u in xlat.funcs}
    x.run(0x6ecd0)
    a=Env('build/rtwlanu_arm64.sys','arm',entmap,maxn=20000000); a.fnrvas=set()
    import re as _re
    epva=[int(m.group(1),16) for l in open('build/drv.map') for m in [_re.match(r'\s+0001:[0-9a-f]+\s+ent_F6ecd0\s+([0-9a-f]+)',l)] if m][0]
    a.run(epva)
    print('x64 : err=%s retval=%s calls=%d'%(x.err,hex(getattr(x,'retval',0)),len(x.trace)))
    print('arm : err=%s retval=%s calls=%d'%(a.err,hex(getattr(a,'retval',0)),len(a.trace)))
    n=min(len(x.trace),len(a.trace)); bad=None
    for k in range(n):
        if (x.trace[k][0],x.trace[k][1][:1])!=(a.trace[k][0],a.trace[k][1][:1]): bad=k; break
    print('first divergence index:',bad)
    if bad is not None:
        for k in range(max(0,bad-3),min(n,bad+3)): print(k,'X',x.trace[k]); print(k,'A',a.trace[k])
    else: print('traces identical over',n,'calls')
    print('x64 names',[t[0] for t in x.trace]); print('arm names',[t[0] for t in a.trace])
    print('x64 last calls',[t[0] for t in x.trace[-5:]],'pc',hex(getattr(x,'errpc',0)))
    print('arm last calls',[t[0] for t in a.trace[-5:]],'pc',hex(getattr(a,'errpc',0)))
