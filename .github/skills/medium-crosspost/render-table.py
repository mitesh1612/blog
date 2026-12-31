import argparse
import json
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def wrap(text, font, width):
    lines = []
    for paragraph in text.split("\n"):
        while font.getlength(paragraph) > width:
            end = 1
            while font.getlength(paragraph[:end + 1]) <= width:
                end += 1
            split = paragraph.rfind(" ", 0, end + 1)
            end = split if split > 0 else end
            lines.append(paragraph[:end])
            paragraph = paragraph[end:].lstrip()
        lines.append(paragraph)
    return lines


def render(title, rows, output):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be nonempty text")
    if not isinstance(rows, list) or len(rows) < 2 or not isinstance(rows[0], list) or not rows[0]:
        raise ValueError("rows must contain a header and at least one data row")
    columns = len(rows[0])
    if columns > 6:
        raise ValueError("split tables with more than six columns into smaller tables")
    if any(not isinstance(row, list) or len(row) != columns
           or any(not isinstance(cell, str) for cell in row) for row in rows):
        raise ValueError("rows must contain the same number of text cells")

    if not os.environ.get("WINDIR"):
        raise ValueError("the table renderer requires Windows and the Segoe UI fonts")
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    if not all((fonts / name).is_file() for name in ("segoeui.ttf", "segoeuib.ttf")):
        raise ValueError(f"Segoe UI fonts not found in {fonts}")
    regular = ImageFont.truetype(str(fonts / "segoeui.ttf"), 24)
    bold = ImageFont.truetype(str(fonts / "segoeuib.ttf"), 24)
    heading = ImageFont.truetype(str(fonts / "segoeuib.ttf"), 32)
    margin, pad, line = 32, 16, 34
    cell_width = 1136 // columns
    width = columns * cell_width
    title_lines = wrap(title, heading, width)
    title_height = len(title_lines) * 44 + 20
    wrapped = [[wrap(cell, bold if r == 0 or c == 0 else regular, cell_width - 2 * pad)
                for c, cell in enumerate(row)] for r, row in enumerate(rows)]
    heights = [max(map(len, row)) * line + 2 * pad for row in wrapped]
    image = Image.new("RGB", (width + 2 * margin, 2 * margin + title_height + sum(heights)), "white")
    draw = ImageDraw.Draw(image)
    for i, text in enumerate(title_lines):
        draw.text((margin, margin + i * 44), text, font=heading, fill="#172944")
    y = margin + title_height
    for r, (row, height) in enumerate(zip(wrapped, heights)):
        background = "#172944" if r == 0 else "#edf2f8" if r % 2 else "#f8fafc"
        draw.rectangle((margin, y, margin + width - 1, y + height - 1), fill=background)
        for c, lines in enumerate(row):
            font = bold if r == 0 or c == 0 else regular
            for i, text in enumerate(lines):
                draw.text((margin + c * cell_width + pad, y + pad + i * line),
                          text, font=font, fill="white" if r == 0 else "#172944")
        y += height
    with output.open("xb") as file:
        image.save(file, format="PNG")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Render a Medium table image from UTF-8 JSON")
    parser.add_argument("input", type=Path, help='JSON object with "title" and "rows"; header first')
    parser.add_argument("output", type=Path, help="PNG path")
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("input must be a JSON object with title and rows")
        render(data.get("title"), data.get("rows"), args.output)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
