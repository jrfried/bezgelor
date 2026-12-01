#!/usr/bin/env python3
"""Write a tiny Windows program that starts a program with an exact command line.

    mkstart.py OUT.exe PROGRAM COMMAND_LINE [WORKING_DIR]

The program calls CreateProcessW(PROGRAM, COMMAND_LINE, ...) and waits for it.  The command line is
passed exactly as given, WITHOUT the program name in front.  WildStar64.exe needs that: it reads the
first word of its command line as "/auth" (the retail launcher starts it that way), and any other
first word makes it start the 32-bit launcher instead.  Windows' own `start` and Wine's `start`
always put the program name first, so neither can do it.

No compiler is needed; the program is assembled by hand (about 100 bytes of code, x86-64, imports
only CreateProcessW, WaitForSingleObject and ExitProcess from KERNEL32.dll).
"""
import struct
import sys

if len(sys.argv) not in (4, 5):
    sys.exit(__doc__)
out, program, cmdline = sys.argv[1:4]
# the working folder of the started program; default: the folder the program is in (the retail
# launcher started WildStar64.exe from Client64, and the client finds its files relative to it)
workdir = sys.argv[4] if len(sys.argv) == 5 else program.rsplit("\\", 1)[0]

SEC_RVA, SEC_SIZE, FILE_ALIGN = 0x1000, 0x1000, 0x200
O_IMPORT, O_ILT, O_IAT, O_NAMES = 0x100, 0x140, 0x170, 0x1A0
O_ENV1, O_ENV2 = 0xF00, 0xF40
O_APP, O_CMD, O_SI, O_PI, O_DIR = 0x200, 0x400, 0xC00, 0xC80, 0xD00
APP_MAX, CMD_MAX, DIR_MAX = 0x200, 0x800, 0x200

sec = bytearray(SEC_SIZE)


def put(off, data):
    sec[off:off + len(data)] = data


def wide(s, limit):
    b = s.encode("utf-16le") + b"\0\0"
    if len(b) > limit:
        sys.exit("string too long: " + s[:40])
    return b


put(O_APP, wide(program, APP_MAX))
put(O_CMD, wide(cmdline, CMD_MAX))
put(O_DIR, wide(workdir, DIR_MAX))
# Proton sets these Steam variables; the client does not need them, so the starter removes them before
# starting it (harmless; they turned out not to be what sends the client to the patcher).
put(O_ENV1, wide("SteamGameId", 0x40))
put(O_ENV2, wide("SteamAppId", 0x40))
put(O_SI, struct.pack("<I", 0x68))

# imports: hint/name entries then the DLL name
names = [b"CreateProcessW", b"WaitForSingleObject", b"ExitProcess", b"SetEnvironmentVariableW"]
pos = O_NAMES
hn = []
for n in names:
    put(pos, struct.pack("<H", 0) + n + b"\0")
    hn.append(SEC_RVA + pos)
    pos += (2 + len(n) + 1 + 1) & ~1
dll_off = pos
assert dll_off + 13 <= O_APP
put(dll_off, b"KERNEL32.dll\0")
for i, rva in enumerate(hn):
    put(O_ILT + 8 * i, struct.pack("<Q", rva))
    put(O_IAT + 8 * i, struct.pack("<Q", rva))
put(O_IMPORT, struct.pack("<IIIII", SEC_RVA + O_ILT, 0, 0, SEC_RVA + dll_off, SEC_RVA + O_IAT))

code = bytearray()


def emit(b):
    code.extend(b)


def rel(target):
    # rip-relative displacement from the end of the 4-byte field being written
    return struct.pack("<i", target - (len(code) + 4))


emit(b"\x48\x83\xEC\x58")                       # sub rsp,0x58
for env in (O_ENV1, O_ENV2):
    emit(b"\x48\x8D\x0D"); emit(rel(env))      # lea rcx,[name]
    emit(b"\x31\xD2")                           # xor edx,edx  (NULL: remove the variable)
    emit(b"\xFF\x15"); emit(rel(O_IAT + 24))   # call [SetEnvironmentVariableW]
emit(b"\x48\x8D\x0D"); emit(rel(O_APP))         # lea rcx,[app]
emit(b"\x48\x8D\x15"); emit(rel(O_CMD))         # lea rdx,[cmd]
emit(b"\x45\x31\xC0")                           # xor r8d,r8d
emit(b"\x45\x31\xC9")                           # xor r9d,r9d
for off in (0x20, 0x28, 0x30, 0x38):
    emit(b"\x48\x83\x64\x24" + bytes([off, 0])) # and qword [rsp+off],0
emit(b"\x48\x8D\x05"); emit(rel(O_DIR))         # lea rax,[dir]
emit(b"\x48\x89\x44\x24\x38")                   # mov [rsp+0x38],rax  (lpCurrentDirectory)
emit(b"\x48\x8D\x05"); emit(rel(O_SI))          # lea rax,[si]
emit(b"\x48\x89\x44\x24\x40")                   # mov [rsp+0x40],rax
emit(b"\x48\x8D\x05"); emit(rel(O_PI))          # lea rax,[pi]
emit(b"\x48\x89\x44\x24\x48")                   # mov [rsp+0x48],rax
emit(b"\xFF\x15"); emit(rel(O_IAT + 0))         # call [CreateProcessW]
emit(b"\x48\x8B\x0D"); emit(rel(O_PI))          # mov rcx,[pi.hProcess]
emit(b"\xBA\xFF\xFF\xFF\xFF")                   # mov edx,-1
emit(b"\xFF\x15"); emit(rel(O_IAT + 8))         # call [WaitForSingleObject]
emit(b"\x31\xC9")                               # xor ecx,ecx
emit(b"\xFF\x15"); emit(rel(O_IAT + 16))        # call [ExitProcess]
assert len(code) < 0x100
put(0, bytes(code))

# PE headers
dos = bytearray(0x40)
dos[0:2] = b"MZ"
struct.pack_into("<I", dos, 0x3C, 0x40)
coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 0xF0, 0x0022)
opt = struct.pack(
    "<HBBIIIIIQIIHHHHHHIIIIHHQQQQII",
    0x20B, 14, 0, 0x200, 0x200, 0, SEC_RVA, SEC_RVA,
    0x140000000, 0x1000, FILE_ALIGN, 6, 0, 0, 0, 6, 0,
    0, SEC_RVA + SEC_SIZE, 0x200, 0, 3, 0x8160,
    0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
dirs = bytearray(16 * 8)
struct.pack_into("<II", dirs, 8, SEC_RVA + O_IMPORT, 40)       # import table
struct.pack_into("<II", dirs, 12 * 8, SEC_RVA + O_IAT, 8 * len(names))  # IAT
section = struct.pack("<8sIIIIIIHHI", b".text", SEC_SIZE, SEC_RVA, SEC_SIZE, 0x200, 0, 0, 0, 0, 0xE0000060)
hdr = bytes(dos) + b"PE\0\0" + coff + opt + bytes(dirs) + section
hdr = hdr.ljust(0x200, b"\0")
with open(out, "wb") as f:
    f.write(hdr + bytes(sec))
