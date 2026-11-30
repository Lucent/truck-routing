"""Truck colors: twelve per theme from palette.json, chosen to stay apart under deuteranopia."""
import json
from pathlib import Path

_palette = json.loads((Path(__file__).parent / "palette.json").read_text())
PALETTE, DARK = _palette["colors"], _palette["dark"]


def ink(hexcolor):
    """Text color that reads on a fill: white on a dark one, black on a light one."""
    r, g, b = (int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return "white" if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.45 else "black"


def css():
    """Truck colors for both themes, and the rule that singles out a truck being pointed at."""
    trucks = range(1, len(PALETTE) + 1)
    out = [f'[data-truck="{t}"] {{ --c: light-dark({PALETTE[t - 1]}, {DARK[t - 1]}); '
           f'--ink: light-dark({ink(PALETTE[t - 1])}, {ink(DARK[t - 1])}); }}' for t in trucks]
    out += [f':root:has([data-truck="{t}"]:hover) #map a:not([data-truck="{t}"]) {{ opacity: .12; }}\n'
            f':root:has([data-truck="{t}"]:hover) #map a[data-truck="{t}"] '
            f'{{ inline-size: auto; block-size: auto; min-inline-size: 1.5em; color: var(--ink); z-index: 2; }}' for t in trucks]
    return "\n".join(out)
