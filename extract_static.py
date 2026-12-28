# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

# Statically decode constant string pool, function bytecode bounds/headers and disassembly from unpacked memory.
# Pure Python (reads mem.bin only, does not execute WASM or inner bytecode).
#
# Usage: python extract_static.py <extract_dir>

import json, os, struct, sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from vm_disasm import decode, mask_byte

sys.stdout.reconfigure(encoding='utf-8')

# Pointer table base in linear memory (after unpack). Entries 0..STRING_COUNT-1 are string byte ranges,
# entries STRING_COUNT..STRING_COUNT+FUNC_COUNT point to the 680 function code buffers (4-byte header + instructions).
PTR_TABLE = 157008
STRING_COUNT = 1398
FUNC_COUNT = 680


def main():
    if len(sys.argv) < 2:
        sys.exit('Usage: python extract_static.py <extract_dir>')
    ext_dir = sys.argv[1]
    mem = open(os.path.join(ext_dir, 'mem.bin'), 'rb').read()
    u32 = lambda off: struct.unpack_from('<I', mem, off)[0]
    dec = lambda p: mem[p] ^ mask_byte(p)

    strings = []
    for idx in range(STRING_COUNT):
        p = u32(PTR_TABLE + idx * 4)
        end = u32(PTR_TABLE + (idx + 1) * 4)
        codes = []
        while p < end:
            b = dec(p)
            p += 1
            if b == 255:
                b1 = dec(p); b2 = dec(p + 1)
                p += 2
                codes.append((b1 | (b2 << 8)) & 0xFFFF)
            else:
                codes.append(b)
        strings.append(''.join(chr(c) for c in codes))

    const_path = os.path.join(ext_dir, 'const_strings.json')
    with open(const_path, 'w', encoding='utf-8') as f:
        json.dump(strings, f, ensure_ascii=True, indent=1)

    funcs_meta = []
    lines = []
    total_instrs = 0
    misaligned = []
    invalid_count = 0
    max_str_idx = 0

    for fi in range(FUNC_COUNT):
        start = u32(PTR_TABLE + (STRING_COUNT + fi) * 4)
        end = u32(PTR_TABLE + (STRING_COUNT + fi + 1) * 4)
        hdr = [dec(start + k) for k in range(4)]
        code_start = start + 4
        funcs_meta.append({'f': fi, 'start': start, 'end': end, 'codeStart': code_start, 'hdr': hdr})

        instrs = []
        targets = set()
        pc = code_start
        while pc < end:
            ins = decode(mem, pc, strings)
            instrs.append(ins)
            if 'target' in ins and isinstance(ins['target'], int) and ins.get('kind') in ('jmp', 'jcc'):
                targets.add(ins['target'])
            if ins.get('strIdx') is not None and ins['strIdx'] > max_str_idx:
                max_str_idx = ins['strIdx']
            if ins['mnem'] == 'INVALID_OR_DATA':
                invalid_count += 1
            pc += ins['size']
        if pc != end:
            misaligned.append((fi, pc, end))
        total_instrs += len(instrs)

        pc_to_idx = {ins['pc']: k for k, ins in enumerate(instrs)}
        lines.append(f"function f{fi}  ; code @0x{code_start:x}, {end - code_start} bytes, {len(instrs)} instrs, header(numParams={hdr[0]}, numSlots={hdr[1]}, reserve={hdr[2]}, flags={hdr[3]})")
        for k, ins in enumerate(instrs):
            lbl = f'L{k:04d}' if ins['pc'] in targets else ''
            txt = ins['text']
            if 'target' in ins and ins.get('kind') in ('jmp', 'jcc') and ins['target'] in pc_to_idx:
                t_idx = pc_to_idx[ins['target']]
                txt = re_label(ins, t_idx)
            if lbl:
                lines.append(f"{lbl:<7} {txt}")
            else:
                lines.append(f"        {txt}")
        lines.append('')

    with open(os.path.join(ext_dir, 'funcs_meta.json'), 'w', encoding='utf-8') as f:
        json.dump(funcs_meta, f, indent=1)
    with open(os.path.join(ext_dir, 'all_functions.asm'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines))

    print(f'Static extraction: strings={len(strings)}, functions={len(funcs_meta)}, instructions={total_instrs}, maxStrIdx={max_str_idx}')
    print(f'Alignment check: misaligned_functions={len(misaligned)}, invalid_opcodes={invalid_count}')
    if misaligned or invalid_count:
        print('MISALIGNED sample:', misaligned[:5])
        sys.exit(1)


def re_label(ins, t_idx):
    # Replace hex target in text with label for readability (simple prefix form)
    mn = ins['mnem']
    if mn == 'JMP':
        return f"JMP -> L{t_idx:04d}"
    if mn == 'FOR_ITER':
        return f"FOR_ITER {ins['text'].split('->')[0].strip()} -> L{t_idx:04d}"
    return f"{mn} -> L{t_idx:04d}"


if __name__ == '__main__':
    main()
