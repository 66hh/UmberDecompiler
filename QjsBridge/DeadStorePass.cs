// Copyright (c) 2026 66hh
// Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
// SPDX-License-Identifier: LicenseRef-MITNC-1.0

using EvilDecompiler.Decompiler.AST;

namespace QjsBridge;

/// <summary>
/// Function-scope-aware dead store and let-declaration cleanup.
/// Rules:
///  - Never delete a store inside a nested block to a variable read anywhere in the enclosing function.
///  - Closure-captured cell variables (ev...) and variables read by nested closures never use tail-position deletion.
///  - Side-effecting RHS is preserved as a standalone expression statement when its store is dropped.
///  - Rebuilds top-level let per function scope, keeping any variable read or assigned (never params).
/// </summary>
public static class DeadStorePass
{
    static bool IsTempLocal(string name)
    {
        if (name.Length < 2) return false;
        if (name[0] == 'l')
        {
            for (int i = 1; i < name.Length; i++) if (!char.IsDigit(name[i])) return false;
            return true;
        }
        if (name.Length > 3 && name[0] == 't' && name[1] == 'm' && name[2] == 'p')
        {
            for (int i = 3; i < name.Length; i++) if (!char.IsDigit(name[i])) return false;
            return true;
        }
        return false;
    }

    public static void CleanFunction(AstBlock body, List<string> args)
    {
        // Recurse into nested function bodies first (separate lexical scopes).
        VisitNestedFunctions(body, fn =>
        {
            CleanFunction(fn.Body, fn.Args);
        });

        SafeAliasPass.Run(body);

        for (int iter = 0; iter < 12; iter++)
        {
            var globalReads = new Dictionary<string, int>();
            foreach (var s in body.Statements) CountStmtReads(s, globalReads, true);

            var closureReads = new HashSet<string>();
            VisitNestedFunctions(body, fn =>
            {
                var sub = new Dictionary<string, int>();
                foreach (var s in fn.Body.Statements) CountStmtReads(s, sub, true);
                foreach (var kv in sub) closureReads.Add(kv.Key);
            });

            bool changed = false;
            CleanBlock(body, true, globalReads, closureReads, ref changed);
            if (!changed) break;
        }

        RebuildLets(body, args);
    }

    static void CleanBlock(AstBlock b, bool isFunctionRoot, Dictionary<string, int> globalReads, HashSet<string> closureReads, ref bool changed)
    {
        // Recurse into nested non-function blocks with isFunctionRoot=false
        foreach (var st in b.Statements)
        {
            switch (st)
            {
                case AstIf i:
                    CleanBlock(i.Then, false, globalReads, closureReads, ref changed);
                    if (i.Else != null) CleanBlock(i.Else, false, globalReads, closureReads, ref changed);
                    break;
                case AstWhile w: CleanBlock(w.Body, false, globalReads, closureReads, ref changed); break;
                case AstDoWhile dw: CleanBlock(dw.Body, false, globalReads, closureReads, ref changed); break;
                case AstForOf fo: CleanBlock(fo.Body, false, globalReads, closureReads, ref changed); break;
                case AstClassicFor cf: CleanBlock(cf.Body, false, globalReads, closureReads, ref changed); break;
                case AstSwitch sw: foreach (var c in sw.Cases) CleanBlock(c.Body, false, globalReads, closureReads, ref changed); break;
                case AstTryCatch tc:
                    CleanBlock(tc.TryBody, false, globalReads, closureReads, ref changed);
                    CleanBlock(tc.CatchBody, false, globalReads, closureReads, ref changed);
                    if (tc.FinallyBody != null) CleanBlock(tc.FinallyBody, false, globalReads, closureReads, ref changed);
                    break;
            }
        }

        var next = new List<AstStmt>();
        for (int idx = 0; idx < b.Statements.Count; idx++)
        {
            var st = b.Statements[idx];
            if (st is AstExprStmt es && es.Expr is AstAssignExpr ae && ae.Target is AstIdentifier tId)
            {
                string name = tId.Name;
                if (IsTempLocal(name))
                {
                    bool dead = false;
                    if (!isFunctionRoot)
                    {
                        dead = globalReads.GetValueOrDefault(name, 0) == 0;
                    }
                    else if (!closureReads.Contains(name))
                    {
                        // Function-root straight-line statement: dead iff no read in later statements of function body.
                        var laterReads = new Dictionary<string, int>();
                        for (int j = idx + 1; j < b.Statements.Count; j++) CountStmtReads(b.Statements[j], laterReads, true);
                        dead = laterReads.GetValueOrDefault(name, 0) == 0;
                    }
                    if (dead)
                    {
                        changed = true;
                        if (HasSideEffects(ae.Value)) next.Add(new AstExprStmt(ae.Value));
                        continue;
                    }
                    if (ae.Value is AstIdentifier vi && vi.Name == name)
                    {
                        changed = true;
                        continue;
                    }
                }
            }
            if (st is AstExprStmt esPure && esPure.Expr is AstIdentifier)
            {
                changed = true;
                continue;
            }
            next.Add(st);
        }
        b.Statements = next;
    }

    static void RebuildLets(AstBlock body, List<string> args)
    {
        var argSet = new HashSet<string>(args);
        var declared = new List<string>();
        var declSeen = new HashSet<string>();
        for (int i = body.Statements.Count - 1; i >= 0; i--)
        {
            if (body.Statements[i] is AstVarDecl vd)
            {
                foreach (var (n, _) in vd.Declarations)
                    if (declSeen.Add(n)) declared.Add(n);
                body.Statements.RemoveAt(i);
            }
        }
        declared.Reverse();

        var reads = new Dictionary<string, int>();
        foreach (var s in body.Statements) CountStmtReads(s, reads, true);

        var assigned = new HashSet<string>();
        CollectAllAssignedIdentifiers(body.Statements, assigned, true);

        var keep = new List<string>();
        var keepSeen = new HashSet<string>();
        foreach (var n in declared)
        {
            if (argSet.Contains(n)) continue;
            if (reads.GetValueOrDefault(n, 0) > 0 || assigned.Contains(n)) keep.Add(n);
            keepSeen.Add(n);
        }
        // Ensure no simple identifier assignment target in this scope lacks a declaration (for l/tmp/ev names).
        foreach (var n in assigned)
        {
            if (keepSeen.Contains(n) || argSet.Contains(n)) continue;
            if (!(IsTempLocal(n) || n.StartsWith("ev", StringComparison.Ordinal))) continue;
            // Only declare if it is actually referenced (assigned) in this scope's statements (not only inner function's own locals)
            if (reads.GetValueOrDefault(n, 0) > 0 || IsAssignedInBlockOwnScope(body, n))
            {
                keep.Add(n);
                keepSeen.Add(n);
            }
        }

        if (keep.Count > 0)
            body.Statements.Insert(0, new AstVarDecl { Kind = "let", Declarations = keep.Select(n => (n, (AstExpr?)null)).ToList() });
    }

    static bool IsAssignedInBlockOwnScope(AstBlock b, string name)
    {
        foreach (var s in b.Statements)
        {
            if (StmtAssignsNameOutsideNestedFn(s, name)) return true;
        }
        return false;
    }

    static bool StmtAssignsNameOutsideNestedFn(AstStmt s, string name)
    {
        switch (s)
        {
            case AstExprStmt es: return ExprAssignsNameOutsideNestedFn(es.Expr, name);
            case AstIf i:
                return i.Then.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name))
                    || (i.Else != null && i.Else.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name)));
            case AstWhile w: return w.Body.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name));
            case AstDoWhile dw: return dw.Body.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name));
            case AstForOf fo: return fo.Body.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name));
            case AstClassicFor cf: return cf.Body.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name));
            case AstTryCatch tc:
                return tc.TryBody.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name))
                    || tc.CatchBody.Statements.Any(x => StmtAssignsNameOutsideNestedFn(x, name));
            default: return false;
        }
    }

    static bool ExprAssignsNameOutsideNestedFn(AstExpr? e, string name)
    {
        if (e == null) return false;
        switch (e)
        {
            case AstAssignExpr a:
                if (a.Target is AstIdentifier id && id.Name == name) return true;
                return ExprAssignsNameOutsideNestedFn(a.Target, name) || ExprAssignsNameOutsideNestedFn(a.Value, name);
            case AstFunctionExpr: return false;
            case AstBinary b: return ExprAssignsNameOutsideNestedFn(b.Left, name) || ExprAssignsNameOutsideNestedFn(b.Right, name);
            case AstUnary u: return ExprAssignsNameOutsideNestedFn(u.Operand, name);
            case AstCall c: return ExprAssignsNameOutsideNestedFn(c.Callee, name) || c.Args.Any(x => ExprAssignsNameOutsideNestedFn(x, name));
            case AstMember m: return ExprAssignsNameOutsideNestedFn(m.Object, name) || ExprAssignsNameOutsideNestedFn(m.KeyExpr, name);
            case AstConditional cd: return ExprAssignsNameOutsideNestedFn(cd.Condition, name) || ExprAssignsNameOutsideNestedFn(cd.ThenExpr, name) || ExprAssignsNameOutsideNestedFn(cd.ElseExpr, name);
            default: return false;
        }
    }

    static void CollectAllAssignedIdentifiers(List<AstStmt> stmts, HashSet<string> set, bool enterFunctions)
    {
        foreach (var s in stmts) CollectAssignedInStmt(s, set, enterFunctions);
    }

    static void CollectAssignedInStmt(AstStmt s, HashSet<string> set, bool enterFn)
    {
        switch (s)
        {
            case AstExprStmt es: CollectAssignedInExpr(es.Expr, set, enterFn); break;
            case AstReturn r: CollectAssignedInExpr(r.Value, set, enterFn); break;
            case AstThrow t: CollectAssignedInExpr(t.Value, set, enterFn); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) CollectAssignedInExpr(d.Init, set, enterFn); break;
            case AstIf i:
                CollectAssignedInExpr(i.Condition, set, enterFn);
                CollectAllAssignedIdentifiers(i.Then.Statements, set, enterFn);
                if (i.Else != null) CollectAllAssignedIdentifiers(i.Else.Statements, set, enterFn);
                break;
            case AstWhile w: CollectAssignedInExpr(w.Condition, set, enterFn); CollectAllAssignedIdentifiers(w.Body.Statements, set, enterFn); break;
            case AstDoWhile dw: CollectAssignedInExpr(dw.Condition, set, enterFn); CollectAllAssignedIdentifiers(dw.Body.Statements, set, enterFn); break;
            case AstForOf fo: CollectAssignedInExpr(fo.Iterable, set, enterFn); CollectAllAssignedIdentifiers(fo.Body.Statements, set, enterFn); break;
            case AstClassicFor cf:
                CollectAssignedInExpr(cf.Init, set, enterFn); CollectAssignedInExpr(cf.Condition, set, enterFn);
                foreach (var e in cf.Inc) CollectAssignedInExpr(e, set, enterFn);
                CollectAllAssignedIdentifiers(cf.Body.Statements, set, enterFn);
                break;
            case AstSwitch sw:
                CollectAssignedInExpr(sw.Discriminant, set, enterFn);
                foreach (var c in sw.Cases) { foreach (var l in c.Labels) CollectAssignedInExpr(l, set, enterFn); CollectAllAssignedIdentifiers(c.Body.Statements, set, enterFn); }
                break;
            case AstTryCatch tc:
                CollectAllAssignedIdentifiers(tc.TryBody.Statements, set, enterFn);
                CollectAllAssignedIdentifiers(tc.CatchBody.Statements, set, enterFn);
                if (tc.FinallyBody != null) CollectAllAssignedIdentifiers(tc.FinallyBody.Statements, set, enterFn);
                break;
            case AstFunctionDecl fd:
                if (enterFn) CollectAllAssignedIdentifiers(fd.Body.Statements, set, enterFn);
                break;
            case AstBreak: case AstContinue: case AstRaw: case AstIteratorStart:
                break;
        }
    }

    static void CollectAssignedInExpr(AstExpr? e, HashSet<string> set, bool enterFn)
    {
        if (e == null) return;
        switch (e)
        {
            case AstAssignExpr a:
                if (a.Target is AstIdentifier id) set.Add(id.Name);
                CollectAssignedInExpr(a.Target, set, enterFn);
                CollectAssignedInExpr(a.Value, set, enterFn);
                break;
            case AstFunctionExpr fn:
                if (enterFn) CollectAllAssignedIdentifiers(fn.Body.Statements, set, enterFn);
                break;
            case AstBinary b: CollectAssignedInExpr(b.Left, set, enterFn); CollectAssignedInExpr(b.Right, set, enterFn); break;
            case AstUnary u: CollectAssignedInExpr(u.Operand, set, enterFn); break;
            case AstCall c: CollectAssignedInExpr(c.Callee, set, enterFn); foreach (var a in c.Args) CollectAssignedInExpr(a, set, enterFn); break;
            case AstNew n: CollectAssignedInExpr(n.Callee, set, enterFn); foreach (var a in n.Args) CollectAssignedInExpr(a, set, enterFn); break;
            case AstMember m: CollectAssignedInExpr(m.Object, set, enterFn); CollectAssignedInExpr(m.KeyExpr, set, enterFn); break;
            case AstConditional cd: CollectAssignedInExpr(cd.Condition, set, enterFn); CollectAssignedInExpr(cd.ThenExpr, set, enterFn); CollectAssignedInExpr(cd.ElseExpr, set, enterFn); break;
            case AstArrayLiteral al: foreach (var i in al.Items) CollectAssignedInExpr(i.Value, set, enterFn); break;
            case AstObjectLiteral ol: foreach (var i in ol.Items) { CollectAssignedInExpr(i.KeyExpr, set, enterFn); CollectAssignedInExpr(i.Value, set, enterFn); } break;
            case AstClassExpr ce:
                CollectAssignedInExpr(ce.SuperClass, set, enterFn);
                foreach (var m in ce.Members) CollectAssignedInExpr(m.Value, set, enterFn);
                break;
        }
    }

    // ==================== Traversal into nested functions ====================

    static void VisitNestedFunctions(AstBlock b, Action<AstFunctionExpr> visit)
    {
        foreach (var s in b.Statements) VisitFnInStmt(s, visit, false);
    }

    static void VisitFnInStmt(AstStmt s, Action<AstFunctionExpr> visit, bool insideFn)
    {
        switch (s)
        {
            case AstExprStmt es: VisitFnInExpr(es.Expr, visit, insideFn); break;
            case AstReturn r: VisitFnInExpr(r.Value, visit, insideFn); break;
            case AstThrow t: VisitFnInExpr(t.Value, visit, insideFn); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) VisitFnInExpr(d.Init, visit, insideFn); break;
            case AstIf i:
                VisitFnInExpr(i.Condition, visit, insideFn);
                foreach (var x in i.Then.Statements) VisitFnInStmt(x, visit, insideFn);
                if (i.Else != null) foreach (var x in i.Else.Statements) VisitFnInStmt(x, visit, insideFn);
                break;
            case AstWhile w: VisitFnInExpr(w.Condition, visit, insideFn); foreach (var x in w.Body.Statements) VisitFnInStmt(x, visit, insideFn); break;
            case AstDoWhile dw: VisitFnInExpr(dw.Condition, visit, insideFn); foreach (var x in dw.Body.Statements) VisitFnInStmt(x, visit, insideFn); break;
            case AstForOf fo: VisitFnInExpr(fo.Iterable, visit, insideFn); foreach (var x in fo.Body.Statements) VisitFnInStmt(x, visit, insideFn); break;
            case AstClassicFor cf:
                VisitFnInExpr(cf.Init, visit, insideFn); VisitFnInExpr(cf.Condition, visit, insideFn);
                foreach (var e in cf.Inc) VisitFnInExpr(e, visit, insideFn);
                foreach (var x in cf.Body.Statements) VisitFnInStmt(x, visit, insideFn);
                break;
            case AstSwitch sw:
                VisitFnInExpr(sw.Discriminant, visit, insideFn);
                foreach (var c in sw.Cases) { foreach (var l in c.Labels) VisitFnInExpr(l, visit, insideFn); foreach (var x in c.Body.Statements) VisitFnInStmt(x, visit, insideFn); }
                break;
            case AstTryCatch tc:
                foreach (var x in tc.TryBody.Statements) VisitFnInStmt(x, visit, insideFn);
                foreach (var x in tc.CatchBody.Statements) VisitFnInStmt(x, visit, insideFn);
                if (tc.FinallyBody != null) foreach (var x in tc.FinallyBody.Statements) VisitFnInStmt(x, visit, insideFn);
                break;
            case AstFunctionDecl fd:
                CleanFunction(fd.Body, fd.Args);
                break;
            case AstIteratorStart its:
                VisitFnInExpr(its.Iterable, visit, insideFn);
                break;
        }
    }

    static void VisitFnInExpr(AstExpr? e, Action<AstFunctionExpr> visit, bool insideFn)
    {
        if (e == null) return;
        switch (e)
        {
            case AstFunctionExpr fn:
                visit(fn);
                break;
            case AstBinary b: VisitFnInExpr(b.Left, visit, insideFn); VisitFnInExpr(b.Right, visit, insideFn); break;
            case AstUnary u: VisitFnInExpr(u.Operand, visit, insideFn); break;
            case AstCall c: VisitFnInExpr(c.Callee, visit, insideFn); foreach (var a in c.Args) VisitFnInExpr(a, visit, insideFn); break;
            case AstNew n: VisitFnInExpr(n.Callee, visit, insideFn); foreach (var a in n.Args) VisitFnInExpr(a, visit, insideFn); break;
            case AstMember m: VisitFnInExpr(m.Object, visit, insideFn); VisitFnInExpr(m.KeyExpr, visit, insideFn); break;
            case AstAssignExpr a: VisitFnInExpr(a.Target, visit, insideFn); VisitFnInExpr(a.Value, visit, insideFn); break;
            case AstConditional cd: VisitFnInExpr(cd.Condition, visit, insideFn); VisitFnInExpr(cd.ThenExpr, visit, insideFn); VisitFnInExpr(cd.ElseExpr, visit, insideFn); break;
            case AstArrayLiteral al: foreach (var i in al.Items) VisitFnInExpr(i.Value, visit, insideFn); break;
            case AstObjectLiteral ol: foreach (var i in ol.Items) { VisitFnInExpr(i.KeyExpr, visit, insideFn); VisitFnInExpr(i.Value, visit, insideFn); } break;
            case AstClassExpr ce:
                VisitFnInExpr(ce.SuperClass, visit, insideFn);
                foreach (var m in ce.Members) VisitFnInExpr(m.Value, visit, insideFn);
                break;
        }
    }

    // ==================== Side effects & exhaustive read counting ====================

    static bool HasSideEffects(AstExpr e)
    {
        if (e == null) return false;
        switch (e)
        {
            case AstCall: case AstNew: case AstAssignExpr: return true;
            case AstUnary u: return u.Op == "++" || u.Op == "--" || HasSideEffects(u.Operand);
            case AstBinary b: return HasSideEffects(b.Left) || HasSideEffects(b.Right);
            case AstMember m: return HasSideEffects(m.Object) || (m.KeyExpr != null && HasSideEffects(m.KeyExpr));
            case AstConditional c: return HasSideEffects(c.Condition) || HasSideEffects(c.ThenExpr) || HasSideEffects(c.ElseExpr);
            case AstArrayLiteral al: return al.Items.Any(i => HasSideEffects(i.Value));
            case AstObjectLiteral ol: return ol.Items.Any(i => HasSideEffects(i.Value));
            default: return false;
        }
    }

    static void CountStmtReads(AstStmt s, Dictionary<string, int> r, bool enterFunctions)
    {
        void Add(string n) => r[n] = r.GetValueOrDefault(n, 0) + 1;
        switch (s)
        {
            case AstExprStmt es: CountExprReads(es.Expr, Add, enterFunctions); break;
            case AstReturn ret: CountExprReads(ret.Value, Add, enterFunctions); break;
            case AstThrow t: CountExprReads(t.Value, Add, enterFunctions); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) CountExprReads(d.Init, Add, enterFunctions); break;
            case AstIf i:
                CountExprReads(i.Condition, Add, enterFunctions);
                foreach (var x in i.Then.Statements) CountStmtReads(x, r, enterFunctions);
                if (i.Else != null) foreach (var x in i.Else.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstWhile w:
                CountExprReads(w.Condition, Add, enterFunctions);
                foreach (var x in w.Body.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstDoWhile dw:
                foreach (var x in dw.Body.Statements) CountStmtReads(x, r, enterFunctions);
                CountExprReads(dw.Condition, Add, enterFunctions);
                break;
            case AstForOf fo:
                CountExprReads(fo.Iterable, Add, enterFunctions);
                foreach (var x in fo.Body.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstClassicFor cf:
                CountExprReads(cf.Init, Add, enterFunctions); CountExprReads(cf.Condition, Add, enterFunctions);
                foreach (var e in cf.Inc) CountExprReads(e, Add, enterFunctions);
                foreach (var x in cf.Body.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstSwitch sw:
                CountExprReads(sw.Discriminant, Add, enterFunctions);
                foreach (var c in sw.Cases)
                {
                    foreach (var l in c.Labels) CountExprReads(l, Add, enterFunctions);
                    foreach (var x in c.Body.Statements) CountStmtReads(x, r, enterFunctions);
                }
                break;
            case AstTryCatch tc:
                foreach (var x in tc.TryBody.Statements) CountStmtReads(x, r, enterFunctions);
                foreach (var x in tc.CatchBody.Statements) CountStmtReads(x, r, enterFunctions);
                if (tc.FinallyBody != null) foreach (var x in tc.FinallyBody.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstFunctionDecl fd:
                if (enterFunctions) foreach (var x in fd.Body.Statements) CountStmtReads(x, r, enterFunctions);
                break;
            case AstIteratorStart its:
                CountExprReads(its.Iterable, Add, enterFunctions);
                break;
            case AstBreak: case AstContinue: case AstRaw:
                break;
            default:
                throw new NotSupportedException("DeadStorePass unknown stmt: " + s.GetType().Name);
        }
    }

    static void CountExprReads(AstExpr? e, Action<string> add, bool enterFunctions)
    {
        if (e == null) return;
        switch (e)
        {
            case AstIdentifier id: add(id.Name); break;
            case AstLiteral: case AstIteratorValue: break;
            case AstBinary b: CountExprReads(b.Left, add, enterFunctions); CountExprReads(b.Right, add, enterFunctions); break;
            case AstUnary u: CountExprReads(u.Operand, add, enterFunctions); break;
            case AstCall c: CountExprReads(c.Callee, add, enterFunctions); foreach (var a in c.Args) CountExprReads(a, add, enterFunctions); break;
            case AstNew n: CountExprReads(n.Callee, add, enterFunctions); foreach (var a in n.Args) CountExprReads(a, add, enterFunctions); break;
            case AstMember m: CountExprReads(m.Object, add, enterFunctions); CountExprReads(m.KeyExpr, add, enterFunctions); break;
            case AstAssignExpr a:
                if (a.Target is AstIdentifier) { }
                else CountExprReads(a.Target, add, enterFunctions);
                CountExprReads(a.Value, add, enterFunctions);
                break;
            case AstConditional cd: CountExprReads(cd.Condition, add, enterFunctions); CountExprReads(cd.ThenExpr, add, enterFunctions); CountExprReads(cd.ElseExpr, add, enterFunctions); break;
            case AstArrayLiteral al: foreach (var i in al.Items) { if (i.KeyExpr != null) CountExprReads(i.KeyExpr, add, enterFunctions); CountExprReads(i.Value, add, enterFunctions); } break;
            case AstObjectLiteral ol: foreach (var i in ol.Items) { if (i.KeyExpr != null) CountExprReads(i.KeyExpr, add, enterFunctions); CountExprReads(i.Value, add, enterFunctions); } break;
            case AstFunctionExpr fn:
                if (enterFunctions)
                {
                    var sub2 = new Dictionary<string, int>();
                    foreach (var x in fn.Body.Statements) CountStmtReads(x, sub2, true);
                    foreach (var kv in sub2) for (int kk = 0; kk < kv.Value; kk++) add(kv.Key);
                }
                break;
            case AstClassExpr ce:
                CountExprReads(ce.SuperClass, add, enterFunctions);
                foreach (var m in ce.Members) { CountExprReads(m.KeyExpr, add, enterFunctions); CountExprReads(m.Value, add, enterFunctions); }
                break;
            default:
                throw new NotSupportedException("DeadStorePass unknown expr: " + e.GetType().Name);
        }
    }
}
