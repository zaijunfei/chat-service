import re


def replace_latex(text: str) -> str:
    return (
        text
        .replace('\\[', '\n$$\n')
        .replace('\\]', '\n$$\n')
        .replace('\\(', '$')
        .replace('\\)', '$')
    )


def ensure_block_formula_newlines(text: str) -> str:
    """对块公式 $$ 前后补换行（避免与已有换行重复）"""
    text = re.sub(r'(?<!\n)\$\$', r'\n$$', text)
    text = re.sub(r'\$\$(?!\n)', r'$$\n', text)
    return text
