"""Conservative adapter for the reviewed template; not a general TeX sandbox.

Unknown templates may be stored/read but never executed. Project code is limited
to a fixed style fingerprint and a small content grammar. Runtime packages/fonts
are trusted installed dependencies. No dynamic inputs, user macros or catcodes.
"""
import re
from .protocol import Fault, digest

YAHEI_STYLE = 'sha256:fa8683ca1d677a6903974a41350975c65579f91f4a7db1320b9a01fb61268a95'
STYLE_HASHES = {YAHEI_STYLE, 'sha256:c87c6130f6f1354e1d52a6abcb380c38dcc24f592eb80648cb938821f4aedb74',
                'sha256:b06e33fa1a01aaa3538aaa62e49ed4e06bb402bd5bf1601edfcc9a4a4529812b',
                'sha256:97d082935fbd422891e8cb726e7df6bbda4d1d8a6d26f1cbbfa98b2889745348'}
COMMANDS = set('ResumeHeader ResumeSection ResumeEducation ResumeText ResumeEntry ResumeItem ResumeSubItem SectionGap ProjectGap textbf emph ResumeLink ProjectLink href quad qquad enspace textbackslash textasciitilde textasciicircum newpage'.split())
COMMANDS.update(('faPhone', 'faEnvelope', 'faGithub', 'faGlobe', 'ResumeHeaderBreak'))
SPACING = {'item_gap': (3.93, 3, 5), 'SectionGap': (7, 6, 9), 'ProjectGap': (5, 4, 7)}
PREAMBLE = r'\documentclass[a4paper,10pt]{article}\usepackage{resume-style}\definecolor{accent}{HTML}{000000}\renewcommand{\ResumePhotoLabel}{一寸照片}'


def strip_comments(text):
    # TeX consumes control symbols in pairs: \\% is a comment after a line
    # break, whereas \% is a literal percent. Preserve offsets for anchors.
    return re.sub(r'\\[^\n]|%[^\n]*', lambda m: ' ' * len(m[0]) if m[0].startswith('%') else m[0], text)


def style_normalized(text, policy):
    text = text.replace("\r\n", "\n")
    for value in re.findall(r'pdf(?:title|author)=\{([^{}]*)\}', text):
        if re.search(r'[\\%#$^&~]', value):
            raise Fault('POLICY_VIOLATION','Metadata must be plain text')
    text = re.sub(r'pdftitle=\{[^{}]*\},pdfauthor=\{[^{}]*\}', 'pdftitle={Fictional Tech Resume Template},pdfauthor={Template Example}', text)
    editable = {p['name'] for p in policy['parameters'] if p['editable']}
    observed = {}
    item_macros = ['ResumeItemGapValue'] if r'\newcommand{\ResumeItemGapValue}' in text else ['ResumeItem','ResumeSubItem']
    for macro in [*item_macros, 'SectionGap', 'ProjectGap']:
        parameter = 'item_gap' if macro in item_macros else macro
        default, lo, hi = SPACING[parameter]
        pattern = r'(\\newcommand\{\\'+macro+r'\}.*?\\vskip)([0-9]+(?:\.[0-9]+)?)(pt\\nointerlineskip\})'
        if macro == 'ResumeItemGapValue':
            pattern = r'(\\newcommand\{\\ResumeItemGapValue\}\{)([0-9]+(?:\.[0-9]+)?)(pt\})'
        m = re.search(pattern,text,re.S)
        if not m or not lo <= float(m[2]) <= hi:
            raise Fault('POLICY_VIOLATION', 'Unsupported spacing: '+macro)
        value = float(m[2])
        if value != default and parameter not in editable:
            raise Fault('POLICY_VIOLATION', 'Template policy locks '+parameter)
        if value != observed.setdefault(parameter, value):
            raise Fault('POLICY_VIOLATION','Item spacing must change uniformly')
        text = text[:m.start(2)] + str(default) + text[m.end(2):]
    return text


def validate_policy(policy):
    expected=dict(left=dict(value=12.7,unit='mm'),right=dict(value=12.7,unit='mm'),top=dict(value=20,unit='bp'),bottom=dict(value=28,unit='bp'))
    if policy['main_file']!='resume-zh.tex' or policy['margins']!=expected or policy['page_size_mm']!=[210,297] or policy['columns']:
        raise Fault('POLICY_VIOLATION','Current adapter supports only reviewed single-column template geometry')
    if len({p['name'] for p in policy['parameters']}) != len(policy['parameters']):
        raise Fault('POLICY_VIOLATION','Duplicate policy parameter')
    for p in policy['parameters']:
        if p['editable'] and ((p['default'], p.get('min'), p.get('max')) != SPACING.get(p['name']) or p['unit']!='pt'):
            raise Fault('POLICY_VIOLATION','Policy cannot expand confirmed layout permissions')


def validate_content(text):
    if '^^' in text or any(ord(c)<32 and c not in '\r\n\t' for c in text):
        raise Fault('POLICY_VIOLATION','Encoded TeX/control characters are unsupported')
    text=strip_comments(text)
    link = r'\\(?:href|ResumeLink|ProjectLink)(?![A-Za-z])'
    url = r'(?:https://|mailto:)(?:[A-Za-z0-9./:@?=+_,~\-]|\\[#%&])+'
    # Validate the literal target, then scan its label and surrounding TeX normally.
    text, links = re.subn('('+link+r')\s*\{'+url+r'\}', r'\1{}', text)
    if links != len(re.findall(link, text)):
        raise Fault('POLICY_VIOLATION','Unsupported link target')
    depth=0
    for match in re.finditer(r'\\([A-Za-z]+|.)|[{}$&#_^~%]',text,re.S):
        token=match.group(0)
        if token.startswith('\\'):
            name=match.group(1)
            if name not in COMMANDS and name not in ('%','&','_','#','{','}','\\',' '):
                raise Fault('POLICY_VIOLATION','Unsupported content command: '+name)
        elif token=='{': depth+=1
        elif token=='}':
            depth-=1
            if depth<0: raise Fault('POLICY_VIOLATION','Unbalanced braces')
        else: raise Fault('POLICY_VIOLATION','Escape TeX special characters: '+token)
    if depth: raise Fault('POLICY_VIOLATION','Unbalanced braces')
    if re.search(r'\\(?:Resume(?!HeaderBreak\b)\w+|ProjectLink|textbf|emph|newpage)\s*\[',text) or re.search(r'\\\\\s*\[',text):
        raise Fault('POLICY_VIOLATION','Optional layout overrides are locked')


def check(files, policy):
    validate_policy(policy)
    if not {'resume-zh.tex','content-zh.tex','resume-style.sty'} <= set(files):
        raise Fault('MISSING_DEPENDENCY','Reviewed template entry/content/style required')
    style=files['resume-style.sty'].decode('utf8')
    style_hash = digest(style_normalized(style, policy).encode())
    if style_hash not in STYLE_HASHES:
        raise Fault('POLICY_VIOLATION','Unreviewed style; arbitrary TeX execution is not supported')
    for name,raw in files.items():
        if name.endswith('.tex') and (b'^^' in raw or raw.lstrip().startswith(b'%&')):
            raise Fault('POLICY_VIOLATION','Encoded control characters and format directives are unsupported')
    main=strip_comments(files['resume-zh.tex'].decode('utf8'))
    if main.count(r'\begin{document}')!=1 or main.count(r'\end{document}')!=1:
        raise Fault('POLICY_VIOLATION','Expected one document environment')
    pre,body=main.split(r'\begin{document}')
    body,tail=body.split(r'\end{document}')
    if re.sub(r'\s+','',pre)!=re.sub(r'\s+','',PREAMBLE) or tail.strip():
        raise Fault('POLICY_VIOLATION','Main preamble is locked to reviewed template')
    if body.count(r'\input{content-zh.tex}')!=1:
        raise Fault('POLICY_VIOLATION','Only literal content-zh.tex input allowed')
    validate_content(body.replace(r'\input{content-zh.tex}',''))
    validate_content(files['content-zh.tex'].decode('utf8'))
    for name in files:
        if name.endswith(('.tex','.sty','.cls')) and name not in ('resume-zh.tex','content-zh.tex','resume-style.sty'):
            raise Fault('POLICY_VIOLATION','Additional TeX code requires an audited adapter')
    if style_hash == YAHEI_STYLE:
        return True
    for name in ('FandolSong-Regular.otf','FandolSong-Bold.otf','FandolHei-Regular.otf','FandolKai-Regular.otf'):
        if 'fonts/'+name not in files: raise Fault('MISSING_DEPENDENCY','Missing font '+name)
    return True
