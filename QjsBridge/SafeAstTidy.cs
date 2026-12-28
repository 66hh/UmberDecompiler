// Copyright (c) 2026 66hh
// Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
// SPDX-License-Identifier: LicenseRef-MITNC-1.0

using EvilDecompiler.Decompiler.AST;
using EvilDecompiler.Decompiler.AstPasses;

namespace QjsBridge;

public static class SafeAstTidy
{
    public static void Run(AstBlock body, List<string> args)
    {
        new AstPassManager()
            .Add(new SelfAssignElimPass())
            .Add(new ConstantFoldPass())
            .Add(new IfNormalizePass())
            .Add(new DeadCodePass())
            .Run(body);

        CatchVarRenamer.Run(body);
        CatchVarRenamer.ReplaceUndefLocal(body);
        DeadStorePass.CleanFunction(body, args);

        new AstPassManager()
            .Add(new DeadCodePass())
            .Add(new SelfAssignElimPass())
            .Run(body);
    }
}
