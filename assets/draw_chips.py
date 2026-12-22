"""Draw the review chips in the mascot's pixel style: python assets/draw_chips.py"""

from pathlib import Path

PAW = ["..W.W..", "W.W.W.W", "W.....W", "..WWW..", ".WWWWW.", ".WWWWW.", "..W.W.."]
BALL = ["..WWW..", ".WWWWW.", "WWW.WWW", "WW.WWWW", "WW.WWWW", ".W.WWW.", "..WWW.."]
BONE = ["WW.....WW", "WWWWWWWWW", ".WWWWWWW.", "WWWWWWWWW", "WW.....WW"]
CHIPS = {
    "high": ("HIGH", "#C4372C", PAW), "medium": ("MEDIUM", "#9A6700", PAW),
    "reproduced": ("REPRODUCED", "#6D3FD9", BALL), "fix-tested": ("FIX TESTED", "#1A7F37", BONE),
}
FONT = {
    "C": "WWW W.. W.. W.. WWW", "D": "WW. W.W W.W W.W WW.", "E": "WWW W.. WW. W.. WWW", "F": "WWW W.. WW. W.. W..",
    "G": "WWW W.. W.W W.W WWW", "H": "W.W W.W WWW W.W W.W", "I": "W W W W W", "M": "W...W WW.WW W.W.W W...W W...W",
    "O": "WWW W.W W.W W.W WWW", "P": "WWW W.W WWW W.. W..", "R": "WW. W.W WW. W.W W.W", "S": "WWW W.. WWW ..W WWW",
    "T": "WWW .W. .W. .W. .W.", "U": "W.W W.W W.W W.W WWW", "X": "W.W W.W .W. W.W W.W", " ": ". . . . .",
}
HEIGHT = 10


def draw(text, color, icon):
    dots, x = [], 3
    for shape in (icon, *(FONT[c].split() for c in text)):
        top = (HEIGHT - len(shape)) // 2
        dots += [f"M{x + i} {top + j}h1v1h-1z" for j, row in enumerate(shape) for i, dot in enumerate(row) if dot == "W"]
        x += len(shape[0]) + (3 if shape is icon else 1)
    width = x + 2
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {HEIGHT}" width="{width * 2}" '
            f'height="{HEIGHT * 2}" shape-rendering="crispEdges"><title>{text.capitalize()}</title>'
            f'<path fill="{color}" d="M1 0h{width - 2}v1h1v{HEIGHT - 2}h-1v1H1v-1H0V1h1z"/>'
            f'<path fill="#FFF" d="{"".join(dots)}"/></svg>\n')


if __name__ == "__main__":
    folder = Path(__file__).with_name("chips")
    folder.mkdir(exist_ok=True)
    for name, chip in CHIPS.items():
        (folder / f"{name}.svg").write_text(draw(*chip))
