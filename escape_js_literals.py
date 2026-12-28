# Copyright (c) 2026 66hh
# Licensed under MIT + No Claude License (MITNC-1.0), see LICENSE in this repository.
# SPDX-License-Identifier: LicenseRef-MITNC-1.0

# Escape control / non-ASCII characters INSIDE JS string literals only (preserves string values).
# Comments and code outside string literals are left untouched.
#
# Usage: python escape_js_literals.py <dir_containing_js>

import glob, os, sys


def escape_js_source(src):
    out = []
    in_str = None
    escaped = False
    in_line_comment = False
    in_block_comment = False
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ''
        if in_line_comment:
            out.append(ch)
            if ch == '\n':
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            out.append(ch)
            if ch == '*' and nxt == '/':
                out.append(nxt)
                i += 2
                in_block_comment = False
            else:
                i += 1
            continue
        if in_str is not None:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == '\\':
                out.append(ch)
                escaped = True
            elif ch == in_str:
                out.append(ch)
                in_str = None
            else:
                o = ord(ch)
                if o < 32 or o == 127:
                    out.append('\\x%02x' % o)
                elif o > 126:
                    if o <= 255:
                        out.append('\\x%02x' % o)
                    elif o <= 0xFFFF:
                        out.append('\\u%04x' % o)
                    else:
                        # Non-BMP code point -> encode as UTF-16 surrogate pair escapes
                        cp = o - 0x10000
                        hi = 0xD800 + (cp >> 10)
                        lo = 0xDC00 + (cp & 0x3FF)
                        out.append('\\u%04x\\u%04x' % (hi, lo))
                else:
                    out.append(ch)
            i += 1
            continue
        if ch == '/' and nxt == '/':
            out.append('//')
            i += 2
            in_line_comment = True
            continue
        if ch == '/' and nxt == '*':
            out.append('/*')
            i += 2
            in_block_comment = True
            continue
        if ch in ('"', "'", '`'):
            in_str = ch
        out.append(ch)
        i += 1
    return ''.join(out)


def main():
    if len(sys.argv) < 2:
        sys.exit('Usage: python escape_js_literals.py <dir_containing_js>')
    root = sys.argv[1]
    files = sorted(glob.glob(os.path.join(root, '**', '*.js'), recursive=True))
    for p in files:
        s = open(p, encoding='utf-8').read()
        es = escape_js_source(s)
        with open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write(es)
    print(f'Escaped string literals in {len(files)} JS files under {root}')


if __name__ == '__main__':
    main()
