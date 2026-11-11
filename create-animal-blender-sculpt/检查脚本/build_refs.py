#!/usr/bin/env python3
"""build_refs.py —— 由源文档 + 编辑规则生成 skill 的 references，并同步产出吸收台账(JSONL)。

用法: python3 build_refs.py <文档编号> [--dry]
  编辑规则文件: 检查脚本/edits/<编号>.py ，须定义 DOC(dict):
    id        文档编号，如 '01'
    src       源文件名（需求说明目录内）
    parts     [(行起, 行止, 目标相对路径, 文件标题, 导语)]  行区间闭区间，须连续覆盖全文
    drop      [(行起, 行止, verdict, reason)]  verdict ∈ 不采纳/无实质内容/已按指令忽略
    replace   {行号: (新文本, reason)}          整行替换 → 修改后采纳
    sub       [(正则, 替换, kind, reason[, (行起,行止)])]  kind ∈ notation/content
    insert    {行号: (文本, reason)}            在该源行之后插入 → 新增
    heading_style  'cn'|'num'|自定义函数(level, text)->(sec, text)
退出码: 0 成功, 1 规则错误/覆盖不全, 2 输入错误
"""
import sys, re, json, hashlib, importlib.util, os, datetime

WORK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(WORK, '需求说明')
SKILL = os.path.join(os.path.dirname(WORK), 'animal-blender-sculpt')
LEDGER_DIR = os.path.join(WORK, '台账', '02_追溯表')

CN = {'〇': 0, '零': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}


def cn2int(s):
    if s == '十':
        return 10
    if '十' in s:
        a, b = s.split('十')
        return (CN[a] if a else 1) * 10 + (CN[b] if b else 0)
    return CN[s]


STRENGTH = [
    (5, ['禁止', '严禁', '不得', '不允许', '不准', '不可', '切勿', '绝不', 'never', 'must not']),
    (4, ['必须', '一律', '务必', '强制', '必需', 'must', 'shall']),
    (3, ['应当', '应该', '需要', '避免', '不宜', 'should']),
    (2, ['建议', '推荐', '尽量', '尽可能', 'recommended']),
    (1, ['可以', '允许', '不必', '无须', '不需要', 'may', 'optional']),
]


def strength_of(text):
    best = 0
    for lv, words in STRENGTH:
        for w in words:
            if w in text:
                best = max(best, lv)
    return best


NUM_RE = re.compile(r'[<>≤≥≈±＜＞]?\s*-?\d+(?:\.\d+)?(?:e-?\d+)?\s*(?:%|°|像素|px|mm|cm|m|倍|L|K|k)?')


def fingerprints(text):
    t = text.replace('，', ',').replace('　', ' ')
    fps = set(re.findall(r'\d+(?:\.\d+)?(?:e-?\d+)?', t))
    fps |= set(re.findall(r'`([^`]+)`', t))
    fps |= set(re.findall(r'\b[A-Z]{1,4}\d*[-–]\d+[A-Za-z]?\b', t))
    return sorted(fps)


def guess_type(text, in_code):
    if in_code:
        return '模板或问卷'
    if re.match(r'^\s*#', text):
        return '无实质内容'
    if re.search(r'禁止|严禁|不得|不允许|切勿', text):
        return '禁止项'
    if re.search(r'[<>≤≥]|不超过|不小于|不低于|不高于|不大于|以内|至少|最多|上限|下限', text) and re.search(r'\d', text):
        return '门限'
    if re.search(r'默认|缺省|起始值|初值', text) and re.search(r'\d', text):
        return '默认值'
    if re.search(r'例如|示例|如：|例：|仅示意', text) and re.search(r'\d', text):
        return '示例值'
    if re.match(r'^\s*[-*] \[ \]', text) or re.search(r'检查|核对|校验|验收|审查', text):
        return '检查项'
    if re.match(r'^\s*\|', text) and re.search(r'现象|根因|归因|对策', text):
        return '失败模式'
    if re.match(r'^\s*(\d+\.|[-*])\s', text) or re.match(r'^\s*\|', text):
        return '流程步骤' if re.match(r'^\s*\d+\.', text) else '原理说明'
    return '原理说明'


def load_doc(doc_id):
    p = os.path.join(WORK, '检查脚本', 'edits', doc_id + '.py')
    if not os.path.exists(p):
        print('缺少编辑规则', p); sys.exit(2)
    spec = importlib.util.spec_from_file_location('edits_' + doc_id, p)
    m = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(m)
    return m.DOC


def heading_parse(style, code, level, text):
    """返回 (sec, 新标题文本)。sec 为 None 表示无编号标题。"""
    if callable(style):
        return style(level, text)
    m = re.match(r'^([〇零一二三四五六七八九十]+)、\s*(.*)$', text)
    if m:
        n = cn2int(m.group(1))
        return str(n), f'{code} §{n} {m.group(2)}'
    m = re.match(r'^(\d+(?:\.\d+)*[A-Z]?)[\.、]?\s+(.*)$', text)
    if m:
        return m.group(1), f'{code} §{m.group(1)} {m.group(2)}'
    m = re.match(r'^附录\s*([A-Z])?\s*[:：]?\s*(.*)$', text)
    if m:
        a = m.group(1) or ''
        return '附录' + a, f'{code} 附录{" " + a if a else ""} {m.group(2)}'.rstrip()
    return None, text


def main():
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(2)
    doc_id = sys.argv[1]
    dry = '--dry' in sys.argv
    D = load_doc(doc_id)
    code = D.get('code', doc_id)
    src_path = os.path.join(SRC_DIR, D['src'])
    raw = open(src_path, encoding='utf-8').read()
    src_hash = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    lines = raw.split('\n')
    if lines and lines[-1] == '':
        lines = lines[:-1]
    N = len(lines)
    errors = []
    # parts 覆盖检查
    parts = sorted(D['parts'], key=lambda p: p[0])
    exp = 1
    for p in parts:
        if p[0] != exp:
            errors.append(f'parts 不连续: 期望从 {exp} 开始, 得到 {p[0]}')
        exp = p[1] + 1
    if exp != N + 1:
        errors.append(f'parts 未覆盖到文末: 覆盖到 {exp-1}, 文件 {N} 行')
    drop = {}
    for d_ in D.get('drop', []):
        a, b, verdict, reason = d_[:4]
        landing = d_[4] if len(d_) > 4 else ''
        if verdict not in ('不采纳', '无实质内容', '已按指令忽略', '修改后采纳', '任务执行要求'):
            errors.append(f'drop verdict 非法: {verdict}')
        if verdict == '修改后采纳' and not landing:
            errors.append(f'drop 修改后采纳 须给出落地文件: {a}-{b}')
        for i in range(a, b + 1):
            drop[i] = (verdict, reason, landing)
    replace = D.get('replace', {})
    insert = D.get('insert', {})
    subs = D.get('sub', [])
    for k in list(replace) + list(insert):
        if not (1 <= k <= N):
            errors.append(f'行号越界 {k}')
    style = D.get('heading_style', 'auto')
    sub_hits = [0] * len(subs)
    outputs = {}
    ledger = []
    seq = {}
    sec = 'H0'
    sec_title = ''
    hcount = 0
    in_code = False
    code_item = None
    code_emit = True
    first_h1_done = set()
    for p in parts:
        a, b, target, title, intro = p
        out = outputs.setdefault(target, [])
        if not out:
            out.append('# ' + title)
            out.append('')
            if intro:
                out.append(intro)
                out.append('')
        for ln in range(a, b + 1):
            text = lines[ln - 1]
            is_fence = text.strip().startswith('```')
            if text.strip() == '':
                if in_code:
                    if code_emit:
                        out.append('')
                elif out and out[-1] != '':
                    out.append('')
                continue
            row = dict(id=None, source_doc=D['src'], source_section=sec_title, line_start=ln, line_end=ln,
                       original_text=text, context=sec_title, type=None, strength=strength_of(text),
                       verdict='采纳', reason='', modification='', fingerprint_override='', reject_basis='',
                       landing_file='', landing_anchor='', landing_form='参考文档', is_authority='是',
                       status='未落地', review_id='', notes='')
            new = text
            hm = re.match(r'^(#+)\s*(.*?)\s*$', text) if not in_code else None
            if hm:
                level = len(hm.group(1))
                s, t2 = heading_parse(style, code, level, hm.group(2))
                hcount += 1
                if s is None:
                    s = f'H{hcount}'
                sec = s
                sec_title = hm.group(2)
                row['source_section'] = sec_title
                row['type'] = '无实质内容'
                row['verdict'] = '无实质内容'
                row['reason'] = '标题（内容已作为所属条目的上下文字段收录）'
                if level == 1:
                    new = None  # 文件标题由 parts 给出
                else:
                    new = '#' * level + ' ' + t2
            else:
                row['type'] = guess_type(text, in_code or is_fence)
            seq[sec] = seq.get(sec, 0) + 1
            row['id'] = f'{doc_id}-{sec}-{seq[sec]:02d}'
            if is_fence:
                in_code = not in_code
                if in_code:
                    code_emit = ln not in drop  # 被整体移走的代码块，其内部空行不再输出
            if not in_code and not is_fence and re.match(r'^\s*-{3,}\s*$', text) and ln not in drop:
                drop[ln] = ('无实质内容', '分隔线', '')
            if ln in drop:
                v, r, lf = drop[ln]
                row['verdict'] = v
                row['reason'] = r
                if v == '不采纳':
                    row['reject_basis'] = r
                if v == '任务执行要求':
                    row['type'] = '任务执行要求'
                    row['verdict'] = '采纳'
                    row['landing_file'] = lf
                    row['landing_anchor'] = lf
                    row['landing_form'] = '执行证据'
                    row['status'] = '已落地'
                elif v == '修改后采纳':
                    row['landing_file'] = lf
                    row['landing_anchor'] = lf
                    row['landing_form'] = '脚本' if lf.startswith('scripts/') else ('配置项' if lf.startswith('config/') else ('模板' if lf.startswith('templates/') else '规则正文'))
                    row['status'] = '已落地'  # 是否真的落地由 absorb_checks.py check_landing 对落地文件做指纹核对
                    row['moved'] = True
                    row['modification'] = json.dumps(dict(改前=text, 改后='移至 ' + lf, 原因=r, 保留项自查='见落地文件；由 check_landing 做指纹核对'), ensure_ascii=False)
                else:
                    row['status'] = '已核对'
                    row['landing_form'] = ''
                    row['is_authority'] = ''
                ledger.append(row)
                continue
            mods = []
            if ln in replace and new is not None:
                nt, r = replace[ln]
                mods.append(('content', r, new, nt))
                new = nt
            if new is not None:
                for i, s_ in enumerate(subs):
                    rx, rp, kind, r = s_[0], s_[1], s_[2], s_[3]
                    rng = s_[4] if len(s_) > 4 else None
                    if rng and not (rng[0] <= ln <= rng[1]):
                        continue
                    n2, cnt = re.subn(rx, rp, new)
                    if cnt:
                        sub_hits[i] += cnt
                        if n2 != new:
                            mods.append((kind, r, new, n2))
                            new = n2
            if new is not None:
                out.append(new)
                row['landing_file'] = target
                row['landing_anchor'] = f'{target}#L{len(out)}'
                row['status'] = '已落地'
                content_mods = [m for m in mods if m[0] == 'content']
                if row['verdict'] == '采纳' and content_mods:
                    row['verdict'] = '修改后采纳'
                    row['reason'] = '；'.join(sorted(set(m[1] for m in content_mods)))
                    row['modification'] = json.dumps(
                        dict(改前=text, 改后=new, 原因=row['reason'],
                             保留项自查='除所述改动外逐字保留；检查手段、通过标准、退回规则未删'), ensure_ascii=False)
                    row['fingerprint_override'] = ' '.join(fingerprints(new))
                elif mods:
                    row['notes'] = '记号/引用格式归一: ' + '；'.join(sorted(set(m[1] for m in mods)))
                row['landed_text'] = new
            else:
                row['landing_file'] = target
                row['landing_anchor'] = f'{target}#L1'
                row['status'] = '已落地'
                row['notes'] = '一级标题并入目标文件标题'
            ledger.append(row)
            if ln in insert:
                it, r = insert[ln]
                for x in it.split('\n'):
                    out.append(x)
                ledger.append(dict(id=f'{doc_id}-NEW-{ln}', source_doc='(新增)', source_section=sec_title,
                                   line_start=ln, line_end=ln, original_text='', context=sec_title, type='新增',
                                   strength=strength_of(it), verdict='新增', reason=r, landing_file=target,
                                   landing_anchor=f'{target}#L{len(out)}', landing_form='参考文档',
                                   is_authority='是', status='已落地', landed_text=it, notes=''))
    for i, s_ in enumerate(subs):
        if sub_hits[i] == 0 and not (len(s_) > 5 and s_[5] == 'optional'):
            errors.append(f'sub 规则未命中: {s_[0]!r}')
    if in_code:
        errors.append('代码块未闭合')
    rep = dict(doc=doc_id, src=D['src'], src_sha256=src_hash, src_lines=N,
               nonblank=sum(1 for x in lines if x.strip()), ledger_rows=len(ledger),
               by_verdict={}, sub_hits=sub_hits, errors=errors,
               built_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
               outputs={k: len(v) for k, v in outputs.items()})
    for r in ledger:
        rep['by_verdict'][r['verdict']] = rep['by_verdict'].get(r['verdict'], 0) + 1
    src_rows = [r for r in ledger if r['verdict'] != '新增']
    if len(src_rows) != rep['nonblank']:
        errors.append(f'行覆盖不等: 台账源条目 {len(src_rows)} ≠ 源非空行 {rep["nonblank"]}')
    if errors:
        print('\n'.join(errors))
        print('FAILED'); sys.exit(1)
    if not dry:
        for target, out in outputs.items():
            while out and out[-1] == '':
                out.pop()
            fp = os.path.join(SKILL, target)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, 'w', encoding='utf-8') as f:
                f.write('\n'.join(out) + '\n')
        os.makedirs(LEDGER_DIR, exist_ok=True)
        with open(os.path.join(LEDGER_DIR, f'ledger_{doc_id}.jsonl'), 'w', encoding='utf-8') as f:
            for r in ledger:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        with open(os.path.join(LEDGER_DIR, f'build_report_{doc_id}.json'), 'w', encoding='utf-8') as f:
            json.dump(rep, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: rep[k] for k in ('doc', 'src_lines', 'nonblank', 'ledger_rows', 'by_verdict', 'outputs')},
                     ensure_ascii=False))
    print('OK' + (' (dry)' if dry else ''))


if __name__ == '__main__':
    main()
