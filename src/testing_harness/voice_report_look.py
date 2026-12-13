"""How the voice test's results file looks (voice_report). Its colours and its Roboto pair are
this report's own files (ui/voice-report), inlined; content sits on solid
rounded surfaces, and only what floats (the brand bar's groups, the result dock) is glass.

The stylesheet and the one script are inlined too. The script opens the How it works sheet
(voice_report_method) and is the player's: it draws each recording's two sides as lanes and lets
a reader seek. It fetches nothing from a network and
reads no evidence; without it each recording keeps the browser's own player. A copy of this tool
without the fonts falls back to system fonts. The file carries no logo: this is not an official
Genesys product."""

from __future__ import annotations

import base64
from functools import cache
from pathlib import Path

_OWN = Path(__file__).resolve().parents[2] / "ui" / "voice-report"
# (family, file, weight range): Roboto and Roboto Mono, under the SIL Open Font License 1.1.
_FONTS = (("Roboto", "Roboto.woff2", "100 900"), ("Roboto Mono", "RobotoMono.woff2", "100 700"))


@cache
def fonts() -> str:
    """@font-face rules with the fonts inlined; "" when this copy of the tool has none."""
    rules = []
    for family, name, weight in _FONTS:
        try:
            data = base64.b64encode((_OWN / "fonts" / name).read_bytes()).decode("ascii")
        except OSError:
            return ""
        rules.append(
            f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weight};'
            f'font-display:swap;src:url(data:font/woff2;base64,{data}) format("woff2")}}'
        )
    return "\n".join(rules)


@cache
def style() -> str:
    """The report's stylesheet (ui/voice-report/report.css)."""
    return (_OWN / "report.css").read_text(encoding="utf-8")


@cache
def script() -> str:
    """The player and the How it works sheet's opener (ui/voice-report/player.js): inline, so
    "</" may not close its element early."""
    return (_OWN / "player.js").read_text(encoding="utf-8").replace("</", "<\\/")
