// Copyright (c) 2026 66hh
// Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
// SPDX-License-Identifier: LicenseRef-MITNC-1.0

using System.Text;
using System.Text.Json;
using EvilDecompiler.ByteCode.Type;
using EvilDecompiler.Decompiler;
using EvilDecompiler.Decompiler.AST;
using EvilDecompiler.JsObject;
using EvilDecompiler.JsObject.Types;
using EvilDecompiler.JsObject.Types.Objects;

namespace QjsBridge;

public static class Program
{
    static Dictionary<string, int> opIndexByName = new();
    static Dictionary<string, int> atomCache = new();
    static AtomSet atoms = new AtomSet();

    static int GetAtom(string s)
    {
        if (atomCache.TryGetValue(s, out int id)) return id;
        int newId = atoms.Add(new JsString(s));
        atomCache[s] = newId;
        return newId;
    }

    static int GetOpIndex(string name)
    {
        if (opIndexByName.TryGetValue(name, out int idx)) return idx;
        throw new Exception("Unknown QuickJS opcode name: " + name);
    }

    static byte[] EncodeFunctionCode(JsonElement codeEl, Dictionary<int, uint>? cpOverride = null)
    {
        var items = new List<JsonElement>();
        foreach (var el in codeEl.EnumerateArray()) items.Add(el);

        var labelPc = new Dictionary<string, long>();
        long curPc = 0;
        for (int i = 0; i < items.Count; i++)
        {
            string op = items[i].GetProperty("op").GetString()!;
            if (op == "__label")
                labelPc[items[i].GetProperty("name").GetString()!] = curPc;
            else
                curPc += QuickJsOPCodeInfo.Info[GetOpIndex(op)].Size;
        }

        using var ms = new MemoryStream();
        using var bw = new BinaryWriter(ms);
        long pos = 0;
        for (int i = 0; i < items.Count; i++)
        {
            var item = items[i];
            string opName = item.GetProperty("op").GetString()!;
            if (opName == "__label") continue;

            long insPc = pos;
            int oi = GetOpIndex(opName);
            var info = QuickJsOPCodeInfo.Info[oi];
            bw.Write((byte)oi);
            pos += 1;

            switch (info.Format)
            {
                case QuickJsOPCodeFormat.OP_FMT_none:
                case QuickJsOPCodeFormat.OP_FMT_none_int:
                case QuickJsOPCodeFormat.OP_FMT_npopx:
                case QuickJsOPCodeFormat.OP_FMT_none_loc:
                case QuickJsOPCodeFormat.OP_FMT_none_arg:
                case QuickJsOPCodeFormat.OP_FMT_none_var_ref:
                    break;
                case QuickJsOPCodeFormat.OP_FMT_i32:
                    bw.Write(item.GetProperty("i").GetInt32()); pos += 4; break;
                case QuickJsOPCodeFormat.OP_FMT_const:
                    uint cIdx = (cpOverride != null && cpOverride.TryGetValue(i, out var ov)) ? ov : item.GetProperty("c").GetUInt32();
                    bw.Write(cIdx); pos += 4; break;
                case QuickJsOPCodeFormat.OP_FMT_atom:
                    bw.Write((uint)GetAtom(item.GetProperty("atom").GetString()!)); pos += 4; break;
                case QuickJsOPCodeFormat.OP_FMT_loc:
                    bw.Write((ushort)item.GetProperty("loc").GetInt32()); pos += 2; break;
                case QuickJsOPCodeFormat.OP_FMT_var_ref:
                    bw.Write((ushort)item.GetProperty("ref").GetInt32()); pos += 2; break;
                case QuickJsOPCodeFormat.OP_FMT_u8:
                    bw.Write((byte)item.GetProperty("u").GetInt32()); pos += 1; break;
                case QuickJsOPCodeFormat.OP_FMT_u16:
                    bw.Write((ushort)item.GetProperty("u").GetInt32()); pos += 2; break;
                case QuickJsOPCodeFormat.OP_FMT_arg:
                    bw.Write((ushort)item.GetProperty("arg").GetInt32()); pos += 2; break;
                case QuickJsOPCodeFormat.OP_FMT_npop:
                    bw.Write((ushort)item.GetProperty("argc").GetInt32()); pos += 2; break;
                case QuickJsOPCodeFormat.OP_FMT_label:
                    {
                        string lbl = item.GetProperty("label").GetString()!;
                        if (!labelPc.TryGetValue(lbl, out long targetPc))
                            throw new Exception($"Undefined label {lbl}");
                        int rel = unchecked((int)(targetPc - (insPc + 1)));
                        bw.Write(unchecked((uint)rel)); pos += 4;
                        break;
                    }
                default:
                    throw new Exception($"Unhandled format {info.Format} for op {opName}");
            }
            if (pos - insPc != info.Size)
                throw new Exception($"Size mismatch for {opName}: wrote {pos - insPc}, expected {info.Size}");
        }
        return ms.ToArray();
    }

    public static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.WriteLine("Usage: QjsBridge <manifest.json> <out_dir>");
            return 1;
        }
        Console.OutputEncoding = Encoding.UTF8;
        for (int i = 0; i < QuickJsOPCodeInfo.Info.Count; i++)
        {
            string nm = QuickJsOPCodeInfo.Info[i].Name;
            if (!opIndexByName.ContainsKey(nm)) opIndexByName[nm] = i;
        }

        string manifestPath = args[0];
        string outDir = args[1];
        Directory.CreateDirectory(outDir);
        string fnDir = Path.Combine(outDir, "functions");
        Directory.CreateDirectory(fnDir);
        foreach (var oldJs in Directory.GetFiles(fnDir, "*.js")) File.Delete(oldJs);

        var doc = JsonDocument.Parse(File.ReadAllText(manifestPath, Encoding.UTF8));
        var fnsJson = doc.RootElement.GetProperty("functions").EnumerateArray().ToList();

        var fbById = new Dictionary<int, JsFunctionBytecode>();
        var utf8NoBom = new UTF8Encoding(false);
        var swTotal = System.Diagnostics.Stopwatch.StartNew();

        foreach (var fj in fnsJson)
        {
            int id = fj.GetProperty("id").GetInt32();
            string name = fj.GetProperty("name").GetString() ?? $"f{id}";
            int argCount = fj.GetProperty("argCount").GetInt32();
            int varCount = fj.GetProperty("varCount").GetInt32();

            var argNames = new List<string>();
            if (fj.TryGetProperty("argNames", out var anEl))
                foreach (var n in anEl.EnumerateArray()) argNames.Add(n.GetString()!);
            var locNames = new Dictionary<int, string>();
            if (fj.TryGetProperty("locNames", out var lnEl))
                foreach (var kv in lnEl.EnumerateObject()) locNames[int.Parse(kv.Name)] = kv.Value.GetString()!;

            var vars = new List<VarDef>();
            for (int a = 0; a < argCount; a++)
            {
                string an = a < argNames.Count ? argNames[a] : $"a{a}";
                vars.Add(new VarDef(new BcIdx(GetAtom(an), false), 0, 0, new VarFlag(0)));
            }
            for (int v = 0; v < varCount; v++)
            {
                string ln = v == 900 ? "e" : (locNames.TryGetValue(v, out var custom) ? custom : $"l{v}");
                vars.Add(new VarDef(new BcIdx(GetAtom(ln), false), 0, 0, new VarFlag(0)));
            }

            var cvars = new List<ClosureVarDef>();
            if (fj.TryGetProperty("closureVarDefs", out var cvEl))
            {
                foreach (var cv in cvEl.EnumerateArray())
                {
                    string cname = cv.GetProperty("name").GetString()!;
                    int isLocal = cv.GetProperty("isLocal").GetInt32();
                    int varIdx = cv.GetProperty("varIdx").GetInt32();
                    cvars.Add(new ClosureVarDef(new BcIdx(GetAtom(cname), false), varIdx, new ClosureVarFlag(isLocal)));
                }
            }

            var cpool = new List<JsObject>();
            if (fj.TryGetProperty("consts", out var constsEl))
            {
                foreach (var c in constsEl.EnumerateArray())
                {
                    string t = c.GetProperty("t").GetString()!;
                    if (t == "f") cpool.Add(new JsFloat64(c.GetProperty("v").GetDouble()));
                    else if (t == "inf") cpool.Add(new JsFloat64(double.PositiveInfinity));
                    else if (t == "ninf") cpool.Add(new JsFloat64(double.NegativeInfinity));
                    else if (t == "nan") cpool.Add(new JsFloat64(double.NaN));
                    else if (t == "s") cpool.Add(new JsString(c.GetProperty("v").GetString()!));
                    else if (t == "i") cpool.Add(new JsInt32(c.GetProperty("v").GetInt32()));
                }
            }

            var fb = new JsFunctionBytecode(
                new FunctionFlag(0), 0,
                new BcIdx(GetAtom(name), false),
                (ushort)argCount, (ushort)varCount, (ushort)argCount,
                1024,
                vars, cvars,
                Array.Empty<byte>(), null, cpool
            );
            fbById[id] = fb;
        }

        foreach (var fj in fnsJson)
        {
            int id = fj.GetProperty("id").GetInt32();
            var fb = fbById[id];
            var cpOverride = new Dictionary<int, uint>();
            var childCpIdx = new Dictionary<int, uint>();
            int codeIdx = 0;
            foreach (var el in fj.GetProperty("code").EnumerateArray())
            {
                if (el.GetProperty("op").GetString() == "fclosure")
                {
                    int childId = el.GetProperty("child").GetInt32();
                    if (!childCpIdx.TryGetValue(childId, out uint cpIdx))
                    {
                        cpIdx = (uint)fb.CPool.Count;
                        fb.CPool.Add(fbById[childId]);
                        childCpIdx[childId] = cpIdx;
                    }
                    cpOverride[codeIdx] = cpIdx;
                }
                codeIdx++;
            }
            fb.Bytecode = EncodeFunctionCode(fj.GetProperty("code"), cpOverride);
        }

        var root = new JsFunctionBytecode(
            new FunctionFlag(0), 0, new BcIdx(GetAtom("umber_vm_bundle"), false),
            0, 0, 0, 1024, new List<VarDef>(), new List<ClosureVarDef>(),
            new byte[] { (byte)QuickJsOPCode.OPCodeValue.OP_return_undef },
            null, new List<JsObject> { fbById[0] }
        );

        string jscPath = Path.Combine(outDir, "umber_vm_all.jsc");
        using (var fs = File.Create(jscPath))
            new JsObjectWriter(fs, root, atoms);
        Console.WriteLine($"Wrote .jsc: {jscPath} ({new FileInfo(jscPath).Length} bytes)");

        using (var fs = File.OpenRead(jscPath))
        {
            var reader = new JsObjectReader(fs);
            var topFb = reader.JsObject as JsFunctionBytecode;
            if (topFb == null || reader.Atoms == null || topFb.CPool.Count == 0)
            {
                Console.WriteLine("ERROR: JsObjectReader did not return expected root");
                return 2;
            }
            var fb0 = topFb.CPool[0] as JsFunctionBytecode;
            if (fb0 == null) { Console.WriteLine("ERROR: root CPool[0] not function"); return 2; }

            var rootFn = new AstFunctionExpr();
            var sw = System.Diagnostics.Stopwatch.StartNew();
            QuickJsDecompilerV2.DecompileInto(fb0, reader.Atoms, rootFn);
            SafeAstTidy.Run(rootFn.Body, rootFn.Args);

            var decl = new AstFunctionDecl { Name = "func_0", Args = new List<string>(rootFn.Args), Body = rootFn.Body, IsAsync = rootFn.IsAsync };
            string fullJs = AstPrinter.Print(decl);
            File.WriteAllText(Path.Combine(outDir, "decompiled_from_jsc.js"), fullJs + "\n", utf8NoBom);

            string header = string.Join("\n", new[]
            {
                "// Decompiled inner-VM JS from " + Path.GetFileName(jscPath) + " via EvilDecompilerV2 QuickJsDecompilerV2",
                "// Root function func_0 contains all VM functions as nested fclosure closures.",
                "// Symbols: g_<N> VM global slot; rt_<name> WASM native builtin (elem slot); ev<slot>_<idx> captured env cell; func_<N> VM function N."
            });
            File.WriteAllText(Path.Combine(outDir, "umber_vm_decompiled.js"), header + "\n\n" + fullJs + "\n", utf8NoBom);

            var found = new Dictionary<int, AstFunctionDecl>();
            CollectNamedClosures(rootFn.Body, found);
            foreach (var kv in found)
            {
                File.WriteAllText(Path.Combine(fnDir, $"f{kv.Key}.js"), AstPrinter.Print(kv.Value) + "\n", utf8NoBom);
            }
            File.WriteAllText(Path.Combine(fnDir, "f0.js"), fullJs + "\n", utf8NoBom);
            Console.WriteLine($"Decompiled OK via EvilDecompiler: inner named closures={found.Count}, root statements={rootFn.Body.Statements.Count}, decompile+clean {sw.ElapsedMilliseconds} ms, total {swTotal.ElapsedMilliseconds} ms");
        }

        return 0;
    }

    static void CollectNamedClosures(AstBlock b, Dictionary<int, AstFunctionDecl> found)
    {
        foreach (var s in b.Statements) CollectFnInStmt(s, found);
    }

    static void CollectFnInStmt(AstStmt s, Dictionary<int, AstFunctionDecl> found)
    {
        switch (s)
        {
            case AstExprStmt es: CollectFnInExpr(es.Expr, found); break;
            case AstReturn r: CollectFnInExpr(r.Value, found); break;
            case AstThrow t: CollectFnInExpr(t.Value, found); break;
            case AstVarDecl vd: foreach (var d in vd.Declarations) CollectFnInExpr(d.Init, found); break;
            case AstIf i:
                CollectFnInExpr(i.Condition, found);
                CollectNamedClosures(i.Then, found);
                if (i.Else != null) CollectNamedClosures(i.Else, found);
                break;
            case AstWhile w: CollectFnInExpr(w.Condition, found); CollectNamedClosures(w.Body, found); break;
            case AstDoWhile dw: CollectFnInExpr(dw.Condition, found); CollectNamedClosures(dw.Body, found); break;
            case AstForOf fo: CollectFnInExpr(fo.Iterable, found); CollectNamedClosures(fo.Body, found); break;
            case AstClassicFor cf:
                CollectFnInExpr(cf.Init, found); CollectFnInExpr(cf.Condition, found);
                foreach (var e in cf.Inc) CollectFnInExpr(e, found);
                CollectNamedClosures(cf.Body, found);
                break;
            case AstSwitch sw:
                CollectFnInExpr(sw.Discriminant, found);
                foreach (var c in sw.Cases) { foreach (var l in c.Labels) CollectFnInExpr(l, found); CollectNamedClosures(c.Body, found); }
                break;
            case AstTryCatch tc:
                CollectNamedClosures(tc.TryBody, found);
                CollectNamedClosures(tc.CatchBody, found);
                if (tc.FinallyBody != null) CollectNamedClosures(tc.FinallyBody, found);
                break;
            case AstFunctionDecl fd:
                CollectNamedClosures(fd.Body, found);
                break;
        }
    }

    static void CollectFnInExpr(AstExpr? e, Dictionary<int, AstFunctionDecl> found)
    {
        if (e == null) return;
        switch (e)
        {
            case AstFunctionExpr fn:
                if (!string.IsNullOrEmpty(fn.Name) && fn.Name.StartsWith("func_") && int.TryParse(fn.Name.Substring(5), out int id))
                    found[id] = new AstFunctionDecl { Name = fn.Name, Args = new List<string>(fn.Args), Body = fn.Body, IsAsync = fn.IsAsync };
                CollectNamedClosures(fn.Body, found);
                break;
            case AstBinary b: CollectFnInExpr(b.Left, found); CollectFnInExpr(b.Right, found); break;
            case AstUnary u: CollectFnInExpr(u.Operand, found); break;
            case AstCall c: CollectFnInExpr(c.Callee, found); foreach (var a in c.Args) CollectFnInExpr(a, found); break;
            case AstNew n: CollectFnInExpr(n.Callee, found); foreach (var a in n.Args) CollectFnInExpr(a, found); break;
            case AstMember m: CollectFnInExpr(m.Object, found); CollectFnInExpr(m.KeyExpr, found); break;
            case AstAssignExpr a: CollectFnInExpr(a.Target, found); CollectFnInExpr(a.Value, found); break;
            case AstConditional cd: CollectFnInExpr(cd.Condition, found); CollectFnInExpr(cd.ThenExpr, found); CollectFnInExpr(cd.ElseExpr, found); break;
            case AstArrayLiteral al: foreach (var i in al.Items) CollectFnInExpr(i.Value, found); break;
            case AstObjectLiteral ol: foreach (var i in ol.Items) { CollectFnInExpr(i.KeyExpr, found); CollectFnInExpr(i.Value, found); } break;
            case AstClassExpr ce:
                CollectFnInExpr(ce.SuperClass, found);
                foreach (var m in ce.Members) { CollectFnInExpr(m.KeyExpr, found); CollectFnInExpr(m.Value, found); }
                break;
        }
    }
}
