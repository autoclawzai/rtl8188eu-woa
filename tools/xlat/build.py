"""Build an ARM64 PE (.sys) from the x64 driver: translate code, re-emit data with relocations -> symbols, link via lld-link."""
import sys,os,re,struct,subprocess,collections,bisect
sys.path.insert(0,'.')
import xlat, abi
from xlat import *
OUT=os.environ.get('OUT','build'); os.makedirs(OUT,exist_ok=True)
EP=pe.OPTIONAL_HEADER.AddressOfEntryPoint
# ---- discovery over all code sections
PD=sorted((s,e) for s,e,u in funcs); pdm={s:e for s,e,u in funcs}
secs=[(a-IB,b-IB) for a,b in CODE]
def sec_end(rva):
    for a,b in secs:
        if a<=rva<b: return b
starts=set(pdm)
for s0,e0 in PD:
    for i in md.disasm(bytes(d[s0:e0]),IB+s0):
        if i.mnemonic in('call','jmp') and i.operands and i.operands[0].type==X86_OP_IMM:
            t=i.operands[0].imm
            if t in FSTART and xlat._free(PD,t-IB): starts.add(t-IB)
ss=sorted(starts); ext={}
for k,a0 in enumerate(ss):
    nxt=min(ss[k+1] if k+1<len(ss) else 1<<62, sec_end(a0) or 1<<62)
    if a0 in pdm: e1=pdm[a0]
    else:
        e1=a0
        for q in md.disasm(bytes(d[a0:nxt]),IB+a0):
            if q.mnemonic=='int3': break
            e1=q.address-IB+q.size
    ext[a0]=e1
ENTRY.update(IB+a for a in ext)
print('functions',len(ext),flush=True)
# ---- translate
res={}; fail=collections.Counter(); failed=set()
for a0,e1 in ext.items():
    if e1-a0<1: continue
    try: res[a0]=translate(a0,e1)
    except Unsup as x: fail[str(x)[:40]]+=1; failed.add(a0)
    except Exception as x: fail['ERR '+type(x).__name__]+=1; failed.add(a0)
print('translated',len(res),'failed',len(failed),fail.most_common(60),flush=True)
if os.environ.get('STOP'): sys.exit(0)
# ---- data relocs
relocs=[]
for b in pe.DIRECTORY_ENTRY_BASERELOC:
    for e in b.entries:
        if e.type==10: relocs.append(e.rva)
relocs=sorted(set(relocs))
need_ent=set(ENTRYUSED); need_ent.add(EP)
unsup_reloc=0
def sec_of(va):
    for nm,a0,sz0 in DATASEC:
        if a0<=va<a0+sz0: return nm,a0
    return None
dat=[]  # asm lines
for nm,a0,sz0 in DATASEC:
    rva0=a0-IB; raw=bytes(d[rva0:rva0+sz0]); open(f'{OUT}/sec_{nm}.bin','wb').write(raw)
    sites=[r for r in relocs if rva0<=r<rva0+sz0]
    dat.append(f'.section .g{nm},"{"dw" if nm=="data" else "dr"}"\n.balign 4096\n.globl G_{nm}\nG_{nm}:')
    CH=0x10000
    def emit_gap(p,q):
        while p<q:
            if p%CH==0: dat.append(f'.globl G_{nm}_{p//CH}\nG_{nm}_{p//CH}:')
            e=min(q,(p//CH+1)*CH)
            dat.append(f'.incbin "sec_{nm}.bin", {p}, {e-p}'); p=e
    def mark(p):
        if p%CH==0: dat.append(f'.globl G_{nm}_{p//CH}\nG_{nm}_{p//CH}:')
    pos=0
    for r in sites:
        off=r-rva0
        if off<pos: continue
        emit_gap(pos,off)
        mark(off)
        va=struct.unpack_from('<Q',raw,off)[0]
        so=sec_of(va)
        if va in FSTART and (va-IB) in ext: need_ent.add(va-IB); dat.append(f'.quad ent_F{va-IB:x}')
        elif so: dat.append(f'.quad G_{so[0]}+{va-so[1]}')
        else:
            dat.append('.quad 0'); unsup_reloc+=1
        pos=off+8
    emit_gap(pos,sz0)
print('data relocs',len(relocs),'unsupported reloc targets',unsup_reloc,flush=True)
# ---- imports
imports=[]  # (key,realname,dll)
seen=set()
for dd in pe.DIRECTORY_ENTRY_IMPORT:
    for ii in dd.imports:
        if not ii.name: continue
        key=dd.dll.decode().split('.')[0].lower()+'_'+ii.name.decode()
        if key in seen: continue
        seen.add(key); imports.append((key,ii.name.decode(),dd.dll.decode()))
bydll=collections.defaultdict(list)
for k,n,dll in imports: bydll[dll].append(n)
bydll['ntoskrnl.exe']=list(dict.fromkeys(bydll['ntoskrnl.exe']+['KeGetCurrentIrql','KeGetCurrentThread']))
libs=[]
for dll,names in bydll.items():
    stem=dll.replace('.','_')
    open(f'{OUT}/{stem}.def','w').write('LIBRARY %s\nEXPORTS\n'%dll+'\n'.join('  '+n for n in dict.fromkeys(names))+'\n')
    subprocess.run(['llvm-dlltool','-m','arm64','-d',f'{OUT}/{stem}.def','-l',f'{OUT}/{stem}.lib'],check=True); libs.append(f'{OUT}/{stem}.lib')
# ---- rt
rt=[abi.THUNK.replace('.text\n','',1)]
for key,n,dll in imports:
    rt.append(f'.balign 4\nimp_{key}:\n    adrp x17, __imp_{n}\n    ldr x17, [x17, :lo12:__imp_{n}]\n    b thunk_common\n')
rt.append('.balign 4\nrt_get_thread:\n    adrp x17, __imp_KeGetCurrentThread\n    ldr x17, [x17, :lo12:__imp_KeGetCurrentThread]\n    b thunk_common\n')
rt.append('.balign 4\nrt_read_cr8:\n    adrp x17, __imp_KeGetCurrentIrql\n    ldr x17, [x17, :lo12:__imp_KeGetCurrentIrql]\n    b thunk_common\n')
for r in sorted(need_ent): rt.append(abi.entry_stub(r).replace('    adr x16, ent_ret_','    adr x16, ent_ret_'))
# ---- load config (kernel loader writes a random security cookie here)
_sc=pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie
_so=sec_of(_sc); assert _so and _so[0]=='data'
rt.append('.section .rdata,"dr"\n.balign 8\n.globl _load_config_used\n_load_config_used:\n .long 96\n .space 84\n .quad G_data+%d\n.text'%(_sc-_so[1]))
print('security cookie at data+%#x'%(_sc-_so[1]),flush=True)
# ---- assemble file
with open(f'{OUT}/drv.s','w') as f:
    f.write('.text\n')
    for a0,ls in res.items():
        f.write('F%x:\n'%a0); f.write('\n'.join(ls)+'\n')
    f.write('\n'.join(rt)+'\n')
    f.write('\n'.join(dat)+'\n')
# trap stubs for referenced-but-undefined code symbols
txt=open(f'{OUT}/drv.s').read()
defined=set(re.findall(r'^([A-Za-z_][A-Za-z0-9_$.]*):',txt,re.M))
refd=set(re.findall(r'\b(F[0-9a-f]{3,8}|L1[0-9a-f]{8}|imp_[A-Za-z0-9_]+|__indirect_x17|rt_[a-z0-9_]+)\b',txt))
und=sorted(x for x in refd if x not in defined)
print('undefined symbols -> trap stubs:',len(und),und[:8],flush=True)
with open(f'{OUT}/drv.s','a') as f:
    f.write('.text\n'); 
    for u in und: f.write(('%s:\n    mov x0, #0\n    ldr x16, [x4], #8\n    br x16\n' if u.startswith('F') else '%s:\n    brk #0xf000\n')%u)
print('wrote',os.path.getsize(f'{OUT}/drv.s')//1024//1024,'MB asm',flush=True)
open(f'{OUT}/drv.s','a').write('\n.globl ent_F%x\n'%EP)
open(f'{OUT}/libs.txt','w').write(' '.join(libs)); open(f'{OUT}/ep.txt','w').write('ent_F%x'%EP)
