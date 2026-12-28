# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

import json, sys, re, math, os
BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from vm_disasm import decode, u16be, u16le, s16
from qjs_stack_perms import seq_call_method_name, seq_call_with_this, seq_call_builtin, seq_new, seq_array_push, seq_index_set_leave_val, seq_set_index_key_leave_obj, seq_to_array, seq_to_str, perm_between
from closure_env import build_closure_plan

if len(sys.argv) < 3:
    sys.exit('Usage: python translate_to_qjs.py <extract_dir> <manifest_out.json> --decompiler <EvilDecompilerV2_dir>')
EXTRACT_DIR = sys.argv[1]
MANIFEST_OUT = sys.argv[2]
decompiler_dir = os.environ.get('EVIL_DECOMPILER_DIR', '')
if '--decompiler' in sys.argv:
    decompiler_dir = sys.argv[sys.argv.index('--decompiler') + 1]
if not decompiler_dir:
    sys.exit('Missing --decompiler <EvilDecompilerV2_dir> (reads EvilDecompiler.ByteCode/Type/QuickJsOPCodeInfo.cs)')

const_strings = json.load(open(os.path.join(EXTRACT_DIR, 'const_strings.json'), encoding='utf-8'))
BUILTIN_NAMES = json.load(open(os.path.join(BASE, 'builtin_names.json'), encoding='utf-8'))
meta_list = json.load(open(os.path.join(EXTRACT_DIR, 'funcs_meta.json'), encoding='utf-8'))
mem = open(os.path.join(EXTRACT_DIR, 'mem.bin'), 'rb').read()

qjs_info_path = os.path.join(decompiler_dir, 'EvilDecompiler.ByteCode', 'Type', 'QuickJsOPCodeInfo.cs')
qjs_info_src = open(qjs_info_path, encoding='utf-8-sig').read()
QJS_INFO = {}
for m in re.finditer(r'new QuickJsOPCodeInfo\("([^"]+)", (\d+), (-?\d+), (-?\d+),', qjs_info_src):
    QJS_INFO[m.group(1)] = (int(m.group(2)), int(m.group(3)), int(m.group(4)))

def qjs_stack_delta(ins):
    op = ins['op']
    if op == '__label': return 0
    if op == 'copy_data_properties': return 0
    if op == 'array_from': return 1 - ins['argc']
    if op == 'call': return -ins['argc']
    if op == 'call_method': return -(ins['argc'] + 1)
    if op == 'call_constructor': return -(ins['argc'] + 1)
    sz, pop, push = QJS_INFO[op]
    return push - pop

func_orig = {}
for m in meta_list:
    f, pc, end = m['f'], m['codeStart'], m['end']
    instrs = []
    a2i = {}
    while pc < end:
        a2i[pc] = len(instrs)
        instrs.append(decode(mem, pc, const_strings))
        pc += instrs[-1]['size']
    func_orig[f] = (m, instrs, a2i)

plan = build_closure_plan(func_orig)
resolved_uv = plan['resolved_uv']
cv_index = plan['cv_index']

fn_comments = {i: [] for i in range(len(meta_list))}
hex8_re = re.compile(r'^[0-9a-f]{8}$')
for m in meta_list:
    pc, end = m['codeStart'], m['end']
    lst = []
    while pc < end:
        ins = decode(mem, pc, const_strings)
        lst.append(ins)
        pc += ins['size']
    for i, ins in enumerate(lst):
        if ins['mnem'] == 'PUSH_STR' and ins.get('strIdx') is not None:
            s = const_strings[ins['strIdx']]
            if s and hex8_re.match(s):
                for nxt in lst[i+1:i+4]:
                    if nxt['mnem'] == 'MAKE_CLOSURE' and nxt.get('targetFunc') in fn_comments:
                        if s not in fn_comments[nxt['targetFunc']]:
                            fn_comments[nxt['targetFunc']].append(s)

def is_qjs_safe_atom_text(s):
    for ch in s:
        o = ord(ch)
        if (32 <= o <= 0x7e) or o == 10 or o == 13:
            continue
        return False
    return True

def compute_set_index_key_lit_tags(instrs):
    # Simulate last 60 VM stack slots with exact list ops; 'objlit' marks fresh {} literal objects.
    res = {}
    W = 60
    s = ['other'] * W
    for ins in instrs:
        mn, op, b = ins['mnem'], ins['op'], ins['b']
        if mn == 'SET_INDEX_KEY':
            res[ins['pc']] = (s[-3] == 'objlit')
            o, k, v = s[-3], s[-2], s[-1]
            s[-3:] = [o]
        elif mn == 'NEW_ARRAY_EMPTY':
            s.append('objlit')
        elif mn in ('PUSH_UNDEF', 'PUSH_NULL', 'PUSH_FALSE', 'PUSH_TRUE', 'PUSH_I16', 'PUSH_F64', 'PUSH_STR',
                    'GET_GLOBAL', 'GET_LOCAL', 'UPVALUE_GET', 'PUSH_FUNC', 'MAKE_CLOSURE'):
            s.append('other')
        elif mn == 'POP':
            s.pop()
        elif mn == 'DUP':
            s.append(s[-1])
        elif mn == 'DUP2':
            s.extend(s[-2:])
        elif mn == 'SWAP':
            s[-1], s[-2] = s[-2], s[-1]
        elif mn in ('ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'BAND', 'BOR', 'BXOR', 'SHR', 'USHR', 'GT', 'LT', 'LE', 'GE', 'EQ', 'IN'):
            s[-2:] = ['other']
        elif mn in ('NEG', 'TO_NUM', 'TYPEOF', 'NOT', 'TO_STR', 'TO_ARRAY', 'GET_PROP'):
            s[-1:] = ['other']
        elif mn == 'INDEX_GET':
            s[-2:] = ['other']
        elif mn == 'INDEX_SET':
            o, k, v = s[-3], s[-2], s[-1]
            s[-3:] = [v]
        elif mn == 'SET_PROP':
            o, v = s[-2], s[-1]
            s[-2:] = [o]
        elif mn in ('ARRAY_PUSH', 'ARRAY_SPREAD_PUSH', 'SPREAD_OBJ'):
            o, v = s[-2], s[-1]
            s[-2:] = [o]
        elif mn == 'BUILD_ARRAY':
            n = b[0] ^ (215 if op == 20 else 127)
            s[len(s) - n:] = ['other']
        elif mn == 'CALL_METHOD':
            n = b[2] ^ 95
            s[len(s) - (n + 2):] = ['other']
        elif mn == 'CALL_BUILTIN':
            n = b[1] ^ 183
            s[len(s) - n:] = ['other']
        elif mn == 'CALL':
            n = b[0] ^ (118 if op == 8 else 48)
            s[len(s) - (n + (2 if op == 8 else 1)):] = ['other']
        elif mn == 'NEW':
            n = b[0] ^ (218 if op == 28 else 243)
            s[len(s) - (n + 1):] = ['other']
        elif mn in ('JMP_IF_FALSE', 'JMP_IF_TRUE', 'JMP_IF_NOT_UNDEF', 'JMP_IF_NULLISH'):
            s.pop()
        elif mn == 'SET_LOCAL':
            s.pop()
        elif mn in ('RETURN', 'THROW', 'JMP'):
            s = ['other'] * W
        if len(s) > W:
            s = s[len(s) - W:]
        elif len(s) < W:
            s = ['other'] * (W - len(s)) + s
    return res

def translate_func(f):
    m, instrs, a2i = func_orig[f]
    setik_lit = compute_set_index_key_lit_tags(instrs)
    byte0 = m['hdr'][0]
    hasRest = (m['hdr'][3] & 2) != 0
    fixedParams = min(byte0, 15)
    nparams = fixedParams + (1 if hasRest else 0)
    restSlot = 4 + byte0
    numSlots = m['hdr'][1]
    HDRBASE = numSlots + 8
    special_loc_map = {}
    loc_names_f = dict(plan['loc_names'][f])
    special_cursor = [HDRBASE + 150]
    def alloc_sp(key, name=None):
        if key not in special_loc_map:
            special_loc_map[key] = special_cursor[0]
            special_cursor[0] += 1
            if name:
                loc_names_f[str(special_loc_map[key])] = name
        return special_loc_map[key]
    SP_A = alloc_sp(('arrsp', 'A'))
    SP_B = alloc_sp(('arrsp', 'B'))
    has_push_undef = any(ins['mnem'] == 'PUSH_UNDEF' for ins in instrs)
    TMP_UNDEF = alloc_sp(('undef',), 'u_undef') if has_push_undef else None
    assert TMP_UNDEF is None or TMP_UNDEF < HDRBASE + 400

    out_code = []
    label_names_at_pc = {}
    for ins in instrs:
        if 'target' in ins and ins.get('kind') in ('jmp', 'jcc') and ins['target'] in a2i:
            tgt = ins['target']
            label_names_at_pc.setdefault(tgt, [])
            nm = f"L_{tgt}"
            if nm not in label_names_at_pc[tgt]:
                label_names_at_pc[tgt].append(nm)

    nonzero_try = {}
    try_exit_jmp_pcs = set()
    catch_pop_replace = set()
    for idx_i, ins in enumerate(instrs):
        if ins['mnem'] == 'SET_TRY':
            raw_u = u16be(ins['b']) ^ 51561
            if raw_u != 0:
                ht = ins['target']
                nonzero_try[ins['pc']] = ht
                label_names_at_pc.setdefault(ht, [])
                h_lbl = f'L_h_{ht}'
                if h_lbl not in label_names_at_pc[ht]:
                    label_names_at_pc[ht].append(h_lbl)
                for j in range(len(instrs) - 1):
                    if instrs[j + 1]['pc'] == ht and instrs[j]['op'] == 29:
                        try_exit_jmp_pcs.add(instrs[j]['pc'])
                        break
                for j in range(len(instrs)):
                    if instrs[j]['pc'] == ht:
                        k2 = j
                        while k2 < len(instrs) and instrs[k2]['mnem'] == 'SET_TRY':
                            k2 += 1
                        if k2 < len(instrs) and instrs[k2]['op'] == 6:
                            catch_pop_replace.add(instrs[k2]['pc'])
                        break

    # Condition-chain jump-chain lowering: when VM merges a short-circuit value at an internal label
    # that is immediately consumed by a single JMP_IF_FALSE/TRUE, emit direct QJS branch chain to
    # exit / loop-continuation so labels carry no operand-stack survivors and StructurePass sees QJS loops.
    jcnt_vm = {}
    for ins in instrs:
        if 'target' in ins and ins.get('kind') in ('jmp', 'jcc'):
            jcnt_vm[ins['target']] = jcnt_vm.get(ins['target'], 0) + 1
    ht_pcs = set(ins['target'] for ins in instrs if ins['mnem'] == 'SET_TRY')
    chain_emit_at_pc = {}
    chain_skip_pcs = set()
    chain_extra_label_at_pc = {}
    chain_m_pcs = set()
    for idx in range(len(instrs) - 3):
        if instrs[idx]['mnem'] == 'DUP' and instrs[idx+1]['mnem'] in ('JMP_IF_FALSE', 'JMP_IF_TRUE') and instrs[idx+2]['mnem'] == 'POP':
            m_pc = instrs[idx+1]['target']
            pop_pc = instrs[idx+2]['pc']
            if m_pc <= pop_pc or m_pc not in a2i or jcnt_vm.get(m_pc, 0) != 1 or m_pc in ht_pcs:
                continue
            mi = a2i[m_pc]
            j2 = instrs[mi]
            if j2['mnem'] not in ('JMP_IF_FALSE', 'JMP_IF_TRUE') or mi + 1 >= len(instrs):
                continue
            j1_mnem = instrs[idx+1]['mnem']
            qbr1 = 'if_false' if j1_mnem == 'JMP_IF_FALSE' else 'if_true'
            p_dup = instrs[idx]['pc']
            dest_exit = f"L_{j2['target']}"
            next_pc = instrs[mi + 1]['pc']
            dest_next = f"L_{next_pc}"
            target_lbl = dest_exit if j1_mnem == j2['mnem'] else dest_next
            chain_emit_at_pc[p_dup] = [{'op': qbr1, 'label': target_lbl}]
            chain_skip_pcs.update((p_dup, instrs[idx+1]['pc'], pop_pc))
            chain_m_pcs.add(m_pc)
            chain_extra_label_at_pc.setdefault(next_pc, set()).add(dest_next)
            if j1_mnem == j2['mnem']:
                # direct jump to exit: no label needed at internal merge m_pc
                if m_pc in label_names_at_pc and label_names_at_pc[m_pc] == [f'L_{m_pc}']:
                    del label_names_at_pc[m_pc]
            label_names_at_pc.setdefault(next_pc, [])
            if dest_next not in label_names_at_pc[next_pc]:
                label_names_at_pc[next_pc].append(dest_next)

    # Canonical QJS ternary lowering for survivor-default pattern:
    #   i: DUP ; i+1: JMP_IF_NOT_UNDEF target ; i+2: POP ; [i+3 .. target) computes default value
    for_iter_tmp = {}
    ntmp = 0
    for ins in instrs:
        if ins['mnem'] == 'FOR_ITER':
            for_iter_tmp[ins['pc']] = alloc_sp(('forit', ins['pc']), f'it_{ntmp}')
            ntmp += 1
    sp_obj_tmp = {}
    nsp = 0
    for ins in instrs:
        if ins['mnem'] == 'SPREAD_OBJ':
            sp_obj_tmp[ins['pc']] = alloc_sp(('spread', ins['pc']), f'sp_{nsp}')
            nsp += 1
    # Type 2 nullish survivor canonical ternary: DUP; JMP_IF_NULLISH L_else; JMP L_merge; L_else: POP; <default>; L_merge:
    type2_pre_at_pc = {}
    pre_merge_emit_at_pc = {}
    type2_skip_pcs = set()
    type2_merge_pcs = set()
    for idx in range(len(instrs) - 4):
        if (instrs[idx]['mnem'] == 'DUP' and instrs[idx+1]['mnem'] == 'JMP_IF_NULLISH'
                and instrs[idx+2]['mnem'] == 'JMP' and instrs[idx+3]['mnem'] == 'POP'):
            merge_pc = instrs[idx+2]['target']
            else_pc = instrs[idx+1]['target']
            if instrs[idx+3]['pc'] != else_pc or merge_pc <= else_pc or merge_pc not in a2i or merge_pc in ht_pcs or jcnt_vm.get(else_pc, 0) != 1 or jcnt_vm.get(merge_pc, 0) != 1:
                continue
            label_names_at_pc.pop(else_pc, None)
            p_dup = instrs[idx]['pc']
            nv_loc = alloc_sp(('nv', p_dup), f'nv{len(type2_pre_at_pc)}')
            surv_lbl = f'L_nv_surv_{p_dup}'
            type2_pre_at_pc[p_dup] = [
                {'op': 'put_loc', 'loc': nv_loc},
                {'op': 'get_loc', 'loc': nv_loc},
                {'op': 'is_undefined_or_null'},
                {'op': 'if_false', 'label': surv_lbl},
            ]
            type2_skip_pcs.update(instrs[k]['pc'] for k in (idx, idx+1, idx+2, idx+3))
            pre_merge_emit_at_pc[merge_pc] = [
                {'op': 'goto', 'label': f'L_{merge_pc}'},
                {'op': '__label', 'name': surv_lbl},
                {'op': 'get_loc', 'loc': nv_loc},
                {'op': 'goto', 'label': f'L_{merge_pc}'},
            ]
            type2_merge_pcs.add(merge_pc)

    # Inner trampoline for nested ternaries sharing one outer merge label (>=2 forward JMPs to T plus fallthrough)
    trampoline_before_pc = {}
    redirect_jmp_at_pc = {}
    jmps_to_t = {}
    for ins in instrs:
        if ins['mnem'] == 'JMP' and 'target' in ins and ins['target'] in a2i:
            jmps_to_t.setdefault(ins['target'], []).append(ins)
    for t_pc, jl in jmps_to_t.items():
        if len(jl) < 2 or t_pc in ht_pcs or t_pc in chain_m_pcs or t_pc in type2_merge_pcs:
            continue
        ti = a2i[t_pc]
        if ti == 0 or any(x['pc'] >= t_pc for x in jl):
            continue  # exclude back-edges / loops
        prev = instrs[ti - 1]
        if prev['mnem'] in ('JMP', 'RETURN', 'THROW'):
            continue  # require a real fall-through into T (nested ternary chain signature)
        t_lbl = f'L_ttramp_{t_pc}'
        trampoline_before_pc[t_pc] = [{'op': '__label', 'name': t_lbl}, {'op': 'goto', 'label': f'L_{t_pc}'}]
        for j in jl[1:]:
            redirect_jmp_at_pc[j['pc']] = t_lbl

    tern_emit_at_pc = {}
    tern_else_labels_at_pc = {}
    skip_pcs = set(type2_skip_pcs)
    jump_targets_all = set(ins['target'] for ins in instrs if 'target' in ins and ins.get('kind') in ('jmp', 'jcc'))
    for idx in range(len(instrs) - 2):
        if instrs[idx]['mnem'] == 'DUP' and instrs[idx+1]['mnem'] == 'JMP_IF_NOT_UNDEF' and instrs[idx+2]['mnem'] == 'POP':
            tgt = instrs[idx+1]['target']
            pop_pc = instrs[idx+2]['pc']
            if tgt > pop_pc and tgt in a2i and instrs[idx]['pc'] not in chain_skip_pcs and tgt not in chain_m_pcs and tgt not in ht_pcs:
                p_dup = instrs[idx]['pc']
                site_tv = alloc_sp(('tern', p_dup), f'tv{len(tern_emit_at_pc)}')
                el_lbl = f'L_tern_else_{p_dup}'
                tern_emit_at_pc[p_dup] = [
                    {'op': 'put_loc', 'loc': site_tv},
                    {'op': 'get_loc', 'loc': site_tv},
                    {'op': 'is_undefined'},
                    {'op': 'lnot'},
                    {'op': 'if_false', 'label': el_lbl},
                    {'op': 'get_loc', 'loc': site_tv},
                    {'op': 'goto', 'label': f'L_{tgt}'},
                    {'op': '__label', 'name': el_lbl},
                ]
                skip_pcs.add(p_dup)
                skip_pcs.add(instrs[idx+1]['pc'])
                skip_pcs.add(pop_pc)

    assert special_cursor[0] < HDRBASE + 400, 'too many special locals in f%d' % f
    consts = []
    def emit(*items):
        out_code.extend(items)
    if TMP_UNDEF is not None:
        emit({'op': 'undefined'}, {'op': 'put_loc', 'loc': TMP_UNDEF})

    def emit_local_read(slot):
        vidx = slot - 4
        if slot == 1:
            emit({'op': 'push_this'})
        elif hasRest and slot == restSlot:
            emit({'op': 'get_arg', 'arg': fixedParams})
        elif vidx < 0:
            emit({'op': 'get_loc', 'loc': HDRBASE + slot})
        elif vidx < fixedParams:
            emit({'op': 'get_arg', 'arg': vidx})
        else:
            emit({'op': 'get_loc', 'loc': vidx})

    for ins in instrs:
        pc = ins['pc']
        if pc in type2_pre_at_pc:
            if pc in label_names_at_pc:
                for lname in label_names_at_pc[pc]:
                    emit({'op': '__label', 'name': lname})
            emit(*type2_pre_at_pc[pc])
            continue
        if pc in type2_skip_pcs:
            continue
        if pc in pre_merge_emit_at_pc:
            emit(*pre_merge_emit_at_pc[pc])
        if pc in trampoline_before_pc:
            emit(*trampoline_before_pc[pc])
        if pc in label_names_at_pc:
            for lname in label_names_at_pc[pc]:
                emit({'op': '__label', 'name': lname})
        if pc in chain_emit_at_pc:
            emit(*chain_emit_at_pc[pc])
            continue
        if pc in chain_skip_pcs:
            continue
        if pc in tern_emit_at_pc:
            emit(*tern_emit_at_pc[pc])
            continue
        if pc in skip_pcs:
            continue
        if pc in try_exit_jmp_pcs:
            emit({'op': 'drop'})
            emit({'op': 'goto', 'label': f'L_{ins["target"]}'})
            continue
        if pc in catch_pop_replace:
            emit({'op': 'put_loc', 'loc': 900})
            continue

        mnem = ins['mnem']
        op = ins['op']
        b = ins.get('b', [])
        kind = ins['kind']

        if mnem == 'INVALID' or kind == 'trap':
            emit({'op': 'nop'})
        elif mnem == 'PUSH_UNDEF': emit({'op': 'get_loc', 'loc': TMP_UNDEF})
        elif mnem == 'PUSH_NULL': emit({'op': 'null'})
        elif mnem == 'PUSH_FALSE': emit({'op': 'push_false'})
        elif mnem == 'PUSH_TRUE': emit({'op': 'push_true'})
        elif mnem == 'PUSH_I16':
            val = s16(u16be(b) ^ (5031 if op == 57 else 57732))
            emit({'op': 'push_i32', 'i': val})
        elif mnem == 'PUSH_F64':
            val = ins['f64']
            if math.isnan(val): c = {'t': 'nan'}
            elif math.isinf(val): c = {'t': 'inf' if val > 0 else 'ninf'}
            else: c = {'t': 'f', 'v': val}
            consts.append(c)
            emit({'op': 'push_const', 'c': len(consts) - 1})
        elif mnem == 'PUSH_STR':
            s = const_strings[ins['strIdx']]
            emit({'op': 'push_atom_value', 'atom': s})
        elif mnem == 'POP': emit({'op': 'drop'})
        elif mnem == 'DUP': emit({'op': 'dup'})
        elif mnem == 'DUP2': emit({'op': 'dup2'})
        elif mnem == 'SWAP': emit({'op': 'swap'})
        elif mnem in ('ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'BAND', 'BOR', 'BXOR', 'SHR', 'USHR', 'GT', 'LT', 'LE', 'GE', 'EQ', 'IN'):
            qmap = {'ADD':'add','SUB':'sub','MUL':'mul','DIV':'div','MOD':'mod','BAND':'and','BOR':'or','BXOR':'xor','SHR':'sar','USHR':'shr',
                    'GT':'gt','LT':'lt','LE':'lte','GE':'gte','EQ':'eq','IN':'in'}
            emit({'op': qmap[mnem]})
        elif mnem == 'NEG': emit({'op': 'neg'})
        elif mnem == 'TO_NUM': emit({'op': 'plus'})
        elif mnem == 'TYPEOF': emit({'op': 'typeof'})
        elif mnem == 'NOT': emit({'op': 'lnot'})
        elif mnem == 'TO_STR':
            emit(*seq_to_str())
        elif mnem == 'TO_ARRAY':
            emit(*seq_to_array())
        elif mnem == 'GET_LOCAL':
            emit_local_read(b[0] ^ 142)
        elif mnem == 'SET_LOCAL':
            slot = b[0] ^ 114
            vidx = slot - 4
            if slot == 1:
                emit({'op': 'put_loc', 'loc': HDRBASE + 1})
            elif hasRest and slot == restSlot:
                emit({'op': 'put_arg', 'arg': fixedParams})
            elif vidx < 0:
                emit({'op': 'put_loc', 'loc': HDRBASE + slot})
            elif vidx < fixedParams:
                emit({'op': 'put_arg', 'arg': vidx})
            else:
                emit({'op': 'put_loc', 'loc': vidx})
        elif mnem == 'GET_GLOBAL':
            emit({'op': 'get_var', 'atom': f'g_{u16le(b)^59691}'})
        elif mnem == 'SET_GLOBAL':
            emit({'op': 'put_var', 'atom': f'g_{u16le(b)^16548}'})
        elif mnem == 'UPVALUE_GET':
            o_f, dst, ci = resolved_uv[ins['pc']]
            if o_f == f:
                emit({'op': 'get_loc', 'loc': plan['cell_var_loc'](f, dst, ci)})
            else:
                nm = plan['cell_name'](o_f, dst, ci)
                emit({'op': 'get_var_ref', 'ref': cv_index[f][nm]})
        elif mnem == 'UPVALUE_SET':
            o_f, dst, ci = resolved_uv[ins['pc']]
            if o_f == f:
                emit({'op': 'put_loc', 'loc': plan['cell_var_loc'](f, dst, ci)})
            else:
                nm = plan['cell_name'](o_f, dst, ci)
                emit({'op': 'put_var_ref', 'ref': cv_index[f][nm]})
        elif mnem == 'GET_PROP':
            key = const_strings[ins['strIdx']]
            if is_qjs_safe_atom_text(key):
                emit({'op': 'get_field', 'atom': key})
            else:
                emit({'op': 'push_atom_value', 'atom': key})
                emit({'op': 'get_array_el'})
        elif mnem == 'SET_PROP':
            key = const_strings[ins['strIdx']]
            if is_qjs_safe_atom_text(key):
                emit({'op': 'define_field', 'atom': key})
            else:
                # stack [obj, val] -> push key -> [obj, val, key] -> swap -> [obj, key, val] -> leave obj
                emit({'op': 'push_atom_value', 'atom': key})
                emit({'op': 'swap'})
                emit(*seq_set_index_key_leave_obj())
        elif mnem == 'INDEX_GET':
            emit({'op': 'get_array_el'})
        elif mnem == 'INDEX_SET':
            emit(*seq_index_set_leave_val())
        elif mnem == 'SET_INDEX_KEY':
            if setik_lit.get(pc, False):
                emit({'op': 'define_method_computed', 'u': 0})
            else:
                emit(*seq_set_index_key_leave_obj())
        elif mnem == 'ARRAY_PUSH':
            emit(*seq_array_push())
        elif mnem == 'ARRAY_SPREAD_PUSH':
            # [arr, iter] -> arr.push.apply(arr, Array.from(iter)); leaves arr (net -1), using 2 rare scratch locals
            emit({'op': 'put_loc', 'loc': SP_B})  # iter
            emit({'op': 'put_loc', 'loc': SP_A})  # arr
            emit({'op': 'get_loc', 'loc': SP_A})
            emit({'op': 'get_field', 'atom': 'push'})
            emit({'op': 'get_loc', 'loc': SP_A})
            emit({'op': 'get_var', 'atom': 'Array'})
            emit({'op': 'get_var', 'atom': 'Array'})
            emit({'op': 'get_field', 'atom': 'from'})
            emit({'op': 'get_loc', 'loc': SP_B})
            emit({'op': 'call_method', 'argc': 1})
            emit({'op': 'apply', 'u': 0})
            emit({'op': 'drop'})
            emit({'op': 'get_loc', 'loc': SP_A})
        elif mnem == 'SPREAD_OBJ':
            sp_loc = sp_obj_tmp[pc]
            emit({'op': 'put_loc', 'loc': sp_loc})
            emit({'op': 'get_loc', 'loc': sp_loc})
            emit({'op': 'copy_data_properties', 'u': 1})
            emit({'op': 'drop'})
        elif mnem == 'BUILD_ARRAY':
            n = b[0] ^ (215 if op == 20 else 127)
            emit({'op': 'array_from', 'argc': n})
        elif mnem == 'NEW_ARRAY_EMPTY':
            emit({'op': 'object'})
        elif mnem in ('ENV_ALLOC_22', 'ENV_ALLOC_91'):
            s = 213 if mnem == 'ENV_ALLOC_22' else 65
            dst, cnt = b[0] ^ s, b[2] ^ s
            emit(*plan['env_alloc_init_items'](f, dst, cnt, ins['pc']))
        elif mnem == 'PUSH_FUNC':
            tab_i = b[0] ^ 215
            emit({'op': 'get_var', 'atom': BUILTIN_NAMES[str(tab_i)]})
        elif mnem == 'MAKE_CLOSURE':
            fidx = u16le(b[:2]) ^ 26
            emit({'op': 'fclosure', 'child': fidx})
        elif mnem == 'CALL' and op == 25:
            n = b[0] ^ 48
            emit({'op': 'call', 'argc': n})
        elif mnem == 'CALL' and op == 8:
            n = b[0] ^ 118
            emit(*seq_call_with_this(n))
        elif mnem == 'CALL_METHOD':
            n = b[2] ^ 95
            key = const_strings[ins['strIdx']]
            emit(*seq_call_method_name(key, n))
        elif mnem == 'CALL_BUILTIN':
            tab_i = b[0] ^ 183
            n = b[1] ^ 183
            emit(*seq_call_builtin(BUILTIN_NAMES[str(tab_i)], n))
        elif mnem == 'NEW':
            n = b[0] ^ (218 if op == 28 else 243)
            emit(*seq_new(n))
        elif mnem == 'JMP':
            emit({'op': 'goto', 'label': redirect_jmp_at_pc.get(pc, f'L_{ins["target"]}')})
        elif mnem == 'JMP_IF_TRUE':
            emit({'op': 'if_true', 'label': f'L_{ins["target"]}'})
        elif mnem == 'JMP_IF_FALSE':
            emit({'op': 'if_false', 'label': f'L_{ins["target"]}'})
        elif mnem == 'JMP_IF_NOT_UNDEF':
            emit({'op': 'is_undefined'})
            emit({'op': 'if_false', 'label': f'L_{ins["target"]}'})
        elif mnem == 'JMP_IF_NULLISH':
            emit({'op': 'is_undefined_or_null'})
            emit({'op': 'if_true', 'label': f'L_{ins["target"]}'})
        elif mnem == 'FOR_ITER':
            s_obj_raw, s_idx_raw = b[0] ^ 14, b[1] ^ 14
            def conv_slot(s_raw):
                v = s_raw - 4
                return v if v >= 0 else HDRBASE + s_raw
            s_obj, s_idx = conv_slot(s_obj_raw), conv_slot(s_idx_raw)
            # Note: if s_obj/s_idx maps to a param slot (vidx < fixedParams) or rest, use shadow local;
            # all four possible mappings resolved via small local only if it aliases arg slots.
            for s_raw in (s_obj_raw, s_idx_raw):
                if s_raw == 1 or (hasRest and s_raw == restSlot) or (4 <= s_raw < 4 + fixedParams):
                    emit_local_read(s_raw)
                    shadow = HDRBASE + 100 + (s_raw - 4) if s_raw >= 4 else HDRBASE + s_raw
                    emit({'op': 'put_loc', 'loc': shadow})
                    if s_raw == s_obj_raw:
                        s_obj = shadow
                    if s_raw == s_idx_raw:
                        s_idx = shadow

            l_exit = f'L_for_exit_{pc}'
            l_next = f'L_for_next_{pc}'
            tmp_elem = for_iter_tmp[pc]
            emit({'op': 'get_loc', 'loc': s_obj})
            emit({'op': 'get_field', 'atom': 'length'})
            emit({'op': 'get_loc', 'loc': s_idx})
            emit({'op': 'gt'})
            emit({'op': 'if_false', 'label': l_exit})
            emit({'op': 'get_loc', 'loc': s_obj})
            emit({'op': 'get_loc', 'loc': s_idx})
            emit({'op': 'get_array_el'})
            emit({'op': 'put_loc', 'loc': tmp_elem})
            emit({'op': 'get_loc', 'loc': s_idx})
            emit({'op': 'push_1'})
            emit({'op': 'add'})
            emit({'op': 'put_loc', 'loc': s_idx})
            emit({'op': 'get_loc', 'loc': tmp_elem})
            emit({'op': 'goto', 'label': l_next})
            emit({'op': '__label', 'name': l_exit})
            emit({'op': 'goto', 'label': f'L_{ins["target"]}'})
            emit({'op': '__label', 'name': l_next})
        elif mnem == 'SET_TRY':
            raw_u = u16be(b) ^ 51561
            if raw_u != 0 and op == 79:
                emit({'op': 'catch', 'label': f'L_h_{ins["target"]}'})
            else:
                emit({'op': 'nop'})
        elif mnem == 'RETURN':
            emit({'op': 'return'})
        elif mnem == 'THROW':
            emit({'op': 'throw'})
        else:
            emit({'op': 'nop'})

    emit({'op': 'return_undef'})

    # CFG stack height verification (native QJS stack must have consistent height at every merge)
    n = len(out_code)
    label_pc_index = {}
    for i, it in enumerate(out_code):
        if it['op'] == '__label':
            label_pc_index[it['name']] = i

    succs = {}
    for i, it in enumerate(out_code):
        op = it['op']
        nxt = i + 1
        while nxt < n and out_code[nxt]['op'] == '__label':
            nxt += 1
        if op == '__label':
            succs[i] = [nxt]
        elif op == 'goto':
            succs[i] = [label_pc_index[it['label']]]
        elif op in ('if_true', 'if_false', 'catch'):
            succs[i] = [label_pc_index[it['label']], nxt]
        elif op in ('return', 'return_undef', 'throw'):
            succs[i] = []
        else:
            succs[i] = [nxt] if nxt < n else []

    heights = {}
    q = [(0, 0)]
    while q:
        idx, h = q.pop(0)
        after_h = h + qjs_stack_delta(out_code[idx])
        if after_h < 0:
            raise RuntimeError(f'f{f} stack underflow at item {idx} ({out_code[idx]}) h={h}')
        for t0 in succs[idx]:
            t = t0
            while t < n and out_code[t]['op'] == '__label':
                t += 1
            if t >= n:
                if after_h != 0:
                    raise RuntimeError(f'f{f} nonzero stack at end {after_h}')
                continue
            if t in heights:
                if heights[t] != after_h:
                    raise RuntimeError(f'f{f} stack merge mismatch at item {t} ({out_code[t]}): {heights[t]} vs {after_h}')
            else:
                heights[t] = after_h
                q.append((t, after_h))

    loc_indices = [it['loc'] for it in out_code if 'loc' in it and it['op'] in ('get_loc', 'put_loc', 'set_loc')]
    max_loc_used = max(loc_indices) if loc_indices else -1
    varCount = max(max_loc_used + 1, 2)
    return {
        'id': f,
        'name': f'func_{f}',
        'argCount': nparams,
        'argNames': ([f'a{i}' for i in range(fixedParams)] + ['rest']) if hasRest else [f'a{i}' for i in range(fixedParams)],
        'varCount': varCount,
        'locNames': loc_names_f,
        'closureVarDefs': plan['cv_defs'][f],
        'consts': consts,
        'code': out_code,
        'comment': '; '.join(fn_comments[f][:12]),
    }

manifest_fns = []
errors = []
for f in sorted(func_orig):
    try:
        manifest_fns.append(translate_func(f))
    except Exception as e:
        errors.append((f, str(e)))

print(f'Translated {len(manifest_fns)} functions OK; stack check errors: {len(errors)}')
for e in errors[:20]:
    print('  ERR:', e)
if errors:
    sys.exit(1)

json.dump({'functions': manifest_fns}, open(MANIFEST_OUT, 'w', encoding='utf-8'))
print('Wrote manifest:', MANIFEST_OUT)
