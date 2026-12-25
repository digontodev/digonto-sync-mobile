"""Digonto USB - make a start-up (boot) USB stick from a Linux image, like Rufus. Linux only for now.

Pick the USB stick, pick the .iso / .img file (Digonto OS, Debian, Ubuntu, Mint, Fedora ...), press START.
The image is copied 1:1 onto the stick (the same way balenaEtcher and `dd` do it) and then read back to check it.
Only USB / removable drives are listed, never the disk the system runs from. Nothing goes online."""
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QProcess, QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QSpinBox,
                               QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

import digonto_ui as ui

try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

APP_NAME = "Digonto USB"
SLUG = "digonto-usb"
VERSION = "1.0.3"
SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var", "/efi", "[SWAP]"}
INK, SOFT, PINK, AMBER = "#2A1241", "#6B5F86", "#FF6F8E", "#FFB05A"

# runs as root through pkexec: unmount the stick, copy the image, flush, then read it back and compare.
# The file and the device come in as $1 and $2 (never pasted into the script).
WRITE_SCRIPT = r'''
set -u
IMG="$1"; DEV="$2"; SIZE="$3"; CHECK="$4"; PERS="${5:-0}"; PLABEL="${6:-persistence}"
case "$DEV" in /dev/sd?|/dev/mmcblk[0-9]|/dev/nvme[0-9]n[0-9]|/dev/vd?) ;; *) echo "@@ERR bad device"; exit 2 ;; esac
for p in $(lsblk -lnpo NAME "$DEV" | tail -n +2) "$DEV"; do umount "$p" 2>/dev/null; done
grep -q "^$DEV" /proc/mounts && { echo "@@ERR still in use"; exit 3; }
echo "@@WRITE"
FLAG=""; [ $((SIZE % 4096)) -eq 0 ] && FLAG="oflag=direct"
dd if="$IMG" of="$DEV" bs=4M iflag=fullblock $FLAG conv=fsync status=progress || { echo "@@ERR write failed"; exit 4; }
sync
blockdev --flushbufs "$DEV" 2>/dev/null
if [ "$CHECK" = 1 ]; then
  echo "@@CHECK"
  echo 3 > /proc/sys/vm/drop_caches 2>/dev/null
  if cmp -n "$SIZE" "$IMG" "$DEV" >/dev/null 2>&1; then echo "@@SAME"; else echo "@@DIFFERENT"; exit 5; fi
fi
partprobe "$DEV" 2>/dev/null
if [ "$PERS" -gt 0 ]; then
  # persistent storage: a Linux partition after the image, where the live system keeps changes
  echo "@@PERSIST"
  START=$(( (SIZE + 1048575) / 1048576 * 2048 + 2048 ))
  if [ "$(dd if="$DEV" bs=512 skip=1 count=1 2>/dev/null | head -c 8)" = "EFI PART" ]; then
    sgdisk -e "$DEV" >/dev/null 2>&1
    sgdisk -n 0:$START:+${PERS}M -t 0:8300 -c 0:"$PLABEL" "$DEV" >/dev/null || { echo "@@ERR persistence"; exit 6; }
  else
    echo "start=$START, size=$((PERS * 2048)), type=83" | sfdisk --append --no-reread --force "$DEV" >/dev/null 2>&1 \
      || { echo "@@ERR persistence"; exit 6; }
  fi
  partprobe "$DEV" 2>/dev/null; command -v udevadm >/dev/null && udevadm settle; sleep 1
  B=$(basename "$DEV"); P=""
  for d in /sys/class/block/$B/$B*; do [ "$(cat "$d/start" 2>/dev/null)" = "$START" ] && P=/dev/$(basename "$d"); done
  [ -b "$P" ] || { echo "@@ERR persistence"; exit 6; }
  C=$(mktemp -d)
  [ "$PLABEL" = persistence ] && echo "/ union" > "$C/persistence.conf"
  mkfs.ext4 -F -q -L "$PLABEL" -d "$C" "$P" || { rm -rf "$C"; echo "@@ERR persistence"; exit 6; }
  rm -rf "$C"
fi
echo "@@DONE"
'''


# runs as root before a job when asked: Rufus' "check device for bad blocks" (writes and reads the whole stick once)
BADBLOCKS_SCRIPT = r'''
BBDEV="@DEV@"
case "$BBDEV" in /dev/sd?|/dev/mmcblk[0-9]|/dev/vd?) ;; *) echo "@@ERR bad device"; exit 2 ;; esac
for p in $(lsblk -lnpo NAME "$BBDEV" | tail -n +2) "$BBDEV"; do umount "$p" 2>/dev/null; done
echo "@@BADBLOCKS"
BBLOG=$(mktemp)
badblocks -wsv -b 4096 -c 64 -t random "$BBDEV" 2>&1 | tr '\b\r' '\n\n' | tee "$BBLOG" | grep --line-buffered "% done"
N=$(grep -o "Pass completed, [0-9]* bad blocks" "$BBLOG" | grep -o "[0-9]*" | head -1)
rm -f "$BBLOG"
[ -n "$N" ] || { echo "@@ERR badblocks failed"; exit 10; }
[ "$N" = 0 ] || { echo "@@ERR bad blocks $N"; exit 10; }
echo "@@BBOK"
'''


# runs as root: a normal (non-start-up) stick again - like Rufus "Non bootable"
FORMAT_SCRIPT = r"""
set -u
DEV="$1"; TABLE="$2"; FS="$3"; LABEL="$4"
case "$DEV" in /dev/sd?|/dev/mmcblk[0-9]|/dev/vd?) ;; *) echo "@@ERR bad device"; exit 2 ;; esac
for p in $(lsblk -lnpo NAME "$DEV" | tail -n +2) "$DEV"; do umount "$p" 2>/dev/null; done
grep -q "^$DEV" /proc/mounts && { echo "@@ERR still in use"; exit 3; }
echo "@@WRITE"
wipefs -a "$DEV" >/dev/null 2>&1
parted -s "$DEV" mklabel "$TABLE" || { echo "@@ERR partition table"; exit 4; }
if [ "$TABLE" = gpt ]; then T=$(echo "$LABEL" | tr -cd "A-Za-z0-9_-"); [ -n "$T" ] || T=data; else T="primary"; fi
case "$FS" in fat32) PT=fat32 ;; ext4) PT=ext4 ;; *) PT=ntfs ;; esac
parted -s -a optimal "$DEV" mkpart $T $PT 1MiB 100% || { echo "@@ERR partition"; exit 4; }
[ "$FS" = exfat ] || [ "$FS" = ntfs ] && [ "$TABLE" = msdos ] && parted -s "$DEV" set 1 msftdata on 2>/dev/null
partprobe "$DEV" 2>/dev/null; udevadm settle 2>/dev/null; sleep 1
P=$(lsblk -lnpo NAME "$DEV" | sed -n 2p)
[ -b "$P" ] || { echo "@@ERR no partition"; exit 4; }
case "$FS" in
  fat32) mkfs.vfat -F 32 -n "$(echo "$LABEL" | cut -c1-11 | tr a-z A-Z)" "$P" ;;
  exfat) mkfs.exfat -n "$(echo "$LABEL" | cut -c1-15)" "$P" ;;
  ntfs)  mkfs.ntfs -f -L "$LABEL" "$P" ;;
  ext4)  mkfs.ext4 -F -L "$(echo "$LABEL" | cut -c1-16)" "$P" ;;
esac || { echo "@@ERR format"; exit 5; }
sync
echo "@@DONE"
"""


# runs as root: a Windows installer stick, the way Rufus / WoeUSB make it for UEFI PCs:
# one FAT32 partition, the ISO's files copied onto it, install.wim over 4 GB split into install.swm parts
WINDOWS_SCRIPT = r"""
set -u -o pipefail
IMG="$1"; DEV="$2"; TABLE="$3"; LABEL="$4"; BIOS="${5:-0}"; UNATTEND="${6:--}"
case "$DEV" in /dev/sd?|/dev/mmcblk[0-9]|/dev/vd?) ;; *) echo "@@ERR bad device"; exit 2 ;; esac
command -v wimlib-imagex >/dev/null || { echo "@@ERR wimtools missing"; exit 6; }
if [ "$BIOS" = 1 ]; then [ -d /usr/lib/grub/i386-pc ] || { echo "@@ERR grub missing"; exit 6; }; fi
for p in $(lsblk -lnpo NAME "$DEV" | tail -n +2) "$DEV"; do umount "$p" 2>/dev/null; done
grep -q "^$DEV" /proc/mounts && { echo "@@ERR still in use"; exit 3; }
W=$(mktemp -d /tmp/digonto-usb.XXXXXX); ISO="$W/iso"; USB="$W/usb"; mkdir -p "$ISO" "$USB"
cleanup() { umount "$USB" 2>/dev/null; umount "$ISO" 2>/dev/null; rmdir "$USB" "$ISO" "$W" 2>/dev/null; }
trap cleanup EXIT
mount -o loop,ro "$IMG" "$ISO" || { echo "@@ERR cannot open image"; exit 4; }
[ -e "$ISO/sources/install.wim" ] || [ -e "$ISO/sources/install.esd" ] || { echo "@@ERR not windows"; exit 7; }
echo "@@WRITE"
wipefs -a "$DEV" >/dev/null 2>&1
parted -s "$DEV" mklabel "$TABLE" || { echo "@@ERR partition table"; exit 4; }
if [ "$TABLE" = gpt ]; then
  parted -s -a optimal "$DEV" mkpart WINSTICK fat32 1MiB 100% && parted -s "$DEV" set 1 msftdata on
else
  parted -s -a optimal "$DEV" mkpart primary fat32 1MiB 100% && parted -s "$DEV" set 1 boot on
fi || { echo "@@ERR partition"; exit 4; }
partprobe "$DEV" 2>/dev/null; command -v udevadm >/dev/null && udevadm settle; sleep 1
P=$(lsblk -lnpo NAME "$DEV" | sed -n 2p)
[ -b "$P" ] || { echo "@@ERR no partition"; exit 4; }
mkfs.vfat -F 32 -n "$(echo "$LABEL" | cut -c1-11 | tr a-z A-Z)" "$P" >/dev/null || { echo "@@ERR format"; exit 5; }
mount "$P" "$USB" || { echo "@@ERR cannot open stick"; exit 5; }
echo "@@COPY"
rsync -r --no-inc-recursive --info=progress2 --exclude=/sources/install.wim "$ISO/" "$USB/" | tr '\r' '\n' || { echo "@@ERR copy failed"; exit 8; }
if [ -e "$ISO/sources/install.wim" ]; then
  if [ "$(stat -c %s "$ISO/sources/install.wim")" -gt 4000000000 ]; then
    echo "@@SPLIT"
    wimlib-imagex split "$ISO/sources/install.wim" "$USB/sources/install.swm" 3800 | tr '\r' '\n' || { echo "@@ERR split failed"; exit 8; }
  else
    cp "$ISO/sources/install.wim" "$USB/sources/install.wim" || { echo "@@ERR copy failed"; exit 8; }
  fi
fi
if [ "$UNATTEND" != "-" ] && [ -f "$UNATTEND" ]; then
  cp "$UNATTEND" "$USB/autounattend.xml" || { echo "@@ERR copy failed"; exit 8; }
fi
if [ "$BIOS" = 1 ]; then
  # old PCs (BIOS): GRUB in the stick's boot sector starts the Windows boot manager (like WoeUSB)
  echo "@@BIOS"
  grub-install --target=i386-pc --boot-directory="$USB/boot" --force --no-floppy "$DEV" >/dev/null 2>&1 \
    || grub-install --target=i386-pc --boot-directory="$USB/boot" --force "$DEV" || { echo "@@ERR bios boot"; exit 9; }
  mkdir -p "$USB/boot/grub"
  printf 'set timeout=0\ninsmod part_msdos\ninsmod fat\ninsmod ntldr\nntldr /bootmgr\nboot\n' > "$USB/boot/grub/grub.cfg"
fi
echo "@@SYNC"
sync
echo "@@DONE"
"""


def unattend_xml(arch="amd64", tpm=True, local=True, privacy=True):
    """autounattend.xml like Rufus writes: Windows 11 on PCs without TPM 2.0 / Secure Boot / 4 GB RAM,
    a local account without internet, and "no" to the data collection questions"""
    ns = 'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State"'
    comp = (f'<component name="{{}}" processorArchitecture="{arch}" publicKeyToken="31bf3856ad364e35" '
            f'language="neutral" versionScope="nonSxS" {ns}>')
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<unattend xmlns="urn:schemas-microsoft-com:unattend">']
    if tpm:
        cmds = [f"reg add HKLM\\SYSTEM\\Setup\\LabConfig /v {k} /t REG_DWORD /d 1 /f"
                for k in ("BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck")]
        out += ['  <settings pass="windowsPE">', "    " + comp.format("Microsoft-Windows-Setup"), "      <RunSynchronous>"]
        for i, c in enumerate(cmds, 1):
            out.append(f'        <RunSynchronousCommand wcm:action="add"><Order>{i}</Order><Path>{c}</Path></RunSynchronousCommand>')
        out += ["      </RunSynchronous>", "    </component>", "  </settings>"]
    if local:
        out += ['  <settings pass="specialize">', "    " + comp.format("Microsoft-Windows-Deployment"), "      <RunSynchronous>",
                '        <RunSynchronousCommand wcm:action="add"><Order>1</Order><Path>reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f</Path></RunSynchronousCommand>',
                "      </RunSynchronous>", "    </component>", "  </settings>"]
    if privacy:
        out += ['  <settings pass="oobeSystem">', "    " + comp.format("Microsoft-Windows-Shell-Setup"),
                "      <OOBE><ProtectYourPC>3</ProtectYourPC></OOBE>", "    </component>", "  </settings>"]
    out.append("</unattend>")
    return "\n".join(out) + "\n"


def _iso_root_names(path, head):
    """names in the ISO 9660 root folder (upper case, no ;1) - enough to see a Windows installer"""
    try:
        rec = head[0x8000 + 156:0x8000 + 156 + 34]
        lba = int.from_bytes(rec[2:6], "little")
        size = min(int.from_bytes(rec[10:14], "little"), 1 << 20)
        with open(path, "rb") as fh:
            fh.seek(lba * 2048)
            data = fh.read(size)
        out, i = set(), 0
        while i < len(data):
            n = data[i]
            if n == 0:
                i = (i // 2048 + 1) * 2048
                continue
            ln = data[i + 32]
            name = data[i + 33:i + 33 + ln].decode("ascii", "replace").upper().split(";")[0].rstrip(".")
            out.add(name)
            i += n
        return out
    except Exception:
        return set()


def image_facts(path):
    """what Rufus shows for an image: name, partition scheme, target system, file system, Windows or not"""
    f = dict(label="", table="", target="", fs="", windows=False, ok=True)
    try:
        with open(path, "rb") as fh:
            head = fh.read(0x8800 + 64)
    except OSError:
        f["ok"] = False
        return f
    mbr = head[510:512] == b"\x55\xaa"
    gpt = head[512:520] == b"EFI PART"
    parts = [head[446 + 16 * i + 4] for i in range(4)] if mbr else []
    iso = head[0x8001:0x8006] == b"CD001"
    if iso:
        f["label"] = head[0x8028:0x8048].decode("ascii", "replace").strip()
        f["fs"] = "ISO 9660"
    bios = mbr and any(head[:440]) and not (len(parts) and parts[0] == 0xEE and not any(head[:440]))
    uefi = gpt or 0xEF in parts or 0xEE in parts
    f["table"] = "GPT + MBR" if gpt and mbr and parts and parts[0] != 0xEE else "GPT" if gpt else "MBR" if mbr else ""
    f["target"] = " + ".join(x for x, y in (("BIOS", bios), ("UEFI", uefi)) if y)
    if iso and not mbr:
        names = _iso_root_names(path, head)
        lab = f["label"].upper()
        if ("SOURCES" in names and ("BOOTMGR" in names or "EFI" in names)) or lab.startswith(("CCCOMA", "CPBA", "CENA", "ESD-ISO")):
            f["windows"] = True
            f["target"] = "UEFI"
    if not iso and not f["fs"]:
        f["fs"] = "disk image"
    return f


def nice_size(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000


def _mounts(node):
    out = [m for m in (node.get("mountpoints") or []) if m]
    for c in node.get("children") or []:
        out += _mounts(c)
    return out


def usb_drives(show_all=False):
    """[(path, label, size)] of USB / removable disks, never one the running system uses"""
    try:
        raw = subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,MODEL,VENDOR,TRAN,RM,HOTPLUG,TYPE,MOUNTPOINTS,LABEL"],
                             capture_output=True, text=True, timeout=10).stdout
        disks = json.loads(raw).get("blockdevices", [])
    except Exception:
        return []
    found = []
    for d in disks:
        if d.get("type") != "disk" or not int(d.get("size") or 0):
            continue
        usb = d.get("tran") == "usb" or str(d.get("rm")) in ("1", "True", "true") or str(d.get("hotplug")) in ("1", "True", "true")
        if not usb and not show_all:
            continue
        if SYSTEM_MOUNTS & set(_mounts(d)):
            continue                       # the disk this computer runs from: never offered
        name = " ".join(x.strip() for x in (d.get("vendor") or "", d.get("model") or "") if x and x.strip()) or _t("USB drive")
        labels = [c.get("label") for c in d.get("children") or [] if c.get("label")]
        size = int(d["size"])
        text = f"{name}  ({nice_size(size)})  {d['path']}"
        if labels:
            text = f"{labels[0]} - " + text
        found.append((d["path"], text, size))
    return found


def looks_bootable(path):
    """a Linux image that starts from USB has the 55 AA boot mark at byte 510 (hybrid ISO / disk image)"""
    try:
        with open(path, "rb") as f:
            f.seek(510)
            return f.read(2) == b"\x55\xaa"
    except OSError:
        return False


class HashJob(QThread):
    done = Signal(str)
    step = Signal(int)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        h = hashlib.sha256()
        total = max(1, os.path.getsize(self.path))
        seen = 0
        with open(self.path, "rb") as f:
            while True:
                b = f.read(8 << 20)
                if not b:
                    break
                h.update(b)
                seen += len(b)
                self.step.emit(int(seen * 100 / total))
        self.done.emit(h.hexdigest())


class Main(QMainWindow):
    def __init__(self, image=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.icon = ui.app_icon(HERE, SLUG)
        self.setWindowIcon(self.icon)
        self.proc = None
        self.hash_job = None
        self.img_size = 0
        self.setAcceptDrops(True)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(26, 20, 26, 20)
        lay.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.drive = QComboBox()
        self.drive.setMinimumWidth(380)
        refresh = QPushButton(_t("Refresh"))
        refresh.clicked.connect(self.load_drives)
        row = QHBoxLayout()
        row.addWidget(self.drive, 1)
        row.addWidget(refresh)
        form.addRow(_t("USB stick"), row)

        self.mode = QComboBox()
        self.mode.addItem(_t("Disk or ISO image (write it to the stick)"), "image")
        self.mode.addItem(_t("Non bootable (format the stick as a normal drive)"), "format")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        form.addRow(_t("Boot selection"), self.mode)

        self.path = QLineEdit()
        self.path.setPlaceholderText(_t("Pick a Linux image (.iso or .img) - or drop it here"))
        self.path.setReadOnly(True)
        pick = QPushButton(_t("Select"))
        pick.clicked.connect(self.pick_image)
        row2 = QHBoxLayout()
        row2.addWidget(self.path, 1)
        row2.addWidget(pick)
        self.img_row = QWidget()
        self.img_row.setLayout(row2)
        row2.setContentsMargins(0, 0, 0, 0)
        form.addRow(_t("Boot image"), self.img_row)
        self._img_label = form.labelForField(self.img_row)

        # what the image brings with it (Rufus shows these; a Linux image decides them itself)
        self.scheme = QComboBox()
        self.scheme.addItem("MBR", "msdos")
        self.scheme.addItem("GPT", "gpt")
        form.addRow(_t("Partition scheme"), self.scheme)
        self.target = QLabel("-")
        form.addRow(_t("Target system"), self.target)
        self.fs = QComboBox()
        for name, key in (("FAT32", "fat32"), ("exFAT", "exfat"), ("NTFS", "ntfs"), ("ext4", "ext4")):
            self.fs.addItem(name, key)
        form.addRow(_t("File system"), self.fs)
        self.pers_box = QWidget()
        pl = QHBoxLayout(self.pers_box)
        pl.setContentsMargins(0, 0, 0, 0)
        self.pers = QSpinBox()
        self.pers.setRange(0, 0)
        self.pers.setSuffix(" GB")
        self.pers.setSpecialValueText(_t("off"))
        self.pers.setToolTip(_t("Space on the stick where the live system keeps your files and settings"))
        pl.addWidget(self.pers)
        self.pers_note = QLabel("")
        self.pers_note.setStyleSheet(f"color:{SOFT}; font-size:11px;")
        self.pers_note.setWordWrap(True)
        pl.addWidget(self.pers_note, 1)
        form.addRow(_t("Persistent storage"), self.pers_box)
        self.win_box = QWidget()
        wl = QVBoxLayout(self.win_box)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(4)
        self.w_tpm = QCheckBox(_t("Remove the need for TPM 2.0, Secure Boot and 4 GB RAM (older PCs)"))
        self.w_local = QCheckBox(_t("Allow a local account (no Microsoft account, no internet needed)"))
        self.w_priv = QCheckBox(_t("Answer the data collection questions with \"no\""))
        for c in (self.w_tpm, self.w_local, self.w_priv):
            c.setChecked(True)
            wl.addWidget(c)
        form.addRow(_t("Windows options"), self.win_box)
        self.label = QLineEdit("DIGONTO")
        self.label.setMaxLength(16)
        form.addRow(_t("Volume label"), self.label)
        self._form = form

        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color:{SOFT}; font-size:12px;")
        form.addRow("", self.info)
        lay.addLayout(form)

        opts = QHBoxLayout()
        self.verify = QCheckBox(_t("Check the stick after writing"))
        self.verify.setChecked(True)
        self.bb = QCheckBox(_t("Check for bad blocks first (slow)"))
        self.bb.setToolTip(_t("Writes and reads the whole stick once to find broken parts - can take a long time"))
        self.show_all = QCheckBox(_t("Also list USB hard drives"))
        self.show_all.toggled.connect(self.load_drives)
        opts.addWidget(self.verify)
        opts.addWidget(self.bb)
        opts.addStretch(1)
        lay.addLayout(opts)
        opts = QHBoxLayout()
        opts.addWidget(self.show_all)
        opts.addStretch(1)
        self.sum_btn = QPushButton(_t("SHA-256"))
        self.sum_btn.setToolTip(_t("Show the image's checksum, to compare with the one on the download page"))
        self.sum_btn.clicked.connect(self.checksum)
        opts.addWidget(self.sum_btn)
        lay.addLayout(opts)

        lay.addStretch(1)
        self.status = QLabel(_t("Ready"))
        self.status.setStyleSheet("font-size:13px; font-weight:600;")
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setStyleSheet(
            "QProgressBar{border:1px solid #8E7FA8; border-radius:8px; height:22px; text-align:center;}"
            f"QProgressBar::chunk{{border-radius:7px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PINK}, stop:1 {AMBER});}}")
        lay.addWidget(self.bar)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.start = QPushButton(_t("START"))
        self.start.setMinimumWidth(130)
        self.start.setStyleSheet(
            f"QPushButton{{border:none; border-radius:10px; padding:10px 22px; color:white; font-weight:700; font-size:14px;"
            f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PINK}, stop:1 {AMBER});}}"
            "QPushButton:disabled{background:#CFC6DB; color:#F6F2FA;}")
        self.start.clicked.connect(self.go)
        self.close_btn = QPushButton(_t("Close"))
        self.close_btn.clicked.connect(self.close)
        btns.addWidget(self.start)
        btns.addWidget(self.close_btn)
        lay.addLayout(btns)

        hd = ui.make_header(APP_NAME, _t("Make a start-up USB stick for Linux"), self.icon, self.about)
        central = QWidget()                     # one page, no scroll bars: the window grows to fit what it shows
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(hd)
        cl.addWidget(body, 1)
        self.setCentralWidget(central)
        self._body = body

        self.load_drives()
        self.watch = QTimer(self)              # sticks plugged in / out show up by themselves
        self.watch.timeout.connect(self._poll)
        self.watch.start(2500)
        self._last = None
        self._mode_changed()
        if image:
            self.set_image(image)

    # ------------------------------------------------------------------ drives
    def _poll(self):
        if self.proc:
            return
        now = [d[0] for d in usb_drives(self.show_all.isChecked())]
        if now != self._last:
            self.load_drives()

    def load_drives(self):
        keep = self.drive.currentData()
        drives = usb_drives(self.show_all.isChecked())
        self._last = [d[0] for d in drives]
        self.drive.clear()
        for path, text, size in drives:
            self.drive.addItem(text, (path, size))
        if not drives:
            self.drive.addItem(_t("No USB stick found - plug one in"), None)
        for i in range(self.drive.count()):
            if self.drive.itemData(i) == keep:
                self.drive.setCurrentIndex(i)
        if hasattr(self, "pers_box"):
            self._pers_update()
        self._update()

    # ------------------------------------------------------------------ image
    def pick_image(self):
        p, _ = QFileDialog.getOpenFileName(self, _t("Pick a Linux image"), os.path.expanduser("~/Downloads"),
                                           _t("Disk images") + " (*.iso *.img *.ISO *.IMG);;" + _t("All files") + " (*)")
        if p:
            self.set_image(p)

    def set_image(self, p):
        if not os.path.isfile(p):
            return
        self.path.setText(p)
        self.img_size = os.path.getsize(p)
        f = image_facts(p)
        self.facts = f
        msg = f"{os.path.basename(p)} - {nice_size(self.img_size)}"
        if f["label"]:
            msg += f"   ({f['label']})"
        if f["windows"]:
            msg += "\n" + _t("Windows image: its files are copied to a FAT32 stick. A big install.wim (over 4 GB) is split automatically.")
        elif not looks_bootable(p):
            msg += "\n" + _t("Note: this image has no USB start-up mark, so it may not start from a stick.")
        self.info.setText(msg)
        self._show_facts()
        self._update()
        self._fit()

    def _show_facts(self):
        f = getattr(self, "facts", None)
        if self.mode.currentData() != "image":
            return
        win = bool(f and f.get("windows"))
        self._pers_update(f)
        self.win_box.setVisible(win)
        lab = self._form.labelForField(self.win_box)
        if lab:
            lab.setVisible(win)
        if win:
            if self.scheme.count() != 2 or self.scheme.itemData(0) != "bios":
                self.scheme.blockSignals(True)
                self.scheme.clear()
                self.scheme.addItem(_t("MBR - old and new PCs (BIOS + UEFI)"), "bios")
                self.scheme.addItem(_t("GPT - new PCs only (UEFI)"), "gpt")
                self.scheme.blockSignals(False)
                if not getattr(self, "_scheme_hooked", False):
                    self.scheme.currentIndexChanged.connect(self._scheme_changed)
                    self._scheme_hooked = True
            self.scheme.setEnabled(True)
            self.fs.clear()
            self.fs.addItem("FAT32", "fat32")
            self._scheme_changed()
            self.verify.setVisible(False)
            return
        self.scheme.setEnabled(False)
        self.verify.setVisible(True)
        # the image is copied as it is: its own partition scheme and file system come with it
        self.scheme.clear()
        self.scheme.addItem(f["table"] or _t("from the image") if f else _t("from the image"), "")
        self.fs.clear()
        self.fs.addItem((f["fs"] + " - " + _t("kept as it is")) if f and f["fs"] else _t("from the image"), "")
        self.target.setText(f["target"] or "-" if f else "-")

    def _pers_update(self, f=None):
        f = f if f is not None else getattr(self, "facts", None)
        linux = bool(f) and not f.get("windows") and self.mode.currentData() == "image" and bool(f.get("table"))
        self.pers_box.setVisible(linux)
        lab = self._form.labelForField(self.pers_box)
        if lab:
            lab.setVisible(linux)
        if not linux:
            self.pers.setValue(0)
            return
        d = self.drive.currentData()
        free = int(((d[1] if d else 0) - self.img_size) / 1e9) - 1
        self.pers.setRange(0, max(0, free))
        name = (f.get("label") or "").lower()
        if "ubuntu" in name or "mint" in name or "pop" in name:
            self.pers_note.setText(_t("Start the stick with the word \"persistent\" added to the start line."))
        elif "digonto" in name:
            self.pers_note.setText(_t("Digonto OS uses it by itself: your files and settings stay on the stick."))
        else:
            self.pers_note.setText(_t("Start the stick with the word \"persistence\" added to the start line."))

    def _scheme_changed(self, *_):
        if self.scheme.currentData() == "bios":
            self.target.setText("BIOS + UEFI")
        elif self.scheme.currentData() == "gpt":
            self.target.setText("UEFI")

    def _fit(self):
        """the window is always big enough for everything in it (no scroll bars, nothing cut off)"""
        QTimer.singleShot(0, self._fit_now)

    def _fit_now(self):
        self.centralWidget().layout().activate()
        hint = self.centralWidget().sizeHint()
        mb = self.menuBar().sizeHint().height() if self.menuBar() and self.menuBar().isVisible() else 0
        w = max(700, hint.width())
        h = hint.height() + mb
        self.setMinimumSize(w, h)
        if self.height() < h or self.width() < w or self.height() > h + 40:
            self.resize(max(self.width(), w), h)

    def _mode_changed(self, *_):
        img = self.mode.currentData() == "image"
        self.img_row.setVisible(img)
        if self._img_label:
            self._img_label.setVisible(img)
        self.info.setVisible(img)
        self.verify.setVisible(img)
        if not img:
            self.pers_box.setVisible(False)
            lab2 = self._form.labelForField(self.pers_box)
            if lab2:
                lab2.setVisible(False)
            self.win_box.setVisible(False)
            lab = self._form.labelForField(self.win_box)
            if lab:
                lab.setVisible(False)
        self.sum_btn.setVisible(img)
        for w in (self.label, self._form.labelForField(self.label)):
            w.setVisible(not img)
        self.scheme.setEnabled(not img)
        self.fs.setEnabled(not img)
        if img:
            self._show_facts()
        else:
            self.scheme.clear()
            self.scheme.addItem(_t("MBR (works everywhere)"), "msdos")
            self.scheme.addItem("GPT", "gpt")
            self.fs.clear()
            for name, key in (("FAT32 " + _t("(all devices, files up to 4 GB)"), "fat32"), ("exFAT " + _t("(big files, Windows / Mac / Linux)"), "exfat"),
                              ("NTFS", "ntfs"), ("ext4 " + _t("(Linux only)"), "ext4")):
                self.fs.addItem(name, key)
            self.fs.setCurrentIndex(1)
            self.target.setText(_t("Normal drive, not for starting a computer"))
        self._update()
        self._fit()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile():
                self.set_image(u.toLocalFile())
                break

    def checksum(self):
        p = self.path.text()
        if not p or self.hash_job:
            return
        self.status.setText(_t("Working out the checksum ..."))
        self.hash_job = HashJob(p)
        self.hash_job.step.connect(self.bar.setValue)
        self.hash_job.done.connect(self._hash_done)
        self.hash_job.start()
        self._update()

    def _hash_done(self, h):
        self.hash_job = None
        self.status.setText(_t("Ready"))
        self.bar.setValue(0)
        self._update()
        box = QMessageBox(self)
        box.setWindowTitle(_t("SHA-256 checksum"))
        box.setText(f"<b>{os.path.basename(self.path.text())}</b><br><br><code>{h}</code>")
        copy = box.addButton(_t("Copy"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is copy:
            QApplication.clipboard().setText(h)

    # ------------------------------------------------------------------ write
    def _update(self):
        busy = bool(self.proc or self.hash_job)
        need_img = self.mode.currentData() == "image"
        ok = bool(self.drive.currentData()) and (bool(self.path.text()) or not need_img) and not busy

        self.start.setEnabled(ok)
        self.drive.setEnabled(not busy)
        self.sum_btn.setEnabled(bool(self.path.text()) and not busy)
        self.close_btn.setEnabled(not self.proc)

    def go(self):
        dev, dsize = self.drive.currentData()
        img = self.path.text()
        if self.mode.currentData() == "format":
            return self._format(dev)
        if getattr(self, "facts", None) and self.facts.get("windows"):
            return self._windows(dev, img, dsize)
        if self.img_size > dsize:
            QMessageBox.warning(self, APP_NAME, _t("This image is bigger than the USB stick. Use a bigger stick."))
            return
        if not shutil_which("pkexec"):
            QMessageBox.warning(self, APP_NAME, _t("pkexec is missing. Install it with: sudo apt install pkexec"))
            return
        text = (_t("Everything on this USB stick will be deleted:") + f"<br><br><b>{self.drive.currentText()}</b><br><br>"
                + _t("Go on?"))
        if ui._styled_question(self, APP_NAME, text) != QMessageBox.StandardButton.Yes:
            return
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self._buf = ""
        self._result = None
        self._phase = "auth"
        self.bar.setValue(0)
        self.status.setText(_t("Asking for your password ..."))
        self._update()
        f = getattr(self, "facts", None) or {}
        pers = self.pers.value() * 1000 if self.pers_box.isVisible() else 0
        nm = (f.get("label") or "").lower()
        plabel = "writable" if ("ubuntu" in nm or "mint" in nm or "pop" in nm) else "persistence"
        self.proc.start("pkexec", ["/bin/bash", "-c", self._with_bb(WRITE_SCRIPT, dev), "digonto-usb", img, dev,
                                   str(self.img_size), "1" if self.verify.isChecked() else "0", str(pers), plabel])

    def _with_bb(self, script, dev):
        """the bad block check in front of the job (same password prompt)"""
        if not self.bb.isChecked() or not re.fullmatch(r"/dev/(sd[a-z]|mmcblk[0-9]|vd[a-z])", dev):
            return script
        return BADBLOCKS_SCRIPT.replace("@DEV@", dev) + "\n" + script

    def _format(self, dev):
        if not shutil_which("pkexec"):
            QMessageBox.warning(self, APP_NAME, _t("pkexec is missing. Install it with: sudo apt install pkexec"))
            return
        text = (_t("Everything on this USB stick will be deleted:") + f"<br><br><b>{self.drive.currentText()}</b><br><br>"
                + f"{self.scheme.currentText()} · {self.fs.currentText()}<br><br>" + _t("Go on?"))
        if ui._styled_question(self, APP_NAME, text) != QMessageBox.StandardButton.Yes:
            return
        label = re.sub(r"[^A-Za-z0-9_ -]", "", self.label.text()).strip() or "DIGONTO"
        self._start_proc(FORMAT_SCRIPT, [dev, self.scheme.currentData(), self.fs.currentData(), label])
        self.bar.setRange(0, 0)

    def _windows(self, dev, img, dsize):
        if self.img_size > dsize:
            QMessageBox.warning(self, APP_NAME, _t("This image is bigger than the USB stick. Use a bigger stick."))
            return
        if not shutil_which("pkexec"):
            QMessageBox.warning(self, APP_NAME, _t("pkexec is missing. Install it with: sudo apt install pkexec"))
            return
        text = (_t("Everything on this USB stick will be deleted:") + f"<br><br><b>{self.drive.currentText()}</b><br><br>"
                + _t("Windows installer") + f" · {self.scheme.currentText()} · FAT32<br><br>" + _t("Go on?"))
        if ui._styled_question(self, APP_NAME, text) != QMessageBox.StandardButton.Yes:
            return
        label = (self.facts.get("label") or "WINSTICK")[:11]
        label = re.sub(r"[^A-Za-z0-9_-]", "", label) or "WINSTICK"
        scheme = self.scheme.currentData() or "bios"
        table, bios = ("msdos", "1") if scheme == "bios" else ("gpt", "0")
        un = "-"
        if self.w_tpm.isChecked() or self.w_local.isChecked() or self.w_priv.isChecked():
            lab = (self.facts.get("label") or "").upper()
            arch = "arm64" if "A64" in lab or "ARM64" in lab else "amd64"
            import tempfile
            fd, un = tempfile.mkstemp(prefix="digonto-usb-", suffix=".xml")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(unattend_xml(arch, self.w_tpm.isChecked(), self.w_local.isChecked(), self.w_priv.isChecked()))
            os.chmod(un, 0o644)
        self._start_proc(WINDOWS_SCRIPT, [img, dev, table, label, bios, un])

    def _start_proc(self, script, args):
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self._buf = ""
        self._result = None
        self._phase = "auth"
        self.bar.setValue(0)
        self.status.setText(_t("Asking for your password ..."))
        self._update()
        dev = next((a for a in args if a.startswith("/dev/")), "")
        self.proc.start("pkexec", ["/bin/bash", "-c", self._with_bb(script, dev), "digonto-usb"] + args)

    def _read(self):
        self._buf += bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        parts = re.split(r"[\r\n]", self._buf)
        self._buf = parts.pop()
        for line in parts:
            line = line.strip()
            if not line:
                continue
            if line == "@@BADBLOCKS":
                self._phase = "bb"
                self.bar.setRange(0, 100)
                self.status.setText(_t("Checking for bad blocks - this takes a while ..."))
                continue
            if line == "@@BBOK":
                self.status.setText(_t("No bad blocks found"))
                continue
            if self._phase == "bb" and "% done" in line:
                m = re.search(r"(\d+(?:\.\d+)?)% done", line)
                if m:
                    v = float(m.group(1)) / 2
                    self.bar.setValue(int(v + (50 if "Reading" in line else 0)))     # write pass, then read pass
                continue
            if line == "@@PERSIST":
                self._phase = "persist"
                self.bar.setRange(0, 0)
                self.status.setText(_t("Making the persistent storage ..."))
                continue
            if line == "@@WRITE":
                self._phase = "write" if self.mode.currentData() == "image" else "format"
                self.status.setText(_t("Writing - do not pull out the stick") if self._phase == "write" else _t("Formatting ..."))
            elif line == "@@COPY":
                self._phase = "copy"
                self.bar.setRange(0, 100)
                self.status.setText(_t("Copying the Windows files ..."))
            elif line == "@@SPLIT":
                self._phase = "split"
                self.bar.setValue(0)
                self.status.setText(_t("Splitting the big install.wim (over 4 GB) ..."))
            elif line == "@@BIOS":
                self._phase = "bios"
                self.bar.setRange(0, 0)
                self.status.setText(_t("Making the stick start on old PCs (BIOS) ..."))
            elif line == "@@SYNC":
                self._phase = "sync"
                self.bar.setRange(0, 0)
                self.status.setText(_t("Finishing - do not pull out the stick ..."))
            elif self._phase in ("copy", "split"):
                m = re.search(r"\((\d+)%\)|\s(\d+)%\s", " " + line + " ")
                if m:
                    self.bar.setValue(int(m.group(1) or m.group(2)))
            elif line == "@@CHECK":
                self._phase = "check"
                self.bar.setRange(0, 0)
                self.status.setText(_t("Checking the stick ..."))
            elif line == "@@DIFFERENT" or line.startswith("@@ERR"):
                self._result = line
            elif line == "@@DONE" and not self._result:
                self._result = line
            elif line.startswith("@@"):
                pass
            elif self._phase == "write":
                m = re.match(r"(\d+) bytes", line)
                if m and self.img_size:
                    done = int(m.group(1))
                    self.bar.setValue(min(100, int(done * 100 / self.img_size)))
                    speed = re.search(r",\s*([\d.,]+\s*[kMG]?B/s)", line)
                    self.status.setText(_t("Writing - do not pull out the stick") + f"   {nice_size(done)} / {nice_size(self.img_size)}"
                                        + (f"   {speed.group(1)}" if speed else ""))

    def _finished(self, code, _status):
        self.bar.setRange(0, 100)
        res = self._result
        self.proc = None
        if code == 0 and res == "@@DONE":
            self.bar.setValue(100)
            self.status.setText(_t("Done - the USB stick is ready"))
            if self.mode.currentData() == "image" and getattr(self, "facts", {}).get("windows"):
                QMessageBox.information(self, APP_NAME, _t("Done. Start the PC from the stick to install Windows."))
            elif self.mode.currentData() == "image":
                QMessageBox.information(self, APP_NAME, _t("Done. You can take out the USB stick and start a computer from it."))
            else:
                QMessageBox.information(self, APP_NAME, _t("Done. The USB stick is a normal drive again."))
        elif code in (126, 127) and self._phase == "auth":
            self.bar.setValue(0)
            self.status.setText(_t("Cancelled"))
        else:
            why = {"@@DIFFERENT": _t("The check found differences - the stick may be faulty. Try another stick."),
                   "@@ERR still in use": _t("The stick is still in use. Close the files and windows that use it and try again."),
                   "@@ERR not windows": _t("This image has no Windows installer files (sources/install.wim)."),
                   "@@ERR wimtools missing": _t("A helper is missing. Install it with: sudo apt install wimtools"),
                   "@@ERR persistence": _t("The persistent storage could not be made. The stick still works without it."),
                   "@@ERR badblocks failed": _t("The bad block check could not run."),
                   "@@ERR grub missing": _t("A helper for old PCs is missing. Install it with: sudo apt install grub-pc-bin"),
                   "@@ERR bios boot": _t("The start-up code for old PCs could not be written. Choose GPT (new PCs only) or try another stick.")}
            msg = why.get(res, _t("Writing failed. Try another USB port or another stick."))
            if res and res.startswith("@@ERR bad blocks"):
                msg = _t("This stick has broken parts") + f" ({res.split()[-1]} " + _t("bad blocks") + "). " + _t("Use another stick.")
            self.status.setText(_t("Failed"))
            QMessageBox.warning(self, APP_NAME, msg)
        self.load_drives()
        self._update()

    def closeEvent(self, e):
        if self.proc:
            e.ignore()
            return
        super().closeEvent(e)

    def about(self):
        QMessageBox.about(self, _t("About") + f" {APP_NAME}",
                          f"<h3>{APP_NAME} {VERSION}</h3><p>" + _t("Makes a start-up USB stick from a Linux image (.iso / .img): Digonto OS, Debian, Ubuntu, Mint, Fedora and more.")
                          + "</p><p>" + _t("Only USB drives are listed, never the disk your system runs from. The stick is checked after writing.")
                          + "</p><p>" + _t("Part of the Digonto family of programs. Nothing goes online.") + "</p>")


def shutil_which(name):
    import shutil
    return shutil.which(name)


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    app = QApplication(sys.argv)
    ui.setup_app(app, APP_NAME, SLUG, ui.app_icon(HERE, SLUG))
    image = next((a for a in sys.argv[1:] if os.path.isfile(a)), None)
    w = Main(image)
    w.show()
    rc = app.exec()
    os._exit(rc)


if __name__ == "__main__":
    main()
