"""
流式 LaTeX 完整分段器。

在逐 chunk 到达的流式文本中，实时识别 $...$ 和 $$...$$ 包围的 LaTeX 公式区域，
保证公式按完整片段输出，并为输出块标记 message_style。

核心策略：
  - $$...$$ : 块级公式，优先级最高，无歧义
  - $...$   : 行内公式，通过 math_score 启发式区分美元符号
  - \$      : 转义，输出为字面量 $
  - ```...``` : 代码块内禁用 LaTeX 边界识别
  - chunk 末尾的 $ / \ 推迟到下一个 chunk 再判断，避免边界截断误判
  - 缓冲区超过 MAX_BUFFER_SIZE 未闭合 → 强制刷新为纯文本，防止 OOM

用法:
    tagger = StreamLatexTagger()
    for chunk in llm_stream:
        for seg in tagger.feed(chunk):
            # seg = {"content": "...", "message_style": "text" | "latex"}
            yield format_response(seg)
    for seg in tagger.flush():
        yield format_response(seg)
"""


class StreamLatexTagger:
    """流式 LaTeX 完整分段并标记样式"""

    MAX_BUFFER_SIZE = 1024 * 64  # 64KB 兜底保护

    def __init__(self):
        self._state = "text"          # text | latex_inline | latex_block | code_block
        self._buffer = ""             # 当前待输出内容
        self._math_score = 0          # 公式特征得分（区分 $ 和美元符号）
        self._pending = ""            # 跨 chunk 暂存

    # ── 公开 API ──────────────────────────────────────

    def feed(self, chunk: str) -> list[dict]:
        """喂入一个文本 chunk，返回按公式边界分段后的块列表。"""
        if not chunk:
            return []

        # 纯文本直通：普通 chunk 不参与跨 chunk 缓冲
        if self._state == "text" and not self._pending and "$" not in chunk and "\\" not in chunk and "`" not in chunk:
            return [{
                "content": chunk,
                "message_style": "text",
            }]

        data = self._pending + chunk
        self._pending = ""

        output = []
        i, n = 0, len(data)

        while i < n:
            ch = data[i]

            # ── fenced code block ``` ──
            if data[i:i+3] == "```" and self._state in ("text", "code_block"):
                i = self._handle_triple_backtick(output, i)

            # ── 代码块内容 ──
            elif self._state == "code_block":
                self._buffer += ch
                i += 1

            # ── 块级公式 $$ ──
            elif data[i:i+2] == "$$":
                i = self._handle_double_dollar(output, i)

            # ── 行内公式 $ ──
            elif ch == "$":
                i = self._handle_dollar(output, data, i, n)

            # ── 转义 ──
            elif ch == "\\" and self._state == "text":
                i = self._handle_escape(data, i, n)

            # ── 普通字符 ──
            else:
                if self._state.startswith("latex"):
                    self._update_math_score(ch)
                self._buffer += ch
                i += 1

            # ── 缓冲区溢出保护 ──
            if len(self._buffer) > self.MAX_BUFFER_SIZE:
                self._emit(output, "text")
                self._state = "text"

        # ── chunk 边界保护 ──
        pending = self._get_trailing_pending(data)
        if pending:
            self._pending = pending
            # 从 buffer 中回退末尾字符
            if self._buffer.endswith(pending):
                self._buffer = self._buffer[:-len(pending)]
                if not self._buffer and self._state.startswith("latex"):
                    self._state = "text"
                    self._math_score = 0

        if self._state == "text" and self._buffer:
            self._emit(output, "text")

        return output

    def flush(self) -> list[dict]:
        """流结束，刷新所有残留缓冲。未闭合公式降级为纯文本。"""
        output = []
        if self._pending:
            self._buffer = self._pending + self._buffer
            self._pending = ""
        if self._buffer:
            self._emit(output, "text")
        self._state = "text"
        self._math_score = 0
        return output

    # ── 内部处理 ──────────────────────────────────────

    def _handle_triple_backtick(self, output: list, i: int) -> int:
        if self._state == "text":
            self._emit(output, "text")
            self._state = "code_block"
            self._buffer = "```"
        else:
            self._buffer += "```"
            self._emit(output, "text")
            self._state = "text"
        return i + 3

    def _handle_double_dollar(self, output: list, i: int) -> int:
        if self._state == "text":
            self._emit(output, "text")
            self._state = "latex_block"
            self._buffer = "$$"
        elif self._state == "latex_block":
            self._buffer += "$$"
            self._emit(output, "latex")
            self._state = "text"
        else:
            # latex_inline 内出现 $$ → 关闭行内，开启块级
            self._buffer += "$$"
            self._emit(output, "latex")
            self._state = "text"
        return i + 2

    def _handle_dollar(self, output: list, data: str, i: int, n: int) -> int:
        # chunk 末尾的 $ 推迟判断
        if i == n - 1:
            self._buffer += "$"
            return i + 1

        if self._state == "text":
            if self._should_open_inline_math(data, i):
                self._emit(output, "text")
                self._state = "latex_inline"
                self._math_score = 0
                self._buffer = "$"
            else:
                self._buffer += "$"
        elif self._state == "latex_inline":
            self._buffer += "$"
            # 闭合后整体吐出，并标记为 latex
            self._emit(output, "latex")
            self._state = "text"
        else:
            # latex_block 内的 $
            self._buffer += "$"

        return i + 1

    def _get_trailing_pending(self, data: str) -> str:
        trailing_backticks = len(data) - len(data.rstrip("`"))
        if trailing_backticks in (1, 2):
            return "`" * trailing_backticks
        if data.endswith("$") or data.endswith("\\"):
            return data[-1]
        return ""

    def _handle_escape(self, data: str, i: int, n: int) -> int:
        if i + 1 < n and data[i+1] in "$\\":
            self._buffer += data[i:i+2]
            return i + 2
        self._buffer += data[i]
        return i + 1

    # ── 启发式判断 ────────────────────────────────────

    def _should_open_inline_math(self, data: str, pos: int) -> bool:
        """$ 开启行内公式的条件：支持 `$0$` / `$ 0 $`，金额样式仍按普通文本处理"""
        next_pos = pos + 1
        while next_pos < len(data) and data[next_pos].isspace():
            next_pos += 1

        next_ch = data[next_pos] if next_pos < len(data) else ""
        if not next_ch:
            return False
        if next_ch == "$":
            return False

        if next_ch.isdigit():
            i = next_pos
            while i < len(data):
                ch = data[i]
                if ch == "$":
                    return True
                if ch.isspace() or ch.isdigit():
                    i += 1
                    continue
                if self._is_cjk(ch):
                    return False
                if ch in "，。！？；：、,.!?;:)]}】）》":
                    return False
                return True
            return True

        return True

    def _is_cjk(self, ch: str) -> bool:
        return "\u4e00" <= ch <= "\u9fff"

    def _update_math_score(self, ch: str):
        """累积公式特征得分，用于区分 $ 和美元符号"""
        if ch in "\\{}":
            self._math_score += 3
        elif ch in "=^_":
            self._math_score += 2
        elif ch in "+-*/":
            self._math_score += 1
        elif ch.isspace():
            self._math_score -= 1

    # ── 输出 ──────────────────────────────────────────

    def _emit(self, output: list, style: str):
        if not self._buffer:
            return
        output.append({
            "content": self._buffer,
            "message_style": style,
        })
        self._buffer = ""
        self._math_score = 0
