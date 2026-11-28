# xlat: static x64 -> ARM64 driver translation (research PoC)

Offline translator that turns an x64 Windows kernel driver (.sys) into ARM64 code.
Goal: reuse vendor x64 drivers on Windows ARM64 without rewriting them.

Input (NOT in repo, vendor binary): `rtwlanu.sys` placed next to the scripts.

- `an.py`   imports / KMDF version / WDI check
- `mix.py`  instruction mix, EH, atomics, privileged-instruction census
- `xlat.py` translator (registers x0-x15 = guest regs, x16-x18 scratch, x4 = rsp), writes poc.s
- `abi.py`  ABI bridge generator: guest(x64 conv)->native thunk (8 reg args + 8 stack args, saves guest nonvolatiles incl xmm6-15), native->guest entry stubs, indirect-call dispatcher. x18 is never used (Windows reserves it).
- `abi_test.py` Unicorn tests of both directions (9 args, callee-saved preserved)
- `difftest.py` differential test: original x64 vs translated ARM64 in Unicorn (random inputs, compares regs+memory)

Run: `python3 xlat.py && clang -target aarch64-linux-gnu -c poc.s -o poc.o && python3 difftest.py`

Status: P2-P4 done in PoC form. 11477/11531 functions translate; build.py produces a linkable ARM64 PE (lld-link, imports/relocs/load-config/security cookie ok). emu_trace.py runs DriverEntry of the original x64 .sys and the translated ARM64 .sys against identical mocks: 21/21 import calls and return value identical. Next: P5 hardware load on the Pi (needs INF + test signing).
Roadmap: P2 full instruction coverage, P3 ABI thunks (imports, WDF table, callbacks), P4 ARM64 PE builder + SEH,
P5 hardware load on Pi, P6 hardening/CI, P7 second driver.

- `build.py` / `make.sh`  translate everything, emit data sections + relocations as symbols, import libs, load config; link with lld-link
- `emu_trace.py` differential DriverEntry run (x64 vs ARM64) in Unicorn
