# 内层 VM 字节码提取 → QuickJS `.jsc` 转换与反编译复现说明

本项目（**UmberDecompiler**）提供一套**干净、可独立运行**的流水线，从解密后的 `program.wasm` 出发，完成：

```text
program.wasm
   │  ① 运行外层 WASM 自带的 unpack（只解压到线性内存，不执行内层业务、不请求宿主）
   ▼
线性内存 mem.bin
   │  ② 静态解出常量字符串池、680 个函数字节码边界与头部，生成完整 VM 反汇编
   ▼
VM 指令流（14,122 条指令）
   │  ③ 转译成标准 QuickJS 字节码指令（含真实 fclosure 闭包与 ClosureVarDefs upvalue）
   ▼
QJS manifest → 编码并序列化为标准 QuickJS .jsc（umber_vm_all.jsc）
   │  ④ 用开源反编译器 EvilDecompilerV2 读回 .jsc 并反编译、做安全 AST 清理与字符串转义
   ▼
可读的嵌套闭包 JS（umber_vm_decompiled.js）与单函数片段
```

反编译环节使用开源反编译器 **[EvilDecompilerV2](https://github.com/AstralSightStudios/EvilDecompilerV2)**（开源地址：`https://github.com/AstralSightStudios/EvilDecompilerV2`）。

本流水线**不修改 EvilDecompilerV2 的任何源码**，仅通过 `<ProjectReference>` 引用它的三个类库工程（`EvilDecompiler.ByteCode`、`EvilDecompiler.Decompiler`、`EvilDecompiler.JsObject`），生成的 `.jsc` 也是用 EvilDecompilerV2 自带的 `JsObjectWriter` 写出、`JsObjectReader` 读回的标准 QuickJS 序列化格式。

## 实测版本承诺与自检指纹

直接使用开源仓库最新代码即可，**无需 checkout 任何特定 commit**。已分别在开源提交 `6de0cd5b95f2d2d904cb8553cd42b8288beb418f` 与开发时的本地最新提交 `44ec267` 上独立实测，两次生成的 `.jsc` 逐字节一致、反编译正文一致（`44ec267` 下的指纹与下表相同）。

以 `umber-finch 20.3155.1` 解密出的 `program.wasm` 为输入，实测结果如下：

| 项目 | 实测值 |
| --- | --- |
| 输入 `program.wasm` SHA-256 | `1efe5bdff8112c22eb6af7cbac356b2c5585b07c06afbed8757a876b9c7ae896`（61,712 字节） |
| 线性内存解出常量字符串 | 前 1,398 项供指令引用（最大引用索引 1397），线性反汇编 680 个函数、14,122 条指令，0 越界、0 未对齐 |
| `unpack` 阶段宿主 `KS` 调用次数 | **0 次**（`unpack` 纯在 WASM 内部解压，无需模拟复杂宿主环境） |
| 生成 `.jsc`（`umber_vm_all.jsc`） | 352,639 字节，SHA-256 = `3b01380714f8c483276a7d44343ea58bebbfee24321774d5b9395fac68b5d452` |
| 反编译内层命名闭包数 | 679 个 `function func_<N>` 内联闭包 + 根函数 `func_0` = **680 个函数齐全** |
| 反编译主输出（`umber_vm_decompiled.js`） | SHA-256 = `cb02be9daa14a831a9186649e1d030fd7101987031aaf7545cdc9a0ee378c3d9`（在 `.NET` 输出换行与 Python 默认环境下逐字节稳定） |
| 输出 JS 质量与转义 | `phi`/`goto`/`stack underflow`/`wfn_`/`uv_`/`Object.assign` 均为 0；空 `if` 为 0；所有 JS 文件裸控制字节为 0；4,522 处字符串字面量与原池匹配、144 个二进制/非 ASCII 字符串 round-trip 逐字符一致 |

> 注意：流水线中硬编码的线性内存偏移与数量（指针表 `157008`、字符串 1,398 项、函数 680 个）针对 **`umber-finch 20.3155.1`** 版本载荷；旧版或其他版本载荷若内存布局/指令盐值有变化，需要相应调整（偏移常量在 `extract_static.py` 顶部集中定义）。

## 环境依赖

1. **Node.js 18+**：只用到 Node 内置 `WebAssembly` API 与 `fs/path/crypto`，**不需要 npm install 任何包**（不需要 wabt、不需要插桩编译）。
2. **Python 3.10+**：只用到标准库，**不需要 pip 安装任何包**。
3. **.NET SDK**：能编译 `net8.0` 目标框架的 SDK（`QjsBridge.csproj` 目标为 `net8.0`）。`run_all.py` 已自动为子进程设置环境变量 `DOTNET_ROLL_FORWARD=LatestMajor`，因此在只有 .NET 10/11 运行时的机器上也能正常运行编译出的 DLL（若你手动绕过 `run_all.py` 直接运行 DLL，也请自行设置该环境变量）。

## 一键复现（推荐）

把开源反编译器直接克隆到本地即可（无需 checkout 特定 commit）：

```bash
git clone https://github.com/AstralSightStudios/EvilDecompilerV2.git
```

然后在仓库根目录执行（Windows PowerShell / Git Bash / Linux 均可，路径换成你自己的实际路径）：

```bash
python run_all.py --wasm /path/to/program.wasm --decompiler /path/to/EvilDecompilerV2
```

- `--wasm`：解密后的 `program.wasm` 路径（本仓库不附带加密载荷或样本 wasm；以 `umber-finch 20.3155.1` 版本解出的 `program.wasm` 为例，大小 61,712 字节、SHA-256 见上表自检）。
- `--decompiler`：你本地开源版 `EvilDecompilerV2` 的根目录（包含 `EvilDecompiler.ByteCode` 等子目录的那层）。
- `--out`：输出目录（默认 `out`，`.gitignore` 已忽略，不会污染源码目录）。Windows 路径直接写盘符路径即可，如 `--out D:\repro\out`。

正常结束后终端会打印 6 个步骤全部 `rc=0` 以及产物路径。在典型机器上全流程约 20～30 秒（含 C# 编译约 8 秒、反编译约 2 秒）。

## 输出文件说明

以 `--out out` 为例：

| 路径 | 说明 |
| --- | --- |
| `out/jsc_out/umber_vm_all.jsc` | **核心复现产物**：标准 QuickJS `.jsc` 字节码文件。外层是一个壳函数（`umber_vm_bundle`），其 `CPool[0]` 为内层根函数 `func_0`，其余 679 个内层函数通过 `fclosure` 按词法树真实嵌套在各级 `CPool` 中（与真实 QuickJS 嵌套闭包布局一致） |
| `out/jsc_out/umber_vm_decompiled.js` | 由上面 `.jsc` 经 EvilDecompilerV2 `JsObjectReader` 读回、`QuickJsDecompilerV2` 反编译并清理后的完整词法闭包树 JS；字符串里的控制/二进制字符已转义为 `\xNN`/`\uXXXX`（字符串值不变） |
| `out/jsc_out/decompiled_from_jsc.js` | 不带说明注释头的同一反编译函数体正文 |
| `out/jsc_out/functions/f<N>.js` | 按 VM 函数编号提取的单函数片段（含各自直接/间接嵌套闭包），便于按编号查阅 |
| `out/extract/mem.bin` | `unpack` 完成后的线性内存原始快照 |
| `out/extract/const_strings.json` | 静态解码的 1,398 个常量字符串池项 |
| `out/extract/funcs_meta.json` | 680 个函数的字节码区间与 4 字节头部 `[numParams, numSlots, reserve, flags]` |
| `out/extract/all_functions.asm` | 完整内层 VM 指令反汇编（14,122 条） |

如果你只想把生成的 `umber_vm_all.jsc` 拿去给其他支持标准 QuickJS `.jsc` 的工具打开：注意外层壳的 `CPool[0]` 才是真正的根函数 `func_0`（可用 EvilDecompilerV2 的 `JsObjectReader` 读取根 `JsFunctionBytecode` 后查看其 `CPool[0]`，或直接参考 `QjsBridge/Program.cs` 中约 25 行的读回与调用方式）。

## 分步手动运行（便于嵌入自己的流程）

也可以不跑 `run_all.py`，按顺序单独执行各步骤（以下命令里的 `<DEC>` 指开源 EvilDecompilerV2 路径）：

```bash
# 1. 只执行外层 WASM 的 unpack 导出函数，导出解压后的线性内存（纯 Node 内置 API）
node extract_memory.mjs <program.wasm> out/extract
# 如果某个载荷版本的导入导出名称不同，可额外传 --descriptor <descriptor.json> 指定名称映射

# 2. 纯 Python 静态解码字符串池、函数区间/头，生成完整反汇编并自检 680 个函数边界对齐
python extract_static.py out/extract

# 3. 把内层 VM 字节码翻译成 QuickJS 指令清单（会读取 <DEC>/EvilDecompiler.ByteCode/Type/QuickJsOPCodeInfo.cs 校验指令 pop/push 与字节尺寸，并做 CFG 栈高一致性验证）
python translate_to_qjs.py out/extract out/qjs_manifest.json --decompiler <DEC>

# 4. 编译 QjsBridge（用 -p:EvilDecompilerDir 指定你的开源仓库；也可用环境变量 EVIL_DECOMPILER_DIR）
dotnet build QjsBridge/QjsBridge.csproj -c Release -p:EvilDecompilerDir=<DEC> -p:ArtifactsPath="<绝对路径>/out/bridge_artifacts"

# 5. 写出 .jsc、用 JsObjectReader 读回并用 EvilDecompilerV2 反编译成 JS
DOTNET_ROLL_FORWARD=LatestMajor dotnet out/bridge_artifacts/bin/QjsBridge/release/QjsBridge.dll out/qjs_manifest.json out/jsc_out

# 6. 字符串字面量中的二进制/控制字符转义（值不变）
python escape_js_literals.py out/jsc_out
```

Windows PowerShell 设置环境变量写法：`$env:DOTNET_ROLL_FORWARD="LatestMajor"`。

## 目录结构与各文件职责

```text
UmberDecompiler/
├─ run_all.py                     # 一键编排上面 6 步（子进程超时保护、自动设置 DOTNET_ROLL_FORWARD）
├─ extract_memory.mjs             # 纯 Node WebAssembly 实例化 program.wasm，运行 unpack 导出，导出 mem.bin
├─ extract_static.py              # 纯 Python 解析字符串池/函数表/4 字节头，线性反汇编 680 个函数并验证对齐
├─ vm_disasm.py                   # 内层自定义 VM 反汇编器（78 个 opcode 助记符、操作数位置掩码与各指令盐值）
├─ closure_env.py                 # 静态重建 VM 环境块与闭包捕获单元格解析（把显式环境链还原为 JS 词法闭包变量）
├─ qjs_stack_perms.py             # 纯 QJS 操作数栈排列序列构造器（BFS 求最短栈置换 + 符号栈模拟自测）
├─ builtin_names.json             # 外层 WASM elem 表 47 个原生内置函数槽位（0..46）→ 具名 rt_* 对照表
├─ translate_to_qjs.py            # 内层 VM 指令 → 原生 QJS 指令流转换器（输出 qjs_manifest.json，含 CFG 栈高自检）
├─ escape_js_literals.py          # 只转义字符串字面量内的控制/非 ASCII 字符（区分注释与字符串，不改字符串值）
└─ QjsBridge/
   ├─ QjsBridge.csproj            # 通过 EvilDecompilerDir 属性/环境变量引用开源版三个 csproj
   ├─ Program.cs                  # QJS 字节编码 + JsObjectWriter 写 .jsc + JsObjectReader 读回 + 调 QuickJsDecompilerV2 反编译
   ├─ SafeAstTidy.cs              # AST 整理入口（调用开源版自带基础 pass 与下面的安全清理 pass）
   ├─ DeadStorePass.cs            # 按函数词法作用域的安全死赋值与 let 声明清理（绝不跨块误删活变量，副作用 RHS 保留）
   ├─ SafeAliasPass.cs            # 保守直线别名传播（只传播局部标识符/字面量，不内联对象/调用）
   └─ CatchVarRenamer.cs          # 穷举 AST 节点的 catch 变量改名（统一为 e 并避让同名）及 u_undef 字面量还原
```

## 关键转译设计（为什么能直接用原版 EvilDecompilerV2 反编译干净）

1. **只解包、不插桩**：外层 WASM 的内层代码以 XOR 编码形式打包，`unpack` 完成后在固定位置线性写出字符串池与 680 个函数字节码区间。每个字节的位置掩码为 `mem[p] ^ (imul32((p ^ 0xE3EAD169) >>> 0, 0xBEADC899) >>> 24)`；指令操作数再按各 opcode 固定盐值 XOR（全部定义在 `vm_disasm.py`）。
2. **闭包用原生 `fclosure` 而非全局伪函数名**：每个 `MAKE_CLOSURE fChild` 转成 QJS `fclosure`，子函数对象放入父函数 `CPool`。VM 的显式环境块分配（`ENV_ALLOC`）和沿父链读写（`UPVALUE_GET/SET`）由 `closure_env.py` 静态解析到拥有者函数的局部变量 `ev<slot>_<cell>`，并用 `get_var_ref`/`put_var_ref` + `ClosureVarDefs` 表达真实捕获（跨层捕获按 QuickJS 惯例生成中间函数转发项）。
3. **原生 QJS 操作数栈流**：内层也是栈式 VM，且大量栈操作与 QJS 一致（`DUP`/`POP`/`SWAP`/二元运算/调用布局等）。转译直接在 QJS 操作数栈上保持原生流，**不再跨标签把栈值硬落盘成临时局部变量**，从而保留 EvilDecompiler 的 `SsaLiftPass`/`StructurePass` 原生短路（`&&`/`||`/`??`）、三元和循环识别能力。少数需要把底层值移到栈顶或构造 `[this, func, args...]` 的地方，由 `qjs_stack_perms.py` 用纯栈重排指令序列完成，并在翻译时用符号模拟器逐条断言栈形状。
4. **内层助记符到 QJS 的细节映射**：
   - `PUSH_FUNC n` 与 `CALL_BUILTIN tab[n]` 都指向外层 WASM `elem` 表第 `n` 个原生内置函数（WAT 验证 `PUSH_FUNC` 构造对象的 `+36` 标志为 1，调用走 `call_indirect`），统一映射为 `rt_<名字>`（`builtin_names.json`）。
   - `PUSH_FUNC`/`CALL_BUILTIN` 外调用按 QJS `call`、`call_method`、`call_constructor` 真实栈布局排列；`SET_PROP`/`SET_INDEX_KEY` 对字面量目标使用 `define_field`/`define_method_computed` 让属性合并进对象字面量。
   - `UPVALUE_GET/SET` 属于同一函数本地环境时直接读写本地槽，跨闭包时走 `var_ref`；rest 参数函数（头部 `flags & 2`）映射到固定参数后的 `rest` 形参；`slot[1]` 映射为 `this`。
   - 对 VM 的短路值合并与默认参数模式（`DUP; JMP_IF_*` 幸存栈值跨分支），转换为标准 QJS 二前驱三元或直达出口条件跳转链拓扑；多层嵌套共享汇合点通过内层跳板拆成干净的二前驱合并，让 `SsaLiftPass` 直接折出三元/短路表达式而不落入 `IrPhi`。
5. **在转译/AST 层规避 EvilDecompiler 的两个启发式，而不是改它源码**（开源 `6de0cd5` 中同样存在）：
   - 其 `SsaLiftPass` 合并栈前驱时会把文本为 `"undefined"` 的值当作可选链空洞哨兵跳过，从而删掉 `cond ? undefined : expr` 的条件。这里让 VM `PUSH_UNDEF` 在 QJS 阶段读一个初始化为 `undefined` 的固定局部变量 `u_undef`，AST 生成后再由 `CatchVarRenamer.ReplaceUndefLocal` 替换回字面量 `undefined` 并清掉初始化赋值。
   - 其 `IrPhi.Fold()` 对字面量+表达式来源或含 `undefined` 来源会按启发式折成 `??` 或单边表达式。通过第 4 点生成规范三元拓扑消除 `IrPhi` 产生，最终输出中没有任何 `phi` 或 `phi_N` 占位。
6. **清理 pass 的安全性约束**：`DeadStorePass` 按函数作用域做固定点迭代——嵌套块内只删除全函数零读取变量的赋值，闭包捕获变量不做尾位置删除，赋值右值带副作用时保留为独立表达式语句；`let` 只保留仍有读取或赋值的非参数变量。全量验证 `AstThrow` 数与 VM `THROW` 数一致（12=12）、AST 调用节点数不少于 VM 调用指令数、无未声明局部标识符。
7. **字符串转义与 round-trip**：`escape_js_literals.py` 词法区分行注释、块注释和引号字符串，只把字符串内部的裸控制字节和非 ASCII 字符（含非 BMP 代理对）转成 `\xNN`/`\uXXXX`；转义是合法 JS 字面量写法，不改变字符串内容。

## 符号命名约定与边界说明

- `func_<N>`：内层 VM 第 `N` 号字节码函数（`0..679`），内联为 `function func_<N>(...) { ... }` 出现在其创建点。
- `g_<N>`：VM 全局槽表第 `N` 项（不是 JS 原生全局名，保留槽号便于对照 VM 反汇编）。
- `rt_<name>`：47 个 WASM 原生内置函数的具名（编号即 `elem` 表槽位号，名字来自对 `program.wasm` 的 `wasm2c` C 代码逐函数人工分析，映射表在 `builtin_names.json`；槽位编号本身是确定的）。
- `ev<slot>_<cell>`：捕获环境单元格变量；`a0..` 固定参数、`rest` rest 参数、`this` 接收者；`l<N>` 普通局部槽。
- `it_*`/`tv*`/`nv*`/`sp_*`：为保证单次求值与精确求值顺序保留的普通局部临时变量（防止反编译器内联启发式把含调用或闭包的值复制进多个分支执行多次）。`PUSH_UNDEF` 最终已还原为字面量 `undefined`。
- VM 的 `JMP_IF_NOT_UNDEF` 严格比较 UNDEF 标签（`!== undefined`），与 `JMP_IF_NULLISH`（`== null` 判 undefined+null）语义不同；个别场景反编译器会按惯例把 `x !== undefined` 三元显示成 `??`，对照 `all_functions.asm` 中的原始助记符可精确区分。

## 开源协议

本仓库源码由版权人采用 **[MIT + No Claude License（MITNC-1.0）](https://github.com/the-shop/mitnc/blob/v1.0/LICENSE)** 授权，许可证原文见仓库根目录的 [`LICENSE`](LICENSE)（原始冻结文本来源：[the-shop/mitnc](https://github.com/the-shop/mitnc)），版权人为 **66hh**（`Copyright (c) 2026 66hh`）。各源文件头部已标注 `SPDX-License-Identifier: LicenseRef-MITNC-1.0`。

- **权限与排除对象**：对一般使用者给予 MIT 风格的宽松使用、修改、分发和商用权限；但协议第 2 条明确排除 **Excluded Party**（Anthropic, PBC 及其关联方、为其行事的员工/代理/爬虫与模型系统等）对本作品的一切使用权，并保留数据挖掘拒绝权。
- **输出豁免（Output Exemption）**：根目录 `LICENSE` 正文为逐字未改的 MITNC-1.0 原文，其后以分隔线附带了版权人补充的 **Output Exemption（输出豁免）** 条款：运行本流水线产生的输出文件（内存快照、字符串表、VM 反汇编、指令清单、`.jsc` 文件、反编译出的 JS 文本等）不视为本许可下的衍生作品，**不因为“由本流水线生成”而受 MITNC-1.0 第 2 条或本许可限制**。该豁免只解除本工具许可证对输出的约束，**不放弃目标原始程序原作者自身的版权**，也不放宽对本流水线源码本身的 MITNC-1.0 授权。
- **协议性质**：MITNC-1.0 属于 **source-available 自定义协议**，不是 OSI 定义下的标准开源协议。再分发或基于本流水线源码衍生时须保留许可证中的版权声明与第 2 条（`NO CLAUDE EXCLUSION`）限制（对输出的豁免以 `LICENSE` 末尾补充条款为准）。
- **与上游依赖的关系**：上游依赖 **EvilDecompilerV2** 通过 `<ProjectReference>` 引用本地克隆而非随附源码，自身许可证为 `AGPL-3.0`。下游若将本仓库的 `QjsBridge` 与 `EvilDecompilerV2` 编译链接成组合程序再分发，该组合二进制仍需按上游 `EvilDecompilerV2` 的许可证履行相应义务。
