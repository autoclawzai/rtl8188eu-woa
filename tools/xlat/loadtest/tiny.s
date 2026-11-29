	.text
	.globl DriverEntry
DriverEntry:
	movz w0, #1
	movk w0, #0xC000, lsl #16
	ret
	.section .rdata,"dr"
	.balign 8
ptr:	.xword DriverEntry
