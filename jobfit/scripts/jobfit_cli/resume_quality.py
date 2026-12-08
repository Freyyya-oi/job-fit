"""Observable content requirements for the controlled Chinese resume adapter.

This checks visible slots and exact confirmed identity values, not prose truth.
Role, status, metrics and causal attribution still require host line review.
"""
import re

from . import tex_policy

ARITY = {
    'ResumeHeader': 3, 'ResumeEducation': 4, 'ResumeEntry': 2,
    'ResumeText': 1, 'ResumeItem': 1, 'ResumeSubItem': 1,
}
ANCHOR = re.compile(r'^% jobfit:begin ([A-Za-z0-9_-]+)\r?\n(.*?)^% jobfit:end \1(?=\r?$)', re.M | re.S)
BULLETS = {'ResumeItem', 'ResumeSubItem'}


def group(text, pos):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text) or text[pos] != '{':
        raise ValueError('Missing content argument')
    start = pos + 1
    depth = 1
    pos += 1
    while pos < len(text):
        if text[pos] == '\\':
            pos += 2
            continue
        if text[pos] == '{':
            depth += 1
        elif text[pos] == '}':
            depth -= 1
            if depth == 0:
                return text[start:pos], pos + 1
        pos += 1
    raise ValueError('Unclosed content argument')


def calls(text):
    text = tex_policy.strip_comments(text)
    pattern = re.compile(r'\\(' + '|'.join(ARITY) + r')(?![A-Za-z])')
    pos = 0
    while match := pattern.search(text, pos):
        args = []
        pos = match.end()
        for _ in range(ARITY[match[1]]):
            value, pos = group(text, pos)
            args.append(value)
        yield match[1], args


def plain(text):
    """Drop formatting and link targets, preserving their visible labels."""
    text = tex_policy.strip_comments(text)
    link = re.compile(r'\\(?:href|ResumeLink|ProjectLink)(?![A-Za-z])')
    while match := link.search(text):
        _, end = group(text, match.end())
        label, end = group(text, end)
        text = text[:match.start()] + label + text[end:]
    text = re.sub(r'\\(?:quad|qquad|enspace|ResumeHeaderBreak|faPhone|faEnvelope|faGithub|faGlobe)\b', ' ', text)
    text = re.sub(r'\\[A-Za-z]+', '', text)
    text = re.sub(r'\\([%&_#{} ])', r'\1', text)
    return re.sub(r'\s+', ' ', text.replace('{', '').replace('}', '')).strip()


def compact(text):
    return re.sub(r'\s+', '', plain(text))


def blocks(files):
    for name, raw in files.items():
        if name.endswith('.tex'):
            for match in ANCHOR.finditer(raw.decode('utf8')):
                yield match[1], match[2]


def line_anchors(files):
    return {aid for aid, body in blocks(files) if any(c in BULLETS for c, _ in calls(body))}


def review_complete(files, reviews):
    try:
        expected = line_anchors(files)
    except ValueError:
        return False
    ids = [r['anchor_id'] for r in reviews]
    return (len(ids) == len(set(ids)) and set(ids) == expected and
            all(r['status'] == 'passed' and r['notes'].strip() for r in reviews))


def check(files, items, experiences, claims):
    """Return (code, message, anchor) blockers, independent of database writes."""
    issues = []

    def missing(message, aid=None, code='REQUIRED_RESUME_CONTENT'):
        issues.append((code, message, aid))

    try:
        main = list(calls(files['resume-zh.tex'].decode('utf8')))
        content = list(calls(files['content-zh.tex'].decode('utf8')))
        anchored = [(aid, list(calls(body))) for aid, body in blocks(files)]
    except (ValueError, KeyError):
        return [('CONTENT_ARGUMENTS', 'Resume content has missing or unbalanced arguments', None)]
    active = [i for i in items if i['status'] == 'active']
    basic = next((i['fields'] for i in active if i['section'] == 'basic'), {})
    headers = [args for name, args in main if name == 'ResumeHeader']
    if len(headers) != 1:
        missing('Keep exactly one visible name/contact header', 'identity')
    else:
        name, _, contact = headers[0]
        text = plain(contact)
        if not plain(name):
            missing('Name or [姓名] is required', 'identity')
        if not re.search(r'\[(?:联系电话|电话|手机|待填写(?:联系电话|电话|手机))\]|(?:\+?\d[\d ()-]{5,}\d)', text):
            missing('Phone or a visible phone placeholder is required', 'identity')
        if not re.search(r'微信(?:同号|不同号)|\[待填写微信是否同号\]', text):
            missing('Mark whether WeChat uses the phone number', 'identity')
        if basic.get('wechat_same_phone') is False and '微信同号' in text:
            missing('WeChat annotation contradicts the confirmed profile', 'identity')
        if not re.search(r'\[(?:邮箱|待填写邮箱)\]|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', text):
            missing('Email or [邮箱] is required', 'identity')
        if not (re.search(r'\\(?:ResumeLink|href)\s*\{https://github\.com/[^{}]+\}\s*\{[^{}]+\}', contact)
                or '[待填写GitHub链接]' in text):
            missing('GitHub link or [待填写GitHub链接] is required', 'identity')
        if not re.search(r'博客[:：]\s*(?:\[待填写博客链接\]|\\(?:ResumeLink|href)\s*\{https://[^{}]+\}\s*\{[^{}]+\})', contact):
            missing('Blog link or 博客：[待填写博客链接] is required', 'identity')

    education = [args for name, args in content if name == 'ResumeEducation']
    if any(any(not plain(value) for value in args) for args in education):
        missing('Education needs institution, major, degree and dates; unknown values need placeholders')
    if not any(re.search(r'本科|学士|bachelor', plain(args[2]), re.I) for args in education):
        missing('Keep an undergraduate education row; use [待填写本科学历] when unknown')
    for item in active:
        f = item['fields']
        if item['section'] == 'education' and re.search(r'本科|学士|硕士|bachelor|master', f.get('degree') or '', re.I):
            degree = f.get('degree') or ''
            kind = r'硕士|master' if re.search(r'硕士|master', degree, re.I) else r'本科|学士|bachelor'
            if not any(re.search(kind, plain(a[2]), re.I) and
                       all(not f.get(k) or compact(f[k]) in compact(a[j]) for j, k in ((0, 'institution'), (1, 'major')))
                       for a in education):
                missing('Confirmed education must retain institution, major and degree: '+item['item_id'])

    text_rows = [plain(args[0]) for name, args in content if name == 'ResumeText']
    course_rows = [r for r in text_rows if re.match(r'(相关课程|主修课程)[：:]', r)]
    award_rows = [r for r in text_rows if re.match(r'荣誉奖项[：:]', r)]
    courses = [i['fields'] for i in active if i['section'] == 'courses']
    awards = [i['fields'] for i in active if i['section'] == 'awards']
    if courses and any(c.get('name') for c in courses):
        if not any(compact(c['name']) in compact(' '.join(course_rows)) for c in courses if c.get('name')):
            missing('Related courses must include confirmed course content')
    elif not any('[待填写相关课程]' in r for r in course_rows):
        missing('Keep 相关课程：[待填写相关课程] when course facts are missing')
    if awards:
        named = [a for a in awards if a.get('name')]
        if named and not any(all(not award.get(k) or compact(award[k]) in compact(r) for k in ('name', 'level'))
                             for award in named for r in award_rows):
            missing('Honor section must retain a confirmed award name and level')
        elif not named and not any('[待填写荣誉奖项]' in r for r in award_rows):
            missing('An unnamed confirmed award needs a visible placeholder')
    elif basic.get('awards_status') != 'none' and not any('[待填写荣誉奖项]' in r for r in award_rows):
        missing('Awards are unknown; keep 荣誉奖项：[待填写荣誉奖项]')

    by_anchor = {}
    for claim in claims:
        for ref in claim['evidence']:
            if ref['kind'] == 'experience':
                by_anchor.setdefault(claim['anchor_id'], set()).add(ref['experience_id'])
    by_id = {e['experience_id']: e for e in experiences}
    for aid, entries in anchored:
        headers = [args for cmd, args in entries if cmd == 'ResumeEntry']
        if headers:
            ids = by_anchor.get(aid, set())
            if len(headers) != 1 or len(ids) != 1 or not ids <= by_id.keys():
                missing('Each experience header needs its own anchor and one confirmed experience', aid)
            else:
                exp = by_id[next(iter(ids))]
                m, details = exp['metadata'], exp['body'].get('details', {})
                title, dates = map(plain, headers[0])
                if m['type'] == 'internship':
                    fields = [(m['organization'], '[待填写实习公司]'),
                              (m['role'], '[待填写职位]'),
                              (details.get('product_line'), '[待填写产品线]')]
                elif m['type'] == 'project':
                    fields = [(m['title'], '[待填写项目名称]'),
                              (details.get('project_type'), '[待填写项目类型]')]
                else:
                    fields = []
                if m['type'] in ('internship', 'project'):
                    for value, placeholder in fields:
                        if compact(value or placeholder) not in compact(title):
                            missing('Experience header must include '+(value or placeholder), aid)
                    for key, label in [('start_date', '开始时间'), ('end_date', '结束时间')]:
                        if key == 'end_date' and m['is_current']:
                            ok = '至今' in dates
                        elif m.get(key):
                            ok = m[key].replace('-', '.') in dates.replace('-', '.')
                        else:
                            ok = '[待填写'+label+']' in dates or '[待填写起止时间]' in dates
                        if not ok:
                            missing('Experience duration must show '+label+' or its placeholder', aid)
        bullets = [args[0] for cmd, args in entries if cmd in BULLETS]
        if len(bullets) > 1:
            missing('Give each bullet its own stable anchor for targeted review', aid, 'BULLET_ANCHOR_REQUIRED')
        for bullet in bullets:
            visible = plain(bullet)
            if re.search(r'[→⇒➜]|(?<!\*)\*\*|(?:^|\s)#{1,6}\s|||【(?:来源|证据|fact_|src_)', visible):
                missing('Remove flow arrows, raw Markdown and internal evidence marks from resume prose', aid, 'INTERNAL_MARKUP')
    return issues
