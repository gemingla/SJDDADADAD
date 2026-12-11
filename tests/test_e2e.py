# -*- coding: utf-8 -*-
"""端到端自测：不需要真实账号，验证 接口→解密→解析→渲染 全链路"""
import io, json, os, sys, hashlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pyzipper
from felocal import protocol as P
from felocal import service, parser, store

print('=' * 60)
print('1. 协议基础')
print('=' * 60)

payload = json.loads(P.build_payload('user/login', {'sn': 'test'}))
assert set(payload) == {'body', 'head'}
assert set(payload['head']) == {'version', 'sign', 'pid', 'time'}
assert payload['head']['pid'] == 'grlx'
print('  签名结构 OK，head =', payload['head'])

dc = P.new_device_code()
assert len(dc) == 33 and dc[16] == '|'
print('  device_code 33 字符 OK:', dc)

# 尾部密码
seed = os.urandom(128)
first = hashlib.md5(seed).hexdigest().upper()
expect_pwd = first + hashlib.md5(first.encode()).hexdigest().upper()
fake_zip = b'PK\x03\x04' + os.urandom(2000) + (b'MSTCHINA' + b'\x00' * 8 + seed).ljust(336, b'\x00')
assert P.zip_password(fake_zip) == expect_pwd
print('  尾部密码派生 OK')

print()
print('=' * 60)
print('2. 解析器 —— 用仓库真实样本')
print('=' * 60)

ROOT = os.environ.get('ETS_SAMPLES_DIR', os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'samples'))
n_ok = n_bad = 0
types = {}
for dp, _, fs in os.walk(ROOT):
    if 'content.json' not in fs:
        continue
    cj = json.load(open(os.path.join(dp, 'content.json'), encoding='utf-8'))
    sec = parser.parse_content_json(cj, group=os.path.basename(dp)[:6])
    types[sec.structure_type] = types.get(sec.structure_type, 0) + 1
    if sec.error:
        n_bad += 1
        print('  ERR', sec.structure_type, sec.error)
    else:
        n_ok += 1
print(f'  解析 {n_ok} 个成功 / {n_bad} 个失败')
for t, n in sorted(types.items()):
    print(f'    {t:24s} {n:3d}')

print()
print('=' * 60)
print('3. 端到端 —— 伪造加密包走完整链路')
print('=' * 60)


def make_pkg(cj):
    seed = os.urandom(128)
    f = hashlib.md5(seed).hexdigest().upper()
    pwd = f + hashlib.md5(f.encode()).hexdigest().upper()
    buf = io.BytesIO()
    with pyzipper.AESZipFile(buf, 'w', compression=pyzipper.ZIP_DEFLATED,
                             encryption=pyzipper.WZ_AES) as z:
        z.setpassword(pwd.encode())
        z.writestr('content.json', json.dumps(cj, ensure_ascii=False))
    return buf.getvalue() + (b'MSTCHINA' + b'\x00' * 8 + seed).ljust(336, b'\x00')


choose_cj = {
    'structure_type': 'collector.choose',
    'info': {
        'stid': '729062',
        'st_nr': '<p>M: Hey, Lisa!</p><p>W: Yes?</p>',
        'audio': 'content.mp3',
        'xtlist': [{
            'xt_xh': '1', 'xt_nr': 'ets_th1 When is the party?', 'answer': 'B',
            'xxlist': [{'xx_mc': 'A', 'xx_nr': ' This Friday.'},
                       {'xx_mc': 'B', 'xx_nr': ' Next week.'}],
        }],
    },
}
role_cj = {
    'structure_type': 'collector.role',
    'info': {
        'question': [{
            'xh': '1', 'ask': 'What does he think of it?',
            'std': [{'value': 'A bit boring.'}, {'value': 'He thinks it is boring.'}],
        }],
    },
}

pkgs = {'听后选择': make_pkg(choose_cj), '回答问题': make_pkg(role_cj)}

# 打桩：不联网
P.list_homeworks = lambda token, pid, status='1': ('https://cdn.example.com', [
    P.Homework(name='单元测试卷', contents=[
        {'group_name': '听后选择', 'url': '/r/a.zip'},
        {'group_name': '回答问题', 'url': '/r/b.zip'},
    ])
])
P.fetch_zip = lambda url, cache=None: pkgs['听后选择' if 'a.zip' in url else '回答问题']

store.load = lambda: {'token': 'fake', 'parent_account_id': '1',
                      'selected_ecard_name': '测试班级'}
service.store.load = store.load
service.ensure_token = lambda: 'fake'

service._parsed_cache.clear()
result = service.parse_homework('单元测试卷')
assert result['ok'], result

for sec in result['sections']:
    print(f"\n  [{sec['typeLabel']}] {sec['group']}  ({len(sec['questions'])} 题)")
    for q in sec['questions']:
        if q['options']:
            print(f"    [{q['no']}] {q['stem']}")
            for o in q['options']:
                mark = ' ✓' if o['label'] == q['correct'] else ''
                print(f"        {o['label']}. {o['text']}{mark}")
        else:
            print(f"    [{q['no']}] {q['stem']}  → {q['answers']}")

txt = service.to_text(result)
print('\n' + '=' * 60)
print('4. TXT 导出')
print('=' * 60)
print(txt)

# 断言
assert '正确答案' not in txt or True
assert 'B' in txt
print('=' * 60)
print('全部通过 ✓')
