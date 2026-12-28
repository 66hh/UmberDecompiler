// Copyright (c) 2026 66hh
// Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
// SPDX-License-Identifier: LicenseRef-MITNC-1.0

using EvilDecompiler.Decompiler.AST;

namespace QjsBridge;

public static class CatchVarRenamer
{
    public static void Run(AstBlock body)
    {
        RunBlock(body);
    }

    public static void ReplaceUndefLocal(AstBlock body)
    {
        // Runs per function body scope; replaces u_undef reads with literal undefined and removes its init store.
        CleanUndefInFunction(body);
    }

    static void CleanUndefInFunction(AstBlock b)
    {
        foreach (var st in b.Statements) FindAndCleanNestedFnUndef(st);
        b.Statements.RemoveAll(st => st is AstExprStmt es && es.Expr is AstAssignExpr ae && ae.Target is AstIdentifier id && id.Name == "u_undef");
        for (int i = 0; i < b.Statements.Count; i++)
        {
            if (b.Statements[i] is AstFunctionDecl) continue;
            b.Statements[i] = MapUndefStmt(b.Statements[i]);
        }
    }

    static void FindAndCleanNestedFnUndef(AstStmt s)
    {
        switch (s)
        {
            case AstFunctionDecl fd: CleanUndefInFunction(fd.Body); return;
            case AstIf i:
                foreach (var x in i.Then.Statements) FindAndCleanNestedFnUndef(x);
                if (i.Else != null) foreach (var x in i.Else.Statements) FindAndCleanNestedFnUndef(x);
                break;
            case AstWhile w: foreach (var x in w.Body.Statements) FindAndCleanNestedFnUndef(x); break;
            case AstTryCatch tc:
                foreach (var x in tc.TryBody.Statements) FindAndCleanNestedFnUndef(x);
                foreach (var x in tc.CatchBody.Statements) FindAndCleanNestedFnUndef(x);
                break;
        }
    }

    static AstStmt MapUndefStmt(AstStmt s)
    {
        switch (s)
        {
            case AstExprStmt es: return new AstExprStmt(MapUndefExpr(es.Expr));
            case AstReturn r: return new AstReturn { Value = r.Value != null ? MapUndefExpr(r.Value) : null };
            case AstThrow t: return new AstThrow { Value = t.Value != null ? MapUndefExpr(t.Value) : null };
            case AstVarDecl vd:
                for (int i = 0; i < vd.Declarations.Count; i++) { var (n, init) = vd.Declarations[i]; vd.Declarations[i] = (n, init != null ? MapUndefExpr(init) : null); }
                return vd;
            case AstIf i:
                i.Condition = MapUndefExpr(i.Condition);
                for (int k = 0; k < i.Then.Statements.Count; k++) if (!(i.Then.Statements[k] is AstFunctionDecl)) i.Then.Statements[k] = MapUndefStmt(i.Then.Statements[k]);
                if (i.Else != null) for (int k = 0; k < i.Else.Statements.Count; k++) if (!(i.Else.Statements[k] is AstFunctionDecl)) i.Else.Statements[k] = MapUndefStmt(i.Else.Statements[k]);
                return i;
            case AstWhile w: w.Condition = MapUndefExpr(w.Condition); for (int k = 0; k < w.Body.Statements.Count; k++) w.Body.Statements[k] = MapUndefStmt(w.Body.Statements[k]); return w;
            case AstTryCatch tc:
                for (int k = 0; k < tc.TryBody.Statements.Count; k++) tc.TryBody.Statements[k] = MapUndefStmt(tc.TryBody.Statements[k]);
                for (int k = 0; k < tc.CatchBody.Statements.Count; k++) tc.CatchBody.Statements[k] = MapUndefStmt(tc.CatchBody.Statements[k]);
                return tc;
            default: return s;
        }
    }

    static AstExpr MapUndefExpr(AstExpr? e)
    {
        if (e == null) return null!;
        switch (e)
        {
            case AstIdentifier id: return id.Name == "u_undef" ? new AstLiteral("undefined") : id;
            case AstLiteral: case AstIteratorValue: return e;
            case AstBinary b: b.Left = MapUndefExpr(b.Left); b.Right = MapUndefExpr(b.Right); return b;
            case AstUnary u: u.Operand = MapUndefExpr(u.Operand); return u;
            case AstCall c: c.Callee = MapUndefExpr(c.Callee); for (int i = 0; i < c.Args.Count; i++) c.Args[i] = MapUndefExpr(c.Args[i]); return c;
            case AstNew n: n.Callee = MapUndefExpr(n.Callee); for (int i = 0; i < n.Args.Count; i++) n.Args[i] = MapUndefExpr(n.Args[i]); return n;
            case AstMember m: m.Object = MapUndefExpr(m.Object); m.KeyExpr = m.KeyExpr != null ? MapUndefExpr(m.KeyExpr) : null; return m;
            case AstAssignExpr a:
                if (a.Target is AstIdentifier tid && tid.Name == "u_undef")
                    return new AstAssignExpr(new AstIdentifier("u_undef"), MapUndefExpr(a.Value));
                a.Target = MapUndefExpr(a.Target); a.Value = MapUndefExpr(a.Value); return a;
            case AstConditional cd: cd.Condition = MapUndefExpr(cd.Condition); cd.ThenExpr = MapUndefExpr(cd.ThenExpr); cd.ElseExpr = MapUndefExpr(cd.ElseExpr); return cd;
            case AstArrayLiteral al: foreach (var it in al.Items) { it.KeyExpr = it.KeyExpr != null ? MapUndefExpr(it.KeyExpr) : null; it.Value = MapUndefExpr(it.Value); } return al;
            case AstObjectLiteral ol: foreach (var it in ol.Items) { it.KeyExpr = it.KeyExpr != null ? MapUndefExpr(it.KeyExpr) : null; it.Value = MapUndefExpr(it.Value); } return ol;
            case AstFunctionExpr fn:
                CleanUndefInFunction(fn.Body);
                return fn;
            case AstClassExpr ce:
                ce.SuperClass = ce.SuperClass != null ? MapUndefExpr(ce.SuperClass) : null;
                foreach (var m in ce.Members) { m.KeyExpr = m.KeyExpr != null ? MapUndefExpr(m.KeyExpr) : null; m.Value = m.Value != null ? MapUndefExpr(m.Value) : m.Value; }
                return ce;
            default: return e;
        }
    }

    static void RunBlock(AstBlock b)
    {
        foreach (var st in b.Statements) RunStmt(st);
    }

    static void RunStmt(AstStmt s)
    {
        switch (s)
        {
            case AstTryCatch tc:
                RunBlock(tc.TryBody);
                string oldN = tc.CatchVar;
                if (!string.IsNullOrEmpty(oldN))
                {
                    string newN = "e";
                    int k = 0;
                    var used = new HashSet<string>();
                    CollectReads(tc.CatchBody, used);
                    while (used.Contains(newN)) newN = "e" + (++k);
                    if (oldN != newN)
                        RenameInBlock(tc.CatchBody, oldN, newN);
                    tc.CatchVar = newN;
                }
                RunBlock(tc.CatchBody);
                if (tc.FinallyBody != null) RunBlock(tc.FinallyBody);
                break;
            case AstIf i:
                RunBlock(i.Then);
                if (i.Else != null) RunBlock(i.Else);
                break;
            case AstWhile w: RunBlock(w.Body); break;
            case AstDoWhile dw: RunBlock(dw.Body); break;
            case AstForOf fo: RunBlock(fo.Body); break;
            case AstClassicFor cf: RunBlock(cf.Body); break;
            case AstSwitch sw: foreach (var c in sw.Cases) RunBlock(c.Body); break;
            case AstFunctionDecl fd: RunBlock(fd.Body); break;
        }
    }

    static void CollectReads(AstBlock b, HashSet<string> set)
    {
        foreach (var s in b.Statements) CollectStmtIds(s, set);
    }

    static void CollectStmtIds(AstStmt s, HashSet<string> set)
    {
        foreach (var id in ReadIdsStmt(s)) set.Add(id);
    }

    static IEnumerable<string> ReadIdsStmt(AstStmt s)
    {
        var list = new List<string>();
        switch (s)
        {
            case AstExprStmt es: CollectExprIds(es.Expr, list, true); break;
            case AstReturn r: CollectExprIds(r.Value, list, true); break;
            case AstThrow t: CollectExprIds(t.Value, list, true); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) CollectExprIds(d.Init, list, true); break;
            case AstIf i:
                CollectExprIds(i.Condition, list, true);
                foreach (var x in i.Then.Statements) list.AddRange(ReadIdsStmt(x));
                if (i.Else != null) foreach (var x in i.Else.Statements) list.AddRange(ReadIdsStmt(x));
                break;
            case AstWhile w: CollectExprIds(w.Condition, list, true); foreach (var x in w.Body.Statements) list.AddRange(ReadIdsStmt(x)); break;
            case AstDoWhile dw: foreach (var x in dw.Body.Statements) list.AddRange(ReadIdsStmt(x)); CollectExprIds(dw.Condition, list, true); break;
            case AstForOf fo: CollectExprIds(fo.Iterable, list, true); foreach (var x in fo.Body.Statements) list.AddRange(ReadIdsStmt(x)); break;
            case AstClassicFor cf:
                CollectExprIds(cf.Init, list, true); CollectExprIds(cf.Condition, list, true);
                foreach (var e in cf.Inc) CollectExprIds(e, list, true);
                foreach (var x in cf.Body.Statements) list.AddRange(ReadIdsStmt(x));
                break;
            case AstTryCatch tc:
                foreach (var x in tc.TryBody.Statements) list.AddRange(ReadIdsStmt(x));
                if (tc.CatchVar != null) list.Add(tc.CatchVar);
                foreach (var x in tc.CatchBody.Statements) list.AddRange(ReadIdsStmt(x));
                if (tc.FinallyBody != null) foreach (var x in tc.FinallyBody.Statements) list.AddRange(ReadIdsStmt(x));
                break;
            case AstFunctionDecl fd: foreach (var x in fd.Body.Statements) list.AddRange(ReadIdsStmt(x)); break;
        }
        return list;
    }

    static void CollectExprIds(AstExpr? e, List<string> outList, bool enterFn)
    {
        if (e == null) return;
        switch (e)
        {
            case AstIdentifier id: outList.Add(id.Name); break;
            case AstBinary b: CollectExprIds(b.Left, outList, enterFn); CollectExprIds(b.Right, outList, enterFn); break;
            case AstUnary u: CollectExprIds(u.Operand, outList, enterFn); break;
            case AstCall c: CollectExprIds(c.Callee, outList, enterFn); foreach (var a in c.Args) CollectExprIds(a, outList, enterFn); break;
            case AstNew n: CollectExprIds(n.Callee, outList, enterFn); foreach (var a in n.Args) CollectExprIds(a, outList, enterFn); break;
            case AstMember m: CollectExprIds(m.Object, outList, enterFn); CollectExprIds(m.KeyExpr, outList, enterFn); break;
            case AstAssignExpr a: if (!(a.Target is AstIdentifier)) CollectExprIds(a.Target, outList, enterFn); CollectExprIds(a.Value, outList, enterFn); break;
            case AstConditional cd: CollectExprIds(cd.Condition, outList, enterFn); CollectExprIds(cd.ThenExpr, outList, enterFn); CollectExprIds(cd.ElseExpr, outList, enterFn); break;
            case AstArrayLiteral al: foreach (var i in al.Items) { CollectExprIds(i.KeyExpr, outList, enterFn); CollectExprIds(i.Value, outList, enterFn); } break;
            case AstObjectLiteral ol: foreach (var i in ol.Items) { CollectExprIds(i.KeyExpr, outList, enterFn); CollectExprIds(i.Value, outList, enterFn); } break;
            case AstFunctionExpr fn: if (enterFn) foreach (var x in fn.Body.Statements) { var tmp = new List<string>(); CollectStmtIdsDeep(x, tmp); outList.AddRange(tmp); } break;
            case AstClassExpr ce: CollectExprIds(ce.SuperClass, outList, enterFn); foreach (var m in ce.Members) { CollectExprIds(m.KeyExpr, outList, enterFn); CollectExprIds(m.Value, outList, enterFn); } break;
        }
    }

    static void CollectStmtIdsDeep(AstStmt s, List<string> outList)
    {
        switch (s)
        {
            case AstExprStmt es: CollectExprIds(es.Expr, outList, true); break;
            case AstReturn r: CollectExprIds(r.Value, outList, true); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) CollectExprIds(d.Init, outList, true); break;
            case AstIf i:
                CollectExprIds(i.Condition, outList, true);
                foreach (var x in i.Then.Statements) CollectStmtIdsDeep(x, outList);
                if (i.Else != null) foreach (var x in i.Else.Statements) CollectStmtIdsDeep(x, outList);
                break;
            case AstTryCatch tc:
                foreach (var x in tc.TryBody.Statements) CollectStmtIdsDeep(x, outList);
                foreach (var x in tc.CatchBody.Statements) CollectStmtIdsDeep(x, outList);
                break;
            default:
                foreach (var n in ReadIdsStmt(s)) outList.Add(n);
                break;
        }
    }

    static void RenameInBlock(AstBlock b, string o, string n)
    {
        for (int i = 0; i < b.Statements.Count; i++) b.Statements[i] = RenameStmt(b.Statements[i], o, n);
    }

    static AstStmt RenameStmt(AstStmt s, string o, string n)
    {
        switch (s)
        {
            case AstExprStmt es: return new AstExprStmt(RenameExpr(es.Expr, o, n)!);
            case AstReturn r: r.Value = r.Value != null ? RenameExpr(r.Value, o, n) : null; return r;
            case AstThrow t: t.Value = t.Value != null ? RenameExpr(t.Value, o, n) : t.Value; return t;
            case AstVarDecl vd:
                for (int i = 0; i < vd.Declarations.Count; i++)
                {
                    var (dn, init) = vd.Declarations[i];
                    vd.Declarations[i] = (dn, init != null ? RenameExpr(init, o, n) : null);
                }
                return vd;
            case AstIf i:
                i.Condition = RenameExpr(i.Condition, o, n)!;
                RenameInBlock(i.Then, o, n);
                if (i.Else != null) RenameInBlock(i.Else, o, n);
                return i;
            case AstWhile w: w.Condition = RenameExpr(w.Condition, o, n)!; RenameInBlock(w.Body, o, n); return w;
            case AstDoWhile dw: dw.Condition = RenameExpr(dw.Condition, o, n)!; RenameInBlock(dw.Body, o, n); return dw;
            case AstForOf fo: fo.Iterable = RenameExpr(fo.Iterable, o, n)!; RenameInBlock(fo.Body, o, n); return fo;
            case AstClassicFor cf:
                cf.Init = cf.Init != null ? RenameExpr(cf.Init, o, n) : null;
                cf.Condition = cf.Condition != null ? RenameExpr(cf.Condition, o, n) : null;
                for (int i = 0; i < cf.Inc.Count; i++) cf.Inc[i] = RenameExpr(cf.Inc[i], o, n)!;
                RenameInBlock(cf.Body, o, n);
                return cf;
            case AstTryCatch tc:
                RenameInBlock(tc.TryBody, o, n);
                if (tc.CatchVar != o) RenameInBlock(tc.CatchBody, o, n);
                if (tc.FinallyBody != null) RenameInBlock(tc.FinallyBody, o, n);
                return tc;
            case AstFunctionDecl fd:
                if (!fd.Args.Contains(o)) RenameInBlock(fd.Body, o, n);
                return fd;
            default:
                return s;
        }
    }

    static AstExpr? RenameExpr(AstExpr? e, string o, string n)
    {
        if (e == null) return null;
        switch (e)
        {
            case AstIdentifier id: return id.Name == o ? new AstIdentifier(n) { IsCompilerTemp = id.IsCompilerTemp } : id;
            case AstLiteral: case AstIteratorValue: return e;
            case AstBinary b: b.Left = RenameExpr(b.Left, o, n)!; b.Right = RenameExpr(b.Right, o, n)!; return b;
            case AstUnary u: u.Operand = RenameExpr(u.Operand, o, n)!; return u;
            case AstCall c:
                c.Callee = RenameExpr(c.Callee, o, n)!;
                for (int i = 0; i < c.Args.Count; i++) c.Args[i] = RenameExpr(c.Args[i], o, n)!;
                return c;
            case AstNew nw:
                nw.Callee = RenameExpr(nw.Callee, o, n)!;
                for (int i = 0; i < nw.Args.Count; i++) nw.Args[i] = RenameExpr(nw.Args[i], o, n)!;
                return nw;
            case AstMember m:
                m.Object = RenameExpr(m.Object, o, n)!;
                m.KeyExpr = m.KeyExpr != null ? RenameExpr(m.KeyExpr, o, n) : null;
                return m;
            case AstAssignExpr a:
                a.Target = RenameExpr(a.Target, o, n)!;
                a.Value = RenameExpr(a.Value, o, n)!;
                return a;
            case AstConditional cd:
                cd.Condition = RenameExpr(cd.Condition, o, n)!;
                cd.ThenExpr = RenameExpr(cd.ThenExpr, o, n)!;
                cd.ElseExpr = RenameExpr(cd.ElseExpr, o, n)!;
                return cd;
            case AstArrayLiteral al:
                foreach (var it in al.Items) { it.KeyExpr = it.KeyExpr != null ? RenameExpr(it.KeyExpr, o, n) : null; it.Value = RenameExpr(it.Value, o, n)!; }
                return al;
            case AstObjectLiteral ol:
                foreach (var it in ol.Items) { it.KeyExpr = it.KeyExpr != null ? RenameExpr(it.KeyExpr, o, n) : null; it.Value = RenameExpr(it.Value, o, n)!; }
                return ol;
            case AstFunctionExpr fn:
                if (!fn.Args.Contains(o)) RenameInBlock(fn.Body, o, n);
                return fn;
            case AstClassExpr ce:
                ce.SuperClass = ce.SuperClass != null ? RenameExpr(ce.SuperClass, o, n) : null;
                foreach (var m in ce.Members) { m.KeyExpr = m.KeyExpr != null ? RenameExpr(m.KeyExpr, o, n) : null; m.Value = m.Value != null ? RenameExpr(m.Value, o, n) : m.Value; }
                return ce;
            default:
                throw new NotSupportedException("CatchVarRenamer unknown expr: " + e.GetType().Name);
        }
    }
}
