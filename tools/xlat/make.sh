#!/bin/sh
cd /tmp/claude-0/-home-claude/718e3cfe-0a48-5f8a-8ecf-a60ed05b5b67/scratchpad/p0
echo "step1 $(date +%T)" > make.log
python3 build.py >> make.log 2>&1 || { echo FAIL1 >> make.log; exit 1; }
cd build; rm -f drv.obj
echo "step2 $(date +%T)" >> ../make.log
clang -target aarch64-windows-msvc -c drv.s -o drv.obj >> ../make.log 2>&1 || { echo FAIL2 >> ../make.log; exit 1; }
echo "step3 $(date +%T)" >> ../make.log
EP=$(cat ep.txt); LIBS=$(cat libs.txt | sed 's#build/##g')
lld-link /machine:arm64 /subsystem:native /driver /entry:$EP /nodefaultlib /base:0x140000000 /fixed:no /align:4096 /filealign:4096 /opt:noref /map:drv.map /out:rtwlanu_arm64.sys drv.obj $LIBS >> ../make.log 2>&1 || { echo FAIL3 >> ../make.log; exit 1; }
echo "DONE $(date +%T)" >> ../make.log
