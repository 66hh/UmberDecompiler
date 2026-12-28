# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

# Static reconstruction of inner-VM environment blocks and closure upvalue bindings.
# VM model (verified from interpreter WAT):
#   ctx[0]      : closure's captured environment pointer (raw u32)
#   ENV_ALLOC dst, parentSlot, count:
#     allocates block E with E.parent = ctx[parentSlot] (raw env pointer), cells E[1..count-1] = UNDEF;
#     stores raw pointer E into frame slot ctx[dst]. dst is a dedicated env slot (never GET/SET_LOCAL).
#   MAKE_CLOSURE fChild (envSlot=S): child closure's envPtr = ctx[S].
#   UPVALUE_GET/SET b0, b1, b2: env = walkParent(ctx[b0], b1); read/write env->cell[b2] (b2 in 1..count-1).

def build_closure_plan(func_orig):
    ea_info = {}          # f -> {dst: (count, parentSlot, ea_pc)}
    creator = {}          # child -> (parentF, envSlot, make_pc)
    children = {}         # parentF -> [child]
    resolved_uv = {}      # ins_pc -> (ownerF, dst, cellIdx)
    for f, (m, instrs, a2i) in func_orig.items():
        ea_info[f] = {}
        for ins in instrs:
            b, mn = ins['b'], ins['mnem']
            if mn in ('ENV_ALLOC_22', 'ENV_ALLOC_91'):
                s = 213 if mn == 'ENV_ALLOC_22' else 65
                ea_info[f][b[0] ^ s] = (b[2] ^ s, b[1] ^ s, ins['pc'])
            elif mn == 'MAKE_CLOSURE':
                fidx = (b[0] | (b[1] << 8)) ^ 26
                es = b[2] ^ 26
                creator[fidx] = (f, es, ins['pc'])
                children.setdefault(f, []).append(fidx)

    for f, lst in children.items():
        lst.sort()

    def resolve_incoming_env(f):
        # returns ('LOCAL', ownerF, dst) or None
        seen = set()
        while True:
            if f == 0:
                return None
            if f in seen:
                raise RuntimeError('cycle in closure incoming env at f%d' % f)
            seen.add(f)
            pf, es, _ = creator[f]
            if es != 0:
                return ('LOCAL', pf, es)
            f = pf

    def env_parent(env):
        if env is None:
            return None
        _, f, dst = env
        _, ps, _ = ea_info[f][dst]
        if ps == 0:
            return resolve_incoming_env(f)
        return ('LOCAL', f, ps)

    # Validate and resolve all UPVALUE_GET/SET to concrete cell (ownerF, dst, cellIdx)
    for f, (m, instrs, a2i) in func_orig.items():
        for ins in instrs:
            mn = ins['mnem']
            if mn not in ('UPVALUE_GET', 'UPVALUE_SET'):
                continue
            b = ins['b']
            s = 126 if mn == 'UPVALUE_GET' else 141
            b0, b1, b2 = b[0] ^ s, b[1] ^ s, b[2] ^ s
            base = resolve_incoming_env(f) if b0 == 0 else ('LOCAL', f, b0)
            cur = base
            for _ in range(b1):
                cur = env_parent(cur)
            if cur is None:
                raise RuntimeError('unresolved env for UPVALUE at pc %#x (f%d)' % (ins['pc'], f))
            owner_f, dst = cur[1], cur[2]
            resolved_uv[ins['pc']] = (owner_f, dst, b2)

    # Cell local variables per owner function: name ev{dst}_{ci}, dense loc indices
    referenced_cells = {f: set() for f in func_orig}
    for (owner_f, dst, ci) in resolved_uv.values():
        referenced_cells[owner_f].add((dst, ci))

    cell_start = {}
    cell_loc = {}         # (ownerF, dst, ci) -> loc in ownerF
    loc_names = {}        # f -> {str(loc): name}
    for f in func_orig:
        m = func_orig[f][0]
        numSlots = m['hdr'][1]
        hdrbase = numSlots + 8
        cs = hdrbase + 400
        cell_start[f] = cs
        loc_names[f] = {}
        for k, (dst, ci) in enumerate(sorted(referenced_cells[f])):
            lc = cs + k
            cell_loc[(f, dst, ci)] = lc
            loc_names[f][str(lc)] = 'ev%d_%d' % (dst, ci)

    # Compute ClosureVarDefs for each function top-down from f0.
    # required external names in cvDefs(F): names accessed by F or any descendant D via var_ref
    # whose owner is not D and not F (i.e. strict ancestor of F that owns the cell).
    # Build descendant cell accesses bottom-up on creator tree.
    creator_of = {f: creator[f][0] for f in creator}
    order_top_down = [0]
    ti = 0
    while ti < len(order_top_down):
        cur = order_top_down[ti]
        ti += 1
        order_top_down.extend(children.get(cur, []))
    if len(order_top_down) != len(func_orig):
        missing = sorted(set(func_orig) - set(order_top_down))
        raise RuntimeError('functions not in creator tree rooted at f0: %r' % missing[:20])

    # Collect external cells needed in each function's ClosureVarDefs (including forwarding for descendants)
    subtree_ext = {f: set() for f in func_orig}
    per_f_uv_cells = {f: set() for f in func_orig}
    for f, (m, instrs, a2i) in func_orig.items():
        for ins in instrs:
            if ins['pc'] in resolved_uv:
                per_f_uv_cells[f].add(resolved_uv[ins['pc']])
    for f in order_top_down:
        for (o_f, dst, ci) in per_f_uv_cells[f]:
            if o_f != f:
                cell_key = (o_f, dst, ci)
                # every strict ancestor of f strictly above o_f must carry it in cvDefs
                x = creator_of.get(f)
                while x is not None and x != o_f:
                    subtree_ext[x].add(cell_key)
                    x = creator_of.get(x)
        # f's own external cells also belong in its cvDefs (handled by ref emission too, ensure entry)
        for (o_f, dst, ci) in per_f_uv_cells[f]:
            if o_f != f:
                # f itself needs entry in cvDefs if owner != f
                subtree_ext[f].add((o_f, dst, ci))

    cv_defs = {}
    cv_index = {}
    for f in order_top_down:
        defs = []
        idx_map = {}
        parent_f = creator_of.get(f)
        for (o_f, dst, ci) in sorted(subtree_ext[f]):
            name = 'ev%d_%d' % (dst, ci)
            loc_in_owner = cell_loc[(o_f, dst, ci)]
            if o_f == parent_f:
                d = {'name': name, 'isLocal': 1, 'varIdx': loc_in_owner}
            else:
                # capture from immediate parent's closure variable table
                var_idx = cv_index[parent_f][name]
                d = {'name': name, 'isLocal': 0, 'varIdx': var_idx}
            idx_map[name] = len(defs)
            defs.append(d)
        cv_defs[f] = defs
        cv_index[f] = idx_map

    def cell_var_loc(f, dst, ci):
        # if owned by f -> normal local loc; else None (must use var_ref)
        if (f, dst, ci) in cell_loc:
            return cell_loc[(f, dst, ci)]
        return None

    def cell_name(o_f, dst, ci):
        return 'ev%d_%d' % (dst, ci)

    # Cells to re-initialize to undefined when ENV_ALLOC is inside a loop
    loop_ea_pcs = set()
    for f, (m, instrs, a2i) in func_orig.items():
        backs = [(ins['target'], ins['pc']) for ins in instrs if 'target' in ins and ins['target'] <= ins['pc']]
        for ins in instrs:
            if ins['mnem'] in ('ENV_ALLOC_22', 'ENV_ALLOC_91'):
                for lo, hi in backs:
                    if lo <= ins['pc'] <= hi:
                        loop_ea_pcs.add(ins['pc'])
                        break

    def env_alloc_init_items(f, dst, count, ea_pc):
        items = []
        if ea_pc not in loop_ea_pcs:
            return items
        for ci in range(1, count):
            lc = cell_var_loc(f, dst, ci)
            if lc is not None:
                items.append({'op': 'undefined'})
                items.append({'op': 'put_loc', 'loc': lc})
        return items

    return {
        'resolved_uv': resolved_uv,
        'loc_names': loc_names,
        'cv_defs': cv_defs,
        'cv_index': cv_index,
        'cell_name': cell_name,
        'cell_var_loc': cell_var_loc,
        'env_alloc_init_items': env_alloc_init_items,
        'cell_start': cell_start,
    }
