"""Digonto setup window for one program on Windows (the same look as Digonto Suite's first window).

The setup .exe unpacks the program to a temporary folder and starts it with  --setup :
a 600 x 400 window with the Digonto horizon, the program's icon, "Double-click to install" and READ ME FIRST.
Double-click: the program is copied to  %LOCALAPPDATA%\\Programs\\Digonto\\<name>  (no admin rights), it gets a
Start menu entry, a desktop shortcut, its file types and an entry in Settings > Apps (Uninstall), then it opens.
--uninstall (from Settings > Apps) removes all of that again.
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

NIGHT, PLUM, WINE = "#1D1548", "#4A1F6E", "#8A2150"
PINK, AMBER = "#FF6F8E", "#FFB05A"
W, H = 600, 400
PUBLISHER = "Digonto"
HOMEPAGE = "https://digonto.dev"


def bundle_dir():
    """the folder with the program file (PyInstaller one-folder build)"""
    return os.path.dirname(os.path.abspath(sys.executable))


def app_conf(base, slug):
    with open(os.path.join(base, "apps", slug, "digonto-app.json"), encoding="utf-8") as f:
        return json.load(f)


def target_dir(name):
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "Digonto", name)


def start_menu():
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Digonto")


def desktop():
    return os.path.join(os.path.expanduser("~"), "Desktop")


def quiet(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return None


def shortcut(lnk, exe, icon, workdir):
    q = lambda s: s.replace("'", "''")                       # noqa: E731
    quiet(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
           f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}');$s.TargetPath='{q(exe)}';"
           f"$s.WorkingDirectory='{q(workdir)}';$s.IconLocation='{q(icon)},0';$s.Save()"])


def del_key(root, path):
    import winreg
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                del_key(root, path + "\\" + sub)
        winreg.DeleteKey(root, path)
    except OSError:
        pass


def folder_kb(path):
    total = 0
    for dp, _d, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return max(1, total // 1024)


def install(base, slug, conf):
    """copy the program and register it; returns the installed program file"""
    import winreg
    name = conf["name"]
    exe_name = os.path.basename(sys.executable)
    dest = target_dir(name)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=False)            # an older version: replaced (fails if it is still open)
    shutil.copytree(bundle_dir(), dest)
    exe = os.path.join(dest, exe_name)
    ico = os.path.join(dest, "_internal", "apps", slug, "assets", f"{slug}.ico")
    if not os.path.isfile(ico):
        ico = exe
    os.makedirs(start_menu(), exist_ok=True)
    shortcut(os.path.join(start_menu(), name + ".lnk"), exe, ico, dest)
    shortcut(os.path.join(desktop(), name + ".lnk"), exe, ico, dest)
    for e in conf.get("extensions", []):
        prog = f"Digonto.{slug}{e}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{e}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, prog)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, name + " file")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, ico)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}" "%1"')
    key = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\Digonto-{slug}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
        for n, v in (("DisplayName", name), ("DisplayVersion", conf.get("version", "")), ("Publisher", PUBLISHER),
                     ("URLInfoAbout", HOMEPAGE), ("DisplayIcon", ico), ("InstallLocation", dest),
                     ("UninstallString", f'"{exe}" --uninstall')):
            winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, folder_kb(dest))
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)   # file icons refreshed
    except Exception:                                                     # noqa: BLE001
        pass
    return exe


def uninstall(base, slug):
    """Settings > Apps > Uninstall: ask, remove shortcuts, file types and the entry, then the folder"""
    import winreg
    conf = app_conf(base, slug)
    name = conf["name"]
    app = QApplication.instance() or QApplication(sys.argv)
    ico = os.path.join(base, "apps", slug, "assets", f"{slug}-256.png")
    if os.path.isfile(ico):
        app.setWindowIcon(QIcon(ico))
    if QMessageBox.question(None, f"Uninstall {name}", f"Remove {name} from this computer?\n\n"
                            "Your own files stay where they are.") != QMessageBox.Yes:
        return 1
    for lnk in (os.path.join(start_menu(), name + ".lnk"), os.path.join(desktop(), name + ".lnk")):
        try:
            os.remove(lnk)
        except OSError:
            pass
    for e in conf.get("extensions", []):
        prog = f"Digonto.{slug}{e}"
        del_key(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{e}", 0, winreg.KEY_ALL_ACCESS) as k:
                if winreg.QueryValueEx(k, "")[0] == prog:
                    winreg.DeleteValue(k, "")
        except OSError:
            pass
    del_key(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\Digonto-{slug}")
    dest = bundle_dir()
    # the folder is in use while this runs: a small hidden command removes it a moment after we close
    subprocess.Popen(f'cmd /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{dest}"', shell=True,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=tempfile.gettempdir())
    QMessageBox.information(None, f"Uninstall {name}", f"{name} was removed.")
    return 0


def paint_horizon(p, w, h, t=1.0):
    """the same horizon as Digonto Suite's first window and the Mac disk"""
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    sky = QLinearGradient(0, 0, 0, h)
    sky.setColorAt(0, QColor(NIGHT))
    sky.setColorAt(0.6, QColor(PLUM))
    sky.setColorAt(1, QColor(WINE))
    p.fillRect(QRectF(0, 0, w, h), sky)
    horizon = h * 0.76
    sx, sy, r = w / 2, horizon + 6, 58 * h / 400
    glow = QRadialGradient(QPointF(sx, sy), w * 0.55)
    glow.setColorAt(0, QColor(255, 176, 90, 120))
    glow.setColorAt(0.5, QColor(255, 111, 142, 40))
    glow.setColorAt(1, QColor(255, 111, 142, 0))
    p.fillRect(QRectF(0, 0, w, h), glow)
    p.setPen(Qt.NoPen)
    for i in range(46):
        x = ((i * 89) % 600) / 600 * w
        y = ((i * 53) % 97) / 97 * horizon * 0.8 + 6
        a = int(70 + 60 * math.sin(t * 2.0 + i))
        p.setBrush(QColor(255, 255, 255, max(0, a)))
        d = 1.7 if i % 5 == 0 else 1.1
        p.drawEllipse(QPointF(x, y), d, d)
    p.save()
    p.setClipRect(QRectF(0, 0, w, horizon))
    g = QLinearGradient(0, sy - r, 0, sy + r)
    g.setColorAt(0, QColor(AMBER))
    g.setColorAt(1, QColor(PINK))
    p.setBrush(g)
    p.setOpacity(0.55)
    p.drawEllipse(QPointF(sx, sy + r * 0.35), r * 1.25, r * 1.25)
    p.setOpacity(1.0)
    p.restore()
    water = QLinearGradient(0, horizon, 0, h)
    water.setColorAt(0, QColor(110, 30, 90))
    water.setColorAt(1, QColor(NIGHT))
    p.fillRect(QRectF(0, horizon, w, h - horizon), water)
    p.setPen(QPen(QColor(255, 190, 130, 220), 1.6))
    p.drawLine(QPointF(0, horizon), QPointF(w, horizon))
    for k in range(6):
        y = horizon + 8 + k * k * 3.2
        path = QPainterPath()
        path.moveTo(0, y)
        for x in range(0, int(w) + 10, 10):
            path.lineTo(x, y + (1.3 + k * 0.5) * math.sin(x / (34.0 + k * 7) + t * (1.2 + k * 0.3) + k))
        p.setPen(QPen(QColor(255, 150, 120, max(8, 46 - k * 7)), 1.0))
        p.drawPath(path)
    p.setPen(Qt.NoPen)
    for k in range(8):
        rw = (r * 1.7 - k * 9) + 5 * math.sin(t * 3 + k * 1.7)
        if rw > 4:
            p.setBrush(QColor(255, 180, 110, max(0, 130 - k * 15)))
            p.drawRoundedRect(QRectF(sx - rw / 2, horizon + 5 + k * (5 + k * 0.7), rw, 2.4), 1.2, 1.2)


README = """{name} {version}

Double-click the {name} icon in the setup window to install.
It goes into your own user folder (no administrator password needed),
with a Start menu entry and a shortcut on the desktop.

To remove it later: Settings > Apps > Installed apps > {name} > Uninstall.

Windows may say that it protected your PC (the program is not signed yet):
click "More info", then "Run anyway". This is needed only once.

Free and open source - {home}
"""


class SetupWindow(QWidget):
    done = Signal(str, str)                       # program file, error

    def __init__(self, base, slug):
        super().__init__()
        self.base, self.slug = base, slug
        self.conf = app_conf(base, slug)
        self.setWindowTitle(f"{self.conf['name']} Setup")
        self.setFixedSize(W, H)
        icon = os.path.join(base, "apps", slug, "assets", f"{slug}-256.png")
        self.icon = QPixmap(icon)
        if os.path.isfile(icon):
            self.setWindowIcon(QIcon(icon))
        self.t, self.hover, self.hover_doc = 0.0, False, False
        self.state = "ready"                     # ready / busy / failed
        self.message = ""
        self.setMouseTracking(True)
        self.timer = QTimer(self, interval=40, timeout=self._tick)
        self.timer.start()
        self.done.connect(self._finished)

    def _tick(self):
        self.t += 0.04
        self.update()

    def icon_rect(self):
        s = 120
        return QRectF((W - s) / 2, 65, s, s)

    def readme_rect(self):
        return QRectF(W - 118, H - 92, 104, 80)

    def paint_doc(self, p, r, hover):
        if hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(r.adjusted(-4, -4, 4, 4), 10, 10)
        w, h = 30, 38
        x, y = r.center().x() - w / 2, r.top() + 4
        page = QPainterPath()
        page.moveTo(x, y)
        page.lineTo(x + w - 9, y)
        page.lineTo(x + w, y + 9)
        page.lineTo(x + w, y + h)
        page.lineTo(x, y + h)
        page.closeSubpath()
        p.setPen(QPen(QColor(200, 190, 220), 1))
        p.setBrush(QColor(250, 248, 252))
        p.drawPath(page)
        p.setPen(QPen(QColor(170, 160, 195), 1.2))
        for i in range(4):
            p.drawLine(QPointF(x + 6, y + 14 + i * 5), QPointF(x + w - 6 - (i == 3) * 8, y + 14 + i * 5))
        f = QFont()
        f.setPointSizeF(9)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(r.left() - 10, y + h + 4, r.width() + 20, 18), Qt.AlignCenter, "READ ME FIRST.txt")

    def paintEvent(self, _):
        p = QPainter(self)
        paint_horizon(p, W, H, self.t)
        r = self.icon_rect()
        if self.hover and self.state == "ready":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 38))
            p.drawRoundedRect(r.adjusted(-10, -10, 10, 10), 22, 22)
        if not self.icon.isNull():
            p.drawPixmap(r, self.icon, QRectF(self.icon.rect()))
        f = QFont()
        f.setPointSizeF(10)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(0, r.bottom() + 8, W, 18), Qt.AlignCenter, f"Install {self.conf['name']}")
        big = QFont()
        big.setPointSizeF(15)
        big.setWeight(QFont.DemiBold)
        p.setFont(big)
        text = {"ready": "Double-click to install", "busy": "Installing" + "." * (1 + int(self.t * 2) % 3),
                "failed": "Not installed"}[self.state]
        p.drawText(QRectF(0, H * 0.565, W, H * 0.08), Qt.AlignCenter, text)
        if self.message:
            f.setPointSizeF(9.5)
            p.setFont(f)
            p.drawText(QRectF(40, H * 0.65, W - 80, 40), Qt.AlignCenter | Qt.TextWordWrap, self.message)
        self.paint_doc(p, self.readme_rect(), self.hover_doc)
        p.end()

    def mouseMoveEvent(self, e):
        h = self.icon_rect().adjusted(-10, -10, 10, 10).contains(e.position())
        d = self.readme_rect().contains(e.position())
        if (h, d) != (self.hover, self.hover_doc):
            self.hover, self.hover_doc = h, d
            self.setCursor(Qt.PointingHandCursor if ((h and self.state != "busy") or d) else Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, e):
        if self.icon_rect().adjusted(-10, -10, 10, 10).contains(e.position()):
            self.start()
        elif self.readme_rect().contains(e.position()):
            path = os.path.join(tempfile.gettempdir(), f"{self.conf['name']} - READ ME FIRST.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(README.format(name=self.conf["name"], version=self.conf.get("version", ""), home=HOMEPAGE))
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.start()
        super().keyPressEvent(e)

    def start(self):
        if self.state == "busy":
            return
        self.state, self.message = "busy", ""

        def work():
            try:
                self.done.emit(install(self.base, self.slug, self.conf), "")
            except PermissionError:
                self.done.emit("", f"{self.conf['name']} is open. Close it and double-click again.")
            except Exception as ex:                          # noqa: BLE001
                self.done.emit("", str(ex))
        threading.Thread(target=work, daemon=True).start()

    def _finished(self, exe, err):
        if err:
            self.state, self.message = "failed", err
            return
        subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        QApplication.quit()


def run(base, slug):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    win = SetupWindow(base, slug)
    win.show()
    return app.exec()

