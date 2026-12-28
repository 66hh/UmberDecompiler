# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

import json, struct, sys


# Decode byte at absolute linear-memory address p:
# D(p) = mem[p] ^ (imul32((p ^ 0xE3EAD169) >>> 0, 0xBEADC899) >>> 24)
def mask_byte(p):
    v = ((p ^ 0xE3EAD169) & 0xFFFFFFFF) * 0xBEADC899 & 0xFFFFFFFF
    return (v >> 24) & 0xFF

def s16(v):
    return v - 0x10000 if v >= 0x8000 else v

INVALID_OPS = {5, 13, 18, 24, 34, 35, 40, 43, 46, 47, 53, 67, 74, 82, 86, 88, 92}

# Declarative opcode spec:
# key -> (mnemonic, kind, fmt_fn)  where fmt_fn(opcode, b) receives list of position-decoded operand bytes b[0..nb-1]
# kind: 'next' (fallthrough pc+1+nb), 'jmp', 'jcc', 'call', 'ret', 'throw', 'trap', 'sys'
# Each entry returns (text, info_dict) where info_dict may include 'target' etc.

def u16le(b): return b[0] | (b[1] << 8)
def u16be(b): return (b[0] << 8) | b[1]

def make_specs():
    S = {}
    def add(ops, nb, mnem, kind='next', fn=None):
        for o in (ops if isinstance(ops, (list, tuple, set)) else [ops]):
            S[o] = (nb, mnem, kind, fn)
    add(INVALID_OPS, 0, 'INVALID', 'trap')
    # Note: nb values verified from handler byte-template counts and will be checked against dynamic trace

    # Stack / constants
    add(41, 0, 'PUSH_UNDEF', 'next', lambda b: 'UNDEF')
    add(31, 0, 'PUSH_NULL', 'next', lambda b: 'NULL')
    add(38, 0, 'PUSH_NULL', 'next', lambda b: 'NULL')
    add(14, 0, 'PUSH_FALSE', 'next', lambda b: 'FALSE')
    add(66, 0, 'PUSH_FALSE', 'next', lambda b: 'FALSE')
    add(44, 0, 'PUSH_TRUE', 'next', lambda b: 'TRUE')
    add(57, 2, 'PUSH_I16', 'next', lambda b: str(s16(u16be(b) ^ 5031)))
    add(84, 2, 'PUSH_I16', 'next', lambda b: str(s16(u16be(b) ^ 57732)))
    add(59, 8, 'PUSH_F64', 'next', None)  # custom below

    # Globals / locals / env
    add(54, 1, 'GET_LOCAL', 'next', lambda b: f'slot[{b[0]^142}]')         # ctx + idx*8
    add(85, 1, 'SET_LOCAL', 'next', lambda b: f'slot[{b[0]^114}]')         # pops T0 into slot
    add(11, 2, 'GET_GLOBAL', 'next', lambda b: f'g[{u16le(b)^59691}]')     # table at 415640
    add(93, 2, 'SET_GLOBAL', 'next', lambda b: f'g[{u16le(b)^16548}]')

    # Stack manipulation
    add(6, 0, 'POP', 'next')
    add(64, 0, 'DUP', 'next')
    add(39, 0, 'DUP2', 'next')
    add(73, 0, 'DUP2', 'next')
    add(42, 0, 'SWAP', 'next')
    add(81, 0, 'SWAP', 'next')

    # Arithmetic & bitwise
    add(51, 0, 'ADD', 'next')          # numeric add or string concat
    add(52, 0, 'SUB', 'next')
    add(23, 0, 'MUL', 'next')
    add(70, 0, 'MUL', 'next')
    add(61, 0, 'DIV', 'next')
    add(32, 0, 'MOD', 'next')
    add(0, 0, 'BAND', 'next')
    add(80, 0, 'BOR', 'next')
    add(65, 0, 'BXOR', 'next')
    add(7, 0, 'SHR', 'next')           # signed shr
    add(55, 0, 'USHR', 'next')         # unsigned shr >>>
    add(30, 0, 'NEG', 'next')          # f64.neg
    add(21, 0, 'TO_NUM', 'next')       # to_f64

    # Comparison / logic
    add(3, 0, 'GT', 'next')            # cmp == 1
    add(76, 0, 'LT', 'next')           # cmp == -1
    add(27, 0, 'LE', 'next')           # cmp <s 1
    add(56, 0, 'GE', 'next')           # cmp <u 2
    add(77, 0, 'GE', 'next')           # cmp <u 2
    add(16, 0, 'EQ', 'next')           # f75 loose_eq? (checked value equality / string eq)
    add(49, 0, 'NOT', 'next')
    add(89, 0, 'IN', 'next')           # f31 -> 'in' operator semantics
    add(1, 0, 'TO_ARRAY', 'next')          # func 3: spread iterable/string (code-point aware) to VM array
    add(9, 0, 'TYPEOF', 'next')        # func 44 -> typeof string
    add(72, 0, 'TO_STR', 'next')           # func 96 -> JS ToString

    # Strings & properties / indexing
    add(10, 2, 'PUSH_STR', 'next', None)
    add(12, 2, 'PUSH_STR', 'next', None)
    add(60, 2, 'GET_PROP', 'next', None)   # key = str_const
    add(62, 2, 'SET_PROP', 'next', None)   # key = str_const
    add(2, 0, 'INDEX_GET', 'next')         # f137(obj, key)
    add(4, 0, 'INDEX_SET', 'call')         # f133(obj, key, val), leaves val on stack (setters may invoke VM)
    add(33, 0, 'ARRAY_PUSH', 'next')       # f79 single append
    add(50, 0, 'ARRAY_SPREAD_PUSH', 'call')# f136: append all iterable elements to array
    add(15, 0, 'SPREAD_OBJ', 'call')       # f108: copy source props into target (Object.assign-like)

    # Closures, arrays, objects, calls
    add(36, 1, 'NEW_ARRAY_EMPTY', 'next', lambda b: f'cap={b[0]^118}')
    add(20, 1, 'BUILD_ARRAY', 'next', lambda b: f'n={b[0]^215}')
    add(78, 1, 'BUILD_ARRAY', 'next', lambda b: f'n={b[0]^127}')
    add(17, 1, 'PUSH_FUNC', 'next', lambda b: f'f{b[0]^215}')   # closure obj with funcIdx=b0^215, flag+36=1
    add(69, 3, 'MAKE_CLOSURE', 'next', None)
    add(22, 3, 'ENV_ALLOC_22', 'next', lambda b: f'{b[0]^213}, {b[1]^213}, {b[2]^213}')
    add(91, 3, 'ENV_ALLOC_91', 'next', lambda b: f'{b[0]^65}, {b[1]^65}, {b[2]^65}')
    add(37, 3, 'UPVALUE_SET', 'next', lambda b: f'{b[0]^141}, {b[1]^141}, {b[2]^141}')
    add(48, 3, 'UPVALUE_GET', 'next', lambda b: f'{b[0]^126}, {b[1]^126}, {b[2]^126}')
    add(8, 1, 'CALL', 'call', lambda b: f'argc={b[0]^118}')
    add(25, 1, 'CALL', 'call', lambda b: f'argc={b[0]^48}')
    add(28, 1, 'NEW', 'call', lambda b: f'argc={b[0]^218}')
    add(87, 1, 'NEW', 'call', lambda b: f'argc={b[0]^243}')
    add(45, 2, 'CALL_BUILTIN', 'call', lambda b: f'tab[{b[0]^183}], argc={b[1]^183}')
    add(90, 3, 'CALL_METHOD', 'call', None)  # str idx BE ^19551, argc = b2^95
    add(58, 0, 'SET_INDEX_KEY', 'next')      # obj[key]=val with stack key -> set_prop(T2, str(T1), T0), net -2 slots

    # Jumps & exceptions & returns
    add(29, 2, 'JMP', 'jmp', None)
    add(19, 2, 'JMP_IF_NOT_UNDEF', 'jcc', None)
    add(63, 2, 'JMP_IF_TRUE', 'jcc', None)
    add(71, 2, 'JMP_IF_FALSE', 'jcc', None)
    add(68, 2, 'JMP_IF_NULLISH', 'jcc', None)
    add(79, 2, 'SET_TRY', 'try', None)
    add(26, 4, 'FOR_ITER', 'jcc', None)
    add(75, 0, 'RETURN', 'ret')
    add(83, 0, 'RETURN', 'ret')
    add(94, 0, 'THROW', 'throw')

    return S

SPECS = make_specs()

def decode(mem, pc, const_strings=None):
    # pc = absolute linear memory address of opcode byte. Returns dict.
    m = memoryview(mem)
    op = m[pc] ^ mask_byte(pc)
    if op not in SPECS:
        return {'pc': pc, 'op': op, 'mnem': 'INVALID_OR_DATA', 'nb': 0, 'size': 1, 'text': f'INVALID_{op}', 'kind': 'trap'}
    nb, mnem, kind, fn = SPECS[op]
    b = [m[pc + 1 + k] ^ mask_byte(pc + 1 + k) for k in range(nb)]
    info = {'pc': pc, 'op': op, 'mnem': mnem, 'nb': nb, 'size': 1 + nb, 'kind': kind, 'b': b}
    fall = pc + 1 + nb
    pc_base = pc + 1  # handler-entry local 2 = instruction address + 1

    if op in (10,):
        idx = u16le(b) ^ 10614
        s = const_strings[idx] if const_strings and 0 <= idx < len(const_strings) else None
        info['text'] = f'PUSH_STR str#{idx} {json.dumps(s, ensure_ascii=False) if s is not None else ""}'
        info['strIdx'] = idx
    elif op in (12,):
        idx = u16be(b) ^ 44729
        s = const_strings[idx] if const_strings and 0 <= idx < len(const_strings) else None
        info['text'] = f'PUSH_STR str#{idx} {json.dumps(s, ensure_ascii=False) if s is not None else ""}'
        info['strIdx'] = idx
    elif op == 60:
        idx = u16le(b) ^ 43261
        s = const_strings[idx] if const_strings and 0 <= idx < len(const_strings) else None
        info['text'] = f'GET_PROP {json.dumps(s) if s is not None else idx} (str#{idx})'
        info['strIdx'] = idx
    elif op == 62:
        idx = u16be(b) ^ 58296
        s = const_strings[idx] if const_strings and 0 <= idx < len(const_strings) else None
        info['text'] = f'SET_PROP {json.dumps(s) if s is not None else idx} (str#{idx})'
        info['strIdx'] = idx
    elif op == 59:
        # 8 bytes each XOR salt 213, little-endian 8-byte IEEE754 double? Check packing order in trace verification
        raw = bytes(bk ^ 213 for bk in b)
        val = struct.unpack('<d', raw)[0]
        info['text'] = f'PUSH_F64 {val!r} (raw={raw.hex()})'
        info['f64'] = val
    elif op == 69:
        fidx = u16le(b[:2]) ^ 26
        slot = b[2] ^ 26
        info['text'] = f'MAKE_CLOSURE f{fidx} (envSlot={slot})'
        info['targetFunc'] = fidx
    elif op == 90:
        idx = u16be(b[:2]) ^ 19551
        s = const_strings[idx] if const_strings and 0 <= idx < len(const_strings) else None
        argc = b[2] ^ 95
        info['text'] = f'CALL_METHOD {json.dumps(s) if s is not None else idx} (argc={argc}, str#{idx})'
        info['strIdx'] = idx
    elif op == 29:  # JMP LE salt 43295
        off = s16(u16le(b) ^ 43295)
        tgt = pc_base + off
        info['target'] = tgt
        info['text'] = f'JMP -> {tgt:#x} (off={off})'
    elif op == 19:  # JMP_IF_NOT_UNDEF: LE salt 57666, pops T0, jump if T0 != UNDEF
        off = s16(u16le(b) ^ 57666)
        tgt = pc_base + off
        info['target'] = tgt; info['fall'] = fall
        info['text'] = f'JMP_IF_NOT_UNDEF -> {tgt:#x}'
    elif op == 63:  # JMP_IF_TRUE: LE salt 53731
        off = s16(u16le(b) ^ 53731)
        tgt = pc_base + off
        info['target'] = tgt; info['fall'] = fall
        info['text'] = f'JMP_IF_TRUE -> {tgt:#x}'
    elif op == 71:  # JMP_IF_FALSE: BE salt 31514
        off = s16(u16be(b) ^ 31514)
        tgt = pc_base + off
        info['target'] = tgt; info['fall'] = fall
        info['text'] = f'JMP_IF_FALSE -> {tgt:#x}'
    elif op == 68:  # JMP_IF_NULLISH: BE salt 24154, NO sign extension in WAT (u16 unsigned)
        raw_off = u16be(b) ^ 24154
        # also test signed version in verification
        tgt_unsigned = pc_base + raw_off
        info['target'] = pc_base + s16(raw_off); info['fall'] = fall
        info['raw_u'] = raw_off
        info['text'] = f'JMP_IF_NULLISH -> {tgt_unsigned:#x} (u={raw_off})'
    elif op == 79:  # SET_TRY: BE salt 51561, unsigned off; target stored in ctx+20
        raw_u = u16be(b) ^ 51561
        tgt = pc_base + raw_u if raw_u != 0 else 0
        info['target'] = tgt
        info['text'] = f'SET_TRY handler={tgt:#x} (raw={raw_u})'
    elif op == 26:  # FOR_ITER: slots (b0^14, b1^14), jump offset bytes b2,b3 BE? earlier: (b2<<8 | b3)^9230 -> BE, target base PC_entry+2 (offset relative to after first 2 bytes!)
        s0, s1 = b[0] ^ 14, b[1] ^ 14
        raw_j = (b[2] << 8 | b[3]) ^ 9230
        # From pc_hist: pc + 2 + ((b2<<8|b3)^9230) where pc was entry pc + ... earlier locals[2] string: 'pc + 2 + (...)' with pc=entry PC.
        # So target = pc_base + 2 + raw_j (unsigned or signed - test in trace)
        info['target'] = pc_base + 2 + s16(raw_j)
        info['target_signed'] = info['target']
        info['target_unsigned'] = info['target']
        info['fall'] = fall
        info['kind'] = 'jcc'
        info['text'] = f'FOR_ITER slot[{s0}], idxSlot[{s1}] -> {info["target"]:#x} (rawj={raw_j})'
    else:
        arg = fn(b) if fn else ''
        info['text'] = (mnem + ' ' + arg).strip()
    return info

if __name__ == '__main__':
    pass
