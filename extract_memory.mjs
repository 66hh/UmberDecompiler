# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

// Extract inner-VM bytecode and string pool by running ONLY the outer WASM's unpack export.
// Uses Node.js built-in WebAssembly only (no npm dependencies, no tracing, no inner VM execution).
//
// Usage:
//   node extract_memory.mjs <program.wasm> <out_dir> [--descriptor <descriptor.json>]
//
// Outputs in <out_dir>:
//   mem.bin           raw linear memory bytes after unpack
//   extract_info.json unpack run stats and SHA-256 of input wasm

import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const args = process.argv.slice(2);
if (args.length < 2) {
  console.error('Usage: node extract_memory.mjs <program.wasm> <out_dir> [--descriptor <descriptor.json>]');
  process.exit(1);
}
const wasmPath = path.resolve(args[0]);
const outDir = path.resolve(args[1]);
const descIdx = args.indexOf('--descriptor');
const descPath = descIdx >= 0 ? path.resolve(args[descIdx + 1]) : null;
fs.mkdirSync(outDir, { recursive: true });

const wasmBytes = fs.readFileSync(wasmPath);
let importModuleName = 'ok';
let hostActName = 'KS', hostGrewName = 'Ef', hostRaiseName = 'el', unpackName = 'xp';
if (descPath && fs.existsSync(descPath)) {
  const d = JSON.parse(fs.readFileSync(descPath, 'utf8'));
  if (d.n) {
    importModuleName = d.n.module || importModuleName;
    hostActName = d.n.hostAct || hostActName;
    hostGrewName = d.n.hostGrew || hostGrewName;
    hostRaiseName = d.n.hostRaise || hostRaiseName;
    unpackName = d.n.unpack || unpackName;
  }
} else {
  const imps = WebAssembly.Module.imports(new WebAssembly.Module(wasmBytes));
  if (imps.length > 0) importModuleName = imps[0].module;
}

let hostActCalls = 0;
const imports = {
  [importModuleName]: {
    [hostActName]: () => { hostActCalls++; return 0; },
    [hostGrewName]: () => {},
    [hostRaiseName]: () => { throw new Error('hostRaise during unpack'); },
  },
};

const { instance } = await WebAssembly.instantiate(wasmBytes, imports);
const ex = instance.exports;
const memExport = ex.Ay instanceof WebAssembly.Memory
  ? ex.Ay
  : Object.values(ex).find(v => v instanceof WebAssembly.Memory);
if (!memExport) throw new Error('Exported linear memory not found');
if (typeof ex[unpackName] !== 'function') {
  throw new Error(`unpack export "${unpackName}" not found; pass --descriptor or check export names`);
}

let ret = 0;
let iters = 0;
while (!ret && iters < 64) {
  ret = ex[unpackName]();
  iters++;
}
if (!ret) throw new Error('unpack did not finish within 64 iterations');

const mem = Buffer.from(memExport.buffer);
fs.writeFileSync(path.join(outDir, 'mem.bin'), mem);
const info = {
  inputWasm: path.basename(wasmPath),
  inputWasmSha256: crypto.createHash('sha256').update(wasmBytes).digest('hex'),
  unpackExport: unpackName,
  unpackIterations: iters,
  unpackReturn: ret,
  hostActCallsDuringUnpack: hostActCalls,
  memoryByteLength: mem.length,
};
fs.writeFileSync(path.join(outDir, 'extract_info.json'), JSON.stringify(info, null, 2) + '\n');
console.log(`unpack OK: iterations=${iters}, hostActCalls=${hostActCalls}, memory=${mem.length} bytes`);
