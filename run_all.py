# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

# One-command reproduction: program.wasm -> unpack memory -> VM disasm -> QJS manifest -> .jsc -> EvilDecompiler JS.
#
# Usage:
#   python clean/run_all.py --wasm <program.wasm> --decompiler <EvilDecompilerV2_dir> [--out <out_dir>]

import argparse, os, subprocess, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))


def run_step(label, cmd, env, timeout=240):
    print(f'\n=== [{label}] ===', flush=True)
    print(' '.join(cmd), flush=True)
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace', timeout=timeout, env=env)
    if p.stdout:
        print(p.stdout.rstrip())
    if p.stderr and p.returncode != 0:
        print(p.stderr.rstrip()[-4000:], file=sys.stderr)
    print(f'--- {label} rc={p.returncode} in {time.time() - t0:.1f}s ---', flush=True)
    if p.returncode != 0:
        sys.exit(f'Step failed: {label}')


def main():
    ap = argparse.ArgumentParser(description='Reproduce inner-VM bytecode extraction and QuickJS .jsc conversion')
    ap.add_argument('--wasm', required=True, help='Path to decrypted program.wasm')
    ap.add_argument('--decompiler', required=True, help='Path to open-source EvilDecompilerV2 repository root')
    ap.add_argument('--out', default=os.path.join(BASE, 'out'), help='Output directory (default: clean/out)')
    args = ap.parse_args()

    wasm = os.path.abspath(args.wasm)
    dec = os.path.abspath(args.decompiler)
    out = os.path.abspath(args.out)
    if not os.path.isfile(wasm):
        sys.exit(f'WASM file not found: {wasm}')
    for sub in ('EvilDecompiler.ByteCode', 'EvilDecompiler.Decompiler', 'EvilDecompiler.JsObject'):
        if not os.path.isdir(os.path.join(dec, sub)):
            sys.exit(f'Decompiler directory missing {sub}: {dec}')

    env = dict(os.environ, DOTNET_ROLL_FORWARD='LatestMajor', PYTHONIOENCODING='utf-8')
    ext_dir = os.path.join(out, 'extract')
    manifest = os.path.join(out, 'qjs_manifest.json')
    jsc_out = os.path.join(out, 'jsc_out')
    artifacts = os.path.join(out, 'bridge_artifacts')
    os.makedirs(ext_dir, exist_ok=True)

    run_step('1. WASM unpack -> linear memory', ['node', os.path.join(BASE, 'extract_memory.mjs'), wasm, ext_dir], env, timeout=60)
    run_step('2. Static decode strings/funcs/disasm', [sys.executable, os.path.join(BASE, 'extract_static.py'), ext_dir], env, timeout=60)
    run_step('3. Translate VM bytecode -> QJS manifest', [sys.executable, os.path.join(BASE, 'translate_to_qjs.py'), ext_dir, manifest, '--decompiler', dec], env, timeout=120)

    csproj = os.path.join(BASE, 'QjsBridge', 'QjsBridge.csproj')
    run_step('4. Build QjsBridge against open-source EvilDecompiler',
             ['dotnet', 'build', csproj, '-c', 'Release', '-p:EvilDecompilerDir=' + dec, '-p:ArtifactsPath=' + artifacts],
             env, timeout=300)
    dll = os.path.join(artifacts, 'bin', 'QjsBridge', 'release', 'QjsBridge.dll')
    run_step('5. Generate .jsc and decompile with EvilDecompiler',
             ['dotnet', dll, manifest, jsc_out], env, timeout=240)
    run_step('6. Escape string-literal binary/control chars',
             [sys.executable, os.path.join(BASE, 'escape_js_literals.py'), jsc_out], env, timeout=60)

    print('\nAll steps completed successfully.')
    print('QuickJS .jsc        :', os.path.join(jsc_out, 'umber_vm_all.jsc'))
    print('Decompiled JS       :', os.path.join(jsc_out, 'umber_vm_decompiled.js'))
    print('Per-function JS dir :', os.path.join(jsc_out, 'functions'))


if __name__ == '__main__':
    main()
