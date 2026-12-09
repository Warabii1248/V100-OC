"""V100 PCIe 32GB (prom-23.bin, 88.00.7E.00.03) から RM `vbios` 上書き用の像を机上で作る。
変えるのは Image 3 の P ステート表の XBAR・SYS 欄と ENTRY0_Q（= XBAR/4）、Image 3 の加算チェックサムの調整バイトだけ。
電圧・VFE・電力・Image 0 には触らない。このスクリプトは像を作るだけで、実機には載せない（載せるのは gpuoc/sr/vbo.sh）。
使い方: python -I build_xbar_payload.py <prom-23.bin> <出力.bin> [XBAR MHz、既定 1597] [VF カーブのオフセット MHz、既定 0] [sec]
オフセット（12-02 13:5x 追加）: GPC の根（VFE 区画 9、比較の式）の next に、空き区画 42 の定数 MHz の式をつなぐ。
正の値 = 同じ電圧でクロックが高い = 同じクロックを低い電圧で回す（xmm2333 tools/apply_vfe_gpc_offset.py の注、
Panchovix nvidia-vbios-vix-editor の gpc_curve_slot / vfe_constant_mhz と同じバイトの形を自前で書いた）。
"""
import hashlib, struct, sys

SRC, OUT = sys.argv[1], sys.argv[2]
MHZ = int(sys.argv[3]) if len(sys.argv) > 3 else 1597
OFS = int(sys.argv[4]) if len(sys.argv) > 4 else 0
assert 0 <= OFS <= 300, 'オフセットは 0..300 MHz に限る'
SEC = len(sys.argv) > 5 and sys.argv[5] == 'sec'   # 16:1x: 性能表 P ステート 3 の従クロックの上限欄（÷4）を GPC MHZ の 95/93/90% に上げる
b = bytearray(open(SRC, 'rb').read())
assert len(b) == 1 << 20 and b[0:2] == b'\x55\xaa', 'VBIOS の 1 MiB の像でない'
# 機種ごとの場所。V100: Image 3（NPDS 0xE0）は 0x32200〜0x40000、調整用の末尾バイト 0x3ffff、最後の像（0x41200、種類 0x70、last 印 0x80、
# 長さ 0x87×512）の末尾 0x52000（scvxzf1 docs/01 §2.1「从 0x55AA 起、到最后一个镜像末尾」）。
# 16:4x: PG500-216（prom-2d.bin、88.00.9C.00.01）も受ける。Image 3 は V100 の +0xA00（0x32c00〜0x41e00、調整バイト 0x41dff）、
# 最後の像は 0x43000 + 0x88×512 = 0x54000 まで。変える欄の元の値と VFE の区画 9・14・42 は V100 と同じバイト（16:4x に確認）
DEV = struct.unpack_from('<H', b, 0x176)[0]
SH, IMG3, FIX, PAYLOAD_END = {0x1db6: (0, (0x32200, 0x40000), 0x3ffff, 0x52000),        # V100 PCIe 32GB
                              0x1df0: (0xA00, (0x32c00, 0x41e00), 0x41dff, 0x54000)}[DEV]  # PG500-216
SEC_FIELDS = {0x32329 + SH: (326, 95), 0x32335 + SH: (320, 93), 0x32341 + SH: (309, 90)}   # XBAR, SYS, NVD/VID (xbar-cap-decode)
VFE_BASE, VFE_SIZE, ROOT, SLOT = 0x32ff4 + SH, 24, 9, 42
XBAR, SYS, Q = 0x32397 + SH, 0x323e9 + SH, 0x32323 + SH
def u16(o): return struct.unpack_from('<H', b, o)[0]
assert u16(XBAR) == 1380 and u16(SYS) == 1380 and u16(Q) == 345, '元の値が想定と違う'
assert sum(b[IMG3[0]:IMG3[1]]) & 0xff == 0
assert all(x == 0xff for x in b[PAYLOAD_END:PAYLOAD_END + 0x1000]), '最後の像の後ろが空きでない'

orig = bytes(b[:PAYLOAD_END])
struct.pack_into('<H', b, XBAR, MHZ)
struct.pack_into('<H', b, SYS, MHZ)
struct.pack_into('<H', b, Q, MHZ // 4)
if SEC:
    for o, (old, pct) in SEC_FIELDS.items():
        assert u16(o) == old, '従クロックの上限欄が想定と違う'
        struct.pack_into('<H', b, o, MHZ * pct // 100 // 4)
if OFS:
    r = VFE_BASE + VFE_SIZE * ROOT; f = VFE_BASE + VFE_SIZE * SLOT
    assert b[r] == 3 and b[r + 23] & 15 == 1 and b[r + 2] == 0xff, 'GPC の根の形が想定と違う'
    assert bytes(b[f:f + VFE_SIZE]) == bytes((0, 0xff, 0xff)) + bytes(21), '区画 42 が空きでない'
    refs = [i for i in range(150) if i != ROOT and SLOT in (b[VFE_BASE + VFE_SIZE * i + 2],) ]
    assert not refs, '区画 42 を指す式がある'
    b[f:f + VFE_SIZE] = bytes((1, b[r + 1], 0xff)) + struct.pack('<5f', OFS, OFS, OFS, 0.0, 0.0) + bytes((1,))
    b[r + 2] = SLOT
b[FIX] = (b[FIX] - (sum(b[IMG3[0]:IMG3[1]]) & 0xff)) & 0xff
p = bytes(b[:PAYLOAD_END])
assert sum(p[IMG3[0]:IMG3[1]]) & 0xff == 0

diff = [i for i in range(PAYLOAD_END) if p[i] != orig[i]]
assert all(IMG3[0] <= i < IMG3[1] for i in diff)
open(OUT, 'wb').write(p)
print(f'device 0x{DEV:04x}, XBAR/SYS {MHZ} MHz, ENTRY0_Q {MHZ // 4}, VF オフセット +{OFS} MHz, 従の上限 {SEC}, 長さ {len(p)} B, 変えたバイト {len(diff)}: ' + ', '.join(f'0x{i:x} {orig[i]:02x}->{p[i]:02x}' for i in diff))
print('sha256', hashlib.sha256(p).hexdigest())
