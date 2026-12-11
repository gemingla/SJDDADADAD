# -*- coding: utf-8 -*-
"""用仓库里的真实样本验证解析器"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from felocal.parser import parse_content_json

ROOT = os.environ.get('ETS_SAMPLES_DIR', os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'samples'))

ok = fail = 0
by_type = {}

for dp, _, fs in os.walk(ROOT):
    if 'content.json' not in fs:
        continue
    path = os.path.join(dp, 'content.json')
    try:
        cj = json.load(open(path, encoding='utf-8'))
    except Exception as e:
        fail += 1
        print('SKIP', path, e)
        continue

    sec = parse_content_json(cj, group=os.path.basename(dp)[:8])
    st = sec.structure_type
    by_type.setdefault(st, [0, 0])
    by_type[st][0] += 1
    if sec.error:
        fail += 1
        by_type[st][1] += 1
        print('ERR ', st, path, sec.error)
    else:
        ok += 1

    if st == 'collector.choose' and by_type[st][0] == 1:
        print('\n=== 样例 choose ===')
        print('题型:', sec.type_label)
        for q in sec.questions:
            print(f'  [{q.no}] {q.stem}')
            for o in q.options:
                print(f'      {o.label}. {o.text}')
            print(f'      答案: {q.correct_label()}')

    if st == 'collector.picture' and by_type[st][0] == 1:
        print('\n=== 样例 picture ===')
        print('topic:', sec.topic)
        for q in sec.questions[:3]:
            print(f'  {q.stem}: {q.answers[0][:70] if q.answers else ""}...')

    if st == 'collector.role' and by_type[st][0] == 1:
        print('\n=== 样例 role ===')
        for q in sec.questions[:3]:
            print(f'  [{q.no}] {q.stem[:60]}')
            print(f'      答案数: {len(q.answers)}, 首条: {q.answers[0][:60] if q.answers else ""}')

print('\n' + '=' * 50)
print(f'通过 {ok} / 失败 {fail}')
for st, (n, e) in sorted(by_type.items()):
    print(f'  {st or "(空)":24s} {n:3d} 个, 错误 {e}')
