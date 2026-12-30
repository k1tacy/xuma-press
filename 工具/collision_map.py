"""教案版四码重码让位；生成 Lua 数据，也供教程工具推算候选。"""

import re
from collections import Counter, defaultdict
from pathlib import Path


MAP_FILE = Path(__file__).resolve().parents[1] / 'Rime' / 'lua' / 'xuma_press_collisions.lua'
CHARS_FILE = MAP_FILE.with_name('xuma_press_chars.lua')
ROW = re.compile(r"    ([a-z]{4}) = \{('[^']'(?:, '[^']')+)\},")


def candidates(entries, charset):
    """上游默认的常用字部分，只算固定词库的精确候选。"""
    out = defaultdict(list)
    for _, text, code in entries:
        if (not charset or all(ch in charset for ch in text)) and text not in out[code]:
            out[code].append(text)
    return out


def derive(cands, full_codes, freq):
    """四码原首选有自己的三简时，将原本没有首选打法的同码字提到它前面。"""
    first = defaultdict(set)
    for code, chars in cands.items():
        if chars:
            first[chars[0]].add(code)
    rules = {}
    counts = Counter()
    for code, chars in sorted(cands.items()):
        if not re.fullmatch(r'[a-z]{4}', code):
            continue
        group = sorted((ch for ch in chars if full_codes.get(ch) == code),
                       key=lambda ch: (-freq.get(ch, 0), ch))
        if len(group) < 2:
            continue
        current = chars[0]
        counts['groups'] += 1
        needy = [ch for ch in group if ch != current and not first[ch]]
        if current not in group:
            counts['not_first'] += 1
        elif any(len(c) < 3 for c in first[current]):
            counts['already_shorter'] += 1
        elif not needy:
            counts['other_has_first'] += 1
        elif code[:3] not in first[current]:
            counts['prefix_occupied' if cands.get(code[:3]) else 'prefix_empty'] += 1
        else:
            rules[code] = (current, *needy)
    return rules, counts


def read_rules(path=MAP_FILE):
    rules = {}
    lines = path.read_text(encoding='utf-8').splitlines()
    if len(lines) < 3 or not lines[0].startswith('--') or lines[1] != 'return {' or lines[-1] != '}':
        raise ValueError('四码让位表格式有误：%s' % path)
    for number, line in enumerate(lines[2:-1], 3):
        item = ROW.fullmatch(line)
        if not item or item[1] in rules:
            raise ValueError('四码让位表第 %d 行格式有误或重复：%s' % (number, line))
        code, row = item.groups()
        chars = tuple(re.findall(r"'([^'])'", row))
        if len(set(chars)) != len(chars):
            raise ValueError('四码让位表第 %d 行有重复候选' % number)
        rules[code] = chars
    return rules


def write_rules(rules):
    lines = ['-- 由 python 工具/build_data.py --refresh-collisions 生成，不要手改。', 'return {']
    lines.extend('    %s = {%s},' % (code, ', '.join(repr(ch) for ch in chars))
                 for code, chars in sorted(rules.items()))
    with MAP_FILE.open('w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines + ['}', '']))


def apply(cands, rules):
    for code, (current, *promote) in rules.items():
        chars = cands.get(code, [])
        if chars and chars[0] == current and all(ch in chars for ch in promote):
            chars[:] = promote + [ch for ch in chars if ch not in promote]


def short_char_data(gb, charset, han):
    def literal(name, chars):
        chars = ''.join(sorted(chars))
        lines = [chars[i:i + 96] for i in range(0, len(chars), 96)]
        return '    %s = [[\n%s\n    ]],' % (name, '\n'.join(lines))

    gb = set(gb)
    return '\n'.join([
        '-- 由 python 工具/build_data.py --refresh-collisions 生成，不要手改。',
        'return {', literal('gb', gb), literal('other_common', (charset & han.keys()) - gb), '}', '',
    ])
