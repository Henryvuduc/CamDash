"""Kiểm tra camera qua đầu ghi Dahua (NVR) bằng HTTP API của đầu ghi, không phụ thuộc Milestone.
Cấu hình: biến môi trường NVR_HOSTS="ip[:cổng]|tài_khoản|mật_khẩu;ip2|tk|mk" (tài khoản chỉ cần quyền xem).
- LogicDeviceManager.cgi?action=getCameraState&channel=All : trạng thái kết nối từng kênh
- configManager.cgi?action=getConfig&name=RemoteDevice      : IP của camera gắn vào kênh
Kết quả chỉ dùng làm bằng chứng; kênh nào không đọc được thì giữ cách đánh giá cũ."""
import os, re, time, socket, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

EVERY = 15


def parse_hosts(s=None):
    out = []
    for part in (s if s is not None else os.getenv("NVR_HOSTS", "")).split(";"):
        p = part.strip().split("|")
        if len(p) >= 3 and p[0].strip():
            hp = p[0].strip()
            host, port = (hp.rsplit(":", 1) + ["80"])[:2] if ":" in hp else (hp, "80")
            out.append({"host": host, "port": int(port) if str(port).isdigit() else 80, "user": p[1], "pw": "|".join(p[2:])})
    return out


def kv(text):
    """'a[0].b=c' dạng Dahua -> {0: {'b': 'c'}} theo chỉ số trong ngoặc đầu tiên."""
    d = {}
    for ln in text.splitlines():
        m = re.match(r"^(?:table\.)?\w+\[(\d+)\]\.(.+?)=(.*)$", ln.strip())
        if m:
            d.setdefault(int(m.group(1)), {})[m.group(2)] = m.group(3).strip()
    return d


def state_of(row):
    """True = đang kết nối, False = mất, None = không hiểu."""
    for k, v in row.items():
        if re.search(r"state|status", k, re.I):
            low = v.lower()
            if "disconnect" in low or "unconnect" in low or "fail" in low or "offline" in low or low in ("no", "false", "0", "error"):
                return False
            if low.startswith("connect") and "ing" not in low or low in ("yes", "true", "1", "online"):
                return True
            if "connecting" in low:
                return False
    return None


class Nvr:
    def __init__(self):
        self.cfg = parse_hosts()
        self.data = {}   # host -> {"at", "ok", "err", "states": {ch: bool|None}, "raw": {ch: row}, "ips": {ch: ip}, "reach": {ch: bool|None}}
        self.misses = {}  # (host, ch) -> số lần liên tiếp báo mất
        self.on = bool(self.cfg)

    def _get(self, h, path, timeout=6):
        base = f"http://{h['host']}:{h['port']}"
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, base, h["user"], h["pw"])
        op = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr), urllib.request.HTTPBasicAuthHandler(mgr))
        with op.open(base + path, timeout=timeout) as r:
            return r.read().decode("utf8", "ignore")

    @staticmethod
    def _tcp(ip, ports=(80, 554, 37777), t=1.5):
        for p in ports:
            try:
                socket.create_connection((ip, p), timeout=t).close()
                return True
            except OSError:
                continue
        return False

    def poll_one(self, h):
        d = {"at": time.time(), "ok": False, "err": "", "states": {}, "raw": {}, "ips": {}, "reach": {}}
        try:
            st = kv(self._get(h, "/cgi-bin/LogicDeviceManager.cgi?action=getCameraState&channel=All"))
            for ch, row in st.items():
                ch_no = int(row.get("Channel", ch)) if str(row.get("Channel", ch)).isdigit() else ch
                d["raw"][ch_no] = row
                d["states"][ch_no] = state_of(row)
            d["ok"] = True
        except Exception as e:
            d["err"] = "getCameraState: " + str(e)[:100]
        try:
            rd = kv(self._get(h, "/cgi-bin/configManager.cgi?action=getConfig&name=RemoteDevice"))
            for ch, row in rd.items():
                ip = row.get("Address") or row.get("address") or ""
                if ip:
                    d["ips"][ch] = ip
            with ThreadPoolExecutor(8) as ex:
                for (ch, ip), ok in zip(d["ips"].items(), ex.map(self._tcp, list(d["ips"].values()))):
                    d["reach"][ch] = ok
        except Exception as e:
            d["err"] += (" | " if d["err"] else "") + "RemoteDevice: " + str(e)[:100]
        for ch, s in d["states"].items():
            k = (h["host"], ch)
            self.misses[k] = 0 if s is not False else self.misses.get(k, 0) + 1
        self.data[h["host"]] = d

    def loop(self):
        while True:
            for h in self.cfg:
                try:
                    self.poll_one(h)
                except Exception:
                    pass
            time.sleep(EVERY)

    def start(self):
        if self.on:
            threading.Thread(target=self.loop, daemon=True).start()

    def verdict(self, host, ch):
        """(online, lý do) hoặc None nếu NVR chưa cho kết quả dùng được cho kênh này."""
        d = self.data.get(host)
        if not d or time.time() - d["at"] > 3 * EVERY or not d["ok"] or ch not in d["states"]:
            return None
        s, ip = d["states"][ch], d["ips"].get(ch, "")
        if s is True:
            return True, f"đầu ghi {host} báo kênh {ch + 1} đang kết nối" + (f" (camera {ip})" if ip else "")
        if s is False:
            if d["reach"].get(ch):
                return True, f"đầu ghi báo mất nhưng camera {ip} vẫn trả lời cổng mạng"
            if self.misses.get((host, ch), 0) >= 2:
                return False, f"đầu ghi {host} báo kênh {ch + 1} mất kết nối" + (f" (camera {ip})" if ip else "")
            return True, "đầu ghi báo mất, chờ xác nhận lần 2"
        return None
