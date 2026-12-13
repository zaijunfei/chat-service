import json
import re


_COMMON_LATEX_COMMANDS = (
    r'alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|rho|sigma|phi|omega|'
    r'begin|end|frac|sqrt|sum|prod|int|lim|log|ln|sin|cos|tan|'
    r'neq|leq|geq|in|notin|rightarrow|left|right|cdot|times|div|pm'
)
_LATEX_TOKEN = rf'(?:(?:{_COMMON_LATEX_COMMANDS})(?![A-Za-z])|[\[\]\(\)\{{\}},;!_%&|])'
_LATEX_COMMAND = rf'(?:{_COMMON_LATEX_COMMANDS})(?![A-Za-z])'
_MATRIX_PATTERN = re.compile(
    r'(?P<prefix>(?<!\\)' + re.escape('\\\\begin') +
    r'\{(?P<environment>(?:[pbBvV]|small)?matrix)\})'
    r'(?P<body>.*?)'
    r'(?P<suffix>(?<!\\)' + re.escape('\\\\end') + r'\{(?P=environment)\})',
    re.DOTALL,
)
_JSON_MATRIX_ROW_SEPARATOR = re.escape('\\' * 4)


def fix_latex_matrix_row_commands(text: str) -> str:
    """补齐 JSON 中矩阵换行后 LaTex 命令所需的反斜杠。"""
    def fix_matrix(match: re.Match) -> str:
        body = match.group('body')
        # LaTex 公式前的矩阵行分隔符处理
        body = re.sub(
            rf'(?<!\\)\\{{4,8}}(?P<space>\s*)(?P<command_slashes>\\{{0,2}})(?P<command>{_LATEX_COMMAND})',
            lambda item: '\\' * 4 + item.group('space') + '\\' * 2 + item.group('command'),
            body,
        )
        # 行分隔符（4 个反斜杠）后直接跟命令/符号时，补 2 个反斜杠。
        body = re.sub(
            rf'(?<!\\)({_JSON_MATRIX_ROW_SEPARATOR})(?={_LATEX_TOKEN})',
            lambda item: item.group(1) + '\\\\',
            body,
        )
        # 行分隔符后已有一个命令反斜杠时，补 1 个反斜杠。
        body = re.sub(
            rf'(?<!\\)({_JSON_MATRIX_ROW_SEPARATOR})\\(?={_LATEX_TOKEN})',
            lambda item: item.group(1) + '\\\\',
            body,
        )
        return match.group('prefix') + body + match.group('suffix')

    return _MATRIX_PATTERN.sub(fix_matrix, text)


# 与 JSON 单字符转义 b/f/n/r/t 前缀冲突的常见 LaTeX 命令（须在保护 \n/\t 之前先双写）
_JSON_ESCAPE_CONFLICT_LATEX_COMMANDS = tuple(sorted({
    'rightarrow', 'leftarrow', 'leftrightarrow', 'infty', 'varepsilon',
    'epsilon', 'vartheta', 'varphi', 'varrho', 'varsigma', 'notin', 'neq',
    'geq', 'leq', 'approx', 'equiv', 'times', 'theta', 'tfrac', 'dfrac',
    'frac', 'sqrt', 'sum', 'prod', 'int', 'oint', 'lim', 'log', 'ln',
    'sin', 'cos', 'tan', 'cot', 'sec', 'csc', 'arcsin', 'arccos', 'arctan',
    'to', 'beta', 'alpha', 'gamma', 'delta', 'zeta', 'eta', 'iota', 'kappa',
    'lambda', 'mu', 'nu', 'xi', 'pi', 'rho', 'sigma', 'tau', 'upsilon',
    'phi', 'chi', 'psi', 'omega', 'cdot', 'ldots', 'cdots', 'vdots',
    'ddots', 'tilde', 'hat', 'bar', 'vec', 'dot', 'ddot', 'partial',
    'nabla', 'forall', 'exists', 'subset', 'supset', 'cup', 'cap', 'pm',
    'mp', 'oplus', 'otimes', 'left', 'right', 'big', 'Big', 'quad',
    'qquad', 'text', 'mathrm', 'mathbf', 'mathbb', 'mathcal', 'begin',
    'end', 'ni', 'neg', 'rm', 'bf', 'it', 'em', 'cal', 'in', 'notin',
}, key=len, reverse=True))


def fix_latex_backslashes_for_json(text: str) -> str:
    """补全 JSON 字符串中未转义的 LaTeX 反斜杠，供 json.loads 失败后的兜底修复。

    步骤：
    1. 先双写与 \\n/\\t 等冲突的 LaTeX 命令（如 \\to \\neq \\frac）
    2. 保护剩余 JSON 合法转义（\\n \\t \\uXXXX …）
    3. 双写其余 LaTeX（命令、\\{ \\}、\\( \\)、反斜杠+空格）
    4. 还原被保护的 JSON 转义，再跑 matrix 修复
    """
    if not text:
        return text

    text = text.replace('\\$', '$')

    for cmd in _JSON_ESCAPE_CONFLICT_LATEX_COMMANDS:
        text = re.sub(rf'(?<!\\)\\{cmd}(?![A-Za-z])', rf'\\\\{cmd}', text)

    protected = []

    def _protect(match: re.Match) -> str:
        protected.append(match.group(0))
        return '\x00J%d\x00' % (len(protected) - 1)

    text = re.sub(r'\\u[0-9a-fA-F]{4}', _protect, text)
    text = re.sub(r'\\["\\/bfnrt]', _protect, text)

    text = re.sub(r'(?<!\\)\\\(', r'\\\\(', text)
    text = re.sub(r'(?<!\\)\\\)', r'\\\\)', text)
    text = re.sub(r'(?<!\\)\\ ', r'\\\\ ', text)
    text = re.sub(r'(?<!\\)\\([a-zA-Z0-9]+)', r'\\\\\1', text)
    text = re.sub(r'(?<!\\)\\([{}])', r'\\\\\1', text)

    for idx, value in enumerate(protected):
        text = text.replace('\x00J%d\x00' % idx, value)

    return fix_latex_matrix_row_commands(text)


def repair_json_closing_delimiters(text: str) -> str:
    """修复完整 JSON 中错位或多余的 ]/}，不补截断的输出。"""
    stripped = text.strip()
    if not stripped or stripped[0] not in '[{' or stripped[-1] not in ']}':
        return text

    expected = []
    result = []
    in_string = False
    escaped = False
    root_closed = False
    changed = False

    for index, char in enumerate(text):
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            if root_closed:
                return text
            in_string = True
            result.append(char)
        elif char in '[{':
            if root_closed:
                return text
            expected.append(']' if char == '[' else '}')
            result.append(char)
        elif char in ']}':
            if not expected:
                # 根对象后只允许丢弃多余的关闭括号。
                if not root_closed or any(c not in ']} \t\r\n' for c in text[index:]):
                    return text
                changed = True
                continue
            if expected[-1] != char:
                # 找到外层关闭符号时，补上此前遗漏的内层关闭符号。
                if char not in expected:
                    # 当前层和所有外层都不需要它，是多余的关闭符号。
                    changed = True
                    continue
                while expected[-1] != char:
                    result.append(expected.pop())
                    changed = True
            expected.pop()
            result.append(char)
            if not expected:
                root_closed = True
        else:
            if root_closed and not char.isspace():
                return text
            result.append(char)

    # 字符串未闭合或根对象仍未闭合时，可能是输出截断，不猜测缺失内容。
    if in_string or expected or not root_closed:
        return text
    if not changed:
        return text
    candidate = ''.join(result)
    try:
        json.loads(candidate, strict=False)
    except json.JSONDecodeError:
        return text
    return candidate
