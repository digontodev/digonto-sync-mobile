"""The Digonto window: one look for every Digonto program (decided 2026-12-05).

- our own glass title bar: app icon + name on the left, three round buttons on the right
  (minimise, maximise: soft white; close: rose). On hover each shows its symbol.
- "smart transparency": the frame (title bar, tool bars, side panels) is dusk glass at the level set in
  Digonto Settings (~/.config/digonto/settings.json "glass_opacity", 94-100 %, default 94); the work area stays solid.
  Without blur behind the window (Windows, macOS, GNOME without blur) at least 97 %.
- menus: macOS and Digonto OS show them in the top bar of the screen; Ubuntu, Debian, Windows ... get them inside
  our title bar.
- light on resources: no timers, the settings file is only re-read when it changes (file watcher).

Use:  frame = digonto_frame.Frame(window, "Digonto SSH", icon)   (in the window's __init__, before show())
      digonto_frame.apply_theme(app)                              (once, after QApplication)
"""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import json
import math
import os
import shutil
import subprocess
import sys

from PySide6.QtCore import QElapsedTimer, QEvent, QFileSystemWatcher, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
                           QRegion,
                           QPixmap, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMenu, QMenuBar, QProxyStyle, QPushButton, QSizeGrip, QSizePolicy, QStatusBar, QStyledItemDelegate, QTextBrowser, QVBoxLayout,
                               QWidget)

# ------------------------------------------------------------------------------------------------ colours --
NIGHT = "#1D1548"
GLASS_RGB = (31, 21, 73)          # the one glass colour of Digonto OS (windows, menus, dock, top bar)
SOLID = "#15102F"                 # solid work areas (lists, pages)
FIELD = "#100B26"                 # text fields
LINE = "#3B2F6B"
TEXT = "#F3EAF7"
MUTED = "#C9B6DA"
SOFT = "#9F8BB5"
# Digonto Dusk (2026-12-09): one colour system for the OS and every app - the app-logo box night -> plum -> rose.
# On / selected / main buttons = plum -> rose; hover = soft white glass. (Names kept for older code: "AMBER" is
# now the rose accent, "AMBER_LIGHT" the soft rose for text, "PINK"/"SUN" the plum -> rose gradient.)
AMBER = "#D8456A"                 # accent lines, focus, checked
AMBER_LIGHT = "#F4B3C6"           # accent text / links on the dark glass
CORAL = "#C2416E"
ROSE = "#E8577E"                  # the close dot
PINK = "#7B2A74"                  # main-button gradient start (plum)
SUN = "#D8456A"                   # main-button gradient end (rose)
INK = "#FFFFFF"                   # text on the main (plum -> rose) buttons
ACCENT_RGB = "216,69,106"         # accent tints: rgba(ACCENT_RGB, alpha)


THEME_NAME = ""                   # "" = Dusk; else night / ocean / sunset (Digonto OS Settings > Appearance)


def _theme_map():
    """Digonto OS themes (Settings > Appearance): Dusk (default), Night Sky, Ocean, Sunset. On Digonto OS the colour map
    comes from /usr/share/digonto/themes/<theme>.map; everywhere else the apps stay Dusk."""
    try:
        import json
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        with open(os.path.join(base, "digonto", "theme.json")) as f:
            name = json.load(f).get("theme", "dusk")
        if name not in ("night", "ocean", "sunset"):
            return []
        global THEME_NAME
        THEME_NAME = name
        pairs = []
        with open(f"/usr/share/digonto/themes/{name}.map") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("# "):
                    continue
                parts = line.split(" ")
                if len(parts) == 2:
                    pairs.append((parts[0], parts[1]))
                elif len(parts) == 6:
                    pairs.append((" ".join(parts[:3]), " ".join(parts[3:])))
        return pairs
    except (OSError, ValueError, AttributeError):
        return []


_TMAP = _theme_map()


def tc(text):
    """a Dusk colour or style sheet in the theme chosen on Digonto OS"""
    for a, b in _TMAP:
        text = text.replace(a, b)
    return text


AMBER, AMBER_LIGHT, CORAL, PINK, SUN, NIGHT = (tc(c) for c in (AMBER, AMBER_LIGHT, CORAL, PINK, SUN, NIGHT))
ACCENT_RGB = tc("216,69,106")
if _TMAP:     # a Digonto OS theme: the glass of the windows takes that theme's glass colour (as the OS itself does)
    try:
        GLASS_RGB = tuple(int(x) for x in tc("40, 22, 64").split(","))
    except ValueError:
        pass

MAC = sys.platform == "darwin"
WIN = sys.platform == "win32"

# ------------------------------------------------------------------------------------------- themed logos --
# the logo colours of each Digonto OS theme (digonto-brand palette): tile night -> mid -> light, the sun in light tints
THEME_LOGO = {"night": ("#0B1030", "#4448B0", "#8C7CF0"), "ocean": ("#0A1A3A", "#1D5FA8", "#2BB8C9"),
              "sunset": ("#2A1430", "#D9542F", "#FFAA4A")}


def _mix(a, b, t):
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * t), round(ca.green() + (cb.green() - ca.green()) * t),
                  round(ca.blue() + (cb.blue() - ca.blue()) * t)).name().upper()


def logo_map():
    """Dusk logo colour -> this theme's colour ({} on Dusk)"""
    if THEME_NAME not in THEME_LOGO:
        return {}
    night, mid, light = THEME_LOGO[THEME_NAME]
    return {"#1D1548": night, "#7B2A74": mid, "#D8456A": light, "#FF6F8E": light,
            "#FFB05A": _mix(light, "#FFFFFF", 0.45), "#FFE7B0": _mix(light, "#FFFFFF", 0.75),
            "#FFF0C9": _mix(light, "#FFFFFF", 0.85)}


def themed_svg(text):
    for a, b in logo_map().items():
        text = text.replace(a, b).replace(a.lower(), b)
    return text


def themed_icon(svg_path):
    """the app's icon in the theme colours (None on Dusk or without the SVG)"""
    if not logo_map() or not os.path.isfile(svg_path):
        return None
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    try:
        with open(svg_path, encoding="utf-8") as f:
            r = QSvgRenderer(QByteArray(themed_svg(f.read()).encode()))
    except OSError:
        return None
    icon = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        img = QImage(n, n, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        r.render(p, QRectF(0, 0, n, n))
        p.end()
        icon.addPixmap(QPixmap.fromImage(img))
    return icon


def _work_colours():
    """the dark work areas (lists, pages, text fields, lines) in the theme: made from its night / mid colours"""
    if THEME_NAME not in THEME_LOGO:
        return {}
    night, mid, light = THEME_LOGO[THEME_NAME]
    return {"#15102F": _mix(night, "#000000", 0.25), "#100B26": _mix(night, "#000000", 0.42),
            "#3B2F6B": _mix(mid, night, 0.55), "#241C4A": _mix(night, mid, 0.18), "#221A3A": _mix(night, mid, 0.15),
            "#17112A": _mix(night, "#000000", 0.2), "#3A2E52": _mix(mid, night, 0.6), "#1D1548": night,
            "#9C8FB5": _mix(light, "#B0B0C0", 0.6), "#C9B6DA": _mix(light, "#FFFFFF", 0.7),
            "#A99FB8": _mix(light, "#B0B0C0", 0.55), "#F3EAF7": _mix(light, "#FFFFFF", 0.93),
            "#EDE6F4": _mix(light, "#FFFFFF", 0.9), "rgba(255,179,71": "rgba(" + ",".join(
                str(int(light[i:i + 2], 16)) for i in (1, 3, 5))}


def theme_colour(c):
    """one Dusk colour (#RRGGBB) in the theme: purples and pinks move to the theme's hue, brightness stays"""
    if THEME_NAME not in THEME_LOGO:
        return c
    q = QColor(c)
    h, sat, val = q.hsvHue(), q.hsvSaturation(), q.value()
    if h < 0 or sat < 25 or not (230 <= h <= 359 or h <= 10):
        return c
    t_mid = QColor(THEME_LOGO[THEME_NAME][1]).hsvHue()
    t_light = QColor(THEME_LOGO[THEME_NAME][2]).hsvHue()
    if min(abs(h - t_mid), abs(h - t_light)) <= 25:          # already in the theme's colours: leave it
        return c
    shift = t_mid - QColor("#7B2A74").hsvHue()                  # Dusk plum -> the theme's middle colour
    return QColor.fromHsv((h + shift) % 360, sat, val).name().upper()


def _hex_map():
    m = {a.upper(): b for a, b in _TMAP if a.startswith("#")}
    m.update({a.upper(): b for a, b in logo_map().items()})
    m.update({a.upper(): b for a, b in _work_colours().items() if a.startswith("#")})
    return m


def theme_css(text):
    """any style sheet / page in the Digonto OS theme colours (unchanged on Dusk): one pass, so no colour is
    changed twice - the theme's own colour list first, every other purple / pink moves to the theme's hue"""
    if not THEME_NAME:
        return text
    import re
    for a, b in _TMAP:                                     # rgb(...) numbers of the theme list
        if not a.startswith("#"):
            text = text.replace(a, b)
    for a, b in _work_colours().items():
        if not a.startswith("#"):
            text = text.replace(a, b)
    hm = _hex_map()
    done = {v.upper() for v in hm.values()}
    return re.sub(r"#[0-9A-Fa-f]{6}\b", lambda m: hm.get(m.group(0).upper()) or (
        m.group(0) if m.group(0).upper() in done else theme_colour(m.group(0))), text)


if THEME_NAME:                     # the colours programs paint with themselves follow the theme too
    SOLID, FIELD, LINE = (_work_colours().get(c, c) for c in (SOLID, FIELD, LINE))


def banner_path():
    """assets/digonto-banner.png, or a copy in the theme colours (made once, kept in ~/.cache/digonto)"""
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "assets", "digonto-banner.png")
    m = logo_map()
    if not m or not os.path.isfile(src):
        return src
    out = os.path.join(os.path.expanduser("~/.cache/digonto"), f"banner-{THEME_NAME}-1.png")
    if os.path.isfile(out):
        return out
    try:
        img = QImage(src).convertToFormat(QImage.Format_ARGB32)
        # the colour of every pixel follows the theme: its brightness stays, its colour moves from the Dusk
        # colours to the theme's (dark -> night, middle -> mid, bright -> light)
        stops = [QColor(c) for c in THEME_LOGO[THEME_NAME]] + [QColor(_mix(THEME_LOGO[THEME_NAME][2], "#FFFFFF", 0.8))]
        lut = []
        for v in range(256):
            t = v / 255 * (len(stops) - 1)
            i = min(int(t), len(stops) - 2)
            f = t - i
            a, b = stops[i], stops[i + 1]
            lut.append((round(a.red() + (b.red() - a.red()) * f), round(a.green() + (b.green() - a.green()) * f),
                        round(a.blue() + (b.blue() - a.blue()) * f)))
        w, h = img.width(), img.height()
        for y in range(h):
            for x in range(w):
                c = img.pixelColor(x, y)
                if c.alpha() == 0 or c.hsvSaturation() < 40:          # white lines and see-through stay
                    continue
                v = round(0.3 * c.red() + 0.59 * c.green() + 0.11 * c.blue())
                r, g, b = lut[v]
                img.setPixelColor(x, y, QColor(r, g, b, c.alpha()))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        img.save(out)
        return out
    except Exception:                                      # noqa: BLE001 - the plain logo is fine too
        return src



# ------------------------------------------------------------------------------------- glass level (94-100) --
def settings_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "digonto", "settings.json")


def window_blur_on():
    """Digonto OS (GNOME): Settings > Appearance > Blur behind windows - the top bar blurs behind our glass"""
    if "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper() or not os.path.isdir("/usr/share/digonto"):
        return False
    try:
        import json
        with open(settings_path()) as f:
            v = json.load(f).get("window_blur")
    except (OSError, ValueError, TypeError, AttributeError):
        v = None
    # off unless turned on in Settings (the rounded blur showed a square box behind the corners, Dec 2026)
    return bool(v)


def publish_glass(inset, radius):
    """tells Digonto OS's top bar where the glass is, so it blurs exactly behind it (nothing elsewhere)"""
    if not os.path.isdir("/usr/share/digonto"):
        return
    d = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "digonto-glass")
    try:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, str(os.getpid())), "w") as f:
            f.write(f"{int(inset)} {int(radius)}")
    except OSError:
        pass


_glass = {"mtime": None, "value": 94}


def glass_percent():
    """the window transparency chosen in Digonto Settings: 94-100 %, default 94 (never below 94)"""
    p = settings_path()
    try:
        m = os.path.getmtime(p)
    except OSError:
        _glass.update(mtime=None, value=94)
        return 94
    if m != _glass["mtime"]:
        val = 94
        try:
            with open(p, encoding="utf-8") as f:
                val = int(json.load(f).get("glass_opacity", 94))
        except (OSError, ValueError, TypeError, AttributeError):
            val = 94
        _glass.update(mtime=m, value=max(94, min(100, val)))
    return _glass["value"]


def _is_gnome():
    return "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def _is_kde():
    return "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


_blur = {"gnome": None}


def blur_behind(win):
    """True when the desktop blurs what is behind our window (KDE on X11, GNOME with 'Blur my Shell')"""
    if MAC or WIN:
        return False
    if _is_gnome():
        if _blur["gnome"] is None:
            try:
                ext = subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                                     capture_output=True, text=True, timeout=2).stdout
                on = subprocess.run(["gsettings", "get", "org.gnome.shell.extensions.blur-my-shell.applications", "blur"],
                                    capture_output=True, text=True, timeout=2).stdout.strip()
                _blur["gnome"] = "blur-my-shell" in ext and on == "true"
            except (OSError, subprocess.SubprocessError):
                _blur["gnome"] = False
        return _blur["gnome"]
    if _is_kde() and QGuiApplication.platformName() == "xcb" and shutil.which("xprop"):
        try:
            subprocess.Popen(["xprop", "-id", str(int(win.winId())), "-f", "_KDE_NET_WM_BLUR_BEHIND_REGION", "32c",
                              "-set", "_KDE_NET_WM_BLUR_BEHIND_REGION", "0"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            return False
    return False


def reduce_motion():
    """animations off: GNOME 'Reduce animation' / 'enable-animations false', or DIGONTO_REDUCE_MOTION=1"""
    if os.environ.get("DIGONTO_REDUCE_MOTION") == "1":
        return True
    if _is_gnome() and shutil.which("gsettings"):
        try:
            out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
                                 capture_output=True, text=True, timeout=2).stdout.strip()
            return out == "false"
        except (OSError, subprocess.SubprocessError):
            return False
    return False


# ------------------------------------------------------------------------------------------- where menus go --
def _os_id():
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("ID="):
                        return line.split("=", 1)[1].strip().strip('"').lower()
        except OSError:
            pass
    return ""


def menu_place(menus_elsewhere=False):
    """where the program's menus go (chosen by itself, per system):
    'native'  macOS: the menu bar at the top of the screen;
    'topbar'  Linux (Digonto OS and any desktop with a global menu): first tried in the top bar; if the desktop
              cannot take them (no D-Bus app-menu registrar, e.g. Wayland) they go to our title bar;
    'frame'   inside our title bar, right after the app name (Windows, Ubuntu, Debian ...).
    DIGONTO_MENUS=native|topbar|frame forces one. menus_elsewhere is kept for old callers and not used."""
    forced = os.environ.get("DIGONTO_MENUS", "")
    if forced in ("native", "topbar", "frame"):
        return forced
    if MAC:
        return "native"
    if sys.platform.startswith("linux"):
        return "topbar"
    return "frame"


# ------------------------------------------------------------------------------------------------- icons --
def gear_pixmap(size=18, color=TEXT, width=2.0):
    """the plain Digonto gear (8 teeth, round hole) as an outline"""
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2 * size / 24, 2 * size / 24)
    path = QPainterPath()
    teeth, r_out, r_in = 8, 10.0, 7.6
    pts = []
    for i in range(teeth):
        a0 = (i / teeth) * 2 * math.pi
        w = math.pi / teeth
        for ang, rad in ((a0 - w * 0.45, r_in), (a0 - w * 0.28, r_out), (a0 + w * 0.28, r_out), (a0 + w * 0.45, r_in)):
            pts.append((12 + rad * math.cos(ang), 12 + rad * math.sin(ang)))
    path.moveTo(*pts[0])
    for q in pts[1:]:
        path.lineTo(*q)
    path.closeSubpath()
    p.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.drawEllipse(QRectF(8.8, 8.8, 6.4, 6.4))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def gear_icon(size=18):
    ic = QIcon()
    ic.addPixmap(gear_pixmap(size, TEXT), QIcon.Normal, QIcon.Off)
    ic.addPixmap(gear_pixmap(size, AMBER), QIcon.Active, QIcon.Off)
    return ic


def stroke_icon(d, size=18, color=TEXT, width=2.0):
    """a 24x24 SVG path (stroke) as an icon - same family as the prototype"""
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"><path d="{d}"/></svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    r.render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


GLYPH = {
    "plus": "M12 5v14M5 12h14",
    "folder": "M3 7h6l2 2h10v10H3z",
    "terminal": "M5 8l4 4-4 4M12 17h7",
    "server": "M4 5h16v6H4zM4 13h16v6H4zM8 8h.01M8 16h.01",
    "lock": "M5 11h14v10H5zM8 11V8a4 4 0 0 1 8 0v3",
    "user": "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6",
    "signout": "M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10",
    "search": "M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0M20 20l-4-4",
    "pen": "M14 4l6 6-11 11H3v-6z",
    "trash": "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
    "connect": "M5 12h14M13 6l6 6-6 6",
    "key": "M15 7a4 4 0 1 1-3.5 6L5 19.5V22H2v-3l6.5-6.5A4 4 0 0 1 15 7z",
    "undo": "M9 14L4 9l5-5M4 9h10.5a5.5 5.5 0 0 1 0 11H11",
    "redo": "M15 14l5-5-5-5M20 9H9.5a5.5 5.5 0 0 0 0 11H13",
    "minus": "M5 12h14",
    "zoomin": "M12 5v14M5 12h14",
    "zoomout": "M5 12h14",
}


# ----------------------------------------------------------------------------------------------- the theme --
def dark_palette():
    p = QPalette()
    for role, col in ((QPalette.Window, NIGHT), (QPalette.WindowText, TEXT), (QPalette.Base, FIELD),
                      (QPalette.AlternateBase, "#1A1438"), (QPalette.Text, TEXT), (QPalette.Button, "#241A4A"),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, "#C2395C"), (QPalette.HighlightedText, "#FFFFFF"),
                      (QPalette.ToolTipBase, "#241A4A"), (QPalette.ToolTipText, TEXT), (QPalette.Link, AMBER),
                      (QPalette.LinkVisited, AMBER_LIGHT), (QPalette.PlaceholderText, "#8F7AA8"),
                      (QPalette.BrightText, "#FFFFFF"), (QPalette.Light, "#4A3A7A"), (QPalette.Midlight, "#3B2F6B"),
                      (QPalette.Mid, "#2E2456"), (QPalette.Dark, "#120C2C"), (QPalette.Shadow, "#000000")):
        p.setColor(role, QColor(theme_css(col) if col.startswith("#") else col))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(theme_colour("#7E6F98")))
    return p


# ------------------------------------------------------------------------------------------- liquid glass --
# buttons: "bubble" glass (a shine on the top half); scroll bars: calm clear glass; arrows: small glass buttons
def _gq(a=1.0, tint="255,255,255", shine=True):
    w = "255,255,255"
    if shine:
        fill = (f"qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba({w},{0.34 * a:.3f}), stop:0.48 rgba({w},{0.15 * a:.3f}),"
                f" stop:0.52 rgba({tint},{0.06 * a:.3f}), stop:1 rgba({tint},{0.14 * a:.3f}))")
        top, side = 0.75, 0.18
    else:
        fill = (f"qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba({tint},{0.20 * a:.3f}), stop:0.55 rgba({tint},{0.07 * a:.3f}),"
                f" stop:1 rgba({tint},{0.11 * a:.3f}))")
        top, side = 0.55, 0.20
    return (f"background: {fill}; border: 1px solid rgba({w},{side:.2f}); border-top-color: rgba({w},{top:.2f});"
            f" border-bottom-color: rgba({w},{side * 0.5:.2f});")


def _arrow_dir():
    """small arrow pictures for the scroll bar buttons (a style sheet can only show arrows from files)"""
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "digonto-glass-arrows")
    try:
        os.makedirs(d, exist_ok=True)
        for n, pts in {"up": "3,10 8,5 13,10", "down": "3,6 8,11 13,6", "left": "10,3 5,8 10,13",
                       "right": "6,3 11,8 6,13"}.items():
            f = os.path.join(d, n + ".svg")
            if not os.path.isfile(f):
                with open(f, "w") as fh:
                    fh.write('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><polyline points="'
                             + pts + '" fill="none" stroke="#F3EAF7" stroke-width="2" stroke-linecap="round"'
                             ' stroke-linejoin="round"/></svg>')
    except OSError:
        pass
    return d.replace("\\", "/")


_ARROWS = _arrow_dir()


THEME_QSS = f"""
QWidget {{ color: {TEXT}; }}
QMainWindow {{ background: transparent; }}
QDialog, QMessageBox, QInputDialog, QFileDialog {{ background: {NIGHT}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: #241A4A; color: {TEXT}; border: 1px solid rgba(255,255,255,0.18); padding: 5px 8px; border-radius: 6px; }}
QMenuBar {{ background: transparent; color: {TEXT}; spacing: 2px; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 6px; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: rgba(255,255,255,0.10); }}
QMenu {{ background: transparent; color: {TEXT}; border: none; padding: 8px; }}
QMenu::item {{ padding: 7px 26px 7px 14px; border-radius: 6px; background: transparent; }}
QMenu::item:selected {{ background: rgba({ACCENT_RGB},0.18); color: {AMBER_LIGHT}; }}
QMenu::item:disabled {{ color: #7E6F98; }}
QMenu::separator {{ height: 1px; background: rgba(255,255,255,0.10); margin: 5px 8px; }}
QPushButton {{ {_gq()} color: {TEXT}; border-radius: 14px; padding: 6px 16px; min-height: 18px; }}
QPushButton:hover {{ {_gq(1.5)} }}
QPushButton:pressed {{ {_gq(0.6)} }}
QPushButton:disabled {{ {_gq(0.4)} color: #7E6F98; }}
QPushButton:checked, QPushButton[amber="true"] {{ {_gq(1.4, ACCENT_RGB)} color: {AMBER_LIGHT}; }}
QPushButton[primary="true"] {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(255,255,255,0.30),
               stop:0.48 {SUN}, stop:1 {PINK}); color: {INK}; border: 1px solid rgba(255,255,255,0.30);
               border-top-color: rgba(255,255,255,0.80); border-radius: 14px; font-weight: 700; padding: 8px 20px; }}
QPushButton[primary="true"]:hover {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(255,255,255,0.40),
               stop:0.48 {QColor(SUN).lighter(112).name()}, stop:1 {QColor(PINK).lighter(125).name()}); }}
QPushButton[primary="true"]:disabled {{ background: #5A3A66; border-color: #5A3A66; color: #B9A6C9; }}
QToolButton {{ {_gq(0.8)} border-radius: 11px; padding: 4px; color: {TEXT}; }}
QToolButton:hover {{ {_gq(1.4)} }}
QToolButton:pressed {{ {_gq(0.6)} }}
QToolButton:checked {{ {_gq(1.4, ACCENT_RGB)} }}
QToolButton[autoRaise="true"] {{ background: transparent; border: 1px solid transparent; }}
QToolButton[autoRaise="true"]:hover {{ {_gq(1.2)} }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit, QDateEdit, QTimeEdit {{
               background: {FIELD}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 8px;
               selection-background-color: #C2395C; selection-color: white; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {AMBER}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled {{ color: #7E6F98; border-color: #2A2250; }}
QComboBox {{ background: {FIELD}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 10px; }}
QComboBox:focus {{ border: 1px solid {AMBER}; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox QAbstractItemView {{ background: #241A4A; color: {TEXT}; border: 1px solid rgba(255,255,255,0.14);
               selection-background-color: rgba({ACCENT_RGB},0.18); selection-color: {AMBER_LIGHT}; outline: 0; }}
QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 0 8px; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 8px; }}
QGroupBox {{ background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.10); border-radius: 10px;
               margin-top: 16px; padding: 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {AMBER_LIGHT}; }}
QTabWidget::pane {{ border: 0; background: transparent; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 6px 12px; margin-right: 4px;
               border: 1px solid rgba(255,255,255,0.20); border-bottom: 0;
               border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QTabBar::tab:selected {{ background: #000000; color: {TEXT}; border-color: rgba(255,255,255,0.26); }}
QTabBar::tab:hover:!selected {{ background: rgba(255,255,255,0.05); }}
QTabBar::tab:bottom {{ border: 1px solid rgba(255,255,255,0.20); border-top: 0; border-radius: 0;
               border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }}
QPushButton#dgNewTab, QToolButton#dgNewTab {{ padding: 0; background: transparent; min-width: 34px; max-width: 34px;
               min-height: 32px; max-height: 32px; border: 1px solid rgba(255,255,255,0.20); border-bottom: 0;
               border-top-left-radius: 8px; border-top-right-radius: 8px; border-bottom-left-radius: 0; border-bottom-right-radius: 0; }}
QPushButton#dgNewTab:hover, QToolButton#dgNewTab:hover {{ background: rgba(255,255,255,0.05); }}
QPushButton#dgNewTabBottom {{ padding: 0; background: transparent; min-width: 34px; max-width: 34px;
               min-height: 30px; max-height: 30px; border: 1px solid rgba(255,255,255,0.20); border-top: 0;
               border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; border-top-left-radius: 0; border-top-right-radius: 0; }}
QPushButton#dgNewTabBottom:hover {{ background: rgba(255,255,255,0.05); }}
QTreeView, QTreeWidget, QListView, QListWidget, QTableView, QTableWidget {{
               background: {SOLID}; color: {TEXT}; alternate-background-color: #1A1438; border: 1px solid rgba(255,255,255,0.10);
               border-radius: 8px; gridline-color: rgba(255,255,255,0.08); outline: 0; }}
QTreeView::item, QListView::item {{ padding: 4px 2px; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: rgba({ACCENT_RGB},0.18); color: {AMBER_LIGHT}; }}
QTreeView::item:hover, QListView::item:hover {{ background: rgba(255,255,255,0.05); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {NIGHT}; color: {MUTED}; border: 0; border-right: 1px solid rgba(255,255,255,0.08);
               border-bottom: 1px solid rgba(255,255,255,0.08); padding: 6px 8px; font-weight: 600; }}
QProgressBar {{ border: 1px solid {LINE}; border-radius: 6px; text-align: center; background: {FIELD}; color: {TEXT}; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PINK}, stop:1 {SUN}); border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,0.15); border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {AMBER}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QScrollBar:vertical {{ background: rgba(255,255,255,0.05); width: 14px; margin: 18px 2px 18px 0; border-radius: 6px; }}
QScrollBar::handle:vertical {{ {_gq(1.2, shine=False)} min-height: 30px; border-radius: 5px; margin: 1px; }}
QScrollBar::handle:vertical:hover {{ {_gq(1.8, shine=False)} }}
QScrollBar:horizontal {{ background: rgba(255,255,255,0.05); height: 14px; margin: 0 18px 2px 18px; border-radius: 6px; }}
QScrollBar::handle:horizontal {{ {_gq(1.2, shine=False)} min-width: 30px; border-radius: 5px; margin: 1px; }}
QScrollBar::handle:horizontal:hover {{ {_gq(1.8, shine=False)} }}
QScrollBar::sub-line:vertical {{ {_gq(shine=False)} subcontrol-origin: margin; subcontrol-position: top; height: 14px; width: 12px; border-radius: 7px; }}
QScrollBar::add-line:vertical {{ {_gq(shine=False)} subcontrol-origin: margin; subcontrol-position: bottom; height: 14px; width: 12px; border-radius: 7px; }}
QScrollBar::sub-line:horizontal {{ {_gq(shine=False)} subcontrol-origin: margin; subcontrol-position: left; width: 14px; height: 12px; border-radius: 7px; }}
QScrollBar::add-line:horizontal {{ {_gq(shine=False)} subcontrol-origin: margin; subcontrol-position: right; width: 14px; height: 12px; border-radius: 7px; }}
QScrollBar::sub-line:hover, QScrollBar::add-line:hover {{ {_gq(1.8, shine=False)} }}
QScrollBar::up-arrow:vertical {{ image: url({_ARROWS}/up.svg); width: 9px; height: 9px; }}
QScrollBar::down-arrow:vertical {{ image: url({_ARROWS}/down.svg); width: 9px; height: 9px; }}
QScrollBar::left-arrow:horizontal {{ image: url({_ARROWS}/left.svg); width: 9px; height: 9px; }}
QScrollBar::right-arrow:horizontal {{ image: url({_ARROWS}/right.svg); width: 9px; height: 9px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: rgba(255,255,255,0.08); }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QStatusBar {{ background: transparent; color: {MUTED}; }}
QWidget#dgTitle {{ background: transparent; border-bottom: 1px solid rgba(255,255,255,0.10); }}
QLabel#dgTitleName {{ font-weight: 600; font-size: 14px; }}
QLabel#dgTitleSub {{ color: #BBA6CF; font-size: 12px; }}
QLabel#dgSection {{ color: #BBA6CF; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel#dgMuted {{ color: {MUTED}; }}
QWidget#dgSolid {{ background: {SOLID}; }}
"""
THEME_QSS = theme_css(THEME_QSS)


def rim_for(w, h):
    """glass rim width: 4 px on ordinary windows, 2 px on small ones so it stays in proportion"""
    return 4 if min(w, h) >= 360 else 2


def paint_rim(p, r, rad, rim):
    """the glass rim like a pane's polished edge: a band of lighter glass, brightest at the top where light
    falls, a faint shine along its middle, and a shadow line where the deeper content area begins"""
    outer = QPainterPath()
    outer.addRoundedRect(r, rad, rad)
    if rim > 0:
        ir = max(3.0, rad - rim)
        inner = QPainterPath()
        inner.addRoundedRect(r.adjusted(rim, rim, -rim, -rim), ir, ir)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0.0, QColor(255, 255, 255, 62))
        g.setColorAt(0.12, QColor(255, 255, 255, 34))
        g.setColorAt(1.0, QColor(255, 255, 255, 18))
        p.fillPath(outer.subtracted(inner), g)
        p.fillPath(inner, QColor(0, 0, 0, 34))
        if rim >= 3:
            mid = QPainterPath()
            h = rim / 2
            mid.addRoundedRect(r.adjusted(h, h, -h, -h), rad - h, rad - h)
            sg = QLinearGradient(0, r.top(), 0, r.bottom())
            sg.setColorAt(0.0, QColor(255, 255, 255, 46))
            sg.setColorAt(0.5, QColor(255, 255, 255, 14))
            sg.setColorAt(1.0, QColor(255, 255, 255, 22))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QBrush(sg), 0.8))
            p.drawPath(mid)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 64), 1))
        p.drawPath(inner)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 80), 1))
    p.drawPath(outer)


MENU_RADIUS = 12
DIALOG_RADIUS = 16
DIALOG_TITLE = 30


def _glass_rgba(alpha):
    return QColor(GLASS_RGB[0], GLASS_RGB[1], GLASS_RGB[2], round(alpha * 255))


class _GlassPopups(QObject):
    """menus get our glass with a 4 px rim; plain dialogs (messages, questions, inputs) become small glass windows
    with a 2 px rim and their title on top. File pickers and dialogs that draw themselves are left alone.
    Speed: this filter sits only on the menus and dialogs themselves (see _PopupStyle), never on the whole
    program, so ordinary widgets pay nothing for it."""

    def hook(self, obj):
        if isinstance(obj, QMenu):
            if obj.property("_dg_glass"):
                return
            obj.setProperty("_dg_glass", True)
            obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
            obj.setAttribute(Qt.WA_TranslucentBackground, True)
        elif isinstance(obj, QDialog) and not isinstance(obj, QFileDialog):
            if obj.property("_dg_glass") or (obj.windowFlags() & Qt.FramelessWindowHint):
                return
            obj.setProperty("_dg_glass", True)
            obj.setProperty("_dg_dialog", True)
            obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint)
            obj.setAttribute(Qt.WA_TranslucentBackground, True)
            obj.setStyleSheet(obj.styleSheet() + "\nQDialog, QMessageBox, QInputDialog, QProgressDialog"
                              " { background: transparent; }")
            m = obj.contentsMargins()
            obj.setContentsMargins(m.left() + 6, m.top() + DIALOG_TITLE, m.right() + 6, m.bottom() + 6)
        else:
            return
        obj.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Paint:
            # QWidget.xxx(obj), not obj.xxx(): a dialog may name its own fields "font", "size", "rect" ... (PDF's
            # "Change text" has self.font = QComboBox()), and a failing paint here used to crash the program on macOS
            dialog = isinstance(obj, QDialog)
            rad = DIALOG_RADIUS if dialog else MENU_RADIUS
            w, h = QWidget.width(obj), QWidget.height(obj)
            p = QPainter(obj)
            try:
                p.setRenderHint(QPainter.Antialiasing)
                r = QRectF(0, 0, w, h).adjusted(0.5, 0.5, -0.5, -0.5)
                path = QPainterPath()
                path.addRoundedRect(r, rad, rad)
                p.fillPath(path, _glass_rgba(0.95 if dialog else 0.97))
                paint_rim(p, r, rad, rim_for(w, h) if dialog else 4)
                title = QWidget.windowTitle(obj) if dialog else ""
                if title:
                    f = QFont(QWidget.font(obj))
                    f.setPixelSize(13)
                    f.setBold(True)
                    p.setFont(f)
                    p.setPen(QColor(255, 255, 255, 220))
                    p.drawText(QRectF(14, 4, w - 28, DIALOG_TITLE - 2), Qt.AlignCenter,
                               p.fontMetrics().elidedText(title, Qt.ElideRight, w - 40))
            except Exception:                                  # noqa: BLE001 - never let painting take the program down
                pass
            finally:
                p.end()
        elif t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton and isinstance(obj, QDialog) \
                and obj.windowHandle():
            obj.windowHandle().startSystemMove()           # frameless: move it by any empty spot
            return True
        return False


class _Grip(QSizeGrip):
    """resize corner: a small triangle of dots, like macOS"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self.setCursor(Qt.SizeFDiagCursor)
        self.setToolTip("")

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 90))
        step, dot, n = 4.0, 2.0, 3
        for row in range(n):                               # 1, 2, 3 dots: a triangle in the corner
            for col in range(row + 1):
                p.drawEllipse(QRectF(self.width() - 1 - dot - col * step,
                                     self.height() - 1 - dot - (n - 1 - row) * step, dot, dot))
        p.end()


class _PopupStyle(QProxyStyle):
    """Fusion with one extra step: when a widget is set up (polished, once), menus and dialogs get our glass and
    their own small filter. Qt calls this from C++ only at set-up time - no Python on every event, unlike a
    filter on the whole program (that made everything slower since the glass rim of 11 Dec)."""

    def __init__(self, popups):
        super().__init__("Fusion")
        self._popups = popups

    def polish(self, arg):
        r = super().polish(arg)
        if isinstance(arg, (QMenu, QDialog)):
            self._popups.hook(arg)
        elif isinstance(arg, QComboBox) and not arg.property("_fx"):
            arg.setProperty("_fx", True)                   # styled lists need a styled delegate (see _ComboFix)
            arg.setItemDelegate(QStyledItemDelegate(arg))
        return r


def _install_popups(app):
    if not hasattr(app, "_dg_popups"):
        app._dg_popups = _GlassPopups(app)
    cur = app.style()
    if getattr(app, "_dg_style_seen", None) is not cur:
        # the program set a new style (setStyle("Fusion")): put ours back; it repolishes the open widgets
        app._dg_style = _PopupStyle(app._dg_popups)
        app.setStyle(app._dg_style)
        app._dg_style_seen = app.style()


class _ComboFix(QObject):
    """styled drop-down lists need a styled delegate to paint their selected row properly"""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Polish and isinstance(obj, QComboBox) and not obj.property("_fx"):
            obj.setProperty("_fx", True)
            obj.setItemDelegate(QStyledItemDelegate(obj))
        return False


def _close_qss():
    """a small round x on every tab: soft, rose on hover"""
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "digonto-ui-dark")
    try:
        os.makedirs(d, exist_ok=True)
        out = {}
        for name, bg, fg in (("close", None, "#A897C0"), ("close_hover", "#E8577E", "#FFFFFF")):
            pm = QPixmap(32, 32)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            if bg:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(bg))
                p.drawEllipse(1, 1, 30, 30)
            p.setPen(QPen(QColor(fg), 3.0, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(11, 11, 21, 21)
            p.drawLine(21, 11, 11, 21)
            p.end()
            path = os.path.join(d, name + ".png")
            pm.save(path)
            out[name] = path.replace("\\", "/")
        return ("QTabBar::close-button { image:url(%s); subcontrol-position:right; margin:2px; width:14px; height:14px; }"
                "QTabBar::close-button:hover { image:url(%s); }" % (out["close"], out["close_hover"]))
    except Exception:  # noqa: BLE001
        return ""


def _indicator_qss():
    """visible tick boxes and round radio buttons on the dark look (a drawn tick, amber when on)"""
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "digonto-ui-dark")
    try:
        os.makedirs(d, exist_ok=True)
        pm = QPixmap(36, 36)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(INK), 4.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(9, 18.5), QPointF(15.5, 25), QPointF(27, 11)])
        p.end()
        tick = os.path.join(d, "tick.png")
        pm.save(tick)
        tick = tick.replace("\\", "/")
    except Exception:  # noqa: BLE001
        return ""
    return (f"QCheckBox::indicator, QGroupBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; "
            f"border: 1px solid #6E5C9E; background: {FIELD}; }}"
            f"QCheckBox::indicator:hover {{ border-color: {AMBER}; }}"
            f"QCheckBox::indicator:checked, QGroupBox::indicator:checked {{ background: {AMBER}; border-color: {AMBER}; image: url({tick}); }}"
            f"QCheckBox::indicator:disabled {{ border-color: #3B2F6B; }}"
            f"QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 8px; border: 1px solid #6E5C9E; background: {FIELD}; }}"
            f"QRadioButton::indicator:checked {{ border: 5px solid {AMBER}; background: {INK}; }}"
            "QSpinBox, QDoubleSpinBox { padding-right: 6px; }"
            "QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button "
            "{ width: 0; border: 0; }")


def apply_theme(app):
    """the dark Digonto look for the whole program"""
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(THEME_QSS + _close_qss() + _indicator_qss())
    if "PySide6.QtWebEngineCore" not in sys.modules:
        _install_popups(app)                               # menus, dialogs and drop-downs, set up once each
    elif not hasattr(app, "_dg_combofix"):
        app._dg_combofix = _ComboFix(app)
        app.installEventFilter(app._dg_combofix)


def primary(button):
    """the main action of a page: the sunset gradient"""
    button.setProperty("primary", True)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def amber(button):
    """a featured / active button: amber tint"""
    button.setProperty("amber", True)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def section(text):
    lab = QLabel(text.upper())
    lab.setObjectName("dgSection")
    return lab


def tool_button(icon, tip, text=""):
    b = QPushButton(text)
    if icon is not None:
        b.setIcon(icon)
        b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if not text:
        b.setFixedSize(34, 32)
        b.setStyleSheet("padding: 0;")
    else:
        b.setFixedHeight(32)
    return b


def bottom_tabs(bar):
    """tabs that hang below their page (Sheets): the same outline as the + below them (open on top, rounded below)"""
    from PySide6.QtWidgets import QTabBar
    bar.setShape(QTabBar.RoundedSouth)
    bar.setDrawBase(False)
    bar.setStyleSheet(
        "/*dg-keep*/ QTabBar::tab, QTabBar::tab:bottom { background: transparent; color: #C9B6DA; padding: 0 16px;"
        " margin-right: 4px; min-height: 30px; max-height: 30px; border: 1px solid rgba(255,255,255,0.20); border-top: 0;"
        " border-top-left-radius: 0; border-top-right-radius: 0;"
        " border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }"
        " QTabBar::tab:selected { background: #000000; color: #F4B3C6; font-weight: 600; border-color: rgba(255,255,255,0.26); }"
        " QTabBar::tab:hover:!selected { background: rgba(255,255,255,0.05); }")
    snug_tabs(bar)


def new_tab_button(callback=None, tip="New tab", bottom=False):
    """the + right after the last tab: a small tab of its own (the same in every Digonto program);
    bottom=True for tabs that hang below their page (Sheets)"""
    b = QPushButton()
    b.setObjectName("dgNewTabBottom" if bottom else "dgNewTab")
    b.setIcon(stroke_icon("M12 4.5v15M4.5 12h15", 20, "#B8A8CF", 2.0))
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if callback is not None:
        b.clicked.connect(callback)
    return b


class CornerClose(QAbstractButton):
    """the x of a tab, in the tab's top-right corner: the same distance from the top and from the right edge"""

    SIZE = 15                     # the x itself (Razaur 2026-12-06: 15 is final)
    GAP = 6                       # from the tab's top edge (to the drawn x)
    GAP_RIGHT = 4                 # from the tab's right edge (Razaur: a bit closer to the right edge)

    def __init__(self, callback=None, tip="Close tab"):
        super().__init__()
        self.setFixedSize(26, 30)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover, True)
        if callback is not None:
            self.clicked.connect(callback)

    def _box(self):
        """where the x goes, in this button's coordinates"""
        from PySide6.QtWidgets import QTabBar
        bar = self.parentWidget()
        x0 = self.width() - self.SIZE - 2
        y0 = 2
        if isinstance(bar, QTabBar):
            for i in range(bar.count()):
                if bar.tabButton(i, QTabBar.RightSide) is self:
                    r = bar.tabRect(i)
                    top = r.top() + int(bar.property("dg_tab_top") or 8)        # the visible tab starts below its margin
                    right = r.right() - int(bar.property("dg_tab_right") or 4)
                    k = self.SIZE * 0.3                       # half the drawn x
                    gx = right - self.GAP_RIGHT - k - self.SIZE / 2 - 1  # the x itself: GAP_RIGHT from the right edge ...
                    gy = top + self.GAP + k - self.SIZE / 2 - 1    # ... and the same GAP from the top edge
                    x0, y0 = gx - self.x(), gy - self.y()
                    break
        return QRectF(x0, y0, self.SIZE, self.SIZE)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        b = self._box()
        hover = self.underMouse()
        if hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ROSE))
            p.drawEllipse(b)
        c = QColor("#FFFFFF") if hover else QColor("#B8A8CF")
        p.setPen(QPen(c, 1.8, Qt.SolidLine, Qt.RoundCap))
        k = self.SIZE * 0.3
        cx, cy = b.center().x(), b.center().y()
        p.drawLine(QPointF(cx - k, cy - k), QPointF(cx + k, cy + k))
        p.drawLine(QPointF(cx + k, cy - k), QPointF(cx - k, cy + k))

    def hitButton(self, pos):
        return self._box().adjusted(-3, -3, 3, 3).contains(QPointF(pos))

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class _Snug(QObject):
    def eventFilter(self, bar, ev):
        if ev.type() in (QEvent.LayoutRequest, QEvent.Polish, QEvent.Show):
            w = bar.sizeHint().width()
            if bar.maximumWidth() != w:
                bar.setMaximumWidth(w)
        return False


class _Follow(QObject):
    def __init__(self, bar, button):
        super().__init__(bar)
        self.bar, self.button = bar, button

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.LayoutRequest, QEvent.Resize, QEvent.Move, QEvent.Show, QEvent.Paint):
            QTimer.singleShot(0, self.place)
        return False

    def place(self):
        bar, b = self.bar, self.button
        try:
            n = bar.count()
        except RuntimeError:
            return
        b.setVisible(bar.isVisible())
        x = bar.x() + (bar.tabRect(n - 1).right() + 1 if n else 0)
        y = bar.y() + bar.height() - b.height()
        if b.pos().x() != x or b.pos().y() != y:
            b.move(x, y)
        b.raise_()


def plus_after_tabs(tabwidget, callback, tip="New tab"):
    """a QTabWidget: the Digonto + right after its last tab"""
    bar = tabwidget.tabBar()
    b = new_tab_button(callback, tip)
    b.setParent(bar.parentWidget())
    f = _Follow(bar, b)
    bar.installEventFilter(f)
    b._dg_follow = f
    QTimer.singleShot(0, f.place)
    return b


def corner_close_tabs(tabwidget, close):
    """our x in the top-right corner of every tab of a QTabWidget; close(index) is called"""
    from PySide6.QtWidgets import QTabBar
    bar = tabwidget.tabBar()
    tabwidget.setTabsClosable(False)

    def fit(*_):
        for i in range(bar.count()):
            if not isinstance(bar.tabButton(i, QTabBar.RightSide), CornerClose):
                w = tabwidget.widget(i)
                bar.setTabButton(i, QTabBar.RightSide,
                                 CornerClose(lambda _=False, w=w: close(tabwidget.indexOf(w))))
    model = getattr(tabwidget, "_dg_cc", None)
    if model is None:
        tabwidget._dg_cc = fit
        bar.tabBarClicked.connect(fit)
        tabwidget.currentChanged.connect(fit)
    fit()
    return fit


def snug_tabs(bar):
    """the tab bar is exactly as wide as its tabs, so the + sits right after the last one"""
    f = _Snug(bar)
    bar.installEventFilter(f)
    bar._dg_snug = f
    bar.setMaximumWidth(bar.sizeHint().width())
    return bar


def gear_button(tip="Settings"):
    b = tool_button(gear_icon(18), tip)
    b.setIconSize(QSize(18, 18))
    return b


# ---------------------------------------------------------------------------------------- window buttons --
class Dot(QAbstractButton):
    """one round window button; its symbol shows on hover"""

    def __init__(self, kind, tip):
        super().__init__()
        self.kind = kind
        self.setFixedSize(QSize(22, 22))
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hover = self.underMouse()
        c = QColor(ROSE) if self.kind == "close" else QColor(255, 255, 255, 120 if hover else 70)
        if self.kind == "close" and hover:
            c = QColor("#F06E96")
        cx, cy, r = self.width() / 2, self.height() / 2, 7
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(cx, cy), r, r)
        # glass ball: a soft shine on the top half and a thin light edge
        shine = QLinearGradient(cx, cy - r, cx, cy)
        shine.setColorAt(0, QColor(255, 255, 255, 150))
        shine.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(shine)
        p.drawEllipse(QRectF(cx - r * 0.72, cy - r * 0.92, r * 1.44, r * 0.95))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 110), 0.8))
        p.drawEllipse(QPointF(cx, cy), r - 0.4, r - 0.4)
        if hover:
            p.setPen(QPen(QColor(NIGHT), 1.5, Qt.SolidLine, Qt.RoundCap))
            if self.kind == "min":
                p.drawLine(QPointF(cx - 3.2, cy), QPointF(cx + 3.2, cy))
            elif self.kind == "max":
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(cx - 3, cy - 3, 6, 6))
            else:
                p.drawLine(QPointF(cx - 2.8, cy - 2.8), QPointF(cx + 2.8, cy + 2.8))
                p.drawLine(QPointF(cx + 2.8, cy - 2.8), QPointF(cx - 2.8, cy + 2.8))

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class TitleBar(QWidget):
    """icon · name · subtitle · (menus) ........ – □ ×   ; drag = move, double-click = maximise"""

    def __init__(self, win, name, icon):
        super().__init__()
        self.win = win
        self.setObjectName("dgTitle")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(44)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 10, 0)
        h.setSpacing(8)
        self.icon = QLabel()
        if icon is not None and not icon.isNull():
            self.icon.setPixmap(icon.pixmap(QSize(20, 20)))
        h.addWidget(self.icon)
        self.name = QLabel(name)
        self.name.setObjectName("dgTitleName")
        h.addWidget(self.name)
        self.sub = QLabel("")
        self.sub.setObjectName("dgTitleSub")
        h.addWidget(self.sub)
        self.menu_slot = QHBoxLayout()
        self.menu_slot.setContentsMargins(10, 0, 0, 0)
        h.addLayout(self.menu_slot)
        h.addStretch(1)
        self.extra = QHBoxLayout()
        self.extra.setSpacing(6)
        h.addLayout(self.extra)
        dots = QHBoxLayout()
        dots.setSpacing(2)
        self.d_min = Dot("min", "Minimise")
        self.d_max = Dot("max", "Maximise")
        self.d_close = Dot("close", "Close")
        self.d_min.clicked.connect(win.showMinimized)
        self.d_max.clicked.connect(self.toggle_max)
        self.d_close.clicked.connect(win.close)
        for d in (self.d_min, self.d_max, self.d_close):
            dots.addWidget(d)
        h.addSpacing(6)
        h.addLayout(dots)

    def toggle_max(self):
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.win.windowHandle() is not None:
            self.win.windowHandle().startSystemMove()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.toggle_max()


class _MenuMirror(QObject):
    """keeps our title-bar menu bar in step with the window's own (hidden) menu bar"""

    def __init__(self, src, dst):
        super().__init__(dst)
        self.src, self.dst = src, dst
        for a in src.actions():
            dst.addAction(a)
        src.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.ActionAdded:
            before = ev.before()
            self.dst.insertAction(before, ev.action()) if before in self.dst.actions() else self.dst.addAction(ev.action())
        elif t == QEvent.ActionRemoved:
            self.dst.removeAction(ev.action())
        return False



# --------------------------------------------------------------------------------------- the opening --
_OPENING_SHOWN = False


class Opening(QWidget):
    """the Digonto opening when a program starts (like the Suite installer and the phone apps): the sun rises over
    the water, the Digonto banner (English and Bangla) and the program's name fade in, then the picture slides down
    and the window comes out of a blur. About 1.25 s, once per start; a click skips it.
    Off with DIGONTO_NO_OPENING=1 (and in tests without a screen)."""

    LENGTH = 0.9      # seconds of sunrise + banner
    LEAVE = 0.35      # seconds of sliding down

    @staticmethod
    def maybe(win, name):
        global _OPENING_SHOWN
        if _OPENING_SHOWN or os.environ.get("DIGONTO_NO_OPENING") or QGuiApplication.platformName() in ("offscreen", "minimal"):
            return None
        _OPENING_SHOWN = True
        return Opening(win, name)

    def __init__(self, win, name):
        super().__init__(win)
        self.win, self.name = win, name
        self.t, self.k = 0.0, 0.0
        self.leaving = False
        self.banner = QPixmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "digonto-banner.png"))
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=16, timeout=self._tick)
        self.blurred = None
        win.installEventFilter(self)
        self.setGeometry(win.rect())
        self.raise_()

    def eventFilter(self, obj, ev):
        if obj is self.win and ev.type() == QEvent.Resize:
            self.setGeometry(self.win.rect())
        return False

    def showEvent(self, e):
        super().showEvent(e)
        self.raise_()
        if not self.timer.isActive() and not self.leaving:
            cw = self.win.centralWidget() if hasattr(self.win, "centralWidget") else None
            if cw is not None and cw.graphicsEffect() is None:
                from PySide6.QtWidgets import QGraphicsBlurEffect
                self.blurred = QGraphicsBlurEffect(cw)
                self.blurred.setBlurRadius(24)
                cw.setGraphicsEffect(self.blurred)
            self.clock.start()
            self.timer.start()

    def mousePressEvent(self, _):
        self._leave()

    def _leave(self):
        if not self.leaving:
            self.leaving = True
            self.clock.restart()

    def _tick(self):
        s = self.clock.elapsed() / 1000.0
        if not self.leaving:
            self.t = min(2.1, s * 2.1 / self.LENGTH)          # the installer's 2.1 s story, played faster
            if s >= self.LENGTH:
                self._leave()
        else:
            self.k = min(1.0, s / self.LEAVE)
            e = 1 - (1 - self.k) ** 2
            if self.blurred is not None:
                self.blurred.setBlurRadius(24 * (1 - e))
            if self.k >= 1.0:
                self.timer.stop()
                cw = self.win.centralWidget() if hasattr(self.win, "centralWidget") else None
                if cw is not None and self.blurred is not None and cw.graphicsEffect() is self.blurred:
                    cw.setGraphicsEffect(None)
                self.win.removeEventFilter(self)
                self.deleteLater()
                return
        self.update()

    def paintEvent(self, _):
        w, h = self.width(), self.height()
        e = 1 - (1 - self.k) ** 2
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(1.0 - e)
        p.translate(0, h * 0.3 * e)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), Frame.RADIUS, Frame.RADIUS)
        p.setClipPath(clip)
        t = self.t
        sky = QLinearGradient(0, 0, 0, h)
        sky.setColorAt(0, QColor(NIGHT)); sky.setColorAt(0.6, QColor("#4A1F6E")); sky.setColorAt(1, QColor("#8A2150"))
        p.fillRect(self.rect(), sky)
        horizon = h * 0.62
        rise = min(1.0, t / 1.2)
        ease = 1 - (1 - rise) ** 3
        r = max(30.0, min(w, h) * 0.07)
        sy = horizon + r - ease * (r + 30)
        glow = QRadialGradient(QPointF(w / 2, sy), max(w, h) * 0.45)
        glow.setColorAt(0, QColor(255, 176, 90, int(160 * ease)))
        glow.setColorAt(1, QColor(255, 111, 142, 0))
        p.fillRect(self.rect(), glow)
        p.save()
        p.setClipRect(QRectF(0, 0, w, horizon), Qt.IntersectClip)
        g = QLinearGradient(0, sy - r, 0, sy + r)
        g.setColorAt(0, QColor("#FFB05A")); g.setColorAt(1, QColor("#FF6F8E"))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(w / 2, sy), r, r)
        p.restore()
        p.setPen(Qt.NoPen)
        for i in range(40):
            x = ((i * 89) % 400) / 400 * w
            y = ((i * 53) % 97) / 97 * horizon * 0.75 + 6
            a = int((60 + 70 * math.sin(t * 2.2 + i)) * (1.15 - ease))
            p.setBrush(QColor(255, 255, 255, max(0, min(255, a))))
            d = 1.7 if i % 5 == 0 else 1.2
            p.drawEllipse(QPointF(x, y), d, d)
        water = QLinearGradient(0, horizon, 0, h)
        water.setColorAt(0, QColor(110, 30, 90)); water.setColorAt(1, QColor(NIGHT))
        p.fillRect(QRectF(0, horizon, w, h - horizon), water)
        p.setPen(QPen(QColor(255, 190, 130, 220), 2))
        p.drawLine(QPointF(0, horizon), QPointF(w, horizon))
        for k in range(9):
            y = horizon + 10 + k * k * 4.5
            amp = 1.5 + k * 0.6
            path = QPainterPath()
            path.moveTo(0, y)
            for x in range(0, w + 10, 10):
                path.lineTo(x, y + amp * math.sin(x / (30.0 + k * 6) + t * (1.2 + k * 0.25) + k))
            p.setPen(QPen(QColor(255, 160, 120, max(10, 80 - k * 8)), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        vis = max(0.0, min(1.0, (horizon - (sy - r)) / (2 * r)))
        p.setPen(Qt.NoPen)
        for k in range(12):
            rw = (r * 1.6 - k * 6) + 6 * math.sin(t * 3 + k * 1.7)
            if rw <= 4:
                continue
            p.setBrush(QColor(255, 180, 110, max(0, int((150 - k * 11) * vis))))
            yy = horizon + 6 + k * (6 + k * 0.8)
            p.drawRoundedRect(QRectF(w / 2 - rw / 2 + 3 * math.sin(t * 2 + k), yy, rw, 2.6), 1.3, 1.3)
        fade = max(0.0, min(1.0, (t - 0.9) / 0.7))
        if fade > 0 and not self.banner.isNull():
            p.setOpacity((1.0 - e) * fade)
            bw = min(w * 0.6, 320.0)
            bh = self.banner.height() * bw / self.banner.width()
            top = h * 0.2 + (1 - fade) * 12
            p.drawPixmap(QRectF((w - bw) / 2, top, bw, bh), self.banner, QRectF(self.banner.rect()))
            p.setPen(QColor(255, 255, 255))
            f = QFont(self.font())
            f.setPointSizeF(13.5)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.drawText(QRectF(0, h * 0.8, w, 30), Qt.AlignCenter, self.name)

class Frame(QObject):
    """turns a QMainWindow / QWidget into the Digonto glass window with our title bar.
    The window's central part keeps its own layout; put `frame.titlebar` at the top yourself, or let the frame do it
    for a QMainWindow (default)."""

    RADIUS = 12
    EDGE = 6
    RIM = 4           # narrow glass rim all round (like the windows on macOS)
    changed = Signal()

    def __init__(self, win, name, icon=None, place_titlebar=True, menus_elsewhere=False):
        super().__init__(win)
        self.win = win
        self.blur = False
        win.setWindowFlags(win.windowFlags() | Qt.FramelessWindowHint | Qt.Window)
        win.setAttribute(Qt.WA_TranslucentBackground, True)
        win.setAutoFillBackground(False)
        # the program's own style sheet must not paint the window itself: that filled the soft resize edge
        # around the glass with a solid dark ring (the black border some apps had)
        win.setProperty("dgFramed", True)
        rule = '*[dgFramed="true"] { background: transparent; border: none; }'
        if rule not in (win.styleSheet() or ""):
            win.setStyleSheet(((win.styleSheet() or "") + "\n" + rule).strip())
        win.setMouseTracking(True)
        if logo_map():                                     # Digonto OS theme: the app's icon in its colours
            app = QApplication.instance()
            slug = (app.desktopFileName() if app else "") or ""
            ti = themed_icon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", slug + ".svg"))
            if ti is not None:
                icon = ti
                win.setWindowIcon(ti)
                if app:
                    app.setWindowIcon(ti)
        self.titlebar = TitleBar(win, name, icon if icon is not None else win.windowIcon())
        self._mb = None
        self._place = menu_place(menus_elsewhere)
        if place_titlebar and hasattr(win, "setMenuWidget"):
            self._wrap_mainwindow()
        win.installEventFilter(self)
        self._watching = False                             # see _watch_cursor
        # the Digonto opening the first time a program shows its window (once per start)
        QTimer.singleShot(0, lambda: Opening.maybe(win, name))
        self._margins()
        # the transparency level follows Digonto Settings at once (no polling)
        self.watch = QFileSystemWatcher(self)
        d = os.path.dirname(settings_path())
        if os.path.isdir(d):
            self.watch.addPath(d)
            if os.path.isfile(settings_path()):
                self.watch.addPath(settings_path())
        tf = os.path.join(d, "theme.json")
        if os.path.isfile(tf):
            self.watch.addPath(tf)
        self.watch.directoryChanged.connect(self._settings_changed)
        self.watch.fileChanged.connect(self._settings_changed)

    # ---- the title bar above the central widget, menus where this system wants them
    def _wrap_mainwindow(self):
        from PySide6.QtWidgets import QVBoxLayout
        win = self.win
        old = win.takeCentralWidget()
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.titlebar)
        self.toolbar = ToolRow()
        self.toolbar.hide()
        v.addWidget(self.toolbar)
        self._body = v
        if old is not None:
            v.addWidget(old, 1)
        was = getattr(win, "_dg_framing", False)
        win._dg_framing = True
        win.setCentralWidget(box)
        win._dg_framing = was
        # setCentralWidget later (some programs do) keeps the title bar: see patch_ui / set_central
        self._box = box

    def set_body(self, w):
        """replace what is under the title bar (and its tool bar)"""
        while self._body.count() > 2:
            it = self._body.takeAt(2)
            if it.widget():
                it.widget().setParent(None)
        self._body.addWidget(w, 1)

    def menubar_setup(self):
        """call after the menus exist (or the frame does it when the window is first shown)"""
        win = self.win
        if not hasattr(win, "menuBar") or self._mb is not None:
            return
        src = win.menuWidget()
        if not isinstance(src, QMenuBar) or not src.actions():
            return
        if self._place == "native":
            src.setNativeMenuBar(True)
            self._mb = src
            return
        if self._place == "topbar":
            src.setNativeMenuBar(True)              # the top bar (D-Bus app menu) takes them if it can
            if src.isNativeMenuBar():
                self._mb = src
                return
            self._place = "frame"                   # no top bar for program menus here -> our title bar
        src.setNativeMenuBar(False)
        src.hide()
        src.setMaximumHeight(0)
        mb = QMenuBar()
        mb.setNativeMenuBar(False)
        mb.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        mb.setFixedHeight(30)
        self.titlebar.menu_slot.addWidget(mb, 0, Qt.AlignVCenter)
        self._mirror = _MenuMirror(src, mb)
        self._mb = mb

    def set_subtitle(self, text):
        self.titlebar.sub.setText(text)

    def alpha(self):
        pct = glass_percent()
        if pct < 100 and window_blur_on():
            return max(66, pct - 16)     # Digonto OS blurs behind the glass: frosted, the desktop shows softly
        if not self.blur:
            pct = max(pct, 97)
        return pct

    def _settings_changed(self, *_):
        if os.path.isfile(settings_path()) and settings_path() not in self.watch.files():
            self.watch.addPath(settings_path())
        tf = os.path.join(os.path.dirname(settings_path()), "theme.json")
        if os.path.isfile(tf) and tf not in self.watch.files():
            self.watch.addPath(tf)
        self._follow_theme()
        self.win.update()
        self.changed.emit()

    def _follow_theme(self):
        """Digonto OS: another theme in Settings > Appearance -> the program starts itself again in the new colours
        (like the OS's own programs). Not while a window has unsaved changes: then the new colours come at the
        next start, nothing is lost."""
        if sys.platform != "linux" or getattr(self, "_restarting", False):
            return
        try:
            import json
            base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
            with open(os.path.join(base, "digonto", "theme.json")) as f:
                name = json.load(f).get("theme", "dusk")
        except (OSError, ValueError):
            return
        if (name if name in ("night", "ocean", "sunset") else "") == THEME_NAME:
            return
        app = QApplication.instance()
        if app is None or any(w.isWindowModified() for w in app.topLevelWidgets() if w.isVisible()):
            return
        self._restarting = True
        try:                       # exactly how this program was started (also through the Studio launcher)
            with open("/proc/self/cmdline", "rb") as f:
                cmd = [a.decode() for a in f.read().split(b"\0") if a]
        except OSError:
            return
        try:
            import subprocess      # the new one starts after this one is gone (programs that allow one window)
            subprocess.Popen(["/bin/sh", "-c", 'sleep 1; exec "$@"', "sh"] + cmd, start_new_session=True,
                             cwd=os.getcwd())
        except OSError:
            self._restarting = False
            return
        QTimer.singleShot(300, lambda: os._exit(0))

    def _margins(self):
        publish_glass(self.EDGE, self.RADIUS)
        m = 0 if (self.win.isMaximized() or self.win.isFullScreen()) else self.EDGE
        # one pixel more than the edge: the window's content sits inside the light border, so the border is
        # the same thin line on all four sides (the content used to cover it left, right and below)
        self.rim = rim_for(self.win.width() - 2 * self.EDGE, self.win.height() - 2 * self.EDGE)
        m = m + self.rim if m else 0
        if self.win.contentsMargins().left() != m:
            self.win.setContentsMargins(m, m, m, m)

    # ---- events of the window: paint the glass, resize from the edges
    def eventFilter(self, obj, ev):
        if obj is not self.win:
            if ev.type() == QEvent.Enter and isinstance(obj, QWidget):
                try:
                    if obj.window() is self.win and self.win.testAttribute(Qt.WA_SetCursor):
                        self._unset_cursor()
                except RuntimeError:
                    pass
            return False
        t = ev.type()
        if t == QEvent.Paint:
            self._paint()
            return False
        if t == QEvent.StyleChange:
            # the program gave the window a new style sheet: keep ours in it, or the glass rim turns into a
            # dark box again
            rule = '*[dgFramed="true"] { background: transparent; border: none; }'
            ss = self.win.styleSheet() or ""
            if rule not in ss:
                QTimer.singleShot(0, lambda: self.win.setStyleSheet((ss + "\n" + rule).strip())
                                  if rule not in (self.win.styleSheet() or "") else None)
            return False
        if t == QEvent.WindowStateChange:
            self._margins()
            self.win.update()
            self._place_grip()                             # no dots in full screen / maximized, back afterwards
            QTimer.singleShot(0, self._place_grip)
            QTimer.singleShot(0, self._shape)
        elif t == QEvent.Resize:
            self._place_grip()
            self._shape()
            if not (self.win.isMaximized() or self.win.isFullScreen()) and \
                    rim_for(self.win.width() - 2 * self.EDGE, self.win.height() - 2 * self.EDGE) != getattr(self, "rim", 0):
                QTimer.singleShot(0, self._margins)
        elif t == QEvent.Show:
            self.menubar_setup()
            self._place_grip()
            QTimer.singleShot(0, self._check_blur)
            QTimer.singleShot(0, self._shape)
        elif t == QEvent.MouseMove:
            self._cursor(ev.position().toPoint())
        elif t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            e = self._edges(ev.position().toPoint())
            if e and self.win.windowHandle() is not None:
                self.win.windowHandle().startSystemResize(e)
                return True
        elif t == QEvent.Leave:
            self._unset_cursor()
        return False

    def _place_grip(self):
        """the same dotted resize corner in every program, tucked into the round corner (bottom right)"""
        w = self.win
        g = getattr(self, "grip", None)
        if g is None:
            g = self.grip = _Grip(w)
        for sb in w.findChildren(QStatusBar):              # one grip only: the status bar's own square one goes
            if sb.isSizeGripEnabled():
                sb.setSizeGripEnabled(False)
                m = sb.contentsMargins()
                sb.setContentsMargins(m.left(), m.top(), m.right() + 22, m.bottom())   # text stops before the dots
        if w.isMaximized() or w.isFullScreen() or (w.windowState() & (Qt.WindowFullScreen | Qt.WindowMaximized)):
            g.hide()
            return
        inset = self.EDGE + self.RADIUS // 2 + 1          # up and left from the corner, so it sits inside the curve
        g.move(w.width() - inset - g.width(), w.height() - inset - g.height())
        g.show()
        g.raise_()

    def _shape(self):
        """a window that got no transparency from the system (it showed a black square around the glass):
        cut it to the rounded glass itself. Windows with transparency keep their soft edge and no mask."""
        w = self.win
        h = w.windowHandle()
        if h is None:
            return
        if h.format().alphaBufferSize() > 0 or w.isMaximized() or w.isFullScreen():
            if not w.mask().isEmpty():
                w.clearMask()
            return
        m = self.EDGE
        path = QPainterPath()
        path.addRoundedRect(QRectF(w.rect()).adjusted(m, m, -m, -m), self.RADIUS, self.RADIUS)
        w.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def _check_blur(self):
        b = blur_behind(self.win)
        if b != self.blur:
            self.blur = b
            self.win.update()

    def _paint(self):
        w = self.win
        p = QPainter(w)
        p.setRenderHint(QPainter.Antialiasing)
        m = 0 if (w.isMaximized() or w.isFullScreen()) else self.EDGE
        r = QRectF(w.rect()).adjusted(m + 0.5, m + 0.5, -m - 0.5, -m - 0.5)
        rad = 0 if (w.isMaximized() or w.isFullScreen()) else self.RADIUS
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        # Until 18 Dec the frame's filter sat twice on the window (on the window and on the whole program), so the
        # glass was painted twice and that is the look we tuned: keep it (it is cheap; the filter was not)
        a = round(self.alpha() * 255 / 100)
        for _ in range(1 if "PySide6.QtWebEngineCore" in sys.modules else 2):     # Browser: it was once there
            p.fillPath(path, QColor(GLASS_RGB[0], GLASS_RGB[1], GLASS_RGB[2], a))
            paint_rim(p, r, rad, getattr(self, "rim", self.RIM) if m else 0)
            if m and MAC:     # macOS draws its own shadow around what we paint: the margin stays (almost) clear,
                # alpha 1 so the mouse still finds the resize edge (fully clear pixels let clicks through on macOS)
                edge = QPainterPath()
                edge.addRoundedRect(r.adjusted(-m, -m, m, m), rad + m, rad + m)
                p.fillPath(edge.subtracted(path), QColor(0, 0, 0, 1))
                break                                      # once is enough there
            if m:        # a soft shadow ring in the resize margin (frameless windows get none from the desktop)
                for i in range(1, m + 1):
                    sh = QPainterPath()
                    sh.addRoundedRect(r.adjusted(-i, -i, i, i), rad + i, rad + i)
                    p.setPen(QPen(QColor(0, 0, 0, max(0, 34 - i * 6)), 1))
                    p.drawPath(sh)
        p.end()

    def _edges(self, pos):
        w = self.win
        e = Qt.Edges()
        if w.isMaximized() or w.isFullScreen():
            return e
        g = self.EDGE + 2
        if pos.x() <= g:
            e |= Qt.LeftEdge
        if pos.x() >= w.width() - g:
            e |= Qt.RightEdge
        if pos.y() <= g:
            e |= Qt.TopEdge
        if pos.y() >= w.height() - g:
            e |= Qt.BottomEdge
        return e

    def _cursor(self, pos):
        e = self._edges(pos)
        w = self.win
        if e in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            w.setCursor(Qt.SizeFDiagCursor)
        elif e in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            w.setCursor(Qt.SizeBDiagCursor)
        elif e & (Qt.LeftEdge | Qt.RightEdge):
            w.setCursor(Qt.SizeHorCursor)
        elif e & (Qt.TopEdge | Qt.BottomEdge):
            w.setCursor(Qt.SizeVerCursor)
        else:
            self._unset_cursor()
            return
        self._watch_cursor(True)

    def _watch_cursor(self, on):
        """the resize arrow belongs to the border only: while it shows, a filter on the whole program turns it
        back to normal once the mouse is over the content. It is there only while the arrow shows - a Python
        filter on every event of every widget made all programs slower.
        (not in programs with the web engine: a Python filter on the whole program recurses inside it)"""
        if on == self._watching or "PySide6.QtWebEngineCore" in sys.modules:
            return
        app = QApplication.instance()
        if app is None:
            return
        self._watching = on
        # one filter at a time, so every event of the window is handled once (the glass is painted once)
        if on:
            self.win.removeEventFilter(self)
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            self.win.installEventFilter(self)

    def _unset_cursor(self):
        self.win.unsetCursor()
        self._watch_cursor(False)


class ToolRow(QWidget):
    """the tool bar under the title bar (prototype): named outline buttons on the left, the main action (sunset)
    and the white gear on the right"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(50)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 12, 0)
        h.setSpacing(6)
        self.left = QHBoxLayout()
        self.left.setSpacing(6)
        self.right = QHBoxLayout()
        self.right.setSpacing(6)
        h.addLayout(self.left)
        h.addStretch(1)
        h.addLayout(self.right)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self.adapt)

    def adapt(self):
        """adaptive: when the row gets too narrow, Open / Save / Print … show only their icons"""
        labelled = [b for b in self.findChildren(QPushButton) if b.property("dg_label")]
        if not labelled:
            return
        full = all(b.text().strip() for b in labelled)
        if full:
            need = self.layout().sizeHint().width()
            if need > self.width():
                for b in labelled:
                    b.setText("")
                    b.setFixedWidth(36)
                    b.setToolTip(b.property("dg_label") + " – " + (b.toolTip() or ""))
                self._spare = need
        else:
            spare = getattr(self, "_spare", 0)
            if spare and self.width() >= spare:
                for b in labelled:
                    b.setMinimumWidth(0)
                    b.setMaximumWidth(16777215)
                    b.setText("  " + b.property("dg_label"))
                    b.setToolTip(b.toolTip().split(" – ", 1)[-1])
                self._spare = 0


_LABELS = {"new": "New", "open": "Open", "save": "Save", "export": "Export", "print": "Print", "find": "Find",
           "folder": "Folder", "record": "Record", "copy": "Copy"}


class TopRail(QWidget):
    """replaces the old left icon bar of digonto_ui (Rail): the same buttons, now in the tool bar under the title bar
    like the prototype. Same API: buttons{}, button(key), set_enabled(keys, flag)."""

    def __init__(self, items, bottom=(), width=58, icon_fn=None):
        super().__init__()
        self.setFixedSize(0, 0)
        self.buttons = {}
        self._left, self._right = [], []
        self._placed = False
        icon_fn = icon_fn or (lambda kind, size: None)
        for it in items:
            if it is None:
                self._left.append(None)
                continue
            if isinstance(it, QWidget):                 # a ready widget (a zoom label, a combo box …)
                self._left.append(it)
                continue
            key, kind, tip, fn = it
            label = _LABELS.get(key, "")
            b = QPushButton(("  " + label) if label else "")
            ic = stroke_icon(GLYPH[kind], 18, TEXT, 1.8) if kind in GLYPH and kind not in ("folder", "pen") \
                else icon_fn(kind, 18)
            if ic is not None:
                b.setIcon(ic)
                b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(32)
            if not label:
                b.setFixedWidth(36)
                b.setStyleSheet("padding: 0;")
            elif key != "export":
                b.setProperty("dg_label", label)
            if fn:
                b.clicked.connect(fn)
            self.buttons[key] = b
            if key == "export":
                b.setText(_t("  Export"))
                primary(b)
                b.setStyleSheet("padding: 4px 16px;")
                self._right.append(b)
            else:
                self._left.append(b)
        for it in bottom:
            if it is None:
                continue
            key, kind, tip, fn = it
            b = gear_button(tip) if kind == "settings" else QPushButton()
            if kind != "settings":
                ic = icon_fn(kind, 18)
                if ic is not None:
                    b.setIcon(ic)
                b.setToolTip(tip)
                b.setFixedSize(36, 32)
            if fn:
                b.clicked.connect(fn)
            self.buttons[key] = b
            self._right.append(b)

    def button(self, key):
        return self.buttons[key]

    def set_enabled(self, keys, flag):
        for k in keys:
            if k in self.buttons:
                self.buttons[k].setEnabled(flag)

    def _place(self):
        if self._placed:
            return True
        fr = getattr(self.window(), "_dg_frame", None)
        if fr is None:
            return False
        row = fr.toolbar
        prev_sep = True
        for b in self._left:
            if b is None:
                if not prev_sep:
                    row.left.addSpacing(10)
                prev_sep = True
                continue
            row.left.addWidget(b)
            prev_sep = False
        for b in self._right:
            row.right.addWidget(b)
        row.show()
        self._placed = True
        return True

    def showEvent(self, e):
        super().showEvent(e)
        if not self._place():
            QTimer.singleShot(0, self._place)


class GlassPanel(QWidget):
    """a see-through area of the window (it shows the window's glass); use for side panels and tool bars"""

    def __init__(self, parent=None, border="right"):
        super().__init__(parent)
        self.border = border
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, _):
        if not self.border:
            return
        p = QPainter(self)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        r = self.rect()
        if self.border == "right":
            p.drawLine(r.right(), 0, r.right(), r.bottom())
        elif self.border == "left":
            p.drawLine(0, 0, 0, r.bottom())
        elif self.border == "bottom":
            p.drawLine(0, r.bottom(), r.right(), r.bottom())
        elif self.border == "top":
            p.drawLine(0, 0, r.right(), 0)


class Solid(QWidget):
    """a solid work area (100 %, never see-through)"""

    def __init__(self, parent=None, color=SOLID):
        super().__init__(parent)
        self.color = QColor(color)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), self.color)


# ================================================================================================================
# The older light look of the Digonto programs -> the dark Dusk look, without rewriting every program:
# colours in the programs' own style sheets are translated when they are set (light backgrounds -> dusk,
# dark text -> light text, light lines -> soft white lines). digonto_ui.py calls patch_ui() at its end.
# ================================================================================================================
import re as _re

_BG_MAP = {      # light backgrounds -> dark
    "#FFFFFF": SOLID, "#FFF": SOLID, "WHITE": SOLID,
    "#F6F2FA": NIGHT, "#F7F4FB": NIGHT, "#FAF7FC": "#1A1438", "#F7F2FB": "#221A47", "#F1EAF8": "#221A47",
    "#EDE6F4": "#241A4A", "#EBE3F3": "#241A4A", "#E3D7EF": "#2E2456", "#E2D8EE": "#2E2456", "#E9E3F0": "#2E2456",
    "#F1ECF6": "#1A1438", "#F2EDF7": "#1A1438", "#F3EEF8": FIELD, "#F1ECF7": "#1A1438", "#E7E2EB": "#241A4A",
    "#FBDCE5": f"rgba({ACCENT_RGB},0.18)", "#FCE4EA": f"rgba({ACCENT_RGB},0.18)", "#FCEFF3": f"rgba({ACCENT_RGB},0.10)",
    "#F3C2CF": "rgba(232,87,126,0.45)", "#FFFFE8": "#241A4A", "#FFFFF0": "#241A4A", "#FFF4E5": "#3A2A1F",
    "#DDD3E9": "rgba(255,255,255,0.10)", "#D0C4E1": "rgba(255,255,255,0.14)", "#E8E8E8": "#241A4A",
    "#ECEFEE": "#1A1438", "#E3E8E5": "#241A4A", "#E2B3C2": "#5A3A66", "#CDBFDD": "rgba(255,255,255,0.20)",
    "#B49CCB": "rgba(255,255,255,0.32)",
}
_FG_MAP = {      # dark text -> light text
    "#1B1040": TEXT, "#3B2A63": TEXT, "#2A1640": TEXT, "#222222": TEXT, "#000000": TEXT, "#000": TEXT, "BLACK": TEXT,
    "#5B5278": MUTED, "#65596E": MUTED, "#6E6475": MUTED, "#6B5F86": MUTED, "#6B5C86": MUTED, "#666666": MUTED,
    "#666": MUTED, "#555": MUTED, "#808080": SOFT, "#888": SOFT, "#8A7FA6": SOFT, "#A79CB8": "#8F7AA8",
    "#A99FC0": "#7E6F98", "#8C7FA0": SOFT, "#55645C": MUTED, "#5B6B63": MUTED,
    "#5A2A86": AMBER_LIGHT, "#4A1F6E": AMBER_LIGHT, "#8A2150": AMBER_LIGHT, "#C2395C": "#FF8FA3",
    "#B00020": "#FF8FA3", "#D93025": "#FF8FA3", "#7C4A03": AMBER_LIGHT,
}
_LINE_MAP = {    # light lines -> soft lines
    "#D0C4E1": "rgba(255,255,255,0.18)", "#DDD3E9": "rgba(255,255,255,0.12)", "#E4DCEE": "rgba(255,255,255,0.12)",
    "#E7E1F0": "rgba(255,255,255,0.12)", "#EAE3F2": "rgba(255,255,255,0.10)", "#D9D0E6": "rgba(255,255,255,0.16)",
    "#E5DDEF": "rgba(255,255,255,0.08)", "#F1ECF6": "rgba(255,255,255,0.06)", "#F3D9B1": f"rgba({ACCENT_RGB},0.4)",
    "#CEC8D3": "rgba(255,255,255,0.16)", "#EDE6F4": "rgba(255,255,255,0.10)", "#E2D8EE": "rgba(255,255,255,0.12)",
}
_HEX = _re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b|\bwhite\b|\bblack\b", _re.I)
_DECL = _re.compile(r"([A-Za-z\-]+)\s*:\s*([^;{}]+)")


def _map_value(prop, value):
    p = prop.lower()
    if "gradient" in value.lower() and ("#FF6F8E" in value.upper() or "#FF86A1" in value.upper() or "#FF5F82" in value.upper()):
        return value                                   # the sunset buttons stay as they are
    if "selection-background" in p:
        table = _BG_MAP
    elif "background" in p or p in ("alternate-background-color", "gridline-color"):
        table = _LINE_MAP if p == "gridline-color" else _BG_MAP
    elif p.startswith("border") or p == "outline":
        table = _LINE_MAP
    elif p in ("color", "selection-color"):
        table = _FG_MAP
    else:
        return value

    def sub(m):
        key = m.group(0).upper()
        if key in table:
            return table[key]
        return _guess(key, table) or m.group(0)
    return _HEX.sub(sub, value)


def _rgb(hexs):
    h = hexs.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return None


def _guess(key, table):
    """a light colour not in the lists: greyish light backgrounds/lines -> dark, greyish dark text -> light.
    Strong colours (the sunset, warnings) stay as they are."""
    if not key.startswith("#"):
        return None
    c = _rgb(key)
    if c is None:
        return None
    mx, mn = max(c), min(c)
    sat = (mx - mn) / mx if mx else 0
    lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    if table is _BG_MAP:
        if lum > 0.92 and sat < 0.12:
            return SOLID
        if lum > 0.78 and sat < 0.25:
            return "#241A4A"
    elif table is _LINE_MAP:
        if lum > 0.7 and sat < 0.3:
            return "rgba(255,255,255,0.12)"
    elif table is _FG_MAP:
        if lum < 0.18 and sat < 0.6:
            return TEXT
        if lum < 0.55 and sat < 0.35:
            return MUTED
    return None


_DUSK_SWAP = None


def _dusk(css):
    """the old sunset accents (amber, coral, pink → amber buttons) in any app's own style sheet become the
    Digonto Dusk accents (plum → rose), so every app matches the OS without touching each app"""
    global _DUSK_SWAP
    if not css:
        return css
    if _DUSK_SWAP is None:
        _DUSK_SWAP = [(_re.compile(a, _re.I), b) for a, b in (
            (r"#FF6F8E|#FF86A1|#FF5F82", PINK), (r"#FFB05A|#FFC46E", SUN), (r"#FFB347", AMBER),
            (r"#FFD08A", AMBER_LIGHT), (r"#FF7A59|#FF8A6B", CORAL),
            (r"rgba\(\s*255\s*,\s*179\s*,\s*71\s*,", f"rgba({ACCENT_RGB},"),
            (r"(?<![-\w])(color\s*:\s*)#2A1241", r"\g<1>" + INK))]
    for rx, rep in _DUSK_SWAP:
        css = rx.sub(rep, css)
    return css


def dark_css(css):
    """the dark look for an old light style sheet, in the Digonto Dusk colours"""
    return theme_css(_dusk(_dark_css(css)))                # and in the Digonto OS theme colours


def _dark_css(css):
    """translate the colours of an old light Digonto style sheet to the dark look"""
    if not css or "/*dg-keep*/" in css:          # a document page (white paper) keeps its colours
        return css

    def decl(m):
        return f"{m.group(1)}:{_map_value(m.group(1), m.group(2))}"

    def block(text):
        # #2A1241 is the dark text ON the sunset buttons: it stays there, everywhere else it becomes light
        sunset = "#FF6F8E" in text.upper() or "#FF86A1" in text.upper() or "#FFB05A" in text.upper()
        out = _DECL.sub(decl, text)
        if not sunset:
            out = _re.sub(r"(?i)(?<![-\w])(color\s*:\s*)#2A1241", r"\1" + TEXT, out)
        return out
    if "{" in css:
        out = _re.sub(r"\{([^{}]*)\}", lambda m: "{" + block(m.group(1)) + "}", css)
    else:
        out = block(css)
    # the main window itself shows the glass (painted by the frame)
    return _re.sub(r"((?:QMainWindow|QMenuBar)\s*\{[^}]*?background(?:-color)?\s*:\s*)[^;}]+", r"\1transparent", out)


def dark_html(html):
    """inline style='color:#1B1040' etc. in rich text labels"""
    if not html or "<" not in html:
        return html
    return _re.sub(r"(style\s*=\s*['\"])([^'\"]*)", lambda m: m.group(1) + dark_css(m.group(2)), html)


_LIGHT_SET = {"#2A1241", "#1B1040", "#5A2A86", "#3B2A63", "#6B5F86", "#4A1F6E"}


def install_dark_styles():
    """from now on every style sheet a program sets is translated to the dark look"""
    from PySide6.QtWidgets import QApplication as _QA, QLabel as _QL, QWidget as _QW
    if getattr(_QW, "_dg_dark", False):
        return
    orig_w = _QW.setStyleSheet
    orig_a = _QA.setStyleSheet
    orig_l = _QL.setText

    def w_set(self, css):
        orig_w(self, dark_css(css))

    def a_set(self, css):
        orig_a(self, THEME_QSS + _close_qss() + _indicator_qss() + dark_css(css or ""))

    def l_set(self, text):
        orig_l(self, dark_html(text) if isinstance(text, str) and "style" in text else text)
    _QW.setStyleSheet = w_set
    _QA.setStyleSheet = a_set
    _QL.setText = l_set
    _QW._dg_dark = True


# ------------------------------------------------------------------------------- horizon animation --
_H_NIGHT, _H_PLUM, _H_WINE, _H_PINK, _H_AMBER = "#1D1548", "#4A1F6E", "#8A2150", "#FF6F8E", "#FFB05A"
CYCLE = 90.0          # seconds for one sunrise + sunset


class Horizon:
    """the Digonto horizon (Studio installer, OS wallpaper): dusk sky, stars, sun over the water"""
    def __init__(self):
        self._sky = None
        self._glow = None

    def _sky_layer(self, w, h):
        if self._sky is None or self._sky.size().width() != w or self._sky.size().height() != h:
            pm = QPixmap(w, h)
            p = QPainter(pm)
            sky = QLinearGradient(0, 0, 0, h)
            sky.setColorAt(0, QColor(_H_NIGHT))
            sky.setColorAt(0.6, QColor(_H_PLUM))
            sky.setColorAt(1, QColor(_H_WINE))
            p.fillRect(0, 0, w, h, sky)
            horizon = h * 0.64
            water = QLinearGradient(0, horizon, 0, h)
            water.setColorAt(0, QColor(110, 30, 90))
            water.setColorAt(1, QColor(_H_NIGHT))
            p.fillRect(QRectF(0, horizon, w, h - horizon), water)
            p.end()
            self._sky = pm
        return self._sky

    def paint(self, p: QPainter, w: int, h: int, t: float):
        """draw one frame; t = seconds since start"""
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._sky_layer(w, h))
        horizon = h * 0.64
        u = h / 800.0
        r = 70 * u
        # the sun: slow ease up and down around the horizon line
        phase = (t % CYCLE) / CYCLE
        lift = 0.5 - 0.5 * math.cos(phase * 2 * math.pi)          # 0 -> 1 -> 0
        ease = lift * lift * (3 - 2 * lift)
        sx = w / 2
        sy = horizon + r - ease * (r + 120 * u)
        gs = int(840 * u)
        if self._glow is None or self._glow.width() != gs:
            self._glow = QPixmap(gs, gs)
            self._glow.fill(Qt.transparent)
            gp = QPainter(self._glow)
            rg = QRadialGradient(QPointF(gs / 2, gs / 2), gs / 2)
            rg.setColorAt(0, QColor(255, 176, 90, 150))
            rg.setColorAt(1, QColor(255, 111, 142, 0))
            gp.fillRect(0, 0, gs, gs, rg)
            gp.end()
        if ease > 0.01:
            p.setOpacity(ease)
            p.drawPixmap(int(sx - gs / 2), int(sy - gs / 2), self._glow)
            p.setOpacity(1)
        p.save()
        p.setClipRect(QRectF(0, 0, w, horizon))
        g = QLinearGradient(0, sy - r, 0, sy + r)
        g.setColorAt(0, QColor(_H_AMBER))
        g.setColorAt(1, QColor(_H_PINK))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(sx, sy), r, r)
        p.restore()
        # stars, brighter while the sun is down
        p.setPen(Qt.NoPen)
        for i in range(70):
            x = ((i * 89) % 400) / 400 * w
            y = ((i * 53) % 97) / 97 * horizon * 0.75 + 6
            a = int((70 + 70 * math.sin(t * 1.6 + i)) * (1.15 - ease))
            p.setBrush(QColor(255, 255, 255, max(0, min(255, a))))
            s = (1.7 if i % 5 == 0 else 1.1) * max(1.0, u)
            p.drawEllipse(QPointF(x, y), s, s)
        # horizon line and moving waves
        p.setPen(QPen(QColor(255, 190, 130, 220), max(1.5, 2 * u)))
        p.drawLine(QPointF(0, horizon), QPointF(w, horizon))
        step = max(16, int(w / 80))
        for k in range(9):
            y = horizon + (10 + k * k * 5.5) * u
            amp = (1.5 + k * 0.7) * u
            pts = QPolygonF([QPointF(x, y + amp * math.sin(x / ((30.0 + k * 6) * u) + t * (0.9 + k * 0.2) + k))
                             for x in range(0, w + step, step)])
            pen = QPen(QColor(255, 160, 120, max(10, 80 - k * 8)), 1)
            pen.setCosmetic(True)            # thin lines take the fast drawing path
            p.setPen(pen)
            p.drawPolyline(pts)
        # reflection of the sun
        vis = max(0.0, min(1.0, (horizon - (sy - r)) / (2 * r)))
        p.setPen(Qt.NoPen)
        for k in range(12):
            rw = (r * 1.6 - k * 8 * u) + 8 * u * math.sin(t * 2.4 + k * 1.7)
            if rw <= 4:
                continue
            a = int((150 - k * 11) * vis)
            p.setBrush(QColor(255, 180, 110, max(0, a)))
            yy = horizon + (6 + k * (7 + k * 0.9)) * u
            p.drawRoundedRect(QRectF(sx - rw / 2 + 4 * u * math.sin(t * 1.6 + k), yy, rw, 3 * u), 1.5, 1.5)


# ------------------------------------------------------------------------------------------- the widget --


class HorizonView(QWidget):
    """the horizon, calm and light on the computer: about 15 frames a second, only while it can be seen,
    the window is in front and the terminal is quiet; a still picture with 'reduce motion'."""

    FPS = 15

    def __init__(self, parent=None, still=False):
        super().__init__(parent)
        self.h = Horizon()
        self.still = still
        self.clock = QElapsedTimer()
        self.clock.start()
        self.t0 = 30.0              # start with the sun a little above the water
        self.paused_at = None
        self.busy_until = 0
        self.timer = QTimer(self, interval=int(1000 / self.FPS), timeout=self._tick)
        self.setMinimumHeight(120)

    def t(self):
        if self.paused_at is not None:
            return self.paused_at
        return self.t0 + self.clock.elapsed() / 1000.0

    def poke_busy(self, ms=1500):
        """the terminal is printing: stand still for a moment"""
        self.busy_until = self.clock.elapsed() + ms

    def _should_run(self):
        w = self.window()
        return (not self.still and not reduce_motion() and self.isVisible() and w is not None and w.isActiveWindow()
                and not w.isMinimized())

    def sync(self):
        """start or stop the timer (call on show/hide/activate changes)"""
        run = self._should_run()
        if run and not self.timer.isActive():
            if self.paused_at is not None:
                self.t0 = self.paused_at - self.clock.elapsed() / 1000.0
                self.paused_at = None
            self.timer.start()
        elif not run and self.timer.isActive():
            self.timer.stop()
            self.paused_at = self.t()
        self.update()

    def _tick(self):
        if self.clock.elapsed() < self.busy_until:
            return
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.sync)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.sync()

    def paintEvent(self, _):
        from PySide6.QtGui import QPainter, QPainterPath
        p = QPainter(self)
        path = QPainterPath()
        path.addRoundedRect(self.rect(), 14, 14)
        p.setClipPath(path)
        self.h.paint(p, self.width(), self.height(), self.t())
        p.end()


# ------------------------------------------------------------------------------- About (every app) --
class AboutWindow(QDialog):
    """the same About window in every Digonto app (600 x 400 glass): on the left the panel of SSH guest mode (the
    big app logo, its name, the horizon animation), on the right the version and the text; the round close button
    in the top-right corner (same gap from the top and the right)"""

    def __init__(self, parent, name, version, html, icon=None):
        super().__init__(parent)
        self.setWindowTitle(_t("About ") + name)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(600, 400)
        self._drag = None
        icon = icon or (parent.windowIcon() if parent is not None else None) or QApplication.windowIcon()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        left = GlassPanel(border="right")
        left.setFixedWidth(210)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(14, 18, 14, 14)
        lv.setSpacing(12)
        logo = QLabel()
        if icon is not None and not icon.isNull():
            pm = icon.pixmap(128, 128)
            pm.setDevicePixelRatio(2)
            logo.setPixmap(pm)
        logo.setAlignment(Qt.AlignCenter)
        lv.addWidget(logo)
        nm = QLabel(name)
        nm.setAlignment(Qt.AlignCenter)
        nm.setStyleSheet(f"/*dg-keep*/ color:{TEXT}; font-weight:700; font-size:14px; background:transparent;")
        lv.addWidget(nm)
        self.hz = HorizonView(left)
        lv.addWidget(self.hz, 1)
        h.addWidget(left)
        right = QVBoxLayout()
        right.setContentsMargins(22, 22, 22, 16)
        right.setSpacing(8)
        title = QLabel(f"<span style='font-size:20px; font-weight:700; color:{TEXT}'>{name}</span>"
                       + (f"<br><span style='color:{MUTED}; font-size:13px'>Version {version}</span>" if version else ""))
        title.setStyleSheet("/*dg-keep*/ background:transparent;")
        right.addWidget(title)
        txt = QTextBrowser()
        txt.setOpenExternalLinks(True)
        txt.setFrameShape(QFrame.NoFrame)
        txt.setStyleSheet(f"/*dg-keep*/ QTextBrowser {{ background:transparent; color:{TEXT}; font-size:13px; border:none; }}")
        txt.document().setDefaultStyleSheet(f"p {{ margin:0 0 8px 0; }} a {{ color:{AMBER}; }} b {{ color:{AMBER_LIGHT}; }}")
        txt.setHtml(html)
        txt.document().setDocumentMargin(0)
        right.addWidget(txt, 1)
        foot = QLabel()                          # the Digonto wordmark of the header logo (Eagle Lake + Ekushey Sharifa)
        foot.setStyleSheet("/*dg-keep*/ background:transparent;")
        banner = QPixmap(banner_path())
        if not banner.isNull():
            word = banner.copy(int(banner.width() * 0.44), 0, int(banner.width() * 0.56), banner.height())
            word = word.scaledToHeight(84, Qt.SmoothTransformation)
            word.setDevicePixelRatio(2)
            foot.setPixmap(word)
        else:
            foot.setText(_t("Digonto · দিগন্ত"))
        right.addWidget(foot)
        h.addLayout(right, 1)
        self.close_btn = Dot("close", "Close")
        self.close_btn.setParent(self)
        self.close_btn.clicked.connect(self.accept)
        g = 12                                       # the round button: 12 px from the top and from the right
        self.close_btn.move(self.width() - g - 7 - 11, g + 7 - 11)   # Dot: 22 px box, 7 px radius in the middle
        self.close_btn.raise_()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        f = getattr(self.parentWidget().window(), "_dg_frame", None) if self.parentWidget() is not None else None
        a = f.alpha() if f is not None else 97
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(QColor(*GLASS_RGB, int(255 * a / 100)))
        p.drawRoundedRect(r, 14, 14)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            h = self.windowHandle()
            if h is not None and h.startSystemMove():
                return
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.accept()
        else:
            super().keyPressEvent(e)


def about_window(parent, name, version, html, icon=None):
    """show the shared About window (modal)"""
    d = AboutWindow(parent, name, version, html, icon)
    d.exec()


def _about_from_old(parent, title, text, icon=None):
    """the old digonto_ui.about_dialog(parent, title, text): find name + version in the old html"""
    import re
    name = QApplication.applicationDisplayName() or title.replace("About ", "")
    version = ""
    m = re.search(r"<h3>(.*?)</h3>", text, re.S) or re.search(r"<b>(.*?)</b>(?: *[0-9][0-9.]*)?(?:<br>)?", text, re.S)
    if m:
        head = re.sub(r"<[^>]+>", "", m.group(0)).strip()
        mv = re.search(r"\bv?([0-9][0-9A-Za-z.\-]*)\s*$", head)
        if mv:
            version = mv.group(1)
        text = text.replace(m.group(0), "", 1)
    text = re.sub(r"^(\s*<br>)+", "", text.strip())
    about_window(parent, name, version, text, icon)


def _patch_panel_block(PB):
    """the side panels (Audio, Images, Vector …): like the prototype's glass sections, small muted titles"""
    if PB is None or getattr(PB, "_dg_patched", False):
        return
    PB._dg_patched = True
    orig_init, orig_hr = PB.__init__, getattr(PB, "_hr", None)

    def look(self):
        self.setStyleSheet("/*dg-keep*/ #pblock{border:none; border-bottom:1px solid rgba(255,255,255,0.08);"
                           " background:transparent;}")
        self.head.setStyleSheet("/*dg-keep*/ #phead{background:transparent;}")
        for lb in self.head.findChildren(QLabel):
            lb.setText(lb.text().upper())
            lb.setStyleSheet("/*dg-keep*/ color:#BBA6CF; font-size:11px; font-weight:700; letter-spacing:1px;"
                             " background:transparent; padding-top:6px;")
        self.arrow.setStyleSheet("/*dg-keep*/ QToolButton{color:#BBA6CF; font-size:14px; border:none; background:transparent;}"
                                 " QToolButton:hover{color:#FFFFFF;}")

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        look(self)
    PB.__init__ = init
    if orig_hr is not None:
        def hr(self, e):
            orig_hr(self, e)
            look(self)
        PB._hr = hr


def patch_ui(ns):
    """digonto_ui.py (any of its versions) -> the new look. ns = the globals() of digonto_ui"""
    from PySide6.QtWidgets import QApplication as _QA, QVBoxLayout as _V, QWidget as _W
    ns["light_palette"] = dark_palette
    ns["THEME_QSS"] = THEME_QSS

    def _banner_pixmap(h=76):                              # the Digonto logo, in the Digonto OS theme colours
        pm = QPixmap(banner_path())
        if pm.isNull():
            return None
        pm = pm.scaledToHeight(h * 2, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(2.0)
        return pm
    ns["_banner_pixmap"] = _banner_pixmap
    ns["GREEN"] = "#FF8FA3"
    if "about_dialog" in ns:
        ns["about_dialog"] = _about_from_old          # the shared About window (400 x 600, horizon)
    _patch_panel_block(ns.get("PanelBlock"))
    old_setup = ns.get("setup_app")

    def apply_dark(app):
        app.setStyle("Fusion")
        app.setPalette(dark_palette())
        install_dark_styles()
        app.setStyleSheet("")
        # a Python filter on the whole program recurses inside the web engine (Browser): not with QtWebEngine
        if "PySide6.QtWebEngineCore" not in sys.modules:
            _install_popups(app)                           # menus, dialogs and drop-downs, set up once each
            old_fix = getattr(app, "_combofix", None)      # the old filter on the whole program: the style does it
            if old_fix is not None:
                app.removeEventFilter(old_fix)
                app._combofix = None
    ns["apply_theme"] = apply_dark

    if old_setup is not None and not getattr(old_setup, "_dg", False):
        import inspect
        try:
            takes_theme = "theme" in inspect.signature(old_setup).parameters
        except (TypeError, ValueError):
            takes_theme = False

        def setup_app(app, name, slug, icon, *a, **k):
            k.pop("theme", None)
            if takes_theme:
                k["theme"] = False
            r = old_setup(app, name, slug, icon, *a[1:] if (a and takes_theme) else a, **k)
            apply_dark(app)
            return r
        setup_app._dg = True
        ns["setup_app"] = setup_app

    # the old dusk header -> our glass title bar (made by wrap_with_header)
    def make_header(title, subtitle, icon, on_about, right_widget=None, slim=True):
        h = _W()
        h._dg = dict(title=title, icon=icon, on_about=on_about, right=right_widget)
        h.setFixedHeight(0)
        keep = ns.get("_keep_help")
        if keep is not None:
            keep(h, title, on_about)
        return h
    ns["make_header"] = make_header
    ns["_header_toggle"] = lambda *a, **k: None

    def wrap_with_header(window, header, body):
        info = getattr(header, "_dg", None) or {}
        central = _W()
        cl = _V(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(header)
        sc = ns["scrolled"](body) if "scrolled" in ns else body
        cl.addWidget(sc, 1)
        window.setCentralWidget(central)            # frames the window (see set_central below)
        fr = getattr(window, "_dg_frame", None)
        if fr is None:
            name = info.get("title") or window.windowTitle() or _QA.applicationDisplayName()
            window._dg_framing = True
            fr = Frame(window, name, info.get("icon"))
            window._dg_framing = False
            if info.get("right") is not None:
                fr.titlebar.extra.addWidget(info["right"])
            window._dg_frame = fr
        return fr
    ns["wrap_with_header"] = wrap_with_header

    # programs that put the header into their own layout: the window gets our frame when the header arrives in it
    from PySide6.QtWidgets import QMainWindow as _MW
    if not getattr(_MW, "_dg_patched", False):
        orig_central = _MW.setCentralWidget

        def set_central(self, w):
            fr0 = getattr(self, "_dg_frame", None)
            if fr0 is not None and not getattr(self, "_dg_framing", False) and w is not None \
                    and getattr(fr0, "_box", None) is not None and w is not fr0._box:
                fr0.set_body(w)                      # a new page under our title bar (the title bar stays)
                return
            orig_central(self, w)
            if getattr(self, "_dg_framing", False) or fr0 is not None or w is None:
                return
            if not self.isWindow():
                return
            hdr = None
            for c in [w] + w.findChildren(_W):
                if getattr(c, "_dg", None) is not None and isinstance(c._dg, dict) and "title" in c._dg:
                    hdr = c
                    break
            if hdr is None:
                return
            self._dg_framing = True
            try:
                fr = Frame(self, hdr._dg.get("title") or self.windowTitle(), hdr._dg.get("icon"))
                if hdr._dg.get("right") is not None:
                    fr.titlebar.extra.addWidget(hdr._dg["right"])
                self._dg_frame = fr
            finally:
                self._dg_framing = False
        _MW.setCentralWidget = set_central
        _MW._dg_patched = True

    # line icons: dark ink -> light (on the dark look)
    old_icon = ns.get("line_icon")
    if old_icon is not None and not getattr(old_icon, "_dg", False):
        def line_icon(kind, size=22, color=TEXT, *a, **k):
            c = color.upper() if isinstance(color, str) else color
            if kind == "settings":
                return QIcon(gear_pixmap(size, TEXT))
            if isinstance(c, str) and c in _LIGHT_SET:
                color = TEXT
            return old_icon(kind, size, color, *a, **k)
        line_icon._dg = True
        ns["line_icon"] = line_icon
    for k in ("INK", "ICON_INK"):
        if k in ns:
            ns[k] = TEXT
    ns["SOFT"] = MUTED
    ns["LINE"] = "#3B2F6B"
    ns["SHELL_QSS"] = f"""
QFrame#dgRail {{ background: transparent; border-right: 1px solid rgba(255,255,255,0.10); }}
QFrame#dgRail QToolButton {{ border: 1px solid transparent; border-radius: 10px; padding: 6px; background: transparent; }}
QFrame#dgRail QToolButton:hover {{ background: rgba(255,255,255,0.08); }}
QFrame#dgRail QToolButton:checked {{ background: rgba({ACCENT_RGB},0.16); border-color: {AMBER}; }}
QWidget#dgStart {{ background: {SOLID}; }}
QWidget#dgStart QLabel {{ background: transparent; }}
QWidget#dgStart[dropping="true"] {{ background: #221A47; border: 2px dashed {AMBER}; border-radius: 16px; }}
QLabel#dgSec {{ color: #BBA6CF; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QPushButton#dgRecent {{ border: none; background: transparent; color: {TEXT}; font-size: 13px; padding: 3px 8px; font-weight: 500; }}
QPushButton#dgRecent:hover {{ color: {AMBER_LIGHT}; text-decoration: underline; }}
QPushButton#dgPrimary {{ border: none; border-radius: 10px; padding: 9px 18px; color: {INK}; font-weight: 700;
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PINK}, stop:1 {SUN}); }}
QPushButton#dgPrimary:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF86A1, stop:1 #FFC273); }}
QPushButton#dgPrimary:disabled {{ background: #5A3A66; color: #B9A6C9; }}
QPushButton#dgPlain {{ background: transparent; border: 1px solid rgba(255,255,255,0.18); border-radius: 10px; padding: 9px 18px;
                       color: {TEXT}; font-weight: 600; }}
QPushButton#dgPlain:hover {{ background: rgba(255,255,255,0.08); }}
"""
    old_rail = ns.get("Rail")
    if old_rail is not None and not getattr(old_rail, "_dg", False):
        def Rail(items, bottom=(), width=58, *a, **k):
            if _QA.applicationName() in ("Digonto Browser",):
                return old_rail(items, bottom, width, *a, **k)
            return TopRail(items, bottom, width, icon_fn=lambda kind, size: ns["line_icon"](kind, size, TEXT))
        Rail._dg = True
        ns["Rail"] = Rail
    ns["_HELP_CSS"] = (f"<style>h3{{color:{AMBER_LIGHT}; margin:14px 0 4px 0; font-size:14px;}} p{{margin:4px 0;}} li{{margin:3px 0;}} "
                       f"td{{padding:3px 10px 3px 0; vertical-align:top;}} td.k{{font-weight:600; color:{AMBER_LIGHT}; "
                       "white-space:nowrap; padding-right:18px;}</style>")
