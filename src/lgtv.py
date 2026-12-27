"""LG webOS TV helpers: discovery (SSDP), Wake-on-LAN and the SSAP control API (port 3001)."""
import json, re, socket, ssl, time, urllib.request
from websockets.sync.client import connect

SSDP_ADDR = ("239.255.255.250", 1900)


def local_ip_towards(ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def _lan_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")):
                ips.add(ip)
    except OSError:
        pass
    return ips or {"0.0.0.0"}


def discover(timeout=3.0):
    """Return a list of dicts {ip, name, model, mac} for LG webOS TVs answering SSDP."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           "MX: 2\r\nST: urn:lge-com:service:webos-second-screen:1\r\n\r\n").encode()
    found = {}
    socks = []
    for ip in _lan_ips():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.bind((ip, 0)); s.settimeout(0.3)
            s.sendto(msg, SSDP_ADDR); s.sendto(msg, SSDP_ADDR)
            socks.append(s)
        except OSError:
            pass
    end = time.time() + timeout
    while time.time() < end and socks:
        for s in socks:
            try:
                data, addr = s.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            if addr[0] in found:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            found[addr[0]] = {"ip": addr[0], "location": m.group(1).decode() if m else None}
    for s in socks:
        s.close()
    tvs = []
    for ip, d in found.items():
        info = describe(ip)
        if info:
            tvs.append(info)
    return tvs


def describe(ip):
    """Read the TV's UPnP description (port varies; the lge 'tv' device carries the MACs)."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           "MX: 1\r\nST: urn:lge:device:tv:1\r\n\r\n").encode()
    loc = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((local_ip_towards(ip), 0)); s.settimeout(0.5)
        s.sendto(msg, SSDP_ADDR)
        end = time.time() + 2
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            if addr[0] == ip:
                m = re.search(rb"(?im)^location:\s*(\S+)", data)
                if m:
                    loc = m.group(1).decode(); break
        s.close()
    except OSError:
        pass
    info = {"ip": ip, "name": "TV LG", "model": "", "mac": ""}
    if loc:
        try:
            x = urllib.request.urlopen(loc, timeout=3).read().decode(errors="replace")
            g = lambda tag: (re.search(rf"<{tag}>([^<]*)</{tag}>", x) or [None, ""])[1]
            info.update(name=g("friendlyName") or "TV LG", model=g("modelName"), mac=g("wifiMac") or g("wiredMac"))
        except OSError:
            pass
    return info


def reachable(ip, port=3001, timeout=1.0):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def wake(mac: str, ip: str = None):
    if not mac:
        return
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    pkt = b"\xff" * 6 + raw * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if ip:
        s.bind((local_ip_towards(ip), 0))
    for dest in ("255.255.255.255",) + ((ip.rsplit(".", 1)[0] + ".255", ip) if ip else ()):
        for port in (9, 7):
            try:
                s.sendto(pkt, (dest, port))
            except OSError:
                pass
    s.close()


# Permissions requested from the TV. Recent LG firmware rejects the old shared signed manifest
# ("blacklisted certificate"), so we register with an unsigned one; the TV then shows a prompt once.
PERMISSIONS = ["LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "CONTROL_AUDIO", "CONTROL_POWER",
               "CONTROL_INPUT_TV", "READ_INSTALLED_APPS", "READ_RUNNING_APPS", "READ_INPUT_DEVICE_LIST",
               "READ_POWER_STATE", "WRITE_NOTIFICATION_TOAST", "READ_APP_STATUS", "READ_CURRENT_CHANNEL"]


class PairingNeeded(Exception):
    """Raised (via callback) when the TV is showing the 'allow connection' prompt."""


class TV:
    def __init__(self, ip, client_key=None, on_prompt=None):
        self.ip, self.client_key, self.on_prompt = ip, client_key, on_prompt
        self.ws = None
        self._id = 0

    def __enter__(self):
        self.open(); return self

    def __exit__(self, *a):
        self.close()

    def open(self, pair_timeout=90):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE           # the TV uses a self-signed certificate (LAN only)
        self.ws = connect(f"wss://{self.ip}:3001", ssl=ctx, open_timeout=6, max_size=None,
                          additional_headers=None)
        reg = {"type": "register", "id": "reg0", "payload": {
            "forcePairing": False, "pairingType": "PROMPT",
            "manifest": {"manifestVersion": 1, "appVersion": "1.1", "permissions": PERMISSIONS}}}
        if self.client_key:
            reg["payload"]["client-key"] = self.client_key
        self.ws.send(json.dumps(reg))
        end = time.time() + pair_timeout
        while time.time() < end:
            try:
                m = json.loads(self.ws.recv(timeout=max(0.1, end - time.time())))
            except TimeoutError:
                break
            if m.get("type") == "response" and m.get("payload", {}).get("pairingType") == "PROMPT":
                if self.on_prompt:
                    self.on_prompt()
            elif m.get("type") == "registered":
                self.client_key = m["payload"]["client-key"]
                return self.client_key
            elif m.get("type") == "error":
                raise RuntimeError(f"A TV recusou a ligação: {m.get('error')}")
        raise TimeoutError("O pedido não foi aceite na TV a tempo.")

    def close(self):
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None

    def request(self, uri, payload=None, timeout=8):
        self._id += 1
        rid = f"r{self._id}"
        self.ws.send(json.dumps({"type": "request", "id": rid, "uri": uri, "payload": payload or {}}))
        end = time.time() + timeout
        while time.time() < end:
            m = json.loads(self.ws.recv(timeout=max(0.1, end - time.time())))
            if m.get("id") == rid:
                if m.get("type") == "error":
                    raise RuntimeError(m.get("error"))
                return m.get("payload", {})
        raise TimeoutError(uri)

    # convenience
    def foreground_app(self):
        return self.request("ssap://com.webos.applicationManager/getForegroundAppInfo").get("appId")

    def open_url(self, url):
        return self.request("ssap://system.launcher/open", {"target": url})

    def launch(self, app_id, params=None):
        p = {"id": app_id}
        if params:
            p["params"] = params
        return self.request("ssap://system.launcher/launch", p)

    def close_app(self, app_id):
        return self.request("ssap://system.launcher/close", {"id": app_id})

    def toast(self, text):
        return self.request("ssap://system.notifications/createToast", {"message": text})
