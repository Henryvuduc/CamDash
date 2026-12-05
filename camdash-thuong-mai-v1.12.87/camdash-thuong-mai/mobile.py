"""Xem trực tiếp bằng "direct streaming" của XProtect Mobile server (công nghệ Milestone Web Client đang dùng).

Mobile server (mặc định cổng 8081, cùng máy Milestone) gửi nguyên luồng H.264 của camera, đóng gói fragmented MP4,
không nén lại. CamDash đăng nhập Mobile server ở phía máy chủ rồi chuyển tiếp luồng fMP4 cho trình duyệt qua chính cổng
web của CamDash, nên không cần mở cổng 8081 ra ngoài. Trình duyệt phát bằng Media Source Extensions (thẻ <video>).

Tài liệu giao thức: doc.developer.milestonesys.com/mipsdkmobile/reference/protocols/ (Commands, Logon and credentials,
Appendix, Video channel).
"""
import base64
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET

try:
    from cryptography.hazmat.primitives import padding as _pad
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except Exception:  # chưa cài gói cryptography
    Cipher = None

# Diffie-Hellman theo tài liệu "Logon and credentials" (khóa 1024 bit, g = 2)
P1024 = int("F488FD584E49DBCD20B49DE49107366B336C380D451D0F7C88B31C7C5B2D8EF6F3C923C043F0A55B188D8EBB558CB85D38D334FD7C1757"
            "43A31D186CDE33212CB52AFF3CE1B1294018118D7C84A70A72D686C40319C807297ACA950CD9969FABD00A509B0246D3083D66A45D419F9C"
            "7CBD894B221926BAABA25EC355E92F78C7", 16)
G = 2


class MobileError(Exception):
    pass


def _le(n, size):
    """Số nguyên lớn sang mảng byte little-endian (byte thấp nhất ở đầu), thêm 1 byte 0 cho chắc là số dương."""
    return n.to_bytes(size, "little") + b"\x00"


def _from_le(b):
    return int.from_bytes(b, "little")


def _aes(data, key, iv):
    if Cipher is None:
        raise MobileError("Máy chủ chưa cài gói cryptography (pip install cryptography)")
    p = _pad.PKCS7(128).padder()
    raw = p.update(data) + p.finalize()
    e = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return e.update(raw) + e.finalize()


def _xml(conn_id, seq, name, params):
    ps = "".join(f'<Param Name="{k}" Value="{_esc(v)}"/>' for k, v in params.items())
    return (f'<?xml version="1.0" encoding="utf-8"?><Communication xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><ConnectionId>{conn_id or ""}</ConnectionId>'
            f'<Command SequenceId="{seq}"><Type>Request</Type><Name>{name}</Name><InputParams>{ps}</InputParams>'
            f'<OutputParams/></Command></Communication>').encode()


def _esc(v):
    return str(v).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


class Mobile:
    """Một phiên đăng nhập Mobile server dùng chung cho mọi người xem; mỗi người xem một VideoId riêng."""

    def __init__(self, cfg):
        self.cfg = cfg  # hàm trả về {"url":..., "user":..., "password":...}
        self.lk = threading.Lock()
        self.conn = None
        self.seq = 0
        self.base = None
        self.at = 0
        self.timeout = 30
        self.info = {}
        self.log = []
        self.ka = None
        self.kl = None        # độ dài khóa AES đăng nhập được (32 hoặc 16), nhớ để lần sau khỏi thử lại
        self.fail_at = 0      # lần đăng nhập lỗi gần nhất: chờ 60 giây mới thử lại, tránh khóa tài khoản
        self.fail_msg = ""

    # ---------- địa chỉ ----------
    def url(self):
        u = os.getenv("MS_MOBILE_URL", "").strip()
        if u:
            return u.rstrip("/")
        c = self.cfg()
        p = urllib.parse.urlparse(c.get("url") or "" if "://" in (c.get("url") or "") else "http://" + (c.get("url") or ""))
        host = p.hostname or "host.docker.internal"
        # Trong Docker, 127.0.0.1/localhost là chính container: đổi sang máy Windows chứa Docker (nơi chạy Milestone)
        if host.lower() in ("127.0.0.1", "localhost", "::1") and (os.getenv("IN_DOCKER") == "1" or os.path.exists("/.dockerenv")):
            host = "host.docker.internal"
        return f"http://{host}:8081"

    def _log(self, **k):
        self.log.append({"t": time.strftime("%H:%M:%S"), **k})
        del self.log[:-40]

    # ---------- lệnh ----------
    def cmd(self, name, params, timeout=15, conn=True):
        self.seq += 1
        body = _xml(self.conn if conn else None, self.seq, name, params)
        req = urllib.request.Request(self.base + "/XProtectMobile/Communication", data=body,
                                     headers={"Content-Type": "text/xml; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except Exception as e:
            self._log(lenh=name, loi=str(e)[:200])
            raise MobileError(f"{name}: không gọi được Mobile server {self.base}: {e}")
        txt = raw.decode("utf8", "ignore")
        docs = re.findall(r"<Communication.*?</Communication>", txt, re.S) or [txt]
        out, res, err = {}, None, None
        for d in docs:  # có thể có thông báo "Processing" trước phản hồi thật
            try:
                x = ET.fromstring(d)
            except ET.ParseError:
                continue
            c = x.find("Command")
            if c is None or (c.findtext("Type") or "") == "Processing":
                continue
            res = c.findtext("Result")
            for p in c.iter("Param"):
                if p.get("Name"):
                    out.setdefault(p.get("Name"), p.get("Value"))
            e = c.find("ErrorCode")
            err = e.text if e is not None else None
        self._log(lenh=name, ketQua=res, maLoi=err)
        if res != "OK":
            raise MobileError(f"{name}: {res or 'không có phản hồi'}{' mã lỗi ' + err if err else ''} ({txt[:200]})")
        return out

    # ---------- đăng nhập ----------
    def ensure(self):
        with self.lk:
            if self.conn and time.time() - self.at < self.timeout * 0.8:
                return
            if self.conn:
                try:
                    self.cmd("LiveMessage", {}, timeout=5)
                    self.at = time.time()
                    return
                except MobileError:
                    self.conn = None
            self._login()

    def _login(self):
        if time.time() - self.fail_at < 60:
            raise MobileError(f"Đăng nhập Mobile server vừa lỗi, thử lại sau ít phút: {self.fail_msg}")
        try:
            self._login2()
        except MobileError as e:
            self.fail_at, self.fail_msg = time.time(), str(e)[:200]
            raise

    def _login2(self):
        c = self.cfg()
        user, pw = c.get("user") or "", c.get("password") or ""
        if not user:
            raise MobileError("Chưa cấu hình tài khoản VMS")
        self.base = self.url()
        self.conn = None
        priv = secrets.randbits(512) | 1
        pub = pow(G, priv, P1024)
        o = self.cmd("Connect", {"PublicKey": base64.b64encode(_le(pub, 128)).decode(), "PrimeLength": "1024",
                                 "EncryptionPadding": "PKCS7", "ProcessingMessage": "No", "DeviceId": str(uuid.uuid4())}, conn=False)
        self.conn = o.get("ConnectionId")
        self.timeout = max(10, int(o.get("Timeout") or 30))
        spub = _from_le(base64.b64decode(o.get("PublicKey") or ""))
        if not self.conn or not spub:
            raise MobileError("Mobile server không trả về ConnectionId hoặc PublicKey")
        sec = pow(spub, priv, P1024).to_bytes(128, "little")  # byte thấp nhất ở đầu
        last = None
        # Tài liệu có hai mô tả khóa AES: 32 byte sau 16 byte IV (AES-256), hoặc 16 byte (AES-128). Thử lần lượt.
        for kl, lt in ([(self.kl, "Basic")] if self.kl else [(32, "Basic"), (16, "Basic")]):
            iv, key = sec[:16], sec[16:16 + kl]
            try:
                info = self.cmd("LogIn", {"Username": base64.b64encode(_aes(user.encode(), key, iv)).decode(),
                                          "Password": base64.b64encode(_aes(pw.encode(), key, iv)).decode(),
                                          "LoginType": lt, "ClientType": "WebClient", "ProcessingMessage": "No",
                                          "SupportsAdaptiveStreaming": "Yes"})
                self.info = {k: info.get(k) for k in ("DirectStreamingLive", "SupportsH264InFmp4", "SupportsH265InFmp4",
                                                     "DirectStreamingValidLicense", "NativeStreamingAvailable", "SupportsAdaptiveStreaming", "UserName")}
                self.kl = kl
                self.at = time.time()
                self._keepalive()
                return
            except MobileError as e:
                last = e
                if "mã lỗi 15" not in str(e) and "mã lỗi 19" not in str(e) and "mã lỗi 16" not in str(e):
                    break
        self.conn = None
        raise last or MobileError("Đăng nhập Mobile server thất bại")

    def _keepalive(self):
        if self.ka and self.ka.is_alive():
            return

        def run():
            while self.conn:
                time.sleep(max(5, self.timeout / 3))
                try:
                    with self.lk:
                        if self.conn:
                            self.cmd("LiveMessage", {}, timeout=5)
                            self.at = time.time()
                except MobileError:
                    self.conn = None
        self.ka = threading.Thread(target=run, daemon=True)
        self.ka.start()

    # ---------- luồng video ----------
    def open(self, cam, w=1920, h=1080, fps=30):
        self.ensure()
        with self.lk:
            o = self.cmd("RequestStream", {"ItemId": cam, "StreamType": "FragmentedMP4", "SignalType": "Live",
                                            "MethodType": "Push", "StreamDataType": "Video", "StreamHeaders": "AllPresent",
                                            "DestWidth": w, "DestHeight": h, "Fps": fps, "ComprLevel": 90,
                                            "KeyFramesOnly": "No", "ByteOrder": "LittleEndian", "ProcessingMessage": "No"})
        vid = o.get("VideoId")
        if not vid:
            raise MobileError("Mobile server không trả về VideoId")
        return vid, ("<" if (o.get("ByteOrder") or "LittleEndian") != "Network" else ">"), o

    def close(self, vid):
        try:
            with self.lk:
                if self.conn:
                    self.cmd("CloseStream", {"VideoId": vid}, timeout=5)
        except Exception:
            pass

    def frames(self, vid, bo, stop=lambda: False):
        """Đọc kênh video: mỗi khung = tiêu đề Milestone (36 byte trở lên) + dữ liệu fMP4. Trả về (tiêu đề, dữ liệu)."""
        url = f"{self.base}/XProtectMobile/Video/{vid}/"
        gid = uuid.UUID(vid).bytes_le
        empty = 0
        while not stop():
            try:
                r = urllib.request.urlopen(urllib.request.Request(url), timeout=20)
            except Exception as e:
                raise MobileError(f"Không mở được kênh video: {e}")
            got = False
            try:
                while not stop():
                    h = _read(r, 36)
                    if not h:
                        break
                    if h[:16] != gid and h[:16] != uuid.UUID(vid).bytes:
                        raise MobileError(f"Dữ liệu video không đúng định dạng (đầu khung {h[:16].hex()})")
                    ts, cnt, size, hs, fl = struct.unpack(bo + "QIIHH", h[16:36])
                    if hs == 0:
                        hs = struct.unpack(bo + "I", _read(r, 4) or b"\0\0\0\0")[0]
                        rest = hs - 40
                    else:
                        rest = hs - 36
                    ext = _read(r, rest) if rest > 0 else b""
                    data = _read(r, size) if size else b""
                    got = True
                    yield {"ts": ts, "n": cnt, "size": size, "hs": hs, "flags": fl, "ext": ext}, data
            finally:
                r.close()
            empty = 0 if got else empty + 1
            if empty >= 3:
                raise MobileError("Mobile server không gửi khung hình nào")


def _read(r, n):
    buf = b""
    while len(buf) < n:
        c = r.read(n - len(buf))
        if not c:
            return buf if buf else None
        buf += c
    return buf


def boxes(b, limit=12):
    """Liệt kê các hộp MP4 cấp ngoài cùng (để chẩn đoán)."""
    out, i = [], 0
    while i + 8 <= len(b) and len(out) < limit:
        sz, typ = struct.unpack(">I4s", b[i:i + 8])
        out.append(typ.decode("latin1"))
        if sz < 8:
            break
        i += sz
    return out
