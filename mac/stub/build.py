#!/usr/bin/env python3
"""Build the universal starter: python3 mac/stub/build.py  (needs `pip install ziglang`)."""
import os, struct, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
slices = []
for target, cputype, sub in (("x86_64-macos.11.0", 0x01000007, 3), ("aarch64-macos.11.0", 0x0100000C, 0)):
    out = os.path.join(HERE, f"stub-{target.split('-')[0]}")
    subprocess.check_call([sys.executable, "-m", "ziglang", "cc", "-target", target, "-O2", "-o", out,
                           os.path.join(HERE, "stub.c")])
    slices.append((cputype, sub, open(out, "rb").read()))
    os.remove(out)
# fat (universal) file: header, then each slice aligned to 16 KB
align = 14
offset = 1 << align
header = struct.pack(">II", 0xCAFEBABE, len(slices))
body, entries = b"", b""
for cputype, sub, data in slices:
    pad = (-offset) % (1 << align)
    offset += pad
    body += b"\0" * pad if body or pad else b""
    entries += struct.pack(">IIIII", cputype, sub, offset, len(data), align)
    body += data
    offset += len(data)
first = 1 << align
blob = header + entries
blob += b"\0" * (first - len(blob)) + body
out = os.path.join(HERE, "Reel Studio")
open(out, "wb").write(blob)
os.chmod(out, 0o755)
print("built", out, len(blob), "bytes")
