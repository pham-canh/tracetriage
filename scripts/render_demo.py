from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 900, 520
BG = "#0b1020"
FG = "#e8ecff"
MUTED = "#8f9bc7"
GREEN = "#59d18c"
RED = "#ff6b8a"
PURPLE = "#b7a4ff"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


def frame(lines: list[tuple[str, str]], command: str) -> Image.Image:
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((14, 14, W - 14, H - 14), 14, fill="#10172d", outline="#283456")
    draw.rounded_rectangle((14, 14, W - 14, 48), 14, fill="#17203d")
    draw.ellipse((30, 25, 42, 37), fill="#ff6b6b")
    draw.ellipse((50, 25, 62, 37), fill="#ffd166")
    draw.ellipse((70, 25, 82, 37), fill="#59d18c")
    draw.text((100, 21), "tracetriage — evidence/runs.json", font=font(16), fill=MUTED)
    draw.text((40, 70), "$ " + command, font=font(18, True), fill=PURPLE)
    y = 108
    for text, color in lines:
        draw.text((40, y), text, font=font(18), fill=color)
        y += 34
    return image


def main() -> None:
    data = json.loads((ROOT / "evidence" / "runs-baseline.json").read_text())
    results = data["results"]
    command = "python -m tracetriage --mode both"
    header = [
        ("TraceTriage: 3 incidents x 2 tool versions", FG),
        ("", FG),
    ]
    rows = []
    for result in results:
        score = result["scoring"]
        grounded = "GROUNDED" if score["grounded"] else "UNGROUNDED"
        color = GREEN if score["grounded"] else RED
        rows.append(
            (
                f"{result['incident_id']}  {result['mode']:6}  "
                f"{grounded:12}  tools={result['tool_calls']:2}  "
                f"silent={result['silent_failures']:2}  tokens={result['total_tokens']:5}",
                color,
            )
        )
    silent = sum(r["silent_failures"] for r in results if r["mode"] == "buggy")
    rows += [
        ("", FG),
        ("buggy: grounded 0/3   fixed: grounded 3/3", PURPLE),
        (f"6 traces sent to Sentry · {silent} hidden failures → 0", MUTED),
    ]
    frames = []
    for count in range(0, len(rows) + 1):
        frames.append(frame(header + rows[:count], command))
    durations = [280] * len(frames)
    durations[0] = 600
    durations[-1] = 4500
    out = ROOT / "assets" / "demo.gif"
    frames[0].save(
        out,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    print(f"Wrote {out} ({out.stat().st_size / 1024:.0f} KiB)")


if __name__ == "__main__":
    main()
