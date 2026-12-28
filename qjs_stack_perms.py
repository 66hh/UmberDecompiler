# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

# Pure QJS operand-stack sequences, verified by symbolic stack simulation (bottom -> top).

from collections import deque

PERM_OPS = ('swap', 'rot3l', 'rot3r', 'perm3', 'rot4l', 'rot5l', 'perm4', 'perm5', 'swap2')

def sim_pure_op(stack, op):
    s = list(stack)
    if op == 'swap':
        s[-1], s[-2] = s[-2], s[-1]
    elif op == 'rot3l':   # x a b -> a b x
        s[-3:] = [s[-2], s[-1], s[-3]]
    elif op == 'rot3r':   # a b x -> x a b
        s[-3:] = [s[-1], s[-3], s[-2]]
    elif op == 'perm3':   # obj a b -> a obj b
        s[-3:] = [s[-2], s[-3], s[-1]]
    elif op == 'dup':
        s.append(s[-1])
    elif op == 'dup1':    # a b -> a a b
        a, b = s[-2], s[-1]
        s[-2:] = [a, a, b]
    elif op == 'insert2': # obj a -> a obj a
        o, a = s[-2], s[-1]
        s[-2:] = [a, o, a]
    elif op == 'insert3': # obj prop a -> a obj prop a
        o, p, a = s[-3], s[-2], s[-1]
        s[-3:] = [a, o, p, a]
    elif op == 'perm4':   # obj prop a b -> a obj prop b
        s[-4:] = [s[-2], s[-4], s[-3], s[-1]]
    elif op == 'perm5':   # this obj prop a b -> a this obj prop b
        s[-5:] = [s[-2], s[-5], s[-4], s[-3], s[-1]]
    elif op == 'rot4l':   # x a b c -> a b c x
        s[-4:] = [s[-3], s[-2], s[-1], s[-4]]
    elif op == 'rot5l':   # x a b c d -> a b c d x
        s[-5:] = [s[-4], s[-3], s[-2], s[-1], s[-5]]
    elif op == 'swap2':   # a b c d -> c d a b
        s[-4:] = [s[-2], s[-1], s[-4], s[-3]]
    else:
        raise ValueError('unknown pure op ' + op)
    return s

_perm_cache = {}

def find_perm(unique_before, unique_after):
    before, after = tuple(unique_before), tuple(unique_after)
    if before == after:
        return []
    key = (before, after)
    if key in _perm_cache:
        return list(_perm_cache[key])
    if sorted(before) != sorted(after):
        raise ValueError('find_perm multiset mismatch')
    q = deque([(before, ())])
    seen = {before}
    found = None
    win_size = {'swap': 2, 'rot3l': 3, 'rot3r': 3, 'perm3': 3, 'rot4l': 4, 'perm4': 4, 'swap2': 4,
                'rot5l': 5, 'perm5': 5}
    avail_ops = [op for op in PERM_OPS if win_size[op] <= len(before)]
    while q:
        st, path = q.popleft()
        for op in avail_ops:
            ns = tuple(sim_pure_op(st, op))
            if ns in seen:
                continue
            npath = path + (op,)
            if ns == after:
                found = npath
                break
            seen.add(ns)
            q.append((ns, npath))
        if found is not None:
            break
        if len(seen) > 300000:
            raise RuntimeError('perm BFS state cap exceeded')
    if found is None:
        raise RuntimeError('no perm found')
    _perm_cache[key] = list(found)
    return list(found)

def apply_perm(vals, ops):
    s = list(vals)
    for op in ops:
        s = sim_pure_op(s, op)
    return s

def perm_between(val_labels, goal_labels):
    # val_labels may contain duplicates; assign unique ids per position, find perm, apply to vals
    n = len(val_labels)
    u_bef = [f'u{i}' for i in range(n)]
    # build u_after by matching positions in goal_labels to indices of val_labels (stable)
    used = [False] * n
    u_after = []
    for g in goal_labels:
        for i, v in enumerate(val_labels):
            if not used[i] and v == g:
                used[i] = True
                u_after.append(u_bef[i])
                break
    ops = find_perm(u_bef, u_after)
    res = apply_perm(val_labels, ops)
    assert res == list(goal_labels), (res, goal_labels)
    return [{'op': op} for op in ops]

def verify(init_vals, items, goal_vals):
    s = list(init_vals)
    for it in items:
        op = it['op']
        if op in PERM_OPS or op in ('dup', 'dup1', 'insert2', 'insert3'):
            s = sim_pure_op(s, op)
        elif op in ('get_var', 'undefined'):
            s.append(it.get('val', op))
        elif op == 'get_field2':
            s.append(it.get('val', 'M:' + it['atom']))
        elif op == 'call':
            s = s[:len(s) - (it['argc'] + 1)] + ['RES']
        elif op == 'call_method':
            s = s[:len(s) - (it['argc'] + 2)] + ['RES']
        elif op == 'call_constructor':
            s = s[:len(s) - (it['argc'] + 2)] + ['RES']
        elif op == 'put_array_el':
            s = s[:-3]
        elif op == 'drop':
            s = s[:-1]
        else:
            raise ValueError('verify unhandled op ' + op)
    assert s == list(goal_vals), f'stack shape mismatch: got {s}, expected {list(goal_vals)}'

# ---------------- Patterns ----------------

def seq_call_method_name(key, argc):
    # [obj, a0..an-1] -> [obj, obj.key, a0..an-1] -> obj.key(a0..an-1) -> [RES]
    args = [f'A{i}' for i in range(argc)]
    if argc == 0:
        items = [{'op': 'get_field2', 'atom': key}, {'op': 'call_method', 'argc': 0}]
        verify(['O'], items, ['RES'])
        return items
    items = perm_between(['O'] + args, args + ['O'])
    items.append({'op': 'get_field2', 'atom': key, 'val': 'METH'})
    # stack values now: args..., 'O', 'METH' -> permute to ['O', 'METH'] + args
    ops_items = perm_between(args + ['O', 'METH'], ['O', 'METH'] + args)
    items += ops_items
    items.append({'op': 'call_method', 'argc': argc})
    verify(['O'] + args, items, ['RES'])
    return items

def seq_call_with_this(argc):
    # [func, this, a0..an-1] -> [this, func, a0..an-1] -> call_method argc
    args = [f'A{i}' for i in range(argc)]
    items = perm_between(['F', 'T'] + args, ['T', 'F'] + args)
    items.append({'op': 'call_method', 'argc': argc})
    verify(['F', 'T'] + args, items, ['RES'])
    return items

def seq_call_builtin(fn_name, argc):
    # [a0..an-1] -> [FN, a0..an-1] -> call argc
    args = [f'A{i}' for i in range(argc)]
    items = [{'op': 'get_var', 'atom': fn_name}]
    items += perm_between(args + ['FN'], ['FN'] + args)
    items.append({'op': 'call', 'argc': argc})
    verify(args, items, ['RES'])
    return items

def seq_new(argc):
    # [ctor, a0..an-1] -> [ctor, new.target(dummy), args...] -> call_constructor argc
    args = [f'A{i}' for i in range(argc)]
    if argc == 0:
        items = [{'op': 'dup'}, {'op': 'call_constructor', 'argc': 0}]
        verify(['C'], items, ['RES'])
        return items
    items = [{'op': 'undefined', 'val': 'NT'}]
    items += perm_between(['C'] + args + ['NT'], ['C', 'NT'] + args)
    items.append({'op': 'call_constructor', 'argc': argc})
    verify(['C'] + args, items, ['RES'])
    return items

def seq_array_push():
    # [arr, val] -> arr.push(val) (side effect), leave [arr] on stack (net -1)
    items = [{'op': 'dup1'}, {'op': 'swap'}, {'op': 'get_field2', 'atom': 'push'}]
    items += perm_between(['K', 'V', 'T', 'F'], ['K', 'T', 'F', 'V'])
    items += [{'op': 'call_method', 'argc': 1}, {'op': 'drop'}]
    vals = ['arr', 'val']
    for it in items:
        op = it['op']
        if op in ('swap', 'dup1', 'rot3l', 'rot3r', 'perm3'):
            vals = sim_pure_op(vals, op)
        elif op == 'get_field2':
            vals.append('PUSHF')
        elif op == 'call_method':
            vals = vals[:len(vals) - 3] + ['PUSHRES']
        elif op == 'drop':
            vals = vals[:-1]
    assert vals == ['arr'], vals
    return items

def seq_index_set_leave_val():
    # [obj, key, val] -> insert3 -> [val, obj, key, val] -> put_array_el -> [val]
    return [{'op': 'insert3'}, {'op': 'put_array_el'}]

def seq_set_index_key_leave_obj():
    # [O, K, V] -> [O_keep, O, K, V] -> put_array_el leaves [O_keep]
    # rot3l: [K, V, O]; dup: [K, V, O, O]; perm ['K','V','O1','O2'] -> ['O1','O2','K','V']
    ops = find_perm(['u0', 'u1', 'u2', 'u3'], ['u2', 'u3', 'u0', 'u1'])
    items = [{'op': 'rot3l'}, {'op': 'dup'}] + [{'op': op} for op in ops] + [{'op': 'put_array_el'}]
    vals = ['O', 'K', 'V']
    for it in items:
        op = it['op']
        if op == 'put_array_el':
            vals = vals[:-3]
        else:
            vals = sim_pure_op(vals, op)
    assert vals == ['O'], vals
    return items

def seq_to_array():
    items = [
        {'op': 'get_var', 'atom': 'Array'},
        {'op': 'get_var', 'atom': 'Array'},
        {'op': 'get_field', 'atom': 'from'},
        {'op': 'rot3l'},
        {'op': 'call_method', 'argc': 1},
    ]
    vals = ['X']
    for it in items:
        op = it['op']
        if op == 'get_var':
            vals.append('ARRAY')
        elif op == 'get_field':
            vals[-1] = 'FROM'
        elif op == 'rot3l':
            vals = sim_pure_op(vals, 'rot3l')
        elif op == 'call_method':
            assert vals == ['ARRAY', 'FROM', 'X'], vals
            vals = ['RES']
    assert vals == ['RES']
    return items

def seq_to_str():
    items = [{'op': 'get_field2', 'atom': 'toString'}, {'op': 'call_method', 'argc': 0}]
    return items

if __name__ == '__main__':
    for n in range(0, 4):
        seq_call_method_name('k', n)
        seq_call_with_this(n)
        seq_new(n)
    for n in range(0, 5):
        seq_call_builtin('rt_x', n)
    seq_call_with_this(0)
    seq_array_push()
    seq_index_set_leave_val()
    seq_set_index_key_leave_obj()
    seq_to_array()
    seq_to_str()
    print('all qjs_stack_perms self-tests OK (within real VM argc bounds)')
