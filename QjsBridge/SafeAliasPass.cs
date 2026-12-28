// Copyright (c) 2026 66hh
// Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
// SPDX-License-Identifier: LicenseRef-MITNC-1.0

using EvilDecompiler.Decompiler.AST;

namespace QjsBridge;

/// <summary>
/// Sound forward alias propagation: only propagates local identifier -> identifier or primitive literal.
/// Never inlines objects, arrays, calls, member reads, or global names. Never removes assignments.
/// </summary>
public static class SafeAliasPass
{
    static bool IsLocalIdent(string n)
    {
        if (n.Length < 2) return false;
        if (!(n[0] == 'l' || n[0] == 'a')) return false;
        for (int i = 1; i < n.Length; i++) if (!char.IsDigit(n[i])) return false;
        return true;
    }

    public static void Run(AstBlock b)
    {
        foreach (var s in b.Statements)
        {
            switch (s)
            {
                case AstIf i: Run(i.Then); if (i.Else != null) Run(i.Else); break;
                case AstWhile w: Run(w.Body); break;
                case AstDoWhile dw: Run(dw.Body); break;
                case AstForOf fo: Run(fo.Body); break;
                case AstClassicFor cf: Run(cf.Body); break;
                case AstTryCatch tc:
                    Run(tc.TryBody); Run(tc.CatchBody);
                    if (tc.FinallyBody != null) Run(tc.FinallyBody);
                    break;
            }
        }

        var env = new Dictionary<string, AstExpr>();
        for (int idx = 0; idx < b.Statements.Count; idx++)
        {
            var st = b.Statements[idx];
            if (st is AstIf || st is AstWhile || st is AstDoWhile || st is AstForOf || st is AstClassicFor || st is AstTryCatch || st is AstSwitch)
            {
                env.Clear();
                continue;
            }

            if (st is AstExprStmt esAssign && esAssign.Expr is AstAssignExpr ae && ae.Target is AstIdentifier tid)
            {
                var val = Subst(ae.Value, env);
                InvalidateContaining(env, tid.Name);
                if (IsLocalIdent(tid.Name) && IsSafeLeaf(val))
                    env[tid.Name] = CloneLeaf(val);
                b.Statements[idx] = new AstExprStmt(new AstAssignExpr(new AstIdentifier(tid.Name), val));
                continue;
            }

            switch (st)
            {
                case AstExprStmt es: b.Statements[idx] = new AstExprStmt(Subst(es.Expr, env)); break;
                case AstReturn r: b.Statements[idx] = new AstReturn { Value = r.Value != null ? Subst(r.Value, env) : null }; break;
                case AstThrow t: b.Statements[idx] = new AstThrow { Value = t.Value != null ? Subst(t.Value, env) : null }; break;
            }
        }
    }

    static bool IsSafeLeaf(AstExpr e)
        => e is AstLiteral || (e is AstIdentifier id && IsLocalIdent(id.Name));

    static AstExpr CloneLeaf(AstExpr e)
        => e is AstIdentifier id ? new AstIdentifier(id.Name) : new AstLiteral(((AstLiteral)e).Text);

    static void InvalidateContaining(Dictionary<string, AstExpr> env, string localName)
    {
        var del = env.Where(kv => kv.Key == localName || ContainsIdent(kv.Value, localName)).Select(kv => kv.Key).ToList();
        foreach (var k in del) env.Remove(k);
    }

    static bool ContainsIdent(AstExpr e, string name)
    {
        if (e == null) return false;
        switch (e)
        {
            case AstIdentifier id: return id.Name == name;
            case AstBinary b: return ContainsIdent(b.Left, name) || ContainsIdent(b.Right, name);
            case AstUnary u: return ContainsIdent(u.Operand, name);
            case AstCall c: return ContainsIdent(c.Callee, name) || c.Args.Any(a => ContainsIdent(a, name));
            case AstNew n: return ContainsIdent(n.Callee, name) || n.Args.Any(a => ContainsIdent(a, name));
            case AstMember m: return ContainsIdent(m.Object, name) || (m.KeyExpr != null && ContainsIdent(m.KeyExpr, name));
            case AstAssignExpr a: return ContainsIdent(a.Target, name) || ContainsIdent(a.Value, name);
            case AstConditional cd: return ContainsIdent(cd.Condition, name) || ContainsIdent(cd.ThenExpr, name) || ContainsIdent(cd.ElseExpr, name);
            default: return false;
        }
    }

    static AstExpr Subst(AstExpr e, Dictionary<string, AstExpr> env)
    {
        if (e == null) return e!;
        switch (e)
        {
            case AstIdentifier id:
                return env.TryGetValue(id.Name, out var rep) ? CloneLeaf(rep) : new AstIdentifier(id.Name) { IsCompilerTemp = id.IsCompilerTemp };
            case AstLiteral l: return new AstLiteral(l.Text);
            case AstBinary b: return new AstBinary(b.Op, Subst(b.Left, env), Subst(b.Right, env), b.OpPrecedence);
            case AstUnary u: return new AstUnary(u.Op, Subst(u.Operand, env)) { IsPrefix = u.IsPrefix };
            case AstCall c: { var nc = new AstCall(Subst(c.Callee, env)); foreach (var a in c.Args) nc.Args.Add(Subst(a, env)); return nc; }
            case AstNew n: { var nn = new AstNew(Subst(n.Callee, env)); foreach (var a in n.Args) nn.Args.Add(Subst(a, env)); return nn; }
            case AstMember m: return m.KeyExpr != null ? new AstMember(Subst(m.Object, env), Subst(m.KeyExpr, env)) : new AstMember(Subst(m.Object, env), m.KeyName!);
            case AstAssignExpr a: return new AstAssignExpr(a.Target, Subst(a.Value, env));
            case AstConditional cd: return new AstConditional(Subst(cd.Condition, env), Subst(cd.ThenExpr, env), Subst(cd.ElseExpr, env));
            case AstArrayLiteral al: { var na = new AstArrayLiteral(); foreach (var it in al.Items) na.Items.Add(new AstObjectItem { Key = it.Key, KeyExpr = it.KeyExpr != null ? Subst(it.KeyExpr, env) : null, Value = Subst(it.Value, env), IsSpread = it.IsSpread }); return na; }
            case AstObjectLiteral ol: { var no = new AstObjectLiteral(); foreach (var it in ol.Items) no.Items.Add(new AstObjectItem { Key = it.Key, KeyExpr = it.KeyExpr != null ? Subst(it.KeyExpr, env) : null, Value = Subst(it.Value, env), IsSpread = it.IsSpread }); return no; }
            default: return e;
        }
    }
}
