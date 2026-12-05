"""Kết nối Milestone XProtect qua API Gateway (REST): camera, ảnh chụp, sự kiện/alarm.
Chạy nền, lưu cache trong bộ nhớ. Mọi chỗ đọc dữ liệu đều chịu được sai khác tên trường giữa các phiên bản."""
import os, re, ssl, socket, struct, json, collections, time, base64, hashlib, threading, datetime, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import nvr as _nvr
try:
    from PIL import Image
    import io as _io
except Exception:  # không có Pillow thì lưu ảnh nguyên bản
    Image = None


def _thumbs(img, fn, shots_dir, widths=(320,)):
    """Ảnh thu nhỏ lưu lâu dài (khoảng 8 đến 15 KB); ảnh toàn cảnh chỉ giữ ít ngày rồi lấy lại từ Milestone khi cần."""
    if Image is None:
        return
    try:
        d = Path(shots_dir) / "t"
        d.mkdir(exist_ok=True)
        with Image.open(_io.BytesIO(img)) as im:
            im.draft("RGB", (max(widths), max(widths)))
            im = im.convert("RGB")
            for w in widths:
                tf = d / f"{w}_{fn}"
                if tf.exists():
                    continue
                t = im.resize((w, max(1, round(im.height * w / im.width))), Image.Resampling.LANCZOS) if im.width > w else im
                t.save(tf, "JPEG", quality=70, optimize=True)
    except Exception:
        pass


def _live_small(img, w=640):
    """Thu ảnh trực tiếp về tối đa w px để lưới camera nhẹ."""
    if Image is None:
        return img
    try:
        im = Image.open(_io.BytesIO(img))
        if im.width <= w:
            return img
        im.draft("RGB", (w * 2, w * 2))
        im = im.convert("RGB").resize((w, max(1, round(im.height * w / im.width))), Image.Resampling.BILINEAR)
        out = _io.BytesIO()
        im.save(out, "JPEG", quality=72)
        return out.getvalue()
    except Exception:
        return img


def _shrink(img, maxw=1280, q=72):
    """Ảnh sự kiện chỉ để xem lại: thu về tối đa 1280 px, JPEG chất lượng 72 (khoảng 80 đến 150 KB thay vì 1 đến 4 MB)."""
    if Image is None or len(img) < 60_000:
        return img
    try:
        im = Image.open(_io.BytesIO(img))
        if im.width > maxw:
            im = im.resize((maxw, round(im.height * maxw / im.width)), Image.Resampling.LANCZOS)
        out = _io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=q, optimize=True)
        r = out.getvalue()
        return r if len(r) < len(img) else img
    except Exception:
        return img

try:
    import psutil
except ImportError:  # chỉ ảnh hưởng ô CPU/RAM của máy Dashboard
    psutil = None

GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PLATE = re.compile(r"\b\d{2}[- ]?[A-ZĐ]{1,2}\d?[- .]?\d{3}[. ]?\d{2}\b")
PKEYS = {"licenseplate", "plate", "platenumber", "licenseplatenumber", "vehicleplate", "anprplate", "lprplate"}
CATS = [("fire", ("fire", "smoke", "flame", "khói", "cháy")),
        ("person", ("person", "pedestrian", "human", "người")),
        ("bike", ("motorbike", "motorcycle", "motor cycle", "two-wheel", "two wheel", "twowheel", "2-wheel", "moped", "scooter", "bicycle", "cyclist",
                  "bike", "xe máy", "xe hai bánh", "mô tô", "xe đạp")),
        ("car", ("truck", "bus ", "bus\"", " bus", "sedan", "suv", "van ", "pickup", "ô tô", "xe tải", "xe khách", "xe con", "car ", "car\"", "\"car", " car")),
        ("vehicle", ("vehicle", "phương tiện", "traffic", "lpr", "anpr", "plate", "biển số"))]
TITLES = {"person": "Phát hiện người", "bike": "Phát hiện xe máy", "car": "Phát hiện ô tô",
          "vehicle": "Phát hiện phương tiện", "fire": "Phát hiện khói / cháy"}


RESTS = ["/api/rest/v1", "/rest/v1"]  # gateway thường nằm ở /api, có khi ở gốc một site riêng


MS_PORTS = [(80, "Management Server (IIS, API Gateway)"), (443, "Management Server HTTPS"),
            (7563, "Recording Server (video, ảnh)"), (9000, "Dịch vụ web nội bộ"),
            (22331, "Event Server"), (22332, "Event Server: Events/Alarms REST"),
            (22333, "Event Server: MIP"), (9011, "O-Insights Query Engine"),
            (8096, "O-Insights Web"), (8081, "Mobile Server / Web Client"), (8082, "Mobile Server")]


class MSError(Exception):
    pass


def norm_url(u):
    """Chấp nhận dán cả '/api' hoặc '/api/rest/v1' ở cuối địa chỉ."""
    return re.sub(r"/api(/rest(/v1)?)?/*$", "", (u or "").strip().rstrip("/"), flags=re.I)


def effective_url(u):
    """Trong Docker, 127.0.0.1/localhost là chính container, nên đổi sang máy chủ Windows chứa Docker."""
    u = norm_url(u)
    if (os.getenv("IN_DOCKER") == "1" or os.path.exists("/.dockerenv")):
        u = re.sub(r"^(https?://)(127\.0\.0\.1|localhost)(?=[:/]|$)", r"\1host.docker.internal", u, flags=re.I)
    return u


def candidates(url):
    """Địa chỉ người dùng nhập có thể là cổng Web Client/Mobile (8081) chứ không phải API Gateway:
    thử đúng địa chỉ đó trước, sau đó dò cùng máy ở các cổng thường gặp của API Gateway."""
    p = urllib.parse.urlparse(url)
    host = p.hostname or ""
    if not host:
        return [url]
    hp = f"[{host}]" if ":" in host else host
    out = [url]
    for pt in [p.port, 8081, None, 80, 443, 8080, 8443, 8082]:  # 8081 = cổng xem live (API Gateway) ưu tiên ngay sau địa chỉ người dùng nhập
        for sc in ([p.scheme] if p.scheme else []) + ["http", "https"]:
            u = f"{sc}://{hp}" + (f":{pt}" if pt else "")
            if u not in out:
                out.append(u)
    return out


LIVE_BODIES = [{"width": 1280, "height": 720}]

REC_KEY = re.compile(r"record|storage|retention|retain|stream|codec|resolution|frame|bitrate|size|used|archive|motion|prebuffer", re.I)


def rec_fields(c):
    """Các trường liên quan ghi hình/lưu trữ có trong JSON của camera (tên trường tùy phiên bản Milestone)."""
    out = {}
    for k, v in (c or {}).items():
        if REC_KEY.search(k) and isinstance(v, (str, int, float, bool, dict)) and k != "id":
            out[k] = v if not isinstance(v, dict) else {kk: vv for kk, vv in v.items() if isinstance(vv, (str, int, float, bool))}
    return out


VT_BIKE = {"twowheelvehicle", "scooter", "motorcycle", "motorbike", "bicycle"}
VT_CAR = {"suvmpv", "truck", "pickuptruck", "van", "largebus", "bus", "sedan", "car", "mpv", "minibus", "smallbus"}
VT_VN = {"twowheelvehicle": "Xe máy", "scooter": "Xe tay ga", "suvmpv": "SUV/MPV", "truck": "Xe tải", "pickuptruck": "Xe bán tải", "van": "Xe van",
         "largebus": "Xe buýt lớn", "threewheelvehicle": "Xe 3 bánh", "buggy": "Xe điện/buggy", "vehicle": "Phương tiện"}
COLOR_VN = {"white": "Trắng", "gray": "Xám", "grey": "Xám", "red": "Đỏ", "black": "Đen", "blue": "Xanh dương", "green": "Xanh lá",
            "yellow": "Vàng", "brown": "Nâu", "orange": "Cam", "silver": "Bạc", "pink": "Hồng", "purple": "Tím", "cyan": "Xanh lơ"}


def kv_desc(a):
    """Alarm của camera ANPR (Hikvision...) có data.description/tag dạng 'ColorStr:White;PlateNumber:37N154339;VehicleTypeStr:SUVMPV;...'."""
    d = a.get("data") if isinstance(a.get("data"), dict) else {}
    txt = ";".join(str(x) for x in (d.get("description"), a.get("tag"), a.get("message")) if x)
    return {k: v for k, v in re.findall(r"(\w+):([^;]*)", txt)}


def plate_box(a):
    """Vị trí biển số trong ảnh (trái, trên, phải, dưới; tỉ lệ 0..1) nếu ứng dụng ANPR gửi kèm.
    Vaxtor gửi qua mẫu XML: thẻ BoundingBox của Object, hoặc chuỗi 'box:$absoluteleft$,$absolutetop$,$absoluteright$,$absolutebottom$' trong Description."""
    d = a.get("data") if isinstance(a.get("data"), dict) else {}

    def ok(v):
        try:
            v = [float(x) for x in v]
        except (TypeError, ValueError):
            return None
        l, t, r, b = v
        if not all(0 <= x <= 1 for x in v) or r - l < 0.004 or b - t < 0.002:
            return None
        return [round(x, 5) for x in v]

    for o in d.get("objects") or []:
        bb = o.get("boundingBox") if isinstance(o, dict) else None
        if isinstance(bb, dict):
            k = {re.sub(r"[^a-z]", "", str(x).lower()): y for x, y in bb.items()}
            if all(x in k for x in ("left", "top", "right", "bottom")):
                v = ok([k["left"], k["top"], k["right"], k["bottom"]])
            elif all(x in k for x in ("x", "y", "width", "height")):
                try:
                    v = ok([k["x"], k["y"], float(k["x"]) + float(k["width"]), float(k["y"]) + float(k["height"])])
                except (TypeError, ValueError):
                    v = None
            else:
                v = None
            if v:
                return v
    txt = " ".join(str(x) for x in (d.get("description"), a.get("tag")) if x)
    m = re.search(r"box\s*[:=]\s*([0-9.]+)\s*[,; ]\s*([0-9.]+)\s*[,; ]\s*([0-9.]+)\s*[,; ]\s*([0-9.]+)", txt, re.I)
    return ok(m.groups()) if m else None


def norm_plate(x):
    return re.sub(r"[\s.\-]", "", str(x).upper())


def plate_class(p):
    """Biển xe máy: 2 số + chữ + 6 số (VD 39P129245, tức 39-P1 292.45). Ô tô: 2 số + chữ + 5 số.
    Chỉ là suy đoán theo độ dài, xe máy đời cũ (chữ + 1 số + 4 số) sẽ bị nhận nhầm là ô tô."""
    return "bike" if re.fullmatch(r"\d{2}[A-ZĐ]{1,2}\d{6}", p) else "car"


def find_plate(a, raw):
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if re.sub(r"[^a-z]", "", k.lower()) in PKEYS and isinstance(v, (str, int)) and str(v).strip():
                    return str(v)
                r = walk(v)
                if r:
                    return r
        elif isinstance(x, list):
            for v in x:
                r = walk(v)
                if r:
                    return r
        return None
    p = walk(a)
    if p and 4 <= len(norm_plate(p)) <= 12:
        return norm_plate(p)
    txt = re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.+\-Z]+", "", GUID.sub("", raw)).upper()
    m = PLATE.search(txt)
    return norm_plate(m.group(0)) if m else ""


def iso_local(ts):
    return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def arr(d):
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ("array", "data", "items", "results", "alarms", "events"):
            v = d.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                for kk in ("array", "items", "events", "alarms"):
                    if isinstance(v.get(kk), list):
                        return v[kk]
    return []


def pick(d, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_point(v):
    """gisPoint dạng WKT 'POINT (lng lat)'. Trả (lat, lng) hoặc (None, None)."""
    m = re.search(r"POINT\s*\(\s*(-?[\d.]+)\s+(-?[\d.]+)", str(v or ""), re.I)
    if not m:
        return None, None
    lng, lat = float(m.group(1)), float(m.group(2))
    return (None, None) if lat == 0 and lng == 0 else (lat, lng)


def extract_jpeg(b):
    if b[:2] == b"\xff\xd8":
        return b
    try:
        j = json.loads(b)
    except Exception:
        return None

    def walk(x):
        if isinstance(x, str):
            s = x.split(",", 1)[1] if x.startswith("data:") and "," in x else x
            if len(s) > 200:
                try:
                    r = base64.b64decode(s)
                    if r[:2] == b"\xff\xd8":
                        return r
                except Exception:
                    pass
        elif isinstance(x, dict):
            for v in x.values():
                r = walk(v)
                if r:
                    return r
        elif isinstance(x, list):
            for v in x:
                r = walk(v)
                if r:
                    return r
        return None
    return walk(j)


def to_ts(v):
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
    try:
        return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()


class Client:
    def __init__(self, cfg_fn, store_fn, disk_path="/", shots_dir=None):
        self.cfg, self.store, self.disk_path = cfg_fn, store_fn, disk_path
        self.shots_dir = Path(shots_dir or Path(disk_path) / "shots")
        self.seen, self.primed, self.seq, self.shot_try = set(), False, 0, {}
        self.skew, self.skew_q, self.on_skew, self.clamp = {}, {}, None, {}
        self.pg_start, self.pg_reset, self.bad_future = 0, 0.0, 0
        self.nvr = _nvr.Nvr()
        self.fresh = collections.deque(maxlen=100)
        self.token, self.exp, self.base, self.turl, self.rest, self.src = None, 0, None, None, None, None
        self.cams, self.cams_at = [], 0
        self.snaps, self.fails, self.lasterr = {}, {}, {}
        self.last_evt, self.overload_until, self.tok_lk = {}, 0, threading.Lock()
        self.snap_ok_rate = 1.0
        self.live_body_i = 0
        self.bf = {"running": False, "done": False}
        self.alarm_samples, self.alarm_names = [], {}
        self.storage_paths, self.stmap, self.cam_detail = [], {}, {}
        self.t0 = time.time()
        self.ws = {"ok": False, "err": "chưa kết nối", "at": 0, "states": {}, "msgs": 0}
        self.ws_off, self.ws_pend = set(), None
        self.snap_supported, self.snap_err = None, ""
        self.grab_i, self.grab_failed, self.grab_rec, self.rec_cache, self.grab_live_try = {}, {}, {}, {}, {}
        self.rec_sem = threading.BoundedSemaphore(2)
        self.probe = {}  # kết quả thử cổng HTTP của camera AI: {id: {ok, at, fails, ms, err}}
        self.ev_msg, self.error, self.connected = "", "", False
        self.storage, self.rservers = [], []
        self.force = threading.Event()
        self.lock = threading.Lock()

    # ---------- HTTP ----------
    def _open(self, req, timeout):
        ctx = ssl._create_unverified_context() if os.getenv("MS_INSECURE") == "1" else None
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)

    def reset(self):
        self.token, self.exp, self.rest, self.base = None, 0, None, None
        self.force.set()

    def login(self, url=None, user=None, pw=None):
        c = self.cfg()
        url = effective_url(url or c.get("url", ""))
        user = user or c.get("user", "")
        pw = pw if pw is not None else c.get("password", "")
        if not url or not user:
            raise MSError("Chưa cấu hình kết nối VMS")
        if url != self.src:
            self.src, self.base, self.turl, self.rest = url, None, None, None
        data = urllib.parse.urlencode({"grant_type": "password", "username": user, "password": pw,
                                       "client_id": "GrantValidatorClient"}).encode()
        tried = []
        cands = [self.base] if self.base else candidates(url)
        for ci, cand in enumerate(cands):
            last = ""
            for path in ([self.turl] if self.turl else ["/api/IDP/connect/token", "/IDP/connect/token"]):
                try:
                    with self._open(urllib.request.Request(cand + path, data=data), 10 if ci == 0 else 4) as r:
                        j = json.load(r)
                    self.token, self.base, self.turl = j["access_token"], cand, path
                    self.exp = time.time() + int(j.get("expires_in", 3600)) - 60
                    return self.token
                except urllib.error.HTTPError as e:
                    body = e.read()[:200].decode("utf8", "ignore")
                    last = f"HTTP {e.code} {path} {body}".strip()
                    if e.code in (400, 401) and '"error"' in body:
                        raise MSError(f"Đã tới máy chủ IDP tại {cand} nhưng sai tài khoản hoặc mật khẩu ({body[:80]})")
                except Exception as e:
                    last = str(e)
            tried.append(f"{cand}: {last[:70]}")
            if self.base:  # địa chỉ đã dùng được trước đó mà giờ lỗi: dò lại từ đầu lần sau
                self.base = None
                break
        raise MSError("Không đăng nhập được. Đã thử " + "; ".join(tried[:6]) + ("…" if len(tried) > 6 else ""))

    def _req(self, pre, method, path, body, timeout, hdr=None):
        for attempt in (0, 1):
            req = urllib.request.Request(
                self.base + pre + path, method=method,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json", **(hdr or {})})
            try:
                with self._open(req, timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    with self.tok_lk:
                        self.token, self.exp = None, 0
                        self.login()
                    continue
                return e.code, e.read()
            except Exception as e:
                raise MSError(f"Không gọi được {path}: {e}")

    def call(self, method, path, body=None, timeout=20, hdr=None):
        if not self.token or time.time() > self.exp:
            with self.tok_lk:  # nhiều luồng cùng hết hạn token: chỉ đăng nhập một lần
                if not self.token or time.time() > self.exp:
                    self.login()
        st, b = 404, b""
        for pre in ([self.rest] if self.rest else RESTS):
            st, b = self._req(pre, method, path, body, timeout, hdr)
            if st != 404:
                self.rest = pre
                break
        return st, b

    def jget(self, path):
        st, b = self.call("GET", path)
        if st >= 400:
            raise MSError(f"{path}: HTTP {st} {b[:160].decode('utf8', 'ignore')}")
        return json.loads(b or b"{}")

    # ---------- Camera ----------
    def sync_cameras(self):
        try:
            d = self.jget("/cameras?page=0&size=1000")
        except MSError:
            d = self.jget("/cameras")
        kws = [k.strip().lower() for k in (self.cfg().get("ai_keywords") or "AI,LPR").split(",") if k.strip()]
        out = []
        for c in arr(d):
            cid = c.get("id")
            if not cid:
                continue
            name = pick(c, "displayName", "name") or cid
            text = f"{name} {c.get('description', '')}".lower()
            lat, lng = parse_point(c.get("gisPoint"))
            direction, fov, depth = num(c.get("coverageDirection")), num(c.get("coverageFieldOfView")), num(c.get("coverageDepth"))
            if fov is not None and fov <= 6.3:  # nhiều phiên bản lưu radian
                direction = None if direction is None else direction * 57.2958
                fov *= 57.2958
            hwo = c.get("hardware")
            hw = c.get("hardwareId") or (hwo.get("id") if isinstance(hwo, dict) else hwo)
            if not hw:  # API Gateway: camera nằm dưới thiết bị qua relations.parent {type: hardware, id}
                par = (c.get("relations") or {}).get("parent") or {}
                if isinstance(par, dict) and str(par.get("type", "")).lower() == "hardware":
                    hw = par.get("id")
            out.append({"id": cid, "name": name, "enabled": c.get("enabled", True) is not False,
                        "ai": any(k in text for k in kws), "lat": lat, "lng": lng,
                        "dir": direction or 0, "fov": fov or 60, "depth": depth,
                        "hw": str(hw or "").lower(), "rec": str(c.get("recorderId") or c.get("recordingServerId") or "").lower(),
                        "ch": c.get("channel"), "cfg": rec_fields(c)})
        self.cams, self.cams_at = out, time.time()
        self.sync_hardware()
        self.sync_storage()
        self.sync_detail()

    def sync_detail(self):
        """Đọc chi tiết từng camera (/cameras/{id}) mỗi 10 phút để lấy cấu hình ghi hình, ổ lưu trữ."""
        if time.time() - getattr(self, "_detail_at", 0) < 600 and self.cam_detail:
            return
        self._detail_at = time.time()

        def one(c):
            try:
                self.cam_detail[c["id"]] = rec_fields(self.jget(f"/cameras/{c['id']}"))
            except Exception:
                pass
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(one, self.cams))

    def sync_hardware(self):
        """Lấy model/địa chỉ IP của thiết bị (nếu API Gateway có /hardware). Không có thì bỏ qua."""
        try:
            hws = {}
            for h in arr(self.jget("/hardware?page=0&size=1000")):
                hid = str(h.get("id") or "").lower()
                if hid:
                    hws[hid] = {"model": pick(h, "model", "hardwareModel") or "", "name": pick(h, "displayName", "name") or "",
                                "addr": re.sub(r"^https?://|/$", "", str(h.get("address") or ""))}
            for c in self.cams:
                h = hws.get(c.get("hw"))
                if h:
                    c["model"], c["addr"] = h["model"] or h["name"], h["addr"]
        except Exception:
            pass

    def sync_storage(self):
        items, servers, paths, stmap = [], [], [], {}
        try:
            for rs in arr(self.jget("/recordingServers"))[:5]:
                servers.append({"id": str(rs.get("id") or "").lower(), "name": pick(rs, "displayName", "name") or "Recording Server",
                                "host": re.sub(r"^https?://|/.*$", "", str(rs.get("hostName") or rs.get("webServerUri") or rs.get("address") or ""))})
                try:
                    for s in arr(self.jget(f"/recordingServers/{rs['id']}/storages")):
                        used = pick(s, "usedSpace", "usedSize", "used", "currentSize", "occupiedSpace")
                        total = pick(s, "diskSize", "totalSize", "totalSpace", "capacity", "diskCapacity", "size", "maxSize")
                        free = pick(s, "freeSpace", "freeSize", "available", "availableSpace")
                        if num(total) and num(used) is None and num(free) is not None:
                            used = num(total) - num(free)
                        # đơn vị: maxSize của Milestone tính bằng MB; giá trị rất lớn là byte
                        mb = bool(num(pick(s, "maxSize")) and total == pick(s, "maxSize") and num(total) < 1e9)
                        name = pick(s, "displayName", "name") or "Ổ ghi hình"
                        pth = str(pick(s, "diskPath", "path") or "")
                        ret = num(pick(s, "retainMinutes", "retention", "retentionMinutes"))
                        sid = str(s.get("id") or "").lower()
                        unit = 1024 if mb else (1073741824 if num(total) and num(total) > 1e9 else 1)
                        info = {"id": sid, "rs": str(rs.get("id") or "").lower(), "name": name, "path": pth,
                                "drive": (re.match(r"^([A-Za-z]):", pth) or [None, ""])[1].upper(),
                                "retainDays": round(ret / 1440, 1) if ret else None,
                                "used": round(num(used) / unit, 1) if num(used) is not None else None,
                                "total": round(num(total) / unit, 1) if num(total) else None,
                                "default": bool(s.get("isDefault") or s.get("default")),
                                "raw": {k: v for k, v in s.items() if isinstance(v, (str, int, float, bool)) and k != "id"}}
                        paths.append(info)
                        stmap[sid] = info
                        if num(used) is not None and num(total):
                            items.append(f"{name}: {num(used)/unit:.1f} / {num(total)/unit:.1f} GB")
                        else:
                            items.append(f"{name} ({s.get('diskPath') or s.get('path') or 'chưa có số liệu dung lượng'})")
                except MSError:
                    pass
        except MSError:
            pass
        self.storage = items
        self.storage_paths = paths
        self.stmap = stmap
        self.rservers = servers

    def is_online(self, c):
        if not c["enabled"]:
            return False
        return self.verdict(c)[0]

    OFF_FAILS, OFF_SECS, EVT_ALIVE = 4, 120, 300

    PROBE_PORT = int(os.getenv("AI_PROBE_PORT", "82"))   # cổng HTTP của camera AI
    PROBE_EVERY, PROBE_FAILS = 15, 3                      # thử mỗi 15 giây; 3 lần liên tiếp không phản hồi (khoảng 45 giây) thì báo mất

    @staticmethod
    def _host(addr):
        h = re.sub(r"^https?://", "", str(addr or "")).split("/")[0]
        return h.rsplit(":", 1)[0] if re.search(r":\d+$", h) else h

    def probe_host(self, c):
        """Camera AI (Hikvision gắn thẳng vào Milestone) có địa chỉ IP riêng: thử kết nối cổng HTTP. Camera trên đầu ghi (Dahua NVR) dùng kết quả theo Milestone."""
        return self._host(c.get("addr")) if c.get("ai") and c.get("addr") else ""

    def _probe_verdict(self, c):
        host = self.probe_host(c)
        p = self.probe.get(c["id"])
        if not host or not p or time.time() - p["at"] > 3 * self.PROBE_EVERY:
            return None  # chưa có kết quả thử cổng: dùng cách đánh giá bằng ảnh
        if p["ok"]:
            return True, f"cổng {self.PROBE_PORT} của {host} phản hồi ({p['ms']} ms)"
        last_img = (self.snaps.get(c["id"]) or (0,))[0]
        if time.time() - last_img < 90:
            return True, f"cổng {self.PROBE_PORT} không phản hồi nhưng vẫn lấy được ảnh ({int(time.time() - last_img)} giây trước)"
        if p["fails"] < self.PROBE_FAILS:
            return True, f"cổng {self.PROBE_PORT} chưa phản hồi ({p['fails']}/{self.PROBE_FAILS} lần), chờ xác nhận"
        return False, f"cổng {self.PROBE_PORT} của {host} không phản hồi {p['fails']} lần liên tiếp ({p['err']})"

    def probe_cycle(self):
        cams = [c for c in self.cams if c["enabled"] and self.probe_host(c)]

        def one(c):
            host, t0 = self.probe_host(c), time.time()
            try:
                with socket.create_connection((host, self.PROBE_PORT), timeout=3):
                    pass
                return c["id"], True, int((time.time() - t0) * 1000), ""
            except Exception as e:
                return c["id"], False, 0, (getattr(e, "strerror", None) or str(e) or type(e).__name__)[:60]
        if not cams:
            return
        with ThreadPoolExecutor(8) as ex:
            for cid, ok, ms, err in ex.map(one, cams):
                old = self.probe.get(cid) or {"fails": 0}
                self.probe[cid] = {"ok": ok, "at": time.time(), "ms": ms, "err": err, "fails": 0 if ok else old["fails"] + 1}

    def _loop_probe(self):
        while True:
            try:
                if self.connected and self.cams:
                    self.probe_cycle()
            except Exception:
                pass
            time.sleep(self.PROBE_EVERY)

    def nvr_key(self, c):
        """(IP đầu ghi, số kênh) nếu camera này nằm trên đầu ghi Dahua đã cấu hình trong NVR_HOSTS."""
        if not self.nvr.on or c.get("ai"):
            return None
        host = self._host(c.get("addr"))
        ch = c.get("ch")
        if host and any(h["host"] == host for h in self.nvr.cfg) and isinstance(ch, int):
            return host, ch
        return None

    def nvr_verdict(self, c):
        k = self.nvr_key(c)
        return self.nvr.verdict(*k) if k else None

    def verdict(self, c):
        """(online, lý do). Chỉ OFFLINE khi cả ba bằng chứng cùng cho thấy camera mất:
        1) xem live lỗi liên tiếp >= OFF_FAILS vòng, 2) đã quá OFF_SECS giây không có ảnh nào, 3) không có sự kiện nào từ camera trong 5 phút.
        Lỗi do máy chủ quá tải (timeout hàng loạt) không được tính là lỗi của camera."""
        cid = c["id"]
        if self.snap_supported is False:
            return True, "không kiểm tra được ảnh qua REST"
        pv = self._probe_verdict(c)
        if pv:
            return pv
        nv = self.nvr_verdict(c)
        if nv:
            return nv
        last_ok = (self.snaps.get(cid) or (self.t0,))[0]
        fails = self.fails.get(cid, 0)
        if fails < self.OFF_FAILS or time.time() - last_ok < self.OFF_SECS:
            return True, "lấy được ảnh live" if fails == 0 else f"lỗi {fails} vòng, chưa đủ ngưỡng"
        ev = self.last_evt.get(cid, 0)
        if ev and 0 <= time.time() - ev < self.EVT_ALIVE:  # sự kiện có giờ ở tương lai (đồng hồ camera lệch) không tính là bằng chứng còn sống
            return True, f"live lỗi nhưng có sự kiện AI cách đây {int(time.time() - ev)} giây"
        return False, f"live lỗi {fails} vòng, {int(time.time() - last_ok)} giây không có ảnh, không có sự kiện: {self.lasterr.get(cid, '')[:80]}"

    def cam_storage(self, c):
        """Tìm ổ lưu trữ của camera: theo tham chiếu storage trong JSON camera, không có thì dùng ổ mặc định của recording server."""
        cfg = dict(c.get("cfg") or {})
        cfg.update(self.cam_detail.get(c["id"], {}))
        ref = ""
        for k, v in cfg.items():
            if re.search(r"storage", k, re.I):
                ref = json.dumps(v) if isinstance(v, dict) else str(v)
                g = next((x for x in GUID.findall(ref) if x.lower() in self.stmap), None)
                if g:
                    st = self.stmap[g.lower()]
                    return {**{k2: st[k2] for k2 in ("name", "path", "drive", "retainDays", "used", "total")}, "src": "camera"}
        cand = [s for s in self.stmap.values() if not c.get("rec") or s["rs"] == c["rec"]]
        pick1 = next((s for s in cand if s["default"]), cand[0] if len(cand) == 1 else None)
        if pick1:
            return {**{k2: pick1[k2] for k2 in ("name", "path", "drive", "retainDays", "used", "total")}, "src": "default"}
        return None

    # ---------- Trạng thái thật từ Milestone: Events and State WebSocket API (XProtect 2023 R3 trở lên) ----------
    def _snap_failing(self, c):
        last_ok = (self.snaps.get(c["id"]) or (self.t0,))[0]
        return self.fails.get(c["id"], 0) >= 3 and time.time() - last_ok >= 90

    def ws_decide(self, cid):
        """True/False nếu Milestone báo rõ trạng thái camera, None nếu chưa có dữ liệu để quyết định."""
        w = self.ws
        if not w["ok"] or time.time() - w["at"] > 120 or not self.ws_off:
            return None
        st = w["states"].get(cid)
        if not st:
            return None
        return not any((g, v["type"]) in self.ws_off for g, v in st.items())

    def ws_calibrate(self):
        """Mã (GUID) loại sự kiện 'mất kết nối' không có trong tài liệu công khai, nên tự học: loại trạng thái nào CHỈ xuất hiện ở các camera
        đang lỗi ảnh liên tục và không xuất hiện ở camera đang có ảnh thì đó là trạng thái mất kết nối. Phải khớp 2 lần liên tiếp."""
        w = self.ws
        if not w["ok"] or not w["states"]:
            return
        bad = [c["id"] for c in self.cams if c["enabled"] and self._snap_failing(c)]
        good = [c["id"] for c in self.cams if c["enabled"] and self.fails.get(c["id"], 0) == 0 and c["id"] in self.snaps
                and time.time() - self.snaps[c["id"]][0] < 90]
        if not bad or len(good) < 3:
            return
        keys = {}
        for cid, st in w["states"].items():
            for g, v in st.items():
                keys.setdefault((g, v["type"]), set()).add(cid)
        cand = {k for k, s in keys.items() if len(s & set(bad)) >= max(1, int(len(bad) * 0.8 + 0.5)) and not (s & set(good))}
        if cand and cand == self.ws_pend:
            self.ws_off = cand
        self.ws_pend = cand or None

    def ws_run(self):
        """Giữ kết nối WebSocket tới API Gateway, đăng ký sự kiện camera, đọc trạng thái hiện tại (getState) và cập nhật theo sự kiện."""
        while True:
            try:
                if not (self.connected and self.cams):
                    time.sleep(5)
                    continue
                self._ws_session()
            except Exception as e:
                self.ws["ok"], self.ws["err"] = False, str(e)[:160]
            time.sleep(15)

    def _ws_session(self):
        if not self.token or time.time() > self.exp:
            self.login()
        u = urllib.parse.urlparse(self.base)
        tls = u.scheme == "https"
        port = u.port or (443 if tls else 80)
        sock = socket.create_connection((u.hostname, port), timeout=10)
        if tls:
            sock = (ssl._create_unverified_context() if os.getenv("MS_INSECURE") == "1" else ssl.create_default_context()).wrap_socket(sock, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET /api/ws/events/v1 HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer {self.token}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            ch = sock.recv(1024)
            if not ch:
                raise MSError("WebSocket đóng ngay khi bắt tay")
            head += ch
            if len(head) > 8192:
                break
        first = head.split(b"\r\n", 1)[0].decode("latin1")
        if " 101 " not in first:
            raise MSError(f"WebSocket bị từ chối: {first}")
        buf = [head.split(b"\r\n\r\n", 1)[1]]

        def send(obj):
            data = json.dumps(obj).encode()
            mask = os.urandom(4)
            n = len(data)
            hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
            sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

        def need(n):
            while len(buf[0]) < n:
                ch = sock.recv(65536)
                if not ch:
                    raise MSError("WebSocket bị đóng")
                buf[0] += ch
            out, buf[0] = buf[0][:n], buf[0][n:]
            return out

        def recv():
            msg = b""
            while True:
                b0, b1 = need(2)
                op, ln = b0 & 0x0F, b1 & 0x7F
                if ln == 126:
                    ln = struct.unpack(">H", need(2))[0]
                elif ln == 127:
                    ln = struct.unpack(">Q", need(8))[0]
                payload = need(ln)
                if op == 8:
                    raise MSError("WebSocket: máy chủ đóng kết nối")
                if op == 9:
                    sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                    continue
                if op in (0, 1, 2):
                    msg += payload
                    if b0 & 0x80:
                        return json.loads(msg.decode("utf8", "ignore"))
        sock.settimeout(40)
        cid = [0]

        def cmd(c, **kw):
            cid[0] += 1
            send({"command": c, "commandId": cid[0], **kw})
            while True:
                r = recv()
                if r.get("commandId") == cid[0]:
                    return r
                self._ws_events(r)
        r = cmd("startSession", sessionId="", eventId="")
        if r.get("status") not in (200, 201):
            raise MSError(f"startSession lỗi: {json.dumps(r)[:120]}")
        r = cmd("addSubscription", filters=[{"modifier": "include", "resourceTypes": ["cameras"], "sourceIds": ["*"], "eventTypes": ["*"]}])
        if r.get("status") != 200:
            raise MSError(f"addSubscription lỗi: {json.dumps(r)[:160]}")
        started = time.time()
        while time.time() - started < 3000:  # token hết hạn khoảng 1 giờ: mở lại phiên trước đó
            r = cmd("getState")
            self._ws_events({"events": r.get("states", [])})
            self.ws.update(ok=True, err="", at=time.time())
            self.ws_calibrate()
            t_end = time.time() + 20
            sock.settimeout(5)
            while time.time() < t_end:
                try:
                    self._ws_events(recv())
                except socket.timeout:
                    pass
            sock.settimeout(40)
        sock.close()

    def _ws_events(self, r):
        for e in (r.get("events") or []):
            src = str(e.get("source") or "")
            g = GUID.search(src)
            if not (src.startswith("cameras/") and g):
                continue
            cam = next((c["id"] for c in self.cams if c["id"].lower() == g.group(0).lower()), g.group(0).lower())
            grp = str(e.get("stategroupid") or "")
            if not grp:
                continue  # chỉ sự kiện có trạng thái
            self.ws["states"].setdefault(cam, {})[grp] = {"type": str(e.get("type") or "").lower(), "time": e.get("time", "")}
            self.ws["msgs"] += 1

    def cameras_dto(self):
        return [{"id": c["id"], "name": c["name"], "lat": c["lat"], "lng": c["lng"], "dir": c["dir"],
                 "fov": c["fov"], "ai": c["ai"], "online": self.is_online(c), "enabled": c["enabled"],
                 "lastSeen": (self.snaps.get(c["id"]) or (None,))[0], "fails": self.fails.get(c["id"], 0),
                 "lastErr": self.lasterr.get(c["id"], ""), "why": self.verdict(c)[1], "lastEvt": self.last_evt.get(c["id"]), "ms_state": self.ws_decide(c["id"]), "storage": self.cam_storage(c),
                 "recCfg": {**(c.get("cfg") or {}), **self.cam_detail.get(c["id"], {})}}
                for c in self.cams]

    # ---------- Ảnh chụp ----------
    GRAB_BODIES = [{"width": 640, "height": 360}, {"width": 1280, "height": 720}, {}]
    NOFRAME = re.compile(rb'"frameDateTime"\s*:\s*"0001-01-01')  # Milestone trả 200 nhưng chưa có khung hình nào của luồng trực tiếp

    def grab(self, cid, timeout=10):
        """Ảnh nhỏ của camera. Các bước:
        1) JpegGetLive 640x360. Nếu Milestone trả 'chưa có khung hình' (frameDateTime 0001-01-01) thì chờ rồi hỏi lại tối đa 3 lần (luồng trực tiếp cần thời gian khởi động, camera H.265 khóa hình thưa).
        2) Nếu vẫn không có: thử cỡ 1280x720, rồi không đổi cỡ (mỗi 60 giây một lần cho camera lỗi hẳn); nhớ kiểu nào chạy.
        3) Vẫn không có ảnh trực tiếp: lấy khung hình vừa ghi (JpegGet lùi 3 giây). Camera đang ghi hình thì coi là còn kết nối."""
        order = self.grab_i.get(cid, 0)
        retry_all = time.time() - self.grab_failed.get(cid, 0) > 60
        ks = [order] + ([k for k in range(len(self.GRAB_BODIES)) if k != order] if retry_all else [])
        last = None
        if self.grab_rec.get(cid) and time.time() - self.grab_live_try.get(cid, 0) < 30:
            ks = []  # camera đang chỉ lấy được từ bản ghi: cứ 30 giây mới hỏi lại luồng trực tiếp một lần
        else:
            self.grab_live_try[cid] = time.time()
        for k in ks:
            tries = 4 if k == order else 1  # chỉ kiểu đang dùng mới chờ và hỏi lại
            for attempt in range(tries):
                st, b = self.call("POST", f"/cameras/{cid}?task=JpegGetLive", self.GRAB_BODIES[k], timeout=timeout)  # hết thời gian chờ: bỏ qua ngay
                if st >= 400:
                    last = MSError(f"HTTP {st} {b[:120].decode('utf8', 'ignore')}")
                    if st in (400, 415, 422):
                        break
                    raise last
                img = extract_jpeg(b)
                if img:
                    self.grab_i[cid] = k
                    self.grab_failed.pop(cid, None)
                    self.grab_rec.pop(cid, None)
                    return _live_small(img) if k else img
                last = MSError(f"Phản hồi không chứa ảnh JPEG (yêu cầu {self.GRAB_BODIES[k] or 'không đổi cỡ'}, HTTP {st}, {len(b)} byte: {b[:50]!r})")
                if self.NOFRAME.search(b[:200]) and attempt < tries - 1:
                    time.sleep(attempt + 1)
                    continue
                break
        try:
            img = self._grab_rec(cid, timeout)
            self.grab_failed.pop(cid, None)
            self.grab_rec[cid] = time.time()
            return img
        except MSError as e:
            self.grab_failed[cid] = time.time()
            raise MSError(f"{last or 'không có ảnh trực tiếp'}; bản ghi: {e}")

    def _grab_rec(self, cid, timeout):
        """Khung hình vừa được ghi (3 giây trước). Giới hạn 2 yêu cầu cùng lúc và nhớ ảnh 4 giây để không giải mã 4 MP liên tục."""
        c = self.rec_cache.get(cid)
        if c and time.time() - c[0] < 4:
            return c[1]
        if not self.rec_sem.acquire(timeout=12):
            raise MSError("Recording Server đang bận")
        try:
            iso = datetime.datetime.fromtimestamp(time.time() - 3, datetime.timezone.utc).isoformat(timespec="milliseconds")
            st, b = self.call("POST", f"/cameras/{cid}?task=JpegGet", {"timeStamp": iso, "width": 640, "height": 360}, timeout=timeout)
            if st in (400, 415, 422):
                st, b = self.call("POST", f"/cameras/{cid}?task=JpegGet", {"timeStamp": iso}, timeout=timeout)
            if st >= 400:
                raise MSError(f"HTTP {st}")
            img = extract_jpeg(b)
            if not img:
                raise MSError("không có khung hình đã ghi")
            img = _live_small(img)
            self.rec_cache[cid] = (time.time(), img)
            return img
        finally:
            self.rec_sem.release()

    def snap_cycle(self):
        self.cyc_at = time.time()
        cams = [c for c in self.cams if c["enabled"]]
        res = {}
        slow = time.time() < self.overload_until  # máy chủ đang quá tải: giảm luồng

        def one(c):
            err = None
            bad = self.fails.get(c["id"], 0)
            sn = self.snaps.get(c["id"])
            if sn and time.time() - sn[0] < 6:  # vừa có ảnh từ luồng lưới/xem live: không hỏi lại Milestone
                res[c["id"]] = (sn[1], None)
                return
            for k in range(2):
                try:  # camera đang lỗi được chờ lâu hơn (giải mã stream nặng có thể quá 10 giây)
                    res[c["id"]] = (self.grab(c["id"], 25 if (bad or k) else 10), None)
                    return
                except Exception as e:
                    err = str(e)
                    time.sleep(1)
            res[c["id"]] = (None, err)
        with ThreadPoolExecutor(2 if slow else 3) as ex:  # ít luồng để không làm nghẽn Recording Server
            list(ex.map(one, cams))
        errs = [e for _, e in res.values() if e]
        if cams and len(errs) == len(cams) and all(re.match(r"HTTP (400|404|405)", e) for e in errs):
            self.snap_supported = False
            self.snap_err = "Phiên bản VMS chưa hỗ trợ ảnh chụp qua REST (cần 2025 R1 trở lên)"
            return
        self.snap_supported, self.snap_err = True, (errs[0] if errs else "")
        # quá tải: từ 30% camera trở lên cùng lỗi kết nối/timeout/429/503 -> lỗi của máy chủ, không tính cho camera
        net = [e for e in errs if re.search(r"timed out|timeout|Không gọi được|HTTP (429|502|503|504)", e, re.I)]
        overload = bool(cams) and len(net) >= max(3, 0.3 * len(cams))
        if overload:
            self.overload_until = time.time() + 120
        self.snap_ok_rate = 1 - len(errs) / max(1, len(cams))
        for cid, (img, e) in res.items():
            if img:
                self.snaps[cid] = (time.time(), img)
                self.fails[cid] = 0
                self.lasterr[cid] = ""
            else:
                if not (overload and e in net):
                    self.fails[cid] = self.fails.get(cid, 0) + 1
                self.lasterr[cid] = (e or "") + (" [máy chủ quá tải, không tính]" if overload and e in net else "")

    def snapshot(self, cid):
        s = self.snaps.get(cid)
        return s[1] if s else None

    # ---------- Sự kiện (Alarms API) ----------
    def _skew_sample(self, cam, d):
        """Camera lệch đồng hồ: sự kiện mới luôn phải xấp xỉ 'bây giờ'. Lệch ổn định > 60 s thì trừ độ lệch khỏi mọi mốc giờ của camera đó."""
        q = self.skew_q.setdefault(cam, collections.deque(maxlen=5))
        q.append(d)
        if len(q) < 3:
            return
        m = sorted(q)[len(q) // 2]
        new = round(m / 5.0) * 5.0 if abs(m) > 60 else 0.0
        old = self.skew.get(cam, 0.0)
        if abs(new - old) >= 30 or (new == 0.0 and old):
            self.skew[cam] = new
            try:
                if self.on_skew:
                    self.on_skew(cam, new - old)
            except Exception:
                pass

    def alarm_rows(self, items, learn=False):
        names = {c["id"]: c["name"] for c in self.cams}
        rows = []
        for a in items:
            if not isinstance(a, dict):
                continue
            raw = json.dumps(a, ensure_ascii=False)
            uid = str(pick(a, "id", "alarmId", "uid") or hashlib.md5(raw.encode()).hexdigest())
            m = GUID.search(json.dumps(pick(a, "source", "sourceId", "camera", "cameraId", "deviceId") or "", ensure_ascii=False))
            cam = m.group(0).lower() if m else ""
            cam = next((i for i in names if i.lower() == cam), cam)
            low = raw.lower()
            kv = kv_desc(a)
            pn = (kv.get("PlateNumber") or "").strip()
            plate = norm_plate(pn) if re.fullmatch(r"[0-9A-Za-zĐđ]{5,12}", pn) and pn.lower() not in ("unknown", "none", "null") else find_plate(a, raw)
            vt = (kv.get("VehicleTypeStr") or "").strip()
            vk = vt.lower()
            cat = ""
            if vk in VT_BIKE:
                cat = "bike"
            elif vk in VT_CAR:
                cat = "car"
            elif vk in ("vehicle", "") and plate:
                cat = plate_class(plate)  # loại chung chung: đoán theo dạng biển
            elif vk:
                cat = "vehicle"  # xe 3 bánh, buggy...: giữ riêng là "phương tiện"
            if not cat:
                cat = next((k for k, words in CATS if any(w in low for w in words)), "")
                if not cat:
                    cat = plate_class(plate) if plate else "other"
                elif cat == "vehicle" and plate:
                    cat = plate_class(plate)
            label = str(pick(a, "name", "message", "description", "eventName") or "Sự kiện")[:80]
            self.alarm_names[label] = self.alarm_names.get(label, 0) + 1
            if len(self.alarm_samples) < 6 and not any(x.get("n") == label for x in self.alarm_samples):
                self.alarm_samples.append({"n": label, "cat": cat, "raw": raw[:600]})
            col = (kv.get("ColorStr") or "").strip()
            extra = {"vt": VT_VN.get(vk, vt), "color": COLOR_VN.get(col.lower(), "") if col.lower() != "unknown" else "",
                     "speed": kv.get("Speed", ""), "dir": kv.get("VehicleDirection", "")}
            box = plate_box(a)
            if box:
                extra["box"] = box  # vị trí biển số trong ảnh (Vaxtor) để tự cắt ảnh biển số
            raw_ts = to_ts(pick(a, "timestamp", "time", "timeStamp", "created", "createdTime", "startTime", "eventTime"))
            if learn and self.primed and cam and uid not in self.seen:
                self._skew_sample(cam, raw_ts - time.time())
            rows.append({"uid": uid, "ts": raw_ts - self.skew.get(cam, 0.0),
                         "cam": cam, "cat": cat, "plate": plate, "place": names.get(cam, label), "extra": json.dumps(extra, ensure_ascii=False),
                         "title": f"Biển số {plate}" if plate else (TITLES.get(cat, label) if cat != "vehicle" else label if label != "Sự kiện" else TITLES["vehicle"])})
        return rows

    def backfill(self, limit=30000):
        """Lần đầu: đọc lại lịch sử alarm (mới nhất trước) để số liệu hôm nay đủ và phân loại đúng theo VehicleTypeStr."""
        total, page = 0, 0
        while total < limit:
            st, b = self.call("GET", f"/alarms?page={page}&size=500", timeout=60)
            if st >= 400:
                break
            items = arr(json.loads(b or b"{}"))
            if not items:
                break
            rows = self.alarm_rows(items)
            for r in rows:
                r["shot"] = ""
            self.store([(r["uid"], r["ts"], r["cam"], r["cat"], r["title"], r["place"], r["plate"], r["shot"], r["extra"]) for r in rows])
            total += len(rows)
            page += 1
            if len(items) < 500:
                break
        return total

    def backfill_since(self, since, max_pages=600):
        """Kéo lịch sử alarm từ mốc `since` (giây UNIX) đến hiện tại. Alarm trả về mới nhất trước nên đọc lần lượt các trang
        cho tới khi cả một trang đều cũ hơn mốc. Tiến độ ở self.bf."""
        bf = self.bf = {"running": True, "since": since, "got": 0, "kept": 0, "pages": 0, "oldest": None, "newest": None, "err": "", "done": False, "at": time.time()}
        try:
            page = 0
            while page < max_pages:
                st, b = self.call("GET", f"/alarms?page={page}&size=500", timeout=90)
                if st >= 400:
                    bf["err"] = f"HTTP {st}: " + b[:120].decode("utf8", "ignore")
                    break
                items = arr(json.loads(b or b"{}"))
                if not items:
                    break
                rows = self.alarm_rows(items)
                for r in rows:
                    r["shot"] = ""
                    if r["cam"] and r["ts"] > self.last_evt.get(r["cam"], 0):
                        self.last_evt[r["cam"]] = r["ts"]
                keep = [r for r in rows if r["ts"] >= since]
                self.store([(r["uid"], r["ts"], r["cam"], r["cat"], r["title"], r["place"], r["plate"], r["shot"], r["extra"]) for r in keep])
                bf["got"] += len(rows)
                bf["kept"] += len(keep)
                bf["pages"] = page + 1
                if rows:
                    lo, hi = min(r["ts"] for r in rows), max(r["ts"] for r in rows)
                    bf["oldest"] = lo if bf["oldest"] is None else min(bf["oldest"], lo)
                    bf["newest"] = hi if bf["newest"] is None else max(bf["newest"], hi)
                    if hi < since:
                        break  # cả trang đã cũ hơn mốc
                if len(items) < 500:
                    break
                page += 1
            bf["reached"] = bf["oldest"] is not None and bf["oldest"] <= since
        except Exception as e:
            bf["err"] = str(e)[:200]
        bf["running"], bf["done"] = False, True
        return bf

    def _alarm_pages(self):
        """Đọc alarm mới nhất. Milestone xếp theo giờ giảm dần; alarm có giờ tương lai (camera sai đồng hồ) nằm đầu danh sách
        và đẩy sự kiện thật xuống các trang sau, nên đọc tiếp trang kế cho tới khi đủ ~100 alarm hợp lệ."""
        now, items, bad = time.time(), [], 0
        pg = self.pg_start if time.time() - self.pg_reset < 60 else 0
        if pg == 0:
            self.pg_reset = time.time()
        first_ok = None
        for n in range(30):
            st, b = self.call("GET", f"/alarms?page={pg}&size=100")
            if st >= 400:
                return st, items, bad
            got = arr(json.loads(b or b"{}"))
            rows = self.alarm_rows(got)
            ok = [r for r in rows if r["ts"] <= now + 120]
            bad += len(rows) - len(ok)
            if ok and first_ok is None:
                first_ok = pg
            items.extend(ok)
            if len(items) >= 100 or len(got) < 100:
                break
            pg += 1
        if first_ok is not None:
            self.pg_start = max(0, first_ok - 1)
        return 200, items, bad

    def poll_events(self):
        st, rows, bad = self._alarm_pages()
        if st == 404:
            self.ev_msg = "Chưa có API Alarms (cần VMS 2023 R2 trở lên và license Alarm Manager)"
            return
        if st in (401, 403):
            self.ev_msg = "Tài khoản không đủ quyền đọc alarm"
            return
        if st >= 400:
            self.ev_msg = f"Đọc alarm lỗi HTTP {st}"
            return
        rows.sort(key=lambda r: r["ts"])
        for r_ in rows:
            if r_["cam"] and r_["ts"] > self.last_evt.get(r_["cam"], 0):
                self.last_evt[r_["cam"]] = r_["ts"]
        now = time.time()
        todo = self._assign_shots(rows)  # gán tên ảnh ngay (không chờ tải ảnh) để sự kiện lên Dashboard tức thì
        self.store([(r["uid"], r["ts"], r["cam"], r["cat"], r["title"], r["place"], r["plate"], r["shot"], r["extra"]) for r in rows])
        if self.primed:
            for r in rows:
                if r["uid"] not in self.seen and now - r["ts"] < 900:
                    self.seq += 1
                    self.fresh.append({"seq": self.seq, "id": r["uid"], "time": iso_local(r["ts"]), "ts": r["ts"], "title": r["title"],
                                       "place": r["place"], "cameraId": r["cam"], "type": r["cat"], "plate": r["plate"], "shot": bool(r["shot"]), "extra": r["extra"]})
        self.seen.update(r["uid"] for r in rows)
        if len(self.seen) > 5000:
            self.seen = {r["uid"] for r in rows}
        self.primed = True
        self._shots_async(todo)
        self.bad_future = bad
        self.ev_msg = ("OK" if rows else "Chưa có alarm nào (cần tạo Alarm Definition cho sự kiện AI/LPR)") + (f" · bỏ {bad} alarm có giờ ở tương lai" if bad else "")

    def _alarm_imgs(self, uid):
        """(ảnh toàn cảnh, ảnh cận biển số) từ GET /alarms/{id}/snapshots. Ảnh lớn nhất là toàn cảnh; nếu có ảnh nhỏ hơn rõ rệt thì là ảnh cắt biển số."""
        if not GUID.fullmatch(uid):
            return None, None
        try:
            st, b = self.call("GET", f"/alarms/{uid}/snapshots", timeout=5)
            if st >= 400:
                return None, None
            imgs = []
            for x in arr(json.loads(b or b"[]")):
                v = x.get("image") if isinstance(x, dict) else None
                if isinstance(v, str) and len(v) > 200:
                    raw = base64.b64decode(v.split(",", 1)[-1])
                    if raw[:2] == b"\xff\xd8" and Image is not None:
                        w, h = Image.open(_io.BytesIO(raw)).size
                        imgs.append((w * h, raw))
                    elif raw[:2] == b"\xff\xd8":
                        imgs.append((len(raw), raw))
            if not imgs:
                return None, None
            imgs.sort(key=lambda t: -t[0])
            scene = imgs[0][1]
            plate = imgs[-1][1] if len(imgs) > 1 and imgs[-1][0] < imgs[0][0] * 0.5 else None
            return scene, plate
        except Exception:
            return None, None

    def _fetch_shots(self, rows):
        self._get_shots(self._assign_shots(rows))

    def _shots_async(self, todo):
        """Tải ảnh thu nhỏ/ảnh biển số ở luồng nền; không chặn việc đưa sự kiện mới lên Dashboard."""
        if not todo or getattr(self, "_sh_run", False):
            return
        self._sh_run = True

        def run():
            try:
                self._get_shots(todo)
            except Exception:
                pass
            self._sh_run = False
        threading.Thread(target=run, daemon=True).start()

    def _assign_shots(self, rows):
        """Ảnh tại đúng thời điểm ANPR: JpegGet (đã ghi) với timeStamp; nếu chưa có thì chụp trực tiếp khi sự kiện còn rất mới."""
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        todo = []
        for r in rows:
            r["shot"] = ""
            if not r["cam"] or not GUID.fullmatch(r["uid"]):
                continue
            fn = hashlib.md5(r["uid"].encode()).hexdigest()[:24] + ".jpg"
            r["shot"] = fn  # mọi alarm đều có ảnh trong Milestone: ảnh lấy lại khi có người xem (lười), không tải về trước cho cả 30 nghìn lượt mỗi ngày
            if r["plate"] and time.time() - r["ts"] < 900 and self.shot_try.get(r["uid"], 0) < 3 \
                    and not (self.shots_dir / "t" / ("320_" + fn)).exists():
                todo.append((r, fn))  # chỉ sự kiện đọc được biển số mới lưu sẵn ảnh thu nhỏ và ảnh biển số
        return todo

    def _get_shots(self, todo):
        def one(t):
            r, fn = t
            self.shot_try[r["uid"]] = self.shot_try.get(r["uid"], 0) + 1
            try:
                img = None
                fresh = time.time() - r["ts"] < 20
                scene, plate = self._alarm_imgs(r["uid"])  # ảnh Milestone đã đính kèm alarm: nhẹ nhất, đúng khung hình camera nhận diện
                if scene:
                    img = scene
                    if plate:
                        pd = self.shots_dir / "p"
                        pd.mkdir(exist_ok=True)
                        (pd / (hashlib.sha1(r["uid"].encode()).hexdigest()[:24] + ".jpg")).write_bytes(_shrink(plate, 640, 85))
                if fresh and not img and (r["plate"] or r["cat"] in ("car", "bike")):  # sự kiện vừa xảy ra: bản ghi chưa kịp lưu, chụp trực tiếp trước cho ảnh hiện ngay (nhanh, khoảng 0,3 giây)
                    st, b = self.call("POST", f"/cameras/{r['cam']}?task=JpegGetLive", {"width": 1280, "height": 720}, timeout=5)
                    img = extract_jpeg(b) if st < 400 else None
                if not img and not (r["plate"] or r["cat"] in ("car", "bike")):
                    return  # alarm khác: chỉ lấy ảnh Milestone đính kèm, không chụp thêm
                if not img:
                    iso = datetime.datetime.fromtimestamp(r["ts"], datetime.timezone.utc).isoformat(timespec="milliseconds")
                    st, b = self.call("POST", f"/cameras/{r['cam']}?task=JpegGet", {"timeStamp": iso}, timeout=6)
                    img = extract_jpeg(b) if st < 400 else None
                if img:
                    _thumbs(_shrink(img), fn, self.shots_dir)  # chỉ giữ ảnh thu nhỏ; ảnh toàn cảnh lấy lại từ Milestone khi bấm xem
            except Exception:
                pass
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(one, todo[-12:]))

    def frame(self, cid, ts=None):
        """Một khung hình: tại thời điểm ts (đã ghi) hoặc trực tiếp."""
        if ts:
            iso = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat(timespec="milliseconds")
            st, b = self.call("POST", f"/cameras/{cid}?task=JpegGet", {"timeStamp": iso}, timeout=10)
        else:
            # xem trực tiếp: lấy độ phân giải gốc (tối đa Full HD), chất lượng nén cao; nếu Milestone từ chối tham số thì tự hạ dần
            while True:
                i = self.live_body_i
                st, b = self.call("POST", f"/cameras/{cid}?task=JpegGetLive", LIVE_BODIES[i], timeout=10)
                if st == 400 and i + 1 < len(LIVE_BODIES):
                    self.live_body_i = i + 1
                    continue
                break
        if st >= 400:
            raise MSError(f"HTTP {st}")
        return extract_jpeg(b)

    def cleanup(self):
        """Dọn từng nhóm ảnh theo hạn riêng (ngày) và trần dung lượng riêng (MB); vượt trần thì xóa ảnh cũ nhất trước.
        Ảnh toàn cảnh chỉ giữ ngắn (lấy lại từ Milestone khi cần); ảnh thu nhỏ và ảnh biển số giữ lâu hơn."""
        if not self.shots_dir.exists():
            return
        env = lambda k, d: float(os.getenv(k, str(d)))
        policy = {  # thư mục: (số ngày giữ, trần MB)
            "": (env("SHOT_KEEP_DAYS", 3), env("SHOT_MAX_MB", 2048)),         # toàn cảnh
            "t": (env("THUMB_KEEP_DAYS", 30), env("THUMB_MAX_MB", 4096)),       # ảnh thu nhỏ
            "p": (env("PLATE_KEEP_DAYS", 30), env("PLATE_MAX_MB", 1024)),       # ảnh biển số
            "a": (env("SHOT_KEEP_DAYS", 3), 256),                              # ảnh alarm đọc theo yêu cầu
        }
        now = time.time()
        for sub, (days, mb) in policy.items():
            d = self.shots_dir / sub if sub else self.shots_dir
            if not d.exists():
                continue
            files, total = [], 0
            for f in d.glob("*.jpg"):
                try:
                    st = f.stat()
                except OSError:
                    continue
                if now - st.st_mtime > days * 86400:
                    f.unlink(missing_ok=True)
                else:
                    files.append((st.st_mtime, st.st_size, f))
                    total += st.st_size
            cap = int(mb * 1048576)
            if total > cap:
                files.sort()
                for _, size, f in files:
                    f.unlink(missing_ok=True)
                    total -= size
                    if total <= cap * 0.9:
                        break

    # ---------- Tổng quan ----------
    def _cg(self, *names):
        for n in names:
            try:
                return Path(n).read_text().strip()
            except Exception:
                pass
        return None

    def host_stats(self):
        """CPU/RAM/ổ đĩa/mạng của container Docker (đọc cgroup nếu có, không thì psutil)."""
        now = time.time()
        out = {"cpu": 0, "ram": 0, "disk": 0, "ramUsed": 0, "ramTotal": 0, "bandwidth": None, "bwUp": None}
        # CPU
        cpu = None
        usage = self._cg("/sys/fs/cgroup/cpu.stat")
        if usage:
            m = re.search(r"usage_usec\s+(\d+)", usage)
            quota = (self._cg("/sys/fs/cgroup/cpu.max") or "max 100000").split()
            ncpu = (os.cpu_count() or 1)
            if quota[0] != "max":
                ncpu = max(0.1, int(quota[0]) / int(quota[1]))
            if m:
                cur = (now, int(m.group(1)))
                prev = getattr(self, "_cpu_prev", None)
                self._cpu_prev = cur
                if prev and cur[0] > prev[0]:
                    cpu = max(0, min(100, (cur[1] - prev[1]) / 1e6 / (cur[0] - prev[0]) / ncpu * 100))
        if cpu is None and psutil:
            cpu = psutil.cpu_percent(None)
        out["cpu"] = round(cpu or 0)
        # RAM
        used = self._cg("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory/memory.usage_in_bytes")
        lim = self._cg("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")
        if psutil:
            vm = psutil.virtual_memory()
            tot = vm.total
            if lim and lim.isdigit() and int(lim) < tot:
                tot = int(lim)
            u = int(used) if used and used.isdigit() else vm.used
            out.update(ram=round(u * 100 / tot), ramUsed=round(u / 2**30, 2), ramTotal=round(tot / 2**30, 1))
            try:
                out["disk"] = round(psutil.disk_usage(self.disk_path).percent)
            except Exception:
                pass
            try:
                n = psutil.net_io_counters()
                prev = getattr(self, "_net_prev", None)
                self._net_prev = (now, n.bytes_recv, n.bytes_sent)
                if prev and now > prev[0]:
                    out["bandwidth"] = round((n.bytes_recv - prev[1]) * 8 / 1e6 / (now - prev[0]), 2)
                    out["bwUp"] = round((n.bytes_sent - prev[2]) * 8 / 1e6 / (now - prev[0]), 2)
            except Exception:
                pass
        return out

    def status(self):
        return {"connected": self.connected, "error": self.error, "cameras": len(self.cams),
                "base": self.base or "", "ws": {"ok": self.ws["ok"], "err": self.ws["err"], "calibrated": bool(self.ws_off), "cams": len(self.ws["states"])}, "updated": self.cams_at, "snapshots": self.snap_supported, "snapshotError": self.snap_err,
                "events": self.ev_msg}

    # ---------- Đọc toàn bộ dữ liệu Milestone cho phép ----------
    DUMP_PATHS = ["/sites", "/managementServers", "/managementServer", "/serverInformation", "/licenses", "/recordingServers", "/failoverGroups",
                  "/hardware", "/cameras", "/microphones", "/speakers", "/metadata", "/inputEvents", "/outputs",
                  "/cameraGroups", "/microphoneGroups", "/speakerGroups", "/metadataGroups", "/inputEventGroups", "/outputGroups", "/deviceGroups",
                  "/storages", "/archiveStorages", "/alarms", "/alarmDefinitions", "/alarmCategories", "/events", "/generalEvents", "/userDefinedEvents",
                  "/analyticsEvents", "/rules", "/timeProfiles", "/notificationProfiles", "/users", "/basicUsers", "/roles", "/clientProfiles",
                  "/views", "/viewGroups", "/smartWall", "/mipKinds", "/stateRetention"]
    CAM_SUB = ["", "/streams", "/recordingStorage", "/storage", "/settings", "/streamSettings", "/motion", "/ptz", "/presets", "/events", "/sequences"]

    def dump(self, limit=5000, budget=150):
        """Gọi mọi endpoint REST mà API Gateway có thể có, phân trang đầy đủ, ghi lại mã trả về và dữ liệu."""
        t0, res = time.time(), {}

        def fetch(path, paged=True):
            items, page, size, status, err = [], 0, 500, 0, ""
            while time.time() - t0 < budget:
                try:
                    st, b = self.call("GET", f"{path}?page={page}&size={size}" if paged else path, timeout=20)
                except MSError as e:
                    return {"status": 0, "error": str(e)[:160], "items": items}
                status = st
                if st >= 400:
                    if page == 0 and paged and st in (400, 405):
                        return fetch(path, False)  # endpoint không hỗ trợ phân trang
                    err = b[:160].decode("utf8", "ignore")
                    break
                try:
                    j = json.loads(b or b"{}")
                except Exception:
                    return {"status": st, "error": "không phải JSON", "items": items}
                rows = arr(j) if isinstance(j, (dict, list)) else []
                if isinstance(j, dict) and not rows and j:
                    rows = [j]
                items.extend(rows)
                if not paged or len(rows) < size or len(items) >= limit:
                    break
                page += 1
            return {"status": status, "error": err, "items": items[:limit], "truncated": len(items) > limit}
        with ThreadPoolExecutor(6) as ex:
            for p, r in zip(self.DUMP_PATHS, ex.map(fetch, self.DUMP_PATHS)):
                res[p] = r
        # từng recording server: ổ lưu trữ, thiết bị
        for rs in res.get("/recordingServers", {}).get("items", [])[:10]:
            rid = rs.get("id")
            if rid:
                for sub in ("/storages", "/hardware", "/cameras"):
                    res[f"/recordingServers/{rid}{sub}"] = fetch(f"/recordingServers/{rid}{sub}")
        # chi tiết từng camera; thăm dò thêm các nhánh con trên camera đầu tiên, nhánh nào có dữ liệu thì áp dụng cho mọi camera
        cams = res.get("/cameras", {}).get("items", [])
        subs = [""]
        if cams:
            for sub in self.CAM_SUB[1:]:
                r = fetch(f"/cameras/{cams[0]['id']}{sub}", False)
                res[f"/cameras/{{id}}{sub}  (thăm dò camera đầu)"] = {k: r[k] for k in ("status", "error")} | {"items": r["items"][:1]}
                if r["status"] == 200 and r["items"]:
                    subs.append(sub)
        det = {}
        todo = [(c["id"], sub) for c in cams for sub in subs if c.get("id")]
        with ThreadPoolExecutor(6) as ex:
            for (cid, sub), r in zip(todo, ex.map(lambda t: fetch(f"/cameras/{t[0]}{t[1]}", False), todo)):
                det.setdefault(cid, {})[sub or "detail"] = r["items"][0] if len(r["items"]) == 1 else r["items"]
        res["cameraDetails"] = {"status": 200, "error": "", "items": [{"id": k, "name": next((c.get("displayName") or c.get("name") for c in cams if c.get("id") == k), ""), **v} for k, v in det.items()]}
        return {"at": time.time(), "base": self.base, "rest": self.rest, "seconds": round(time.time() - t0, 1), "data": res}

    # ---------- Chẩn đoán: xem phản hồi thật của máy chủ Milestone ----------
    def diag(self):
        out, base = [], effective_url(self.cfg().get("url"))
        out.append({"path": "Địa chỉ đang dùng", "status": 200, "ms": 0, "sample": base or "(trống)"})

        def plain(path):
            t = time.time()
            try:
                with self._open(urllib.request.Request(base + path), 8) as r:
                    st, b = r.status, r.read(200)
            except urllib.error.HTTPError as e:
                st, b = e.code, e.read(200)
            except Exception as e:
                return {"path": path, "status": 0, "ms": 0, "sample": str(e)}
            return {"path": path, "status": st, "ms": int((time.time() - t) * 1000), "sample": b.decode("utf8", "ignore")}
        # không cần đăng nhập: xem máy chủ có API Gateway không
        for p in ("/api/.well-known/uris", "/.well-known/uris", "/installation/Admin/default-en-US.htm"):
            out.append(plain(p))
        # dò các cổng thường gặp của API Gateway trên cùng máy
        host = urllib.parse.urlparse(base).hostname
        if host:
            ctx = ssl._create_unverified_context()

            def scan(sp):
                u = f"{sp[0]}://{host}:{sp[1]}/api/.well-known/uris"
                try:
                    with urllib.request.urlopen(urllib.request.Request(u), timeout=3, context=ctx) as r:
                        return {"path": u, "status": r.status, "ms": 0, "sample": r.read(120).decode("utf8", "ignore")}
                except urllib.error.HTTPError as e:
                    return {"path": u, "status": e.code, "ms": 0, "sample": "có máy chủ web trả lời nhưng không có API Gateway ở đường dẫn này"}
                except Exception:
                    return {"path": u, "status": 0, "ms": 0, "sample": "không kết nối được (cổng đóng hoặc chưa NAT)"}
            with ThreadPoolExecutor(7) as ex:
                out.extend(ex.map(scan, [("http", 80), ("https", 443), ("http", 8080), ("https", 8443),
                                         ("http", 8081), ("http", 8082), ("http", 8600)]))
        # kiểm tra kết nối TCP tới các cổng dịch vụ Milestone (từ máy chạy Dashboard)
        if host:
            def tcp(sp):
                port, name = sp
                try:
                    socket.create_connection((host, port), timeout=3).close()
                    return {"path": f"TCP {host}:{port}  {name}", "status": 200, "ms": 0, "sample": "MỞ"}
                except Exception:
                    return {"path": f"TCP {host}:{port}  {name}", "status": 0, "ms": 0, "sample": "ĐÓNG hoặc không tới được"}
            with ThreadPoolExecutor(8) as ex:
                out.extend(ex.map(tcp, MS_PORTS))
        # thăm dò Recording Server (cổng 7563): xem nó nói giao thức gì khi gọi HTTP
        if host:
            ctx = ssl._create_unverified_context()
            for sc in ("http", "https"):
                for path in ("/", "/ImageServer", "/api/rest/v1/cameras"):
                    u = f"{sc}://{host}:7563{path}"
                    try:
                        with urllib.request.urlopen(urllib.request.Request(u), timeout=5, context=ctx) as r:
                            out.append({"path": f"7563 {u}", "status": r.status, "ms": 0,
                                        "sample": f"{dict(r.headers)} | {r.read(150).decode('utf8', 'ignore')}"})
                    except urllib.error.HTTPError as e:
                        out.append({"path": f"7563 {u}", "status": e.code, "ms": 0, "sample": f"{dict(e.headers)} | {e.read(150).decode('utf8', 'ignore')}"})
                    except Exception as e:
                        out.append({"path": f"7563 {u}", "status": 0, "ms": 0, "sample": str(e)[:120]})
        try:
            self.login()
            out.append({"path": "Đăng nhập (IDP)", "status": 200, "ms": 0, "sample": f"OK qua {self.turl}"})
        except MSError as e:
            out.append({"path": "Đăng nhập (IDP)", "status": 0, "ms": 0, "sample": str(e)})
            return out
        probes = ["/sites", "/cameras?page=0&size=2", "/hardware?page=0&size=1", "/recordingServers", "/alarms?page=0&size=2"]
        for p in probes:
            t = time.time()
            try:
                st, b = self.call("GET", p)
                out.append({"path": p, "status": st, "ms": int((time.time() - t) * 1000), "sample": b[:500].decode("utf8", "ignore")})
            except MSError as e:
                out.append({"path": p, "status": 0, "ms": 0, "sample": str(e)})
        out.append({"path": "Tên alarm đã thấy (số lượng)", "status": 200, "ms": 0,
                    "sample": json.dumps(self.alarm_names, ensure_ascii=False)[:800] or "(chưa có)"})
        for sm in self.alarm_samples:
            out.append({"path": f"Mẫu alarm → loại {sm['cat']}", "status": 200, "ms": 0, "sample": sm["raw"]})
        out.append({"path": "Đánh giá từng camera (online/offline và lý do)", "status": 200, "ms": 0,
                    "sample": "\n".join(f"{'ON ' if self.verdict(c)[0] else 'OFF'} {c['name']}: {self.verdict(c)[1]}" for c in self.cams if c["enabled"])[:3500]})
        out.append({"path": "Camera lỗi ảnh (lý do gần nhất)", "status": 200, "ms": 0,
                    "sample": "; ".join(f"{c['name']}: {self.lasterr[c['id']][:80]}" for c in self.cams if self.lasterr.get(c["id"]))[:900] or "không có"})
        w = self.ws
        types = {}
        for cid_, st in w["states"].items():
            for g_, v_ in st.items():
                types.setdefault(f"{g_}/{v_['type']}", []).append(next((c["name"] for c in self.cams if c["id"] == cid_), cid_))
        out.append({"path": "WebSocket trạng thái VMS", "status": 200 if w["ok"] else 0, "ms": 0,
                    "sample": f"{'đang nhận' if w['ok'] else 'lỗi'}: {w['err'] or ''} | camera có trạng thái: {len(w['states'])} | đã học loại 'mất kết nối': {sorted(self.ws_off) or 'chưa'}"})
        for k_, names_ in list(types.items())[:12]:
            out.append({"path": f"Trạng thái {k_}", "status": 200, "ms": 0, "sample": f"{len(names_)} camera: " + ", ".join(names_[:6])})
        out.append({"path": "Tiền tố REST đang dùng", "status": 200 if self.rest else 0, "ms": 0, "sample": self.rest or "không tìm thấy (mọi endpoint REST trả 404)"})
        if self.cams:
            try:
                out.append({"path": "snapshot JpegGetLive", "status": 200, "ms": 0, "sample": f"OK, {len(self.grab(self.cams[0]['id']))} byte JPEG"})
            except Exception as e:
                out.append({"path": "snapshot JpegGetLive", "status": 0, "ms": 0, "sample": str(e)})
        return out

    # ---------- Luồng nền ----------
    def start(self):
        threading.Thread(target=self._loop_main, daemon=True).start()
        threading.Thread(target=self._loop_snap, daemon=True).start()
        threading.Thread(target=self._loop_events, daemon=True).start()
        self.nvr.start()
        threading.Thread(target=self._loop_probe, daemon=True).start()
        threading.Thread(target=self.ws_run, daemon=True).start()

    def _configured(self):
        c = self.cfg()
        if c.get("url") and c.get("user"):
            return True
        self.connected, self.error = False, "Chưa cấu hình kết nối VMS"
        return False

    def _loop_events(self):
        """Đọc alarm/ANPR từ Milestone ở luồng riêng (không chờ đồng bộ camera, dọn dẹp, chụp ảnh)."""
        while True:
            try:
                if self._configured():
                    self.poll_events()
                    self.ev_at = time.time()
            except Exception as e:
                self.ev_msg = "Đọc sự kiện lỗi: " + str(e)[:80]
                time.sleep(3)
            time.sleep(1.0)

    def _loop_main(self):
        last_cam = last_ev = last_clean = 0
        while True:
            try:
                if self._configured():
                    now = time.time()
                    if self.force.is_set():
                        self.force.clear()
                        last_cam = last_ev = 0
                    if now - last_cam > 300:
                        self.sync_cameras()
                        last_cam = now
                    if not getattr(self, "_bf", False) and self.cams:
                        self._bf = True
                        threading.Thread(target=self._backfill_bg, daemon=True).start()
                    if now - last_clean > 3600 and not getattr(self, "_cl_run", False):
                        last_clean = now
                        self._cl_run = True  # dọn dẹp chạy luồng riêng: quét hàng trăm nghìn file không được chặn việc nhận cảnh báo

                        def _clean():
                            try:
                                self.cleanup()
                            except Exception:
                                pass
                            self._cl_run = False
                        threading.Thread(target=_clean, daemon=True).start()
                    self.connected, self.error = True, ""
            except Exception as e:
                self.connected, self.error = False, str(e)
                time.sleep(10)
            time.sleep(1)

    def _backfill_bg(self):
        try:
            n = self.backfill()
            self.ev_msg = f"OK (đã nạp lại {n} alarm lịch sử)"
        except Exception as e:
            self.ev_msg = f"Nạp lịch sử alarm lỗi: {str(e)[:80]}"

    def _loop_snap(self):
        last = 0
        while True:
            try:
                if self.connected and self.cams:
                    every = max(2, int(self.cfg().get("snap_interval") or 10))
                    bo = getattr(self, "boost", None)
                    if bo and bo[0] > time.time():
                        every = min(every, bo[1])
                    if time.time() - last > every:
                        self.snap_cycle()
                        last = time.time()
            except Exception as e:
                self.snap_err = str(e)
            time.sleep(1)
