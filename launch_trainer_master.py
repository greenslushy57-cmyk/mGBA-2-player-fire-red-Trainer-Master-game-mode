import os
import sys
import json
import time
import shutil
import subprocess
import struct, random, base64, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

IS_MAC = (sys.platform == "darwin")
IS_WIN = (sys.platform == "win32")
UI_FONT = "Helvetica Neue" if IS_MAC else "Segoe UI"

try:
    if IS_WIN:
        import pygetwindow as gw
    else:
        gw = None
except Exception:
    gw = None


# ---------------- room-code networking (formerly stun_p2p.py) ----------------
STUN_SERVERS = [
    ("stun.l.google.com", 19302),
    ("stun1.l.google.com", 19302),
    ("74.125.250.129", 19302),
]



def get_local_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip, _ = s.getsockname()
        s.close()
        return ip
    except Exception:
        return None


def try_upnp_forward_udp(internal_port, external_port, desc="SoulLinkHub P2P"):
    lan_ip = get_local_lan_ip()
    if not lan_ip:
        return False, "No LAN IP"

    ssdp_req = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        "MAN: \"ssdp:discover\"\r\n"
        "MX: 2\r\n"
        "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n"
    ).encode("utf-8")

    location_url = None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.settimeout(1.5)
    try:
        sock.sendto(ssdp_req, ("239.255.255.250", 1900))
        for _ in range(5):
            data, _ = sock.recvfrom(4096)
            text = data.decode("utf-8", errors="ignore")
            for line in text.splitlines():
                if line.lower().startswith("location:"):
                    _, loc_val = line.split(":", 1)
                    location_url = loc_val.strip()
                    break
            if location_url:
                break
    except Exception:
        pass
    finally:
        sock.close()

    if not location_url:
        return False, "UPnP router not found"

    try:
        xml_bytes = urllib.request.urlopen(location_url, timeout=2.0).read()
        root = ET.fromstring(xml_bytes)
        control_url = None
        service_type = None
        for srv in root.iter():
            if srv.tag.endswith("service"):
                stype = ""
                curl = ""
                for child in srv:
                    if child.tag.endswith("serviceType"):
                        stype = (child.text or "").strip()
                    elif child.tag.endswith("controlURL"):
                        curl = (child.text or "").strip()
                if "WANIPConnection" in stype or "WANPPPConnection" in stype:
                    service_type = stype
                    control_url = urllib.parse.urljoin(location_url, curl)
                    break

        if not control_url or not service_type:
            return False, "UPnP WAN service unavailable"

        soap_body = f"""<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
  <s:Body>
    <u:AddPortMapping xmlns:u="{service_type}">
      <NewRemoteHost></NewRemoteHost>
      <NewExternalPort>{external_port}</NewExternalPort>
      <NewProtocol>UDP</NewProtocol>
      <NewInternalPort>{internal_port}</NewInternalPort>
      <NewInternalClient>{lan_ip}</NewInternalClient>
      <NewEnabled>1</NewEnabled>
      <NewPortMappingDescription>{desc}</NewPortMappingDescription>
      <NewLeaseDuration>0</NewLeaseDuration>
    </u:AddPortMapping>
  </s:Body>
</s:Envelope>""".encode("utf-8")

        req = urllib.request.Request(
            control_url,
            data=soap_body,
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPAction": f'"{service_type}#AddPortMapping"',
            },
        )
        urllib.request.urlopen(req, timeout=2.0).read()
        return True, f"UPnP UDP {external_port} -> {lan_ip}:{internal_port}"
    except Exception as e:
        return False, f"UPnP blocked ({type(e).__name__})"


def discover_public_endpoint(udp_sock):
    old_timeout = udp_sock.gettimeout()
    udp_sock.settimeout(1.5)
    try:
        for host, port in STUN_SERVERS:
            try:
                txn_id = bytes(random.getrandbits(8) for _ in range(12))
                req = struct.pack("!HHI12s", 0x0001, 0, 0x2112A442, txn_id)
                udp_sock.sendto(req, (host, port))
                data, _ = udp_sock.recvfrom(2048)
                if len(data) < 20:
                    continue
                msg_type, msg_len, magic, resp_txn = struct.unpack("!HHI12s", data[:20])
                if msg_type != 0x0101 or resp_txn != txn_id:
                    continue
                idx = 20
                while idx + 4 <= len(data):
                    attr_type, attr_len = struct.unpack("!HH", data[idx:idx + 4])
                    val = data[idx + 4:idx + 4 + attr_len]
                    if attr_type == 0x0020 and len(val) >= 8:
                        _, family, raw_xport, raw_xip = struct.unpack("!BBHI", val[:8])
                        if family == 0x01:
                            xport = raw_xport ^ 0x2112
                            xip = raw_xip ^ 0x2112A442
                            return socket.inet_ntoa(struct.pack("!I", xip)), xport
                    elif attr_type == 0x0001 and len(val) >= 8:
                        _, family, xport = struct.unpack("!BBH", val[:4])
                        if family == 0x01:
                            return socket.inet_ntoa(val[4:8]), xport
                    idx += 4 + ((attr_len + 3) & ~3)
            except Exception:
                continue
    finally:
        udp_sock.settimeout(old_timeout)

    # Fallback: fetch public IP via HTTPS and use local bound UDP port for UPnP mapping
    try:
        pub_ip = urllib.request.urlopen("https://api.ipify.org", timeout=2.5).read().decode("utf-8").strip()
        socket.inet_aton(pub_ip)
        _, local_port = udp_sock.getsockname()
        return pub_ip, local_port
    except Exception:
        return None, None



def encode_room_code(ip, port, lan_ip=None, lan_port=None):
    raw = socket.inet_aton(ip) + struct.pack("!H", int(port))
    if lan_ip and lan_port:      # used instead when both players share a public IP
        raw += socket.inet_aton(lan_ip) + struct.pack("!H", int(lan_port))
    return "SL-" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_room_code(code):
    code = code.strip()
    if ":" in code and not code.upper().startswith("SL-"):
        ip_part, port_part = code.rsplit(":", 1)
        socket.inet_aton(ip_part.strip())
        return ip_part.strip(), int(port_part.strip()), None
    if code.upper().startswith("SL-"):
        code = code[3:]
    pad = "=" * ((4 - len(code) % 4) % 4)
    raw = base64.urlsafe_b64decode(code + pad)
    if len(raw) not in (6, 12):
        raise ValueError("Invalid room code length")
    pairs = [(socket.inet_ntoa(raw[i:i + 4]), struct.unpack("!H", raw[i + 4:i + 6])[0]) for i in range(0, len(raw), 6)]
    ip, port = pairs[0]
    return ip, port, pairs[1] if len(pairs) > 1 else None


class StunUdpPeer:
    def __init__(self, on_message_cb, on_status_cb):
        self.on_message = on_message_cb
        self.on_status = on_status_cb
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.settimeout(0.5)
        _, self.local_port = self.sock.getsockname()

        self.public_ip, self.public_port = discover_public_endpoint(self.sock)
        self.upnp_active = False
        self.upnp_note = ""

        if self.public_ip and self.public_port:
            ok, note = try_upnp_forward_udp(self.local_port, self.public_port)
            self.upnp_active = ok
            self.upnp_note = note
            self.local_code = encode_room_code(self.public_ip, self.public_port, get_local_lan_ip(), self.local_port)
        else:
            self.local_code = ""

        self.peer_addr = None
        self.connected = False
        self.running = True
        self.last_recv = 0.0

        threading.Thread(target=self._recv_loop, daemon=True).start()
        threading.Thread(target=self._punch_loop, daemon=True).start()

    def set_peer_code(self, code):
        ip, port, lan = decode_room_code(code)
        if lan and ip == self.public_ip:      # same router: talk over the local network
            ip, port = lan
        self.peer_addr = (ip, port)
        self.connected = False
        self.last_recv = time.time()
        self.on_status(f"Punching NAT to {ip}:{port}...")

    def send_json(self, obj):
        if not self.peer_addr:
            return
        try:
            payload = json.dumps(obj, separators=(",", ":")).encode("utf-8")
            self.sock.sendto(b"MSG:" + payload, self.peer_addr)
        except Exception:
            pass

    def _punch_loop(self):
        while self.running:
            if self.peer_addr:
                try:
                    self.sock.sendto(b"PUNCH", self.peer_addr)
                except Exception:
                    pass
            if self.connected and (time.time() - self.last_recv > 30.0):
                self.connected = False
                self.on_status("Connection idle — re-punching NAT...")
            time.sleep(0.5)

    def _recv_loop(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(65535)
                if not data:
                    continue
                if self.peer_addr != addr:
                    self.peer_addr = addr
                self.last_recv = time.time()
                if data == b"PUNCH":
                    try:
                        self.sock.sendto(b"PONG", addr)
                    except Exception:
                        pass
                if not self.connected:
                    self.connected = True
                    peer_ip, peer_port = addr
                    self.on_status(f"P2P Connected ({peer_ip}:{peer_port})")
                if data.startswith(b"MSG:"):
                    msg = json.loads(data[4:].decode("utf-8"))
                    self.on_message(msg)
            except socket.timeout:
                continue
            except Exception:
                continue

# ---------------- launcher ----------------
BUNDLE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

LEGACY_MAC_DIR = os.path.expanduser("~/Library/Application Support/TrainerMasterHub")
if getattr(sys, "frozen", False):
    APP_DATA_DIR = os.path.dirname(os.path.abspath(sys.executable))
    if IS_MAC:        # .../Name.app/Contents/MacOS/Name -> the folder the .app sits in
        APP_DATA_DIR = os.path.dirname(os.path.dirname(os.path.dirname(APP_DATA_DIR)))
else:
    APP_DATA_DIR = os.path.dirname(os.path.abspath(__file__))
if IS_MAC and not os.access(APP_DATA_DIR, os.W_OK):      # e.g. a read-only disk image
    APP_DATA_DIR = LEGACY_MAC_DIR

os.makedirs(APP_DATA_DIR, exist_ok=True)
# Where the Lua scripts, games/ folder and sprite packs are looked for: your data folder first, then what is bundled in the app.
ASSET_DIRS = [APP_DATA_DIR] + ([BUNDLE_DIR] if os.path.abspath(BUNDLE_DIR) != os.path.abspath(APP_DATA_DIR) else [])
PROFILES_DIR = os.path.join(APP_DATA_DIR, "profiles")
os.makedirs(PROFILES_DIR, exist_ok=True)
PROFILES_FILE = os.path.join(PROFILES_DIR, "profiles.json")
_old = os.path.join(LEGACY_MAC_DIR, "profiles", "profiles.json")      # runs made by earlier Mac versions
if IS_MAC and not os.path.exists(PROFILES_FILE) and os.path.exists(_old):
    shutil.copy2(_old, PROFILES_FILE)

class WinControl:
    """Window, keyboard and mouse control using only Windows itself; stands in for pygetwindow and pyautogui."""
    FAILSAFE = False
    KEYS = {"alt": 0x12, "ctrl": 0x11, "shift": 0x10, "enter": 0x0D, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.c, self.w, self.u = ctypes, wintypes, ctypes.windll.user32
        self.u.SetProcessDPIAware()

    def getAllWindows(self):
        found = []
        def add(hwnd, _):
            if self.u.IsWindowVisible(hwnd): found.append(Window(self, hwnd))
            return True
        kind = self.c.WINFUNCTYPE(self.w.BOOL, self.w.HWND, self.w.LPARAM)
        self.u.EnumWindows(kind(add), 0)
        return found

    def _key(self, name, up):
        code = self.KEYS.get(name) or ord(name.upper())
        flags = (1 if 0x25 <= code <= 0x28 else 0) | (2 if up else 0)
        self.u.keybd_event(code, self.u.MapVirtualKeyW(code, 0), flags, 0)

    def keyDown(self, name): self._key(name, False)
    def keyUp(self, name): self._key(name, True)

    def press(self, name):
        self.keyDown(name); time.sleep(0.03); self.keyUp(name)

    def hotkey(self, *names):
        for n in names: self.keyDown(n); time.sleep(0.03)
        for n in reversed(names): self.keyUp(n)

    def click(self, x, y):
        self.u.SetCursorPos(int(x), int(y)); time.sleep(0.05)
        self.u.mouse_event(2, 0, 0, 0, 0); self.u.mouse_event(4, 0, 0, 0, 0)


class Window:
    def __init__(self, control, hwnd):
        self.u, self._hWnd = control.u, hwnd
        text = control.c.create_unicode_buffer(256)
        self.u.GetWindowTextW(hwnd, text, 256)
        rect = control.w.RECT()
        self.u.GetWindowRect(hwnd, control.c.byref(rect))
        self.title, self.left, self.top = text.value, rect.left, rect.top
        self.width, self.height = rect.right - rect.left, rect.bottom - rect.top

    def activate(self): self.u.SetForegroundWindow(self._hWnd)
    def close(self): self.u.PostMessageW(self._hWnd, 0x10, 0, 0)

    def place(self, x, y, width=None, height=None):
        self.u.ShowWindow(self._hWnd, 9)                      # un-maximise first
        flags = 4 if width else 5                             # 5 = move only, keep the size
        self.u.SetWindowPos(self._hWnd, 0, int(x), int(y), int(width or 0), int(height or 0), flags)


if IS_WIN:
    gw = sys.modules["pyautogui"] = WinControl()   # your auto-loading code then runs unchanged


def sanitize_filename(name):
    cleaned = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in name.strip())
    return cleaned.strip("_") or "Default_Run"

def resolve_mgba_binary(path):
    if not path:
        return ""
    path = os.path.normpath(path.strip())
    if IS_MAC and path.endswith(".app"):
        inner = os.path.join(path, "Contents", "MacOS", "mGBA")
        if os.path.exists(inner):
            return inner
    return path

def ensure_save_directory(save_path, rom_path):
    """Ensure mGBA gets a directory and migrate a legacy single .sav file."""
    save_path = os.path.abspath(os.path.expanduser(os.path.normpath(save_path)))
    if os.path.isfile(save_path):
        migrated_dir = save_path + "_files"
        os.makedirs(migrated_dir, exist_ok=True)
        rom_stem = os.path.splitext(os.path.basename(rom_path))[0]
        target = os.path.join(migrated_dir, rom_stem + ".sav")
        if not os.path.exists(target):
            shutil.move(save_path, target)
        save_path = migrated_dir
    else:
        os.makedirs(save_path, exist_ok=True)
    return save_path


def backup_saves(folder):
    """Keep one fresh backup per save file; replace the previous backup each launch."""
    backup_dir = os.path.join(folder, "backups")
    save_files = [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if name.lower().endswith(".sav")
        and os.path.isfile(os.path.join(folder, name))
    ]
    if not save_files:
        return

    os.makedirs(backup_dir, exist_ok=True)

    # Remove the old rolling backups first, including timestamped backups made
    # by earlier launcher versions. Non-.sav files in this folder are untouched.
    for name in os.listdir(backup_dir):
        old = os.path.join(backup_dir, name)
        if name.lower().endswith(".sav") and os.path.isfile(old):
            os.remove(old)

    for src in save_files:
        dst = os.path.join(backup_dir, os.path.basename(src))
        tmp = dst + ".tmp"
        try:
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)  # atomic replacement once the copy is complete
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

def load_profiles():
    if os.path.exists(PROFILES_FILE):
        try:
            with open(PROFILES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("mgba_exe", "")
                    data.setdefault("runs", {})
                    return data
        except Exception:
            pass
    return {"mgba_exe": "", "runs": {}}

def save_profiles(data):
    try:
        with open(PROFILES_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

def get_window_dpi_scale(hwnd):
    if not IS_WIN or not hwnd:
        return 1.0
    try:
        import ctypes
        dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
        return (dpi / 96.0) if dpi else 1.0
    except Exception:
        return 1.0

class MacAX:
    """Controls one specific process through the macOS Accessibility API.
    System Events cannot be used to pick the window: both emulators are called mGBA, and it may resolve a
    "unix id" lookup back to the name, which always means the first one."""
    def __init__(self, pid):
        import ctypes as c
        self.c = c
        cf = self.cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ax = self.ax = c.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        P = c.c_void_p
        def sig(fn, res, *args): fn.restype, fn.argtypes = res, list(args)
        sig(cf.CFStringCreateWithCString, P, P, c.c_char_p, c.c_uint32)
        sig(cf.CFStringGetCString, c.c_bool, P, c.c_char_p, c.c_long, c.c_uint32)
        sig(cf.CFStringGetTypeID, c.c_ulong)
        sig(cf.CFGetTypeID, c.c_ulong, P)
        sig(cf.CFArrayGetCount, c.c_long, P)
        sig(cf.CFArrayGetValueAtIndex, P, P, c.c_long)
        sig(cf.CFBooleanGetValue, c.c_bool, P)
        sig(ax.AXIsProcessTrusted, c.c_bool)
        sig(ax.AXUIElementCreateApplication, P, c.c_int32)
        sig(ax.AXUIElementCopyAttributeValue, c.c_int32, P, P, c.POINTER(P))
        sig(ax.AXUIElementSetAttributeValue, c.c_int32, P, P, P)
        sig(ax.AXUIElementPerformAction, c.c_int32, P, P)
        sig(ax.AXUIElementSetMessagingTimeout, c.c_int32, P, c.c_float)
        sig(ax.AXValueCreate, P, c.c_uint32, P)
        if not ax.AXIsProcessTrusted():
            raise RuntimeError("Accessibility access is not allowed for this app")
        # The few CF objects made here are never released; that is negligible for a launcher.
        self.app = ax.AXUIElementCreateApplication(pid)
        ax.AXUIElementSetMessagingTimeout(self.app, 2.0)

    def text(self, value):
        return self.cf.CFStringCreateWithCString(None, value.encode("utf-8"), 0x08000100)

    def get(self, element, name):
        out = self.c.c_void_p()
        err = self.ax.AXUIElementCopyAttributeValue(element, self.text(name), self.c.byref(out))
        return out.value if err == 0 else None

    def items(self, element, name):
        array = self.get(element, name)
        if not array: return []
        return [self.cf.CFArrayGetValueAtIndex(array, i) for i in range(self.cf.CFArrayGetCount(array))]

    def title(self, element):
        value = self.get(element, "AXTitle")
        if not value or self.cf.CFGetTypeID(value) != self.cf.CFStringGetTypeID(): return ""
        buf = self.c.create_string_buffer(1024)
        return buf.value.decode("utf-8") if self.cf.CFStringGetCString(value, buf, 1024, 0x08000100) else ""

    def flag(self, element, name):
        value = self.get(element, name)
        return bool(value) and self.cf.CFBooleanGetValue(value)

    def set_flag(self, element, name, on):
        boolean = self.c.c_void_p.in_dll(self.cf, "kCFBooleanTrue" if on else "kCFBooleanFalse")
        self.ax.AXUIElementSetAttributeValue(element, self.text(name), boolean)

    def set_pair(self, element, name, kind, a, b):
        """kind 1 = a point (position), 2 = a size."""
        pair = (self.c.c_double * 2)(a, b)
        value = self.ax.AXValueCreate(kind, self.c.byref(pair))
        self.ax.AXUIElementSetAttributeValue(element, self.text(name), value)

    def press(self, element):
        err = self.ax.AXUIElementPerformAction(element, self.text("AXPress"))
        if err not in (0, -25204):          # -25204: no reply yet, normal when the press opens a dialog
            raise RuntimeError(f"Could not press a button or menu item (error {err})")

    def wait(self, find, what, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            found = find()
            if found: return found
            time.sleep(0.2)
        raise RuntimeError(f"Timed out waiting for {what}")

    def window(self, scripting=False):
        for w in self.items(self.app, "AXWindows"):
            if (self.title(w) == "Scripting") == scripting: return w
        return None

    def front(self, window):
        def is_front():
            self.set_flag(self.app, "AXFrontmost", True)
            return self.flag(self.app, "AXFrontmost")
        self.wait(is_front, "that mGBA window to come to the front", 5)
        self.ax.AXUIElementPerformAction(window, self.text("AXRaise"))
        time.sleep(0.4)

    def menu(self, menu_name, item_name):
        clean = lambda t: t.replace("\u2026", "").rstrip(". ").lower()
        def find():
            bar = self.get(self.app, "AXMenuBar")
            for top in (self.items(bar, "AXChildren") if bar else []):
                if clean(self.title(top)) != clean(menu_name): continue
                for sub in self.items(top, "AXChildren"):
                    for item in self.items(sub, "AXChildren"):
                        if clean(self.title(item)) == clean(item_name): return item
            return None
        self.press(self.wait(find, f"the menu item {menu_name} > {item_name}"))


def load_lua_mac(lua_script, pid):
    """Loads the script into the mGBA with this process id. Needs Accessibility permission.
    The path is typed, not pasted, and replaces whatever the file dialog had pre-filled (mGBA remembers its last script)."""
    typed = os.path.abspath(lua_script).replace("\\", "\\\\").replace('"', '\\"')
    keys = f'''
    tell application "System Events"
        keystroke "g" using {{command down, shift down}}
        delay 0.6
        keystroke "a" using {{command down}}
        keystroke "{typed}"
        delay 0.4
        keystroke return
        delay 0.7
        keystroke return
    end tell
    '''
    try:
        mg = MacAX(pid)
        mg.front(mg.wait(mg.window, "the mGBA window"))
        mg.menu("Tools", "Scripting...")
        scripting = mg.wait(lambda: mg.window(scripting=True), "the Scripting window")
        mg.front(scripting)
        mg.menu("File", "Load script...")
        time.sleep(0.9)
        if not mg.flag(mg.app, "AXFrontmost"):
            raise RuntimeError("Another window took focus before the path could be typed")
        r = subprocess.run(["osascript", "-e", keys], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "osascript failed")
        time.sleep(0.5)
        scripting = mg.window(scripting=True)
        close = mg.get(scripting, "AXCloseButton") if scripting else None
        if close: mg.press(close)
        return ""
    except Exception as e:
        print("Loading the script failed:", e)
        return str(e) or "unknown error"


def mac_place(pid, x, y, w=None, h=None):
    """Move (and optionally resize) the window of one process once it exists."""
    try:
        mg = MacAX(pid)
        win = mg.wait(mg.window, "a window", 15)
        if mg.flag(win, "AXFullScreen"):
            mg.set_flag(win, "AXFullScreen", False)
            time.sleep(1.3)
        for _ in range(2):                  # again, in case the app restores its own position while opening
            mg.set_pair(win, "AXPosition", 1, x, y)
            if w: mg.set_pair(win, "AXSize", 2, w, h)
            time.sleep(0.4)
    except Exception as e:
        print("Could not place a window:", e)

def get_mgba_down_key():
    if not IS_WIN:
        return "down"
    try:
        import configparser
        cfg_path = os.path.join(os.environ.get("APPDATA", ""), "mGBA", "config.ini")
        if os.path.exists(cfg_path):
            cp = configparser.ConfigParser(strict=False)
            cp.read(cfg_path, encoding="utf-8")
            for sec in ("gba.input.QT_K", "gb.input.QT_K", "input.QT_K"):
                if cp.has_option(sec, "keyDown"):
                    raw = cp.get(sec, "keyDown").strip()
                    if raw.isdigit():
                        code = int(raw)
                        if 32 <= code <= 126:
                            return chr(code).lower()
                        qt_special = {
                            16777234: "left",
                            16777235: "up",
                            16777236: "right",
                            16777237: "down"
                        }
                        if code in qt_special:
                            return qt_special[code]
    except Exception:
        pass
    return "down"

def mark(step, started):
    print(f"  {time.time() - started:5.2f}s  {step}")


def load_lua_into_mgba(win, lua_script):
    started = time.time()
    try:
        import pyautogui
        import ctypes
        import threading
        
        pyautogui.FAILSAFE = False
        user32 = ctypes.windll.user32
        
        # Shared flag to track if automation completed successfully
        completed = [False]

        # Background watchdog thread to force-unblock after 10 seconds if it hangs
        def safety_watchdog():
            time.sleep(10)
            if not completed[0]:
                try:
                    user32.BlockInput(False)
                except Exception:
                    pass

        watchdog_thread = threading.Thread(target=safety_watchdog, daemon=True)
        watchdog_thread.start()

        # Block user input
        user32.BlockInput(True)
        
        try:
            # Keep handling window messages while clip runs: if the launcher owns the clipboard
            # (say, after copying a room code), Windows waits for it to answer.
            clip = subprocess.Popen(["clip"], stdin=subprocess.PIPE)
            clip.stdin.write(lua_script.encode("utf-16le")); clip.stdin.close()
            while clip.poll() is None and time.time() - started < 8:
                tk._default_root.update(); time.sleep(0.01)

            mark("clipboard set", started)
            win.activate()
            mark("game window focused", started)
            time.sleep(0.15)
            pyautogui.hotkey("alt", "t")
            time.sleep(0.12)
            pyautogui.press("s")
            time.sleep(0.1)
            for _ in range(4):
                pyautogui.press("down")
                time.sleep(0.08)
            pyautogui.press("enter")
            mark("menu keys sent", started)
            for _ in range(60):                     # continue as soon as the window exists
                time.sleep(0.05)
                script_wins = [w for w in gw.getAllWindows() if "Scripting" in w.title]
                if script_wins: break
            mark("Scripting window found" if script_wins else "Scripting window NOT found", started)
            time.sleep(0.1)
            print("Scripting window open", time.strftime("%X"))
            if script_wins:
                sw = next(iter(script_wins))
                sw.activate()
                time.sleep(0.25)

                scale = get_window_dpi_scale(getattr(sw, "_hWnd", None))
                pyautogui.click(int(sw.left + round(22 * scale)), int(sw.top + round(42 * scale)))
                time.sleep(0.25)
                pyautogui.click(int(sw.left + round(45 * scale)), int(sw.top + round(68 * scale)))

                dlg = None
                for _ in range(25):
                    time.sleep(0.2)
                    dlg_wins = [w for w in gw.getAllWindows() if "Select script" in w.title or "Load script" in w.title or w.title == "Open"]
                    if dlg_wins:
                        dlg = next(iter(dlg_wins))
                        break

                if dlg:
                    dlg.activate()
                    time.sleep(0.35)
                    pyautogui.click(int(dlg.left + dlg.width * 0.5), int(dlg.top + dlg.height - round(52 * scale)))
                    time.sleep(0.2)

                pyautogui.hotkey("ctrl", "a")
                time.sleep(0.1)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.25)
                pyautogui.press("enter")
                time.sleep(0.5)
                sw.close()
                time.sleep(0.25)
            
            # Mark as completed so the watchdog knows everything went fine
            completed[0] = True
        finally:
            # Always ensure input is unblocked
            user32.BlockInput(False)
            pyautogui.FAILSAFE = True
    except Exception:
        pass

def _window_pid(win):
    """Return the owning process ID for a pygetwindow window (Windows)."""
    if not IS_WIN:
        return None
    try:
        import ctypes
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(
            int(getattr(win, "_hWnd", 0)), ctypes.byref(pid)
        )
        return int(pid.value) or None
    except Exception:
        return None

class LauncherApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Trainer Master Run Manager")
        self.root.geometry("520x510")
        self.bg_main = "#eceff4" if IS_MAC else "#1e1e2e"
        self.bg_card = "#e5e9f0" if IS_MAC else "#181825"
        self.fg_text = "#11111b" if IS_MAC else "#ffffff"
        self.fg_title = "#5e35b1" if IS_MAC else "#cba6f7"
        self.fg_sub = "#b45309" if IS_MAC else "#f9e2af"
        self.root.configure(bg=self.bg_main)

        self.data = load_profiles()
        self.build_ui()
        self.root.after(200, lambda: self.ensure_mgba_path(force=False))

    def build_ui(self):
        hdr = tk.Frame(self.root, bg=self.bg_card, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="POKÉMON TRAINER MASTER LAUNCHER", font=(UI_FONT, 13, "bold"), bg=self.bg_card, fg=self.fg_title).pack()

        emu_row = tk.Frame(hdr, bg=self.bg_card)
        emu_row.pack(pady=(4, 0))
        self.lbl_mgba = tk.Label(emu_row, text="mGBA: Not Configured", font=(UI_FONT, 8), bg=self.bg_card, fg=self.fg_sub)
        self.lbl_mgba.pack(side="left", padx=6)
        tk.Button(
            emu_row, text="Change mGBA",
            command=lambda: self.ensure_mgba_path(force=True),
            bg="#d1d5db" if IS_MAC else "#45475a", fg="#11111b" if IS_MAC else "#ffffff", font=(UI_FONT, 8, "bold"), relief="flat", padx=6
        ).pack(side="left")

        body = tk.Frame(self.root, bg=self.bg_main, padx=18, pady=10)
        body.pack(fill="both", expand=True)

        # --- SECTION 1: LOCAL 2-WINDOW CO-OP ---
        local_card = tk.Frame(body, bg=self.bg_card, padx=12, pady=10)
        local_card.pack(fill="x", pady=(0, 10))

        l_top = tk.Frame(local_card, bg=self.bg_card)
        l_top.pack(fill="x", pady=(0, 4))
        tk.Label(l_top, text="LOCAL 2-WINDOW RUNS", font=(UI_FONT, 9, "bold"), bg=self.bg_card, fg="#a6e3a1" if not IS_MAC else "#15803d").pack(side="left")
        tk.Button(l_top, text="Delete", command=lambda: self.delete_run("local"), bg="#f38ba8", fg="#11111b", font=(UI_FONT, 8, "bold"), relief="flat", padx=8).pack(side="right", padx=(4, 0))
        tk.Button(l_top, text="+ New Local Run", command=self.create_local_run, bg="#89b4fa", fg="#11111b", font=(UI_FONT, 8, "bold"), relief="flat", padx=8).pack(side="right")

        self.local_run_var = tk.StringVar()
        self.local_combo = ttk.Combobox(local_card, textvariable=self.local_run_var, state="readonly", font=(UI_FONT, 10))
        self.local_combo.pack(fill="x", pady=(2, 8))

        tk.Button(
            local_card, text="▶ Launch Local 2-Window Co-Op",
            command=lambda: self.start_selected("local"),
            bg="#a6e3a1", fg="#11111b", font=(UI_FONT, 10, "bold"), relief="flat", pady=7
        ).pack(fill="x")

        # --- SECTION 2: ONLINE P2P CO-OP ---
        online_card = tk.Frame(body, bg=self.bg_card, padx=12, pady=10)
        online_card.pack(fill="x")

        o_top = tk.Frame(online_card, bg=self.bg_card)
        o_top.pack(fill="x", pady=(0, 4))
        tk.Label(o_top, text="ONLINE P2P RUNS (HOST / GUEST)", font=(UI_FONT, 9, "bold"), bg=self.bg_card, fg=self.fg_title).pack(side="left")
        tk.Button(o_top, text="Delete", command=lambda: self.delete_run("online"), bg="#f38ba8", fg="#11111b", font=(UI_FONT, 8, "bold"), relief="flat", padx=8).pack(side="right", padx=(4, 0))
        tk.Button(o_top, text="+ New Online Run", command=self.create_online_run, bg="#89b4fa", fg="#11111b", font=(UI_FONT, 8, "bold"), relief="flat", padx=8).pack(side="right")

        self.online_run_var = tk.StringVar()
        self.online_combo = ttk.Combobox(online_card, textvariable=self.online_run_var, state="readonly", font=(UI_FONT, 10))
        self.online_combo.pack(fill="x", pady=(2, 8))

        net_row = tk.Frame(online_card, bg=self.bg_card)
        net_row.pack(fill="x")
        tk.Button(
            net_row, text="🌐 Host Online (P1)",
            command=lambda: self.start_selected("host"),
            bg="#cba6f7", fg="#11111b", font=(UI_FONT, 10, "bold"), relief="flat", pady=7
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Button(
            net_row, text="🔗 Join Online (P2)",
            command=self.join_online,
            bg="#f9e2af", fg="#11111b", font=(UI_FONT, 10, "bold"), relief="flat", pady=7
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))

        self.refresh_run_list()
        self.update_mgba_label()

    def update_mgba_label(self):
        exe = self.data.get("mgba_exe", "")
        if exe and os.path.exists(exe):
            short = "mGBA.app" if ".app/" in exe else os.path.basename(exe)
            self.lbl_mgba.config(text=f"mGBA: {short} ✓", fg="#15803d" if IS_MAC else "#a6e3a1")
        else:
            self.lbl_mgba.config(text="mGBA: Not Configured", fg=self.fg_sub)

    def ensure_mgba_path(self, force=False):
        exe = resolve_mgba_binary(self.data.get("mgba_exe", ""))
        if not force and exe and os.path.exists(exe):
            self.data["mgba_exe"] = exe
            self.update_mgba_label()
            return True

        if IS_MAC and not force:
            for candidate in ("/Applications/mGBA.app", os.path.expanduser("~/Applications/mGBA.app")):
                auto_resolved = resolve_mgba_binary(candidate)
                if auto_resolved and os.path.exists(auto_resolved):
                    self.data["mgba_exe"] = auto_resolved
                    save_profiles(self.data)
                    self.update_mgba_label()
                    return True

        target_label = "mGBA.app" if IS_MAC else "mGBA.exe"
        if not force:
            messagebox.showinfo(
                "One-Time mGBA Setup",
                f"Please select your {target_label} emulator.\n\nThis will be saved permanently so you won't be asked again."
            )
        if IS_MAC:
            picked = filedialog.askopenfilename(title="Select mGBA.app", initialdir="/Applications")
        else:
            picked = filedialog.askopenfilename(title="Locate mGBA.exe", filetypes=(("mGBA Executable", "mGBA.exe"), ("All Executables", "*.exe")))

        resolved = resolve_mgba_binary(picked)
        if resolved and os.path.exists(resolved):
            self.data["mgba_exe"] = resolved
            save_profiles(self.data)
            self.update_mgba_label()
            return True
        self.update_mgba_label()
        return False

    def refresh_run_list(self):
        runs = self.data.get("runs", {})
        local_names = []
        online_names = []
        for k in sorted(runs.keys()):
            cfg = runs[k]
            rtype = cfg.get("run_type")
            if rtype == "online" or ("online_rom" in cfg and "local_p1_rom" not in cfg):
                online_names.append(k)
            else:
                local_names.append(k)

        self.local_combo["values"] = local_names
        if local_names and self.local_run_var.get() not in local_names:
            self.local_run_var.set(next(iter(local_names)))
        elif not local_names:
            self.local_run_var.set("")

        self.online_combo["values"] = online_names
        if online_names and self.online_run_var.get() not in online_names:
            self.online_run_var.set(next(iter(online_names)))
        elif not online_names:
            self.online_run_var.set("")

    def create_local_run(self):
        if not self.ensure_mgba_path(force=False):
            return
        name = simpledialog.askstring("New Local Run", "Enter a name for this Local 2-Window run:", parent=self.root)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.data.get("runs", {}):
            messagebox.showwarning("Duplicate Name", f"A run named '{name}' already exists.")
            return

        p1_rom = filedialog.askopenfilename(title=f"[{name}] Select Player 1 ROM (Local)", filetypes=(("GB/GBC/GBA ROMs", "*.gb *.gbc *.gba"), ("All Files", "*.*")))
        if not p1_rom:
            return
        p2_rom = filedialog.askopenfilename(title=f"[{name}] Select Player 2 ROM (Local)", filetypes=(("GB/GBC/GBA ROMs", "*.gb *.gbc *.gba"), ("All Files", "*.*")))
        if not p2_rom:
            return

        saves_dir = os.path.join(PROFILES_DIR, "saves")
        os.makedirs(saves_dir, exist_ok=True)
        slug = sanitize_filename(name)

        self.data.setdefault("runs", {})[name] = {
            "run_type": "local",
            "mgba": self.data.get("mgba_exe", ""),
            "local_p1_rom": p1_rom,
            "local_p2_rom": p2_rom,
            "local_p1_save": os.path.join(saves_dir, f"{slug}_P1"),
            "local_p2_save": os.path.join(saves_dir, f"{slug}_P2"),
            "save_file": os.path.join(PROFILES_DIR, f"{slug}.json")
        }
        save_profiles(self.data)
        self.refresh_run_list()
        self.local_run_var.set(name)

    def create_online_run(self):
        if not self.ensure_mgba_path(force=False):
            return
        name = simpledialog.askstring("New Online Run", "Enter a name for this Online P2P run:", parent=self.root)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.data.get("runs", {}):
            messagebox.showwarning("Duplicate Name", f"A run named '{name}' already exists.")
            return

        online_rom = filedialog.askopenfilename(title=f"[{name}] Select YOUR ROM (Online Host)", filetypes=(("GB/GBC/GBA ROMs", "*.gb *.gbc *.gba"), ("All Files", "*.*")))
        if not online_rom:
            return

        saves_dir = os.path.join(PROFILES_DIR, "saves")
        os.makedirs(saves_dir, exist_ok=True)
        slug = sanitize_filename(name)

        self.data.setdefault("runs", {})[name] = {
            "run_type": "online",
            "mgba": self.data.get("mgba_exe", ""),
            "online_rom": online_rom,
                        "online_save": os.path.join(saves_dir, f"{slug}_online"),
            "save_file": os.path.join(PROFILES_DIR, f"{slug}.json")
        }
        save_profiles(self.data)
        self.refresh_run_list()
        self.online_run_var.set(name)
    def delete_run(self, section):
        name = self.local_run_var.get() if section == "local" else self.online_run_var.get()
        if not name or name not in self.data.get("runs", {}):
            return

        if not messagebox.askyesno(
            "Delete Run",
            f"Delete '{name}' and its associated emulator .sav files and project .json file?\n\n"
            "This cannot be undone."
        ):
            return

        cfg = self.data["runs"].get(name, {})
        slug = sanitize_filename(name)
        saves_dir = os.path.join(PROFILES_DIR, "saves")

        # Remove explicitly recorded paths, plus the canonical paths generated
        # by older launcher versions when those fields were absent.
        recorded_save_paths = [
            cfg.get("local_p1_save"),
            cfg.get("local_p2_save"),
            cfg.get("online_save"),
        ]
        candidates = [
            *recorded_save_paths,
            cfg.get("save_file"),
            os.path.join(saves_dir, f"{slug}_P1"),
            os.path.join(saves_dir, f"{slug}_P2"),
            os.path.join(saves_dir, f"{slug}_online"),
            # mGBA may create a regular save file by appending .sav to the
            # configured savegamePath. Remove both the path and that file.
            os.path.join(saves_dir, f"{slug}_P1.sav"),
            os.path.join(saves_dir, f"{slug}_P2.sav"),
            os.path.join(saves_dir, f"{slug}_online.sav"),
            os.path.join(PROFILES_DIR, f"{slug}.json"),
        ]
        # Older profiles may store a save *base path* without the .sav suffix,
        # while mGBA writes the actual battery save beside it as <base>.sav.
        for raw_save_path in recorded_save_paths:
            if raw_save_path:
                raw_save_path = os.path.abspath(os.path.expanduser(os.path.normpath(str(raw_save_path))))
                if not raw_save_path.lower().endswith(".sav"):
                    candidates.append(raw_save_path + ".sav")

        removed = []
        failures = []
        seen = set()
        saves_root = os.path.realpath(saves_dir)
        for raw_path in candidates:
            if not raw_path:
                continue
            fpath = os.path.abspath(os.path.expanduser(os.path.normpath(str(raw_path))))
            if fpath in seen:
                continue
            seen.add(fpath)
            try:
                if os.path.isfile(fpath):
                    os.remove(fpath)
                    removed.append(fpath)
                elif os.path.isdir(fpath):
                    # Recursively remove only a run-owned folder under saves/.
                    real_path = os.path.realpath(fpath)
                    if os.path.commonpath([saves_root, real_path]) == saves_root and real_path != saves_root:
                        shutil.rmtree(real_path)
                        removed.append(real_path)
            except (OSError, ValueError) as exc:
                failures.append(f"{fpath}: {exc}")

        # Remove the run entry only after attempting every associated file.
        self.data["runs"].pop(name, None)
        save_profiles(self.data)
        self.refresh_run_list()

        if section == "local":
            self.local_run_var.set("")
        else:
            self.online_run_var.set("")

        if failures:
            messagebox.showwarning(
                "Run Deleted With File Errors",
                "The run entry was deleted, but some files could not be removed:\n\n"
                + "\n".join(failures)
            )
        else:
            messagebox.showinfo(
                "Run Deleted",
                f"Deleted '{name}' and {len(removed)} associated file(s)."
            )

    def join_online(self):
        """Joining needs no run: Player 1's game tells us which save to use."""
        if self.ensure_mgba_path(force=False):
            launch(self, None, {}, "join")

    def start_selected(self, mode):
        if not self.ensure_mgba_path(force=False):
            return
        name = self.local_run_var.get() if mode == "local" else self.online_run_var.get()
        if not name or name not in self.data.get("runs", {}):
            label = "Local" if mode == "local" else "Online"
            messagebox.showwarning(f"No {label} Run Selected", f"Please select or create a {label} run first.")
            return
        run_cfg = dict(self.data["runs"][name])
        launch(self, name, run_cfg, mode)

import socket, threading, re, uuid

HERE = BUNDLE_DIR
LUA = os.path.join(HERE, "trainer_master_fr.lua")


def find_lua(rom):
    """The script for this ROM: any games/list.lua (yours first, then the ones built into the app) is searched by fingerprint."""
    try:
        with open(rom, "rb") as f: data = f.read(0x1000000)
        h = 0
        for off in range(0, len(data) - 3, 0x1000):
            h = (h * 31 + int.from_bytes(data[off:off + 4], "little")) & 0xFFFFFFFF
    except OSError:
        h = None
    for base in ASSET_DIRS:
        listing = os.path.join(base, "games", "list.lua")
        if h is None or not os.path.isfile(listing): continue
        with open(listing, encoding="utf-8") as f:
            for k, v in re.findall(r'\[(0x\w+)\]="([^"]+)"', f.read()):
                cand = os.path.join(base, "games", v, "trainer_master_fr.lua")
                if int(k, 16) == h and os.path.isfile(cand):
                    print(f"Recognised game '{v}' ({h:08X})"); return cand
    for base in ASSET_DIRS:                                  # unknown ROM: stock script
        for cand in (os.path.join(base, "games", "original", "trainer_master_fr.lua"), os.path.join(base, "trainer_master_fr.lua")):
            if os.path.isfile(cand):
                print(f"ROM {h if h is None else format(h, '08X')} is not in any games list; using {cand}"); return cand
    print("Could not find trainer_master_fr.lua. Looked in:", ", ".join(ASSET_DIRS))
    return LUA


PORT = 8766
HUB = "import sys,tkinter as tk; sys.path.insert(0,sys.argv[1]); import trainer_master_fr as h; h.SAVE=sys.argv[2]; r=tk.Tk(); h.Hub(r); r.mainloop()"


class Tunnel:
    """Carries the mod's connection over the room-code link, resending anything lost."""
    def __init__(self, host):
        self.host, self.conn, self.opened = host, None, False
        self.hello, self.guest_ready = None, False
        self.out, self.seq, self.want, self.status = {}, 0, 0, "Share your code."
        self.lock, self.running = threading.RLock(), True
        self.server = socket.create_server(("127.0.0.1", PORT)) if host else None
        self.peer = StunUdpPeer(self.receive, lambda s: setattr(self, "status", s))
        threading.Thread(target=self.resend, daemon=True).start()
        if host: threading.Thread(target=self.accept, daemon=True).start()

    def put(self, kind, data=""):
        with self.lock:
            self.out[self.seq] = {"s": self.seq, "k": kind, "d": data}
            self.seq += 1

    def resend(self):
        while self.running:
            with self.lock: batch = list(self.out.values())[:32]
            for m in batch: self.peer.send_json(m)
            time.sleep(0.05 if not batch else 0.15)

    def receive(self, m):
        if "a" in m:
            with self.lock:
                for s in [s for s in self.out if s < m["a"]]: del self.out[s]
            return
        if m["s"] == self.want:
            self.want += 1
            if m["k"] == "hello": self.hello = json.loads(m["d"])
            elif m["k"] == "ready": self.guest_ready = True
            elif m["k"] == "open":
                self.drop()
                end = time.time() + 15            # the team picker may still be starting
                while self.running:
                    try: conn = socket.create_connection(("127.0.0.1", PORT), timeout=3)
                    except OSError:
                        if time.time() < end: time.sleep(0.3); continue
                        self.put("close")
                    else: self.attach(conn); self.opened = True
                    break
            elif m["k"] == "close": self.drop()
            elif self.conn:
                try: self.conn.sendall(m["d"].encode("latin-1"))
                except OSError: self.drop()
        self.peer.send_json({"a": self.want})

    def attach(self, conn):
        conn.settimeout(None)
        self.conn = conn
        threading.Thread(target=self.read, args=(conn,), daemon=True).start()

    def accept(self):
        while self.running:
            try: conn = self.server.accept()[0]
            except OSError: return
            if not self.peer.connected: conn.close(); continue
            self.drop(); self.put("open"); self.attach(conn)

    def read(self, conn):
        try:
            while data := conn.recv(1000): self.put("data", data.decode("latin-1"))
        except OSError: pass
        if conn is self.conn: self.drop(); self.put("close")

    def drop(self):
        conn, self.conn = self.conn, None
        if conn: conn.close()

    def close(self):
        self.running = self.peer.running = False
        self.drop()
        if self.server: self.server.close()
        self.peer.sock.close()


def game_windows():
    return {_window_pid(w): w for w in gw.getAllWindows() if "mGBA" in w.title and "Scripting" not in w.title}


def position_windows(pids, want_hub):
    """P1 on the left, the hub in the middle, P2 on the right."""
    started = time.time()
    for _ in range(35):
        time.sleep(0.3)
        found = game_windows()
        hub = next((w for w in gw.getAllWindows() if w.title == "Trainer Master: FireRed"), None)
        if all(pid in found for pid in pids) and (hub or not want_hub): break
    print(f"Game and picker windows found after {time.time() - started:.1f}s")
    games = [found[pid] for pid in pids if pid in found]
    sw, sh = gw.u.GetSystemMetrics(0), gw.u.GetSystemMetrics(1) - 40
    hub_w = hub.width if want_hub and hub else 0              # the hub cannot be resized
    emu_w = max(320, (sw - hub_w) // max(1, len(games)))
    if games: games[0].place(0, 0, emu_w, sh)
    if hub_w: hub.place(emu_w, 0)
    if len(games) > 1: games[1].place(emu_w + hub_w, 0, emu_w, sh)


def release_down(pids):
    """Tap Down in each game so a held Down from loading the script does not keep the player walking."""
    key = get_mgba_down_key()
    found = game_windows()
    for pid in pids:
        w = found.get(pid)
        if not w: continue
        w.activate(); time.sleep(0.15)
        gw.click(w.left + w.width // 2, w.top + w.height // 2)
        time.sleep(0.15)
        gw.keyDown(key); time.sleep(0.06); gw.keyUp(key)


def start_games(app, mgba, games):
    """games: list of (rom, save folder). Loads the script into each window in order, P1 first."""
    extra = ["-C", "fullscreen=0"] if IS_MAC else []
    luas = [find_lua(rom) for rom, _ in games]
    def copy_path(i=0): app.root.clipboard_clear(); app.root.clipboard_append(luas[i])
    if IS_MAC:
        # One window at a time: start it, place it, load its script while it is the front window, then start the next.
        sw, sh = app.root.winfo_screenwidth(), app.root.winfo_screenheight() - 60
        hub_w = 640 if app.hub is not None else 0               # the hub window is about this wide
        emu_w = max(320, (sw - hub_w) // max(1, len(games)))
        if hub_w: mac_place(app.hub.pid, emu_w, 25)
        for i, (rom, save) in enumerate(games):
            p = subprocess.Popen([mgba, "-C", f"savegamePath={save}", "-C", "fullscreen=0", rom])
            mac_place(p.pid, 0 if i == 0 else emu_w + hub_w, 25, emu_w, sh)
            time.sleep(1.0)
            err = load_lua_mac(luas[i], p.pid)
            if err:
                copy_path(i)
                perm = "-1743" in err or "-25211" in err or "assistive" in err.lower() or "not allowed" in err.lower()
                why = ("macOS is blocking this app from controlling mGBA. In System Settings > Privacy & Security, remove this app from "
                       "Accessibility and Automation, add it again and turn both on, then quit and reopen it."
                       if perm else "The automatic load failed.")
                messagebox.showinfo("Load the script", f"{why}\n\nDetails: {err[:300]}\n\nLoad {os.path.basename(luas[i])} by hand in the window for Player {i + 1}. The path is copied.")
            time.sleep(1.0)
        return
    procs = [subprocess.Popen([mgba, "-C", f"savegamePath={save}", rom]) for rom, save in games]
    pids = [p.pid for p in procs]
    position_windows(pids, want_hub=app.hub is not None)
    print("Windows placed", time.strftime("%X"))
    for i, pid in enumerate(pids):
        w = game_windows().get(pid)
        if w:
            load_lua_into_mgba(w, luas[i])
            time.sleep(1.0)
        else:
            copy_path(i)
            messagebox.showinfo("Load the script", "Load trainer_master_fr.lua by hand (path copied).")
    release_down(pids)


def run_hub(save_file):
    import tkinter as tk
    import trainer_master_fr as h          # PyInstaller sees this import and bundles the hub
    h.SAVE = save_file
    r = tk.Tk(); h.Hub(r); r.mainloop()


def start_hub(save_file):
    env = dict(os.environ, TM_ASSETS=APP_DATA_DIR)      # sprite packs live in the data folder, not inside the app
    if getattr(sys, "frozen", False):                  # a built .app/.exe cannot run "python -c", so it starts itself in hub mode
        return subprocess.Popen([sys.executable, "--hub", save_file], env=env)
    return subprocess.Popen([sys.executable, "-c", HUB, HERE, save_file], env=env)


def record_file(cfg, folder):
    """Run records live beside the run's saves, so deleting that run removes them too."""
    record = os.path.join(folder, "run_records.json")
    old = cfg.get("save_file")                         # where earlier versions kept them
    if old and os.path.isfile(old) and not os.path.exists(record):
        shutil.move(old, record)
    return record


def join_run(app, hello):
    """Finds or creates our run for Player 1's game. Returns its games list, or None if cancelled."""
    runs = app.data.setdefault("runs", {})
    host_id = hello["id"]
    name = next((n for n, c in runs.items() if c.get("host_id") == host_id), None)
    if not name:
        old = app.online_run_var.get()           # lets a run made the old way carry on
        if old in runs and not runs[old].get("run_id") and not runs[old].get("host_id") and messagebox.askyesno(
                "Continue a run?", f"First time joining '{hello['name']}'.\n\nContinue your existing run '{old}' with it?\n"
                                   "Choose No to start a new save."):
            name = old
        else:
            name, n = hello["name"], 2
            while name in runs:
                name, n = f"{hello['name']} ({n})", n + 1
    cfg = dict(runs.get(name, {}))
    if not os.path.exists(cfg.get("online_rom", "")):
        cfg["online_rom"] = filedialog.askopenfilename(title=f"[{name}] Select YOUR ROM", filetypes=(("GB/GBC/GBA ROMs", "*.gb *.gbc *.gba"), ("All Files", "*.*")))
        if not cfg["online_rom"]:
            return None
    cfg.setdefault("online_save", os.path.join(PROFILES_DIR, "saves", f"{sanitize_filename(name)}_{sanitize_filename(host_id[:8])}_join"))
    cfg.update(run_type="online", host_id=host_id)
    runs[name] = cfg
    save_profiles(app.data)
    app.refresh_run_list()
    app.online_run_var.set(name)
    folder = ensure_save_directory(cfg["online_save"], cfg["online_rom"])
    backup_saves(folder)
    app.hub = start_hub(record_file(cfg, folder))
    return [(cfg["online_rom"], folder)]


def launch(app, name, cfg, mode):
    stop(app)
    mgba = resolve_mgba_binary(app.data.get("mgba_exe", ""))
    if mode == "join":
        try: app.tunnel = Tunnel(False)
        except OSError as e: return messagebox.showerror("Could not start", str(e))
        return online_window(app, mgba, None)
    if mode == "host":
        if cfg.get("host_id"):
            return messagebox.showerror("Joined run", "This run belongs to another host. Use Join, or select one of your own runs.")
        if not cfg.get("run_id"):                # permanent ID, so the guest recognises this run
            cfg["run_id"] = app.data["runs"][name]["run_id"] = uuid.uuid4().hex
            save_profiles(app.data)
    keys = [("local_p1_rom", "local_p1_save"), ("local_p2_rom", "local_p2_save")] if mode == "local" else [("online_rom", "online_save")]
    games = []
    for rom_key, save_key in keys:
        rom = cfg.get(rom_key, "")
        if not os.path.exists(rom): return messagebox.showerror("ROM missing", rom or "No ROM set for this run.")
        folder = ensure_save_directory(cfg[save_key], rom)
        backup_saves(folder)  # replace the previous backup(s) with the latest save copy
        games.append((rom, folder))
    try:
        if mode == "local": app.hub = start_hub(record_file(cfg, games[0][1]))
        if mode == "local": return start_games(app, mgba, games)
        app.tunnel = Tunnel(True)
        app.tunnel.put("hello", json.dumps({"id": cfg["run_id"], "name": name}))
    except OSError as e:
        stop(app); return messagebox.showerror("Could not start", str(e))
    online_window(app, mgba, games)


def online_window(app, mgba, games):
    t = app.tunnel
    win = app.window = tk.Toplevel(app.root); win.title("Online connection (keep open)")
    tk.Label(win, text="Your room code (send it to your friend):").pack(padx=12, pady=(10, 0))
    mine = tk.Entry(win, width=28, justify="center"); mine.insert(0, t.peer.local_code or "No internet address found"); mine.pack()
    tk.Label(win, text="Friend's room code:").pack(pady=(8, 0))
    theirs = tk.Entry(win, width=28, justify="center"); theirs.pack()
    def connect():
        try: t.peer.set_peer_code(theirs.get())
        except (ValueError, OSError) as e: messagebox.showerror("Bad code", str(e), parent=win)
    tk.Button(win, text="Connect", command=connect).pack(pady=6)
    status = tk.Label(win, width=48); status.pack(pady=(0, 10))
    started, setup = [False], [games]
    def poll():
        if app.tunnel is not t: return
        status["text"] = t.status
        if not t.host and t.hello and setup[0] is None:
            try:
                setup[0] = join_run(app, t.hello)
            except OSError as e:
                messagebox.showerror("Could not start", str(e), parent=win)
            if app.tunnel is not t: return
            if setup[0] is None: return stop(app)
            t.put("ready")
        ready = (t.guest_ready and t.peer.connected) if t.host else t.opened      # P2's game opens only after P1 is in the hub
        if ready and not started[0]:
            started[0] = True; start_games(app, mgba, setup[0])
        elif t.peer.connected and not started[0]: status["text"] = f"Connected. Waiting for Player {2 if t.host else 1}..."
        win.after(300, poll)
    win.protocol("WM_DELETE_WINDOW", lambda: stop(app))
    poll()


def stop(app):
    if app.tunnel: app.tunnel.close()
    if app.hub: app.hub.terminate()
    if app.window: app.window.destroy()
    app.tunnel = app.hub = app.window = None


class App(LauncherApp):
    hub = tunnel = window = None


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--hub":
        run_hub(sys.argv[2]); sys.exit(0)
    import faulthandler                      # records hard crashes, which print no normal Python error
    crash_log = open(os.path.join(APP_DATA_DIR, "crash.log"), "a", encoding="utf-8")
    faulthandler.enable(crash_log)
    root = tk.Tk()
    print("Python", sys.version.split()[0], "Tk", root.tk.call("info", "patchlevel"), file=crash_log, flush=True)
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (stop(app), root.destroy()))
    root.mainloop()
