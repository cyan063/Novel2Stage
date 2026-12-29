"""段落切分：规范化文本中的每个非空行就是一个段落（设计文档 6.3 节“段落规则”）。"""

from n2s.core.ids import paragraph_id
from n2s.core.models_internal import Paragraph


def split_paragraphs(text: str) -> list[Paragraph]:
    """按行切分规范化文本，按出现顺序分配全局段落 ID。

    输入必须是 ``normalize()`` 的输出：行首尾已无空白，空行只用于分隔，不产生段落。
    """
    paragraphs: list[Paragraph] = []
    position = 0
    for line in text.split("\n"):
        if line:
            paragraphs.append(
                Paragraph(
                    id=paragraph_id(len(paragraphs) + 1),
                    char_start=position,
                    char_end=position + len(line),
                    text=line,
                )
            )
        position += len(line) + 1
    return paragraphs
