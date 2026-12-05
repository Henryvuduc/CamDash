#!/usr/bin/env python3
"""Service cầu nối của Dashboard: đăng nhập, phân quyền, tài khoản, cấu hình.
Chạy:  pip install fastapi uvicorn
       uvicorn server:app --host 0.0.0.0 --port 8000
Mặc định đăng nhập admin / admin lần đầu. Đặt dashboard.html cùng thư mục. Chạy sau HTTPS thì đặt COOKIE_SECURE=1."""
import asyncio, os, re, unicodedata, ssl, json, time, hmac, struct, hashlib, secrets, sqlite3, shutil, tarfile, threading, io, urllib.parse, urllib.request
from pathlib import Path
from fastapi import FastAPI, Request, Response, HTTPException, Depends
from fastapi.responses import FileResponse, StreamingResponse, PlainTextResponse
from pydantic import BaseModel
import milestone
import mobile
import plateocr

BASE = Path(__file__).parent
DB = os.getenv("DASH_DB", str(BASE / "dashboard.db"))
SECURE = os.getenv("COOKIE_SECURE", "0") == "1"
LEVEL = {"xem": 1, "vanhanh": 2, "quantri": 3}
from contextlib import asynccontextmanager


@asynccontextmanager
async def _lifespan(_app):
    """Khởi tạo CSDL và luồng nền khi máy chủ bật (thay cho @app.on_event đã bị loại khỏi Starlette 1.x)."""
    init()
    yield


app = FastAPI(docs_url=None, redoc_url=None, lifespan=_lifespan)

from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import JSONResponse


class SelectiveGZip:
    """Nén gzip cho JSON và văn bản (danh sách sự kiện, camera, báo cáo...). Bỏ qua luồng hình, ảnh và tải về để không làm chậm."""
    SKIP = ("/api/live", "/api/grid", "/api/stream", "/api/shot", "/api/snapshot", "/api/frame", "/api/backups", "/api/ms/dump", "/api/rtc", "/icon")

    def __init__(self, app):
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/" and not scope["path"].startswith(self.SKIP):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(SelectiveGZip)
MAPDIR = Path(os.getenv("DASH_MAPS", str(Path(DB).parent / "maps")))
# Thư mục trao đổi với tiến trình cập nhật chạy ngoài container (bind-mount ra máy chủ).
UPDDIR = Path(os.getenv("DASH_UPDATE", str(Path(DB).parent / "update")))
MAX_MAP = int(os.getenv("MAX_MAP_MB", "800")) * 1048576
CODE = re.compile(r"[a-z0-9-]{2,40}")
BACKDIR = Path(os.getenv("DASH_BACKUPS", str(Path(DB).parent / "backups")))
VERSION = "1.12.88-tm"



def q(sql, a=(), one=False):
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        cur = c.execute(sql, a)
        c.commit()
        return cur.fetchone() if one else cur.fetchall()
    finally:
        c.close()


def sha(t): return hashlib.sha256(t.encode()).hexdigest()


def hash_pw(p, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.scrypt(p.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_pw(p, stored):
    s, h = stored.split("$")
    return secrets.compare_digest(hash_pw(p, bytes.fromhex(s)).split("$")[1], h)


@app.exception_handler(Exception)
async def _err500(req: Request, exc: Exception):
    import traceback
    traceback.print_exception(exc)
    return JSONResponse({"detail": f"Lỗi máy chủ: {type(exc).__name__}: {str(exc)[:200]}"}, status_code=500)


def init():
    q("create table if not exists users(username text primary key,name text,role text,pw text)")
    q("create table if not exists sessions(tid text primary key,user text,exp real)")
    q("create table if not exists kv(k text primary key,v text)")
    q("create table if not exists log(t real,ip text,user text,ok int)")
    q("create table if not exists events(uid text primary key,ts real,cam text,cat text,title text,place text,plate text default '',shot text default '')")
    for col in ("plate", "shot", "extra"):
        try:
            q(f"alter table events add column {col} text default ''")
        except sqlite3.OperationalError:
            pass  # đã có cột (DB tạo từ bản mới)
    q("create index if not exists ev_plate on events(plate,ts)")
    q("create index if not exists ev_ts on events(ts)")  # số liệu hôm nay và dọn 90 ngày không phải quét cả bảng
    threading.Thread(target=learner_cleanup, daemon=True).start()
    threading.Thread(target=learner_ocr_worker, daemon=True).start()  # cắt biển thật + OCR cho lượt "TAPLAI"  # xử lý các lượt "TAPLAI" đã lưu trước đây
    q("create table if not exists devmeta(cam text primary key,install text,warranty text,serial text,vendor text,cycle int,last_maint text,next_maint text,note text)")
    q("create table if not exists maintlog(id integer primary key autoincrement,cam text,day text,who text,what text)")
    q("create table if not exists cammeta(cam text primary key,num int,lat real,lng real,dir real,fov real,depth real,layer text,zone text,ai int)")
    q("create table if not exists camlog(id integer primary key autoincrement,cam text,t0 real,t1 real)")
    q("create index if not exists camlog_cam on camlog(cam,t0)")
    BACKDIR.mkdir(parents=True, exist_ok=True)
    UPDDIR.mkdir(parents=True, exist_ok=True)
    CL.start()
    threading.Thread(target=lambda: (time.sleep(5), fix_future_events()), daemon=True).start()  # sửa sự kiện giờ-tương-lai còn sót
    threading.Thread(target=monitor_loop, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    threading.Thread(target=drive_loop, daemon=True).start()
    q("create table if not exists maps(code text primary key,name text,version text,size int,bbox text,sha text,active int)")
    MAPDIR.mkdir(parents=True, exist_ok=True)
    if not q("select 1 from users", one=True):
        pw = os.getenv("ADMIN_PASSWORD", "admin")
        q("insert into users values('admin','Quản trị hệ thống','quantri',?)", (hash_pw(pw),))
        print(f"\n== Đã tạo tài khoản admin / {pw}. Hãy đổi mật khẩu sau khi đăng nhập. ==\n")
    if os.getenv("RESET_ADMIN_PASSWORD"):  # đặt lại mật khẩu admin, dùng xong nên bỏ biến này
        q("update users set pw=? where username='admin'", (hash_pw(os.environ["RESET_ADMIN_PASSWORD"]),))
        q("delete from sessions where user='admin'")
        print("== Đã đặt lại mật khẩu admin ==")


SESSION_LIFE = int(float(os.getenv("SESSION_DAYS", "30")) * 86400)


def current(req: Request):
    t = req.cookies.get("sid")
    r = t and q("select u.username,u.name,u.role,s.exp from sessions s join users u "
                "on u.username=s.user where s.tid=?", (sha(t),), one=True)
    if not r or r["exp"] < time.time():
        raise HTTPException(401, "Chưa đăng nhập hoặc phiên đã hết hạn")
    if r["exp"] - time.time() < SESSION_LIFE - 3600:  # gia hạn trượt, tối đa mỗi giờ một lần
        q("update sessions set exp=? where tid=?", (time.time() + SESSION_LIFE, sha(t)))
    return dict(r)


def need(level):
    def dep(u=Depends(current)):
        if LEVEL[u["role"]] < level:
            raise HTTPException(403, "Không đủ quyền")
        return u
    return dep


fails = {}  # (ip, user) -> [số lần sai, khóa đến]


class Login(BaseModel):
    username: str
    password: str
    remember: bool = False


@app.post("/api/login")
def login(b: Login, req: Request, res: Response):
    ip = req.client.host if req.client else "?"
    key = (ip, b.username.lower())
    f = fails.get(key, [0, 0])
    if f[1] > time.time():
        raise HTTPException(429, f"Sai quá nhiều lần. Thử lại sau {int(f[1]-time.time())+1} giây")
    u = q("select * from users where username=?", (b.username,), one=True)
    ok = bool(u) and check_pw(b.password, u["pw"])
    try:
        q("insert into log(t,ip,user,ok) values(?,?,?,?)", (time.time(), ip, b.username, int(ok)))
    except Exception as e:  # ghi nhật ký lỗi không được làm hỏng đăng nhập
        print("[login] không ghi được nhật ký:", repr(e))
    if not ok:
        f[0] += 1
        if f[0] >= 5:
            f = [0, time.time() + 300]
        fails[key] = f
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu")
    fails.pop(key, None)
    tok = secrets.token_urlsafe(32)
    life = SESSION_LIFE  # luôn ghi nhớ đăng nhập (mỗi lần mở trang được gia hạn)
    q("delete from sessions where exp<?", (time.time(),))
    q("insert into sessions values(?,?,?)", (sha(tok), u["username"], time.time() + life))
    res.set_cookie("sid", tok, max_age=life, httponly=True, samesite="lax", secure=SECURE)
    return {"ok": True}


@app.post("/api/logout")
def logout(req: Request, res: Response):
    t = req.cookies.get("sid")
    if t:
        q("delete from sessions where tid=?", (sha(t),))
    res.delete_cookie("sid")
    return {"ok": True}


@app.get("/api/me")
def me(req: Request, res: Response, u=Depends(current)):
    t = req.cookies.get("sid")
    if t:  # gia hạn cả cookie trên trình duyệt
        res.set_cookie("sid", t, max_age=SESSION_LIFE, httponly=True, samesite="lax", secure=SECURE)
    row = q("select pw from users where username=?", (u["username"],), one=True)
    return {"username": u["username"], "name": u["name"], "role": u["role"],
            "weak": check_pw("admin", row["pw"])}


class Pw(BaseModel):
    current: str
    new: str


@app.post("/api/me/password")
def my_password(b: Pw, u=Depends(current)):
    row = q("select pw from users where username=?", (u["username"],), one=True)
    if not check_pw(b.current, row["pw"]):
        raise HTTPException(400, "Mật khẩu hiện tại không đúng")
    if len(b.new) < 8:
        raise HTTPException(400, "Mật khẩu mới cần ít nhất 8 ký tự")
    q("update users set pw=? where username=?", (hash_pw(b.new), u["username"]))
    return {"ok": True}


class User(BaseModel):
    username: str
    name: str = ""
    role: str = "xem"
    password: str = ""


@app.get("/api/users")
def users(u=Depends(need(3))):
    return [dict(r) for r in q("select username,name,role from users order by username")]


@app.post("/api/users")
def save_user(b: User, u=Depends(need(3))):
    if not re.fullmatch(r"[\w.-]{3,32}", b.username):
        raise HTTPException(400, "Tên đăng nhập 3-32 ký tự, không dấu, không khoảng trắng")
    if b.role not in LEVEL:
        raise HTTPException(400, "Quyền không hợp lệ")
    old = q("select * from users where username=?", (b.username,), one=True)
    if not old and len(b.password) < 8:
        raise HTTPException(400, "Tài khoản mới cần mật khẩu ít nhất 8 ký tự")
    if b.password and len(b.password) < 8:
        raise HTTPException(400, "Mật khẩu cần ít nhất 8 ký tự")
    if old and old["role"] == "quantri" and b.role != "quantri" and \
            q("select count(*) c from users where role='quantri'", one=True)["c"] < 2:
        raise HTTPException(400, "Phải còn ít nhất một tài khoản Quản trị")
    if old:
        q("update users set name=?,role=? where username=?", (b.name, b.role, b.username))
        if b.password:
            q("update users set pw=? where username=?", (hash_pw(b.password), b.username))
            q("delete from sessions where user=?", (b.username,))
    else:
        q("insert into users values(?,?,?,?)", (b.username, b.name, b.role, hash_pw(b.password)))
    return {"ok": True}


@app.delete("/api/users/{name}")
def del_user(name: str, u=Depends(need(3))):
    if name == u["username"]:
        raise HTTPException(400, "Không thể xóa chính mình")
    q("delete from sessions where user=?", (name,))
    q("delete from users where username=?", (name,))
    return {"ok": True}


@app.get("/api/config")
def get_config(u=Depends(need(1))):
    r = q("select v from kv where k='config'", one=True)
    return json.loads(r["v"]) if r else {}


@app.put("/api/config")
async def put_config(req: Request, u=Depends(need(3))):
    raw = await req.body()
    if len(raw) > 8_000_000:
        raise HTTPException(413, "Cấu hình quá lớn")
    d = json.loads(raw)
    if not isinstance(d, dict):
        raise HTTPException(400, "Sai định dạng")
    d.pop("accounts", None)
    q("insert or replace into kv values('config',?)", (json.dumps(d, ensure_ascii=False),))
    return {"ok": True}


class MS(BaseModel):
    url: str
    user: str
    password: str = ""
    ai_keywords: str = "AI,LPR"
    snap_interval: int = 10


def ms_cfg():
    r = q("select v from kv where k='milestone'", one=True)
    return json.loads(r["v"]) if r else {}


# ---------- Xe tập lái: camera đọc nhầm biển "TẬP LÁI" trên nóc/đầu xe thành biển số ("TAPLAI", "TAP LAI"...) ----------
# Cách xử lý: bỏ kết quả "TAPLAI"; tìm lượt đọc biển thật của CÙNG chiếc xe (cùng camera, cách vài giây, cùng màu/kiểu xe)
# rồi gộp vào lượt đó (đánh dấu là xe tập lái). Không tìm được thì giữ lượt xe nhưng để trống biển số (không tính là biển).
LEARNER_WIN = 8  # giây


def is_learner(p):
    x = re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFD", str(p or "")).encode("ascii", "ignore").decode().upper())
    return bool(x) and ("TAPLAI" in x or re.fullmatch(r"T[A4][PB][L1I][A4][I1L]?", x) is not None)


def _ex(s):
    try:
        return json.loads(s or "{}") or {}
    except Exception:
        return {}


def resolve_learners(c, t0, t1):
    """Xe tập lái trong khoảng [t0, t1]: GIỮ lượt "TAPLAI" để tra cứu được, nhưng tìm lượt đọc biển thật của cùng xe
    (cùng camera, cách vài giây, cùng màu) để lấy biển thật và ảnh biển thật. Lượt TAPLAI đã ghép được đánh dấu dup=1
    để báo cáo không đếm hai lần. Trả về (ghép được, chưa rõ biển)."""
    merged = unknown = 0
    cand = c.execute("select uid,ts,cam,cat,plate,extra from events where ts>=? and ts<=? and cat in ('car','vehicle','bike')",
                     (t0 - LEARNER_WIN, t1 + LEARNER_WIN)).fetchall()
    for uid, ts, cam, cat, plate, extra in cand:
        ex = _ex(extra)
        if not (t0 <= ts <= t1) or not (is_learner(plate) or (ex.get("tl") == 1 and not plate)):
            continue
        if ex.get("realUid") or ex.get("realSrc") == "tay":
            continue  # đã ghép hoặc người dùng đã nhập tay
        best, bs = None, 0
        for u2, ts2, cam2, cat2, p2, ex2s in cand:
            if u2 == uid or cam2 != cam or cat2 == "bike" or abs(ts2 - ts) > LEARNER_WIN or not p2 or not PLATE_OK.fullmatch(p2):
                continue
            ex2 = _ex(ex2s)
            sc = LEARNER_WIN + 2 - abs(ts2 - ts)
            col, col2 = str(ex.get("color", "")).lower(), str(ex2.get("color", "")).lower()
            if col and col2 and "unknown" not in (col, col2) and "không" not in col + col2:
                sc += 3 if col == col2 else -5  # khác màu: nhiều khả năng là xe khác
            if ex.get("vt") and ex.get("vt") == ex2.get("vt"):
                sc += 1
            if ex2.get("tlFrom") and ex2.get("tlFrom") != uid:
                sc -= 5  # biển này đã được ghép với một lượt tập lái khác
            if sc > bs:
                best, bs = (u2, p2, ex2), sc
        ex.update({"tl": 1, "learner": 1, "raw": ex.get("raw") or plate})
        if best and bs >= 6:
            u2, p2, ex2 = best
            ex.update({"realPlate": p2, "realUid": u2, "dup": 1, "realSrc": "ghép"})
            ex2.update({"learner": 1, "tlFrom": uid})
            c.execute("update events set extra=? where uid=?", (json.dumps(ex2, ensure_ascii=False), u2))
            merged += 1
        else:
            unknown += 1
        c.execute("update events set plate='TAPLAI', title=?, extra=? where uid=?",
                  ("Xe tập lái" + (" – biển thật " + ex["realPlate"] if ex.get("realPlate") else " (chưa đọc được biển thật)"),
                   json.dumps(ex, ensure_ascii=False), uid))
    return merged, unknown


def store_events(rows):
    rows = [tuple(r) + ("",) * (9 - len(r)) for r in rows]
    if rows:
        c = sqlite3.connect(DB)
        try:
            c.executemany("insert or replace into events(uid,ts,cam,cat,title,place,plate,shot,extra) values(?,?,?,?,?,?,?,?,?)", rows)
            try:
                tss = [r[1] for r in rows if isinstance(r[1], (int, float))]
                if tss and any(r[6] and r[3] != "bike" for r in rows):  # có biển ô tô mới (hoặc "TAPLAI"): xử lý quanh khoảng đó
                    resolve_learners(c, min(tss) - LEARNER_WIN, max(tss) + LEARNER_WIN)
            except Exception as e:
                print("[xe tập lái] lỗi:", repr(e))
            c.execute("delete from events where ts<?", (time.time() - 90 * 86400,))
            c.commit()
        finally:
            c.close()


def learner_cleanup():
    """Chạy một lần khi khởi động: xử lý các lượt "TAPLAI" đã lưu từ trước (90 ngày)."""
    try:
        c = sqlite3.connect(DB)
        try:
            m, u = resolve_learners(c, time.time() - 91 * 86400, time.time() + 60)
            c.commit()
            if m or u:
                print(f"[xe tập lái] gộp {m} lượt với biển thật, {u} lượt chưa rõ biển")
        finally:
            c.close()
    except Exception as e:
        print("[xe tập lái] dọn lỗi:", repr(e))



# ---------- Xe tập lái: loại biển "TẬP LÁI" (nền xanh chữ trắng), cắt biển thật và đọc lại bằng OCR ----------
OCR_LOG = []


def _learner_imgs(uid):
    """Ảnh để tìm biển thật, theo thứ tự ưu tiên:
    1. ảnh toàn cảnh GỐC (độ phân giải đầy đủ) đính kèm alarm trong Milestone,
    2. ảnh toàn cảnh đã lưu (thu nhỏ) nếu Milestone không trả ảnh,
    3. ảnh cận biển camera gửi (thường có cả biển TẬP LÁI) – dự phòng."""
    d, f = _pcrop_file(uid)
    orig = d / (f.stem + "_goc.jpg")
    try:
        scene, plate = CL._alarm_imgs(uid)
    except Exception:
        scene, plate = None, None
    out = []
    if scene:
        out.append(("toancanh", scene))
    else:  # không có ảnh đính kèm alarm: ảnh đã lưu, hoặc lấy khung hình đã ghi đúng thời điểm (độ phân giải đầy đủ)
        sf, raw = _ensure_shot(uid)
        if raw:
            out.append(("toancanh", raw))
        elif sf:
            out.append(("toancanh", sf.read_bytes()))
    if not orig.exists():  # giữ ảnh cận biển gốc của camera (có biển TẬP LÁI) trước khi thay bằng ảnh biển thật
        b = plate or (f.read_bytes() if f.exists() else None)
        if b:
            d.mkdir(parents=True, exist_ok=True)
            orig.write_bytes(b)
    if orig.exists():
        out.append(("bien", orig.read_bytes()))
    return out


PRIOR = {"t": 0, "v": None}


def plate_prior():
    """Mã tỉnh và chữ seri hay gặp ở chính hệ thống này (7 ngày, camera đọc chuẩn): giúp OCR chọn đúng khi ảnh mờ."""
    if PRIOR["v"] is not None and time.time() - PRIOR["t"] < 600:
        return PRIOR["v"]
    pv, ps = {}, {}
    for r in q("select substr(plate,1,2) p, substr(plate,3,1) s, count(*) n from events where ts>? and plate glob '[0-9][0-9][A-Z]*' "
               "and cat!='bike' group by p, s", (time.time() - 7 * 86400,)):
        pv[r["p"]] = pv.get(r["p"], 0) + r["n"]
        ps[r["s"]] = ps.get(r["s"], 0) + r["n"]
    norm = lambda d: {k: v / float(max(d.values())) for k, v in d.items()} if d else {}
    PRIOR.update(t=time.time(), v={"prov": norm(pv), "ser": norm(ps)})
    return PRIOR["v"]


OCR_MIN = int(os.environ.get("OCR_MIN_CONF", "80"))  # độ tin cậy tối thiểu (%) để tự nhận kết quả OCR là biển thật
OCR_VER = 5  # đổi thuật toán đọc: các lượt TAPLAI đã đọc bằng bản cũ được đọc lại


def _learner_link(c, uid, ex, plate, src, tail="", need_match=False):
    """Gán biển thật cho lượt TAPLAI. Cùng camera trong 60 giây có lượt camera đọc ra biển (gần) giống,
    hoặc trùng dãy số cuối (khi OCR không đọc đủ biển), thì lấy biển camera đọc và ghép hai lượt (không đếm hai lần)."""
    r = c.execute("select ts,cam from events where uid=?", (uid,)).fetchone()
    if not r:
        return
    ts, cam = r
    if not ex.get("realUid") and (plate or len(tail) >= 4):
        best = None
        for u2, ts2, p2, ex2s in c.execute("select uid,ts,plate,extra from events where cam=? and ts between ? and ? and uid!=? and plate!='' and plate!='TAPLAI'",
                                           (cam, ts - 60, ts + 60, uid)).fetchall():
            if not PLATE_OK.fullmatch(p2) or _ex(ex2s).get("tlFrom") not in (None, uid):
                continue
            ok = (plate and plateocr.similar(plate, p2)) or (len(tail) >= 4 and "?" not in tail and p2.endswith(tail))
            if ok and (best is None or abs(ts2 - ts) < best[0]):
                best = (abs(ts2 - ts), u2, p2, ex2s)
        if best:
            _, u2, p2, ex2s = best
            ex2 = _ex(ex2s)
            ex2.update({"learner": 1, "tlFrom": uid})
            c.execute("update events set extra=? where uid=?", (json.dumps(ex2, ensure_ascii=False), u2))
            ex.update({"realUid": u2, "dup": 1})
            src += "+ghép"
            plate = p2  # camera đọc biển thật đáng tin hơn OCR
    if need_match and "+ghép" not in src:
        plate = ""  # OCR chưa đủ tin cậy và không khớp lượt camera đọc: chỉ để gợi ý (ex.ocr), không tự nhận
    if plate and ex.get("realPlate") and ex.get("realUid") and src.startswith("ocr") and "+ghép" not in src:
        ex["ocrAgree"] = int(plateocr.similar(plate, ex["realPlate"]))  # đã ghép theo thời gian/màu: giữ biển camera đọc
    elif plate:
        ex.update({"realPlate": plate, "realSrc": src})
    c.execute("update events set title=?, extra=? where uid=?",
              ("Xe tập lái" + (" – biển thật " + ex["realPlate"] if ex.get("realPlate") else " (chưa đọc được biển thật)"),
               json.dumps(ex, ensure_ascii=False), uid))


def learner_ocr(uid, force=False):
    """Một lượt TAPLAI: trên ảnh toàn cảnh tìm biển nền xanh chữ trắng (TẬP LÁI), quét quanh đó biển nền trắng/vàng chữ đen,
    cắt biển thật từ chính ảnh toàn cảnh rồi đọc (so khớp mẫu + Tesseract). Trả về kết quả (dict)."""
    if not plateocr.OK:
        return {"ok": False, "error": "Máy chủ chưa có OpenCV/Tesseract"}
    r = q("select extra from events where uid=?", (uid,), one=True)
    if not r:
        return {"ok": False, "error": "Không có sự kiện"}
    ex = _ex(r["extra"])
    if ex.get("ocrDone") and ex.get("ocrV") == OCR_VER and not force:
        return {"ok": True, "skip": True}
    if ex.get("realSrc") in ("ocr", "ocr-cắt tay"):  # kết quả OCR cũ (chưa được người hay camera xác nhận): bỏ để đọc lại
        ex.pop("realPlate", None); ex.pop("realSrc", None)
    prior = plate_prior()
    found = []
    for src, img in _learner_imgs(uid):
        try:
            x = plateocr.analyse(img, scene=(src == "toancanh"), prior=prior)
        except Exception as e:
            x = None
            OCR_LOG.append([time.time(), uid, src, "lỗi " + repr(e)])
        if x and x.get("box"):
            x["src"] = src
            found.append(x)
            if x.get("plate") and x.get("conf", 0) >= 70:
                break  # đọc chắc chắn: không cần thử ảnh khác
    ex["ocrDone"] = 1
    ex["ocrV"] = OCR_VER
    ex["ocrTry"] = ex.get("ocrTry", 0) + 1
    out = {"ok": True, "found": bool(found), "plate": ""}
    res = None
    if found:
        crop = next((x for x in found if x["src"] == "toancanh"), found[0])  # ảnh biển cắt từ ảnh toàn cảnh (nét hơn)
        res = max(found, key=lambda x: (bool(x.get("plate")), x.get("conf", 0)))  # kết quả đọc tốt nhất
        reads = [x["plate"] for x in found if x.get("plate")]
        if len(reads) > 1 and reads[0] == reads[1]:
            res = dict(res, conf=min(99, res.get("conf", 0) + 15))  # ảnh toàn cảnh và ảnh cận biển đọc ra cùng biển: tin cậy hơn
        elif len(reads) > 1:
            res = dict(res, conf=max(0, min(x.get("conf", 0) for x in found if x.get("plate")) - 10))  # hai ảnh đọc khác nhau: cần người xác nhận
        d, f = _pcrop_file(uid)
        d.mkdir(parents=True, exist_ok=True)
        f.write_bytes(crop["crop"])  # ảnh biển thật (đã loại biển TẬP LÁI) thay cho ảnh camera gửi
        ex["pcReal"] = 1
        ex["ocr"] = {"plate": res["plate"], "conf": res.get("conf", 0), "tail": res.get("tail", ""), "src": res["src"], "cropSrc": crop["src"],
                     "rapid": res.get("rapid") or (crop.get("rapid") or {}),
                     "fixSeries": res.get("fixSeries", ""),
                     "box": crop["box"], "sign": crop["sign"], "raw": res["raw"][:80]}
        out.update(plate=res["plate"], conf=res.get("conf", 0), src=res["src"])
    c = sqlite3.connect(DB)
    try:
        if ex.get("realSrc") == "tay" or not res:  # người dùng đã nhập tay: không ghi đè
            c.execute("update events set extra=? where uid=?", (json.dumps(ex, ensure_ascii=False), uid))
        else:
            _learner_link(c, uid, ex, res["plate"], "ocr", res.get("tail", ""), need_match=res.get("conf", 0) < OCR_MIN)
        c.commit()
    finally:
        c.close()
    OCR_LOG.append([time.time(), uid, out.get("src", ""), out.get("plate", ""), out.get("conf", 0), (res or {}).get("raw", "")[:50]])
    del OCR_LOG[:-200]
    return out


def learner_ocr_worker():
    """Chạy nền: mọi lượt TAPLAI chưa đọc lại (cả dữ liệu cũ 90 ngày) được cắt biển thật và OCR."""
    if not plateocr.OK:
        print("[xe tập lái] chưa có OpenCV/Tesseract: bỏ qua bước OCR biển thật")
        return
    time.sleep(20)
    while True:
        try:
            rows = q("select uid from events where plate='TAPLAI' and coalesce(extra,'') not like ? and coalesce(extra,'') not like '%\"realSrc\": \"tay\"%' and ts>? order by ts desc limit 20",
                     ('%"ocrV": ' + str(OCR_VER) + '%', time.time() - 90 * 86400))
            for r in rows:
                learner_ocr(r["uid"])
        except Exception as e:
            print("[xe tập lái] OCR lỗi:", repr(e))
            rows = []
        time.sleep(3 if rows else 15)


class LearnerPlate(BaseModel):
    plate: str = ""


@app.post("/api/learner/{uid}/plate")
def learner_set_plate(uid: str, b: LearnerPlate, u=Depends(need(2))):
    """Người dùng nhập / sửa tay biển thật của xe tập lái (để trống: bỏ biển đã nhập)."""
    p = re.sub(r"[^0-9A-Z]", "", unicodedata.normalize("NFD", b.plate).encode("ascii", "ignore").decode().upper())
    if p and not PLATE_OK.fullmatch(p):
        raise HTTPException(400, "Biển số không đúng dạng (vd 37K60532)")
    r = q("select extra from events where uid=?", (uid,), one=True)
    if not r:
        raise HTTPException(404, "Không có sự kiện")
    ex = _ex(r["extra"])
    c = sqlite3.connect(DB)
    try:
        if ex.get("realUid") and ex.get("realPlate") != p:  # bỏ ghép cũ
            old = c.execute("select extra from events where uid=?", (ex["realUid"],)).fetchone()
            if old:
                e2 = _ex(old[0]); e2.pop("tlFrom", None); e2.pop("learner", None)
                c.execute("update events set extra=? where uid=?", (json.dumps(e2, ensure_ascii=False), ex["realUid"]))
            for k in ("realUid", "dup"):
                ex.pop(k, None)
        for k in ("realPlate", "realSrc"):
            ex.pop(k, None)
        if p:
            _learner_link(c, uid, ex, p, "tay")
            ex["realPlate"], ex["realSrc"] = p, "tay"  # giữ đúng biển người dùng nhập
        c.execute("update events set title=?, extra=? where uid=?",
                  ("Xe tập lái" + (" – biển thật " + p if p else " (chưa đọc được biển thật)"), json.dumps(ex, ensure_ascii=False), uid))
        c.commit()
    finally:
        c.close()
    return {"ok": True, "plate": p, "extra": ex}


@app.post("/api/learner/{uid}/ocr")
def learner_reocr(uid: str, u=Depends(need(2))):
    """Đọc lại (OCR) biển thật của một lượt xe tập lái."""
    r = learner_ocr(uid, force=True)
    x = q("select extra from events where uid=?", (uid,), one=True)
    r["extra"] = _ex(x["extra"]) if x else {}
    return r


@app.get("/api/diag/ocr")
def diag_ocr(u=Depends(need(2))):
    n = q("select count(*) c, sum(extra like '%\"realPlate\"%') rp, sum(extra like '%\"ocrDone\"%') d from events where plate='TAPLAI'", one=True)
    return {"engine": plateocr.status(), "taplai": n["c"], "coBienThat": n["rp"] or 0, "daOCR": n["d"] or 0, "log": OCR_LOG[-40:]}


CL = milestone.Client(lambda: ms_cfg(), store_events, str(Path(DB).parent))
MOB = mobile.Mobile(lambda: ms_cfg())  # Mobile server: xem trực tiếp bằng direct streaming (fMP4)


def _fix_skew(cam, delta):
    """Sửa các sự kiện đã lưu của camera lệch giờ (mốc nằm ở tương lai hoặc lệch đúng bằng độ lệch)."""
    try:
        c = sqlite3.connect(DB)
        try:
            if delta > 0:
                c.execute("update events set ts=ts-? where cam=? and ts>?", (delta, cam, time.time() + 30))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


CL.on_skew = _fix_skew


def fix_future_events():
    """Xóa các sự kiện có giờ nằm ở tương lai (do camera từng chạy nhanh đồng hồ). Trả về số dòng đã xóa."""
    c = sqlite3.connect(DB)
    try:
        n = c.execute("delete from events where ts>?", (time.time() + 120,)).rowcount
        c.commit()
    finally:
        c.close()
    return n


@app.get("/api/diag/nvr")
def diag_nvr(u=Depends(need(3))):
    """Kết quả hỏi đầu ghi Dahua: trạng thái từng kênh, IP camera trong đầu ghi, và camera Milestone nào ứng với kênh nào."""
    n = CL.nvr
    out = {"bat": n.on, "dauGhi": []}
    for h in n.cfg:
        d = n.data.get(h["host"]) or {}
        out["dauGhi"].append({"host": h["host"], "giayTuLanDocCuoi": round(time.time() - d["at"]) if d.get("at") else None, "ok": d.get("ok"), "loi": d.get("err", ""),
                              "kenh": {str(ch): {"trangThai": d.get("states", {}).get(ch), "ip": d.get("ips", {}).get(ch, ""), "ipTraLoi": d.get("reach", {}).get(ch), "raw": d.get("raw", {}).get(ch, {})}
                                       for ch in sorted(set(d.get("states", {})) | set(d.get("ips", {})))}})
    out["camera"] = [{"ten": c["name"], "diaChi": c.get("addr", ""), "kenhMilestone": c.get("ch"), "ai": c.get("ai"),
                      "ketQuaDauGhi": (lambda v: None if not v else {"online": v[0], "lyDo": v[1]})(CL.nvr_verdict(c))} for c in CL.cams]
    return out


@app.post("/api/events/fixtime")
def events_fixtime(u=Depends(need(3))):
    """Quản trị: xóa các sự kiện có giờ ở tương lai (sai giờ camera)."""
    return {"fixed": fix_future_events()}
SHOTS = CL.shots_dir


def ms_clean(b: MS):
    if not re.match(r"https?://", b.url):
        raise HTTPException(400, "Địa chỉ phải bắt đầu bằng http:// hoặc https://")
    return milestone.norm_url(b.url), b.user.strip(), b.password or ms_cfg().get("password", "")


@app.get("/api/milestone")
def get_ms(u=Depends(need(3))):
    c = ms_cfg()
    return {"url": c.get("url", ""), "user": c.get("user", ""), "hasPw": bool(c.get("password")),
            "ai_keywords": c.get("ai_keywords", "AI,LPR"), "snap_interval": c.get("snap_interval", 10)}


@app.put("/api/milestone")
def put_ms(b: MS, u=Depends(need(3))):
    url, user, pw = ms_clean(b)
    q("insert or replace into kv values('milestone',?)", (json.dumps({
        "url": url, "user": user, "password": pw, "ai_keywords": b.ai_keywords.strip() or "AI,LPR",
        "snap_interval": max(2, min(b.snap_interval, 600))}),))
    CL.reset()
    return {"ok": True}


@app.post("/api/milestone/test")
def test_ms(b: MS, u=Depends(need(3))):
    url, user, pw = ms_clean(b)
    tmp = milestone.Client(lambda: {}, lambda r: None)
    try:
        tmp.login(url, user, pw)
        n = len(milestone.arr(tmp.jget("/cameras?page=0&size=1000")))
    except milestone.MSError as e:
        hint = (" Đăng nhập được nhưng không tìm thấy REST API: API Gateway có thể chưa cài trên máy này hoặc nằm ở địa chỉ/cổng khác. Bấm Chẩn đoán."
                if tmp.token and "404" in str(e) else "")
        raise HTTPException(400, str(e) + hint)
    return {"ok": True, "message": f"Đăng nhập VMS thành công, đọc được {n} camera."}


@app.post("/api/milestone/diag")
def diag_ms(u=Depends(need(3))):
    try:
        return CL.diag()
    except milestone.MSError as e:
        raise HTTPException(400, str(e))


HOSTDRV = Path(os.getenv("HOST_DRIVES", "/hostdrives"))
DRV = {"last": None, "adds": [], "bw": None, "cache": (0, [])}


def drives():
    """Dung lượng các ổ đĩa Windows được gắn vào container (docker-compose: F:/:/hostdrives/F:ro). Không gắn thì trả rỗng."""
    t, v = DRV["cache"]
    if time.time() - t < 10:
        return v
    out = []
    try:
        import psutil
        for d in sorted(HOSTDRV.iterdir()) if HOSTDRV.is_dir() else []:
            if d.is_dir():
                u = psutil.disk_usage(str(d))
                out.append({"name": d.name.upper().rstrip(":"), "used": round(u.used / 2**30, 1), "total": round(u.total / 2**30, 1)})
    except Exception:
        pass
    DRV["cache"] = (time.time(), out)
    return out


def drive_loop():
    """Ước tính băng thông ghi hình từ tốc độ tăng dung lượng ổ ghi (chỉ cộng phần tăng, bỏ phần Milestone xóa theo thời gian giữ)."""
    while True:
        try:
            ds = drives()
            tot = sum(d["used"] for d in ds) * 2**30
            now = time.time()
            if ds and DRV["last"]:
                dt = now - DRV["last"][0]
                if 5 < dt < 300:
                    DRV["adds"].append((now, max(0.0, tot - DRV["last"][1]), dt))
            DRV["last"] = (now, tot) if ds else None
            DRV["adds"] = [x for x in DRV["adds"] if now - x[0] < 900]
            span = sum(x[2] for x in DRV["adds"])
            DRV["bw"] = round(sum(x[1] for x in DRV["adds"]) * 8 / 1e6 / span, 1) if span >= 120 else None
        except Exception:
            pass
        time.sleep(30)


def host_view():
    """Hiệu năng trực tiếp của chính container Docker đang chạy Dashboard; ổ đĩa Windows nếu có gắn vào container."""
    return {**CL.host_stats(), "source": "container", "hostName": "", "disks": drives(), "recBw": DRV["bw"]}


@app.post("/api/ms/dump")
def ms_dump(u=Depends(need(3))):
    """Đọc toàn bộ dữ liệu Milestone; lưu bản mới nhất vào /data để tải về."""
    try:
        d = CL.dump()
    except milestone.MSError as e:
        raise HTTPException(502, str(e))
    (Path(DB).parent / "ms_dump.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf8")
    return {"at": d["at"], "base": d["base"], "seconds": d["seconds"],
            "summary": [{"path": k, "status": v["status"], "count": len(v["items"]), "error": v["error"][:100]} for k, v in d["data"].items()]}


@app.post("/api/ms/backfill")
def ms_backfill(since: float, u=Depends(need(3))):
    """Kéo lại sự kiện (alarm) lịch sử từ Milestone kể từ mốc since (giây UNIX), chạy nền."""
    if CL.bf.get("running"):
        raise HTTPException(409, "Đang kéo dữ liệu, vui lòng đợi")
    if not CL.connected:
        raise HTTPException(502, "Chưa kết nối VMS")
    if since > time.time():
        raise HTTPException(400, "Mốc thời gian nằm trong tương lai")
    CL.bf = {"running": True, "since": since, "got": 0, "kept": 0, "pages": 0, "oldest": None, "newest": None, "err": "", "done": False}
    threading.Thread(target=CL.backfill_since, args=(since,), daemon=True).start()
    return CL.bf


@app.get("/api/ms/backfill")
def ms_backfill_status(u=Depends(need(3))):
    bf = dict(CL.bf)
    if bf.get("since"):
        bf["inDb"] = q("select count(*) c from events where ts>=?", (bf["since"],), one=True)["c"]
    return bf


@app.get("/api/ms/dump.json")
def ms_dump_file(u=Depends(need(3))):
    f = Path(DB).parent / "ms_dump.json"
    if not f.exists():
        raise HTTPException(404, "Chưa đọc dữ liệu VMS")
    return Response(f.read_bytes(), media_type="application/json", headers={"Content-Disposition": "attachment; filename=milestone-dump.json"})


@app.get("/api/overview")
def overview(since: float = 0, cam: str = "", u=Depends(need(1))):
    """Số liệu hôm nay. since = mốc 0h theo giờ của trình duyệt (giây UNIX), cam = lọc 1 camera."""
    mid = since if since > 0 else time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    # Khử trùng ảnh: cùng camera, cùng biển số, cách nhau dưới PASS_GAP giây = cùng một lượt (camera chụp nhiều ảnh cho một xe)
    pk = "upper(replace(replace(replace(plate,' ',''),'-',''),'.',''))"
    where, a = "ts>=?", [mid - PASS_GAP]
    if cam:
        where += " and cam=?"
        a.append(cam)
    sub_q = (f"select cat, plate, ts, {pk} k, lag(ts) over (partition by cam, {pk} order by ts) prev from events where {where}")
    keep = f"ts>=? and (plate='' or plate is null or prev is null or ts-prev>=?)"
    cnt, dis = {}, {}
    for r in q(f"select cat,count(*) c,count(distinct case when plate!='' then k end) d from ({sub_q}) where {keep} group by cat", tuple(a) + (mid, PASS_GAP)):
        cnt[r["cat"]], dis[r["cat"]] = r["c"], r["d"]
    raw = {r["cat"]: r["c"] for r in q("select cat,count(*) c from events where ts>=?" + (" and cam=?" if cam else "") + " group by cat", (mid, cam) if cam else (mid,))}
    uniq = q(f"select count(distinct {pk}) n from events where ts>=?" + (" and cam=?" if cam else "") + " and plate!='' and cat in ('car','vehicle','bike')", (mid, cam) if cam else (mid,), one=True)["n"]
    carU = q(f"select count(distinct {pk}) n from events where ts>=?" + (" and cam=?" if cam else "") + " and plate!='' and cat in ('car','vehicle')", (mid, cam) if cam else (mid,), one=True)["n"]
    veh = ("car", "vehicle", "bike")
    cams = cams_all()
    hs = host_view()
    return {**hs, "recording": CL.storage, "recPaths": [{k: v for k, v in p.items() if k != "raw"} for p in CL.storage_paths], "ms": CL.status(), "ver": VERSION,
            "stats": {"total": len(cams), "ai": sum(1 for c in cams if c["type"] == "ai"),
                      "offline": sum(1 for c in cams if c["status"] == "offline"),
                      "noPos": sum(1 for c in cams if c["noPos"])},
            "events": q("select count(*) c from events", one=True)["c"],
            "counts": {"person": raw.get("person", 0), "car": raw.get("car", 0), "vehicle": raw.get("vehicle", 0),
                       "bike": raw.get("bike", 0), "fire": raw.get("fire", 0)},
            "veh": {"passes": sum(cnt.get(k, 0) for k in veh), "unique": uniq,
                    "car": cnt.get("car", 0) + cnt.get("vehicle", 0), "carUnique": carU,
                    "bike": cnt.get("bike", 0), "bikeUnique": dis.get("bike", 0), "gap": PASS_GAP}}


@app.get("/api/cameras")
def cameras(u=Depends(need(1))):
    return CL.cameras_dto()


def ev_dto(r):
    return {"id": r["uid"], "ts": r["ts"], "time": milestone.iso_local(r["ts"]), "title": r["title"], "place": r["place"],
            "cameraId": r["cam"], "type": r["cat"], "plate": r["plate"] or "", "shot": bool(r["shot"]),
            "extra": json.loads(r["extra"] or "{}") if "extra" in r.keys() and r["extra"] else {}}


@app.get("/api/events")
def events(kind: str = "all", limit: int = 50, cam: str = "", dedup: int = 0, u=Depends(need(1))):
    where, a = ["ts<=?"], [time.time() + 120]
    if kind == "plate":
        where.append("plate!=''")
    elif kind == "car":
        where.append("cat in ('car','vehicle')")
    elif kind in ("bike", "person", "fire"):
        where.append("cat=?")
        a.append(kind)
    if cam:
        where.append("cam=?")
        a.append(cam)
    lim = max(1, min(limit, 500))
    if dedup:  # bỏ ảnh trùng: cùng camera + cùng biển số trong PASS_GAP giây chỉ giữ ảnh đầu tiên
        pk = "upper(replace(replace(replace(plate,' ',''),'-',''),'.',''))"
        w = " and ".join(where) + " and ts>=?"
        sql = (f"select * from (select e.*, lag(ts) over (partition by cam, {pk} order by ts) prev from events e where {w}) "
               "where plate='' or plate is null or prev is null or ts-prev>=? order by ts desc limit ?")
        return [ev_dto(r) for r in q(sql, tuple(a) + (time.time() - 3 * 86400, PASS_GAP, lim))]
    a.append(lim)
    return [ev_dto(r) for r in q("select * from events where " + " and ".join(where) + " order by ts desc limit ?", tuple(a))]


@app.get("/api/stream")
async def stream(req: Request, u=Depends(need(1))):
    """Đẩy cảnh báo mới xuống trình duyệt ngay khi server đọc được từ Milestone (Server-Sent Events)."""
    async def gen():
        last, idle = CL.seq, 0
        yield "retry: 3000\n\n"
        while not await req.is_disconnected():
            if CL.seq != last:
                items = [e for e in list(CL.fresh) if e["seq"] > last]
                last, idle = CL.seq, 0
                for e in items:
                    yield f"id: {e['seq']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
            else:
                idle += 1
                if idle >= 15:
                    idle = 0
                    yield ": ping\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


try:
    from PIL import Image as _PIL
except Exception:  # chưa cài Pillow: trả ảnh gốc
    _PIL = None
THUMB_W = (160, 320, 640)
FRAME_SEM = threading.BoundedSemaphore(3)
THUMB_SEM = threading.BoundedSemaphore(2)  # tạo ảnh thu nhỏ: tối đa 2 ảnh cùng lúc, không chiếm hết CPU
IMM = {"Cache-Control": "private, max-age=31536000, immutable"}  # ảnh sự kiện không đổi: trình duyệt giữ lại, không tải lại


def _thumb(f: Path, w: int):
    """Ảnh thu nhỏ (rộng w px) lưu cạnh ảnh gốc, tạo một lần rồi dùng lại."""
    d = SHOTS / "t"
    tf = d / f"{w}_{f.name}"
    if tf.exists():
        return tf
    try:
        d.mkdir(exist_ok=True)
        THUMB_SEM.acquire()
        if tf.exists():
            THUMB_SEM.release()
            return tf
        try:
            return _thumb_make(f, w, d, tf)
        finally:
            THUMB_SEM.release()
    except Exception:
        return f


def _thumb_make(f, w, d, tf):
    try:
        with _PIL.open(f) as im:
            im.draft("RGB", (w, w))  # giải mã JPEG ở độ phân giải thấp, nhanh hơn nhiều với ảnh 4 MP
            im = im.convert("RGB")
            if im.width > w:
                im = im.resize((w, max(1, round(im.height * w / im.width))), _PIL.Resampling.LANCZOS)
            tmp = d / f".{os.getpid()}_{threading.get_ident()}_{tf.name}"
            im.save(tmp, "JPEG", quality=78, optimize=True)
            tmp.replace(tf)
        return tf
    except Exception:
        return f


RESTORE_SEM = threading.BoundedSemaphore(6)  # lấy lại ảnh từ Milestone: tối đa 6 yêu cầu cùng lúc


def _restore_shot(uid, f):
    """Ảnh toàn cảnh đã bị dọn: lấy lại từ ảnh đính kèm alarm trong Milestone (ảnh alarm nằm trong CSDL Milestone, không phụ thuộc thời gian lưu bản ghi)."""
    if not milestone.GUID.fullmatch(uid) or not RESTORE_SEM.acquire(timeout=20):
        return
    try:
        if f.exists():
            return
        scene, _ = CL._alarm_imgs(uid)
        if scene:
            img = milestone._shrink(scene)
            SHOTS.mkdir(parents=True, exist_ok=True)
            f.write_bytes(img)
    except Exception:
        pass
    finally:
        RESTORE_SEM.release()


def _ensure_shot(uid):
    """Bảo đảm sự kiện có ảnh toàn cảnh lưu trên máy: (đường dẫn hoặc None, ảnh gốc độ phân giải đầy đủ nếu vừa tải).
    Thứ tự: ảnh đã lưu → ảnh đính kèm alarm trong Milestone → khung hình đã ghi của camera đúng thời điểm sự kiện
    (trường hợp sự kiện không có ảnh đính kèm: trước đây không cắt / không đọc lại được biển)."""
    r = q("select shot,cam,ts from events where uid=?", (uid,), one=True)
    if not r:
        return None, None
    fn = r["shot"] or (hashlib.md5(uid.encode()).hexdigest()[:24] + ".jpg")
    f = SHOTS / fn
    if f.exists():
        return f, None
    raw = None
    try:
        if milestone.GUID.fullmatch(uid):
            raw, _ = CL._alarm_imgs(uid)
    except Exception:
        raw = None
    if not raw and r["cam"] and milestone.GUID.fullmatch(r["cam"]) and r["ts"] and FRAME_SEM.acquire(timeout=8):
        try:
            raw = CL.frame(r["cam"], r["ts"])
        except Exception:
            raw = None
        finally:
            FRAME_SEM.release()
    if not raw:
        return None, None
    SHOTS.mkdir(parents=True, exist_ok=True)
    f.write_bytes(milestone._shrink(raw))
    if not r["shot"]:
        c = sqlite3.connect(DB)
        try:
            c.execute("update events set shot=? where uid=?", (fn, uid))
            c.commit()
        finally:
            c.close()
    return f, raw


@app.get("/api/shot/{uid}")
def shot(uid: str, w: int = 0, u=Depends(need(1))):
    r = q("select shot from events where uid=?", (uid,), one=True)
    f = SHOTS / r["shot"] if r and r["shot"] else None
    if not f:
        raise HTTPException(404, "Chưa có ảnh")
    w2 = next((x for x in THUMB_W if w <= x), 0) if w and _PIL else 0
    if w2:
        for ww in (x for x in THUMB_W if x >= w2):  # ảnh thu nhỏ (cùng cỡ hoặc lớn hơn) còn thì không cần ảnh toàn cảnh
            tf = SHOTS / "t" / f"{ww}_{f.name}"
            if tf.exists():
                return FileResponse(tf, media_type="image/jpeg", headers=IMM)
    if not f.exists():
        _restore_shot(uid, f)
    if not f.exists():
        raise HTTPException(404, "Chưa có ảnh")
    if w2:
        f = _thumb(f, w2)
    return FileResponse(f, media_type="image/jpeg", headers=IMM)


# ---------- Ảnh biển số: cắt từ ảnh toàn cảnh của sự kiện (Milestone không gửi kèm ảnh cận biển số) ----------
class CropBody(BaseModel):
    x: float
    y: float
    w: float
    h: float


def _pcrop_file(uid):
    d = SHOTS / "p"
    return d, d / (hashlib.sha1(uid.encode()).hexdigest()[:24] + ".jpg")


def _auto_box(uid):
    """Vị trí biển số do camera gửi kèm sự kiện (Vaxtor), nới rộng một chút vì ảnh toàn cảnh có thể lệch vài khung hình."""
    r = q("select extra from events where uid=?", (uid,), one=True)
    try:
        box = (json.loads(r["extra"] or "{}") if r and r["extra"] else {}).get("box")
    except Exception:
        box = None
    if not box or len(box) != 4:
        return None
    l, t, rr, b = box
    w, h = rr - l, b - t
    pw, ph = max(w * 0.35, 0.01), max(h * 0.6, 0.01)
    x, y = max(0.0, l - pw), max(0.0, t - ph)
    return x, y, min(1.0, rr + pw) - x, min(1.0, b + ph) - y


@app.get("/api/platecrop/{uid}")
def platecrop_get(uid: str, u=Depends(need(1))):
    f = _pcrop_file(uid)[1]
    r = q("select plate,extra from events where uid=?", (uid,), one=True)
    if r and r["plate"] == "TAPLAI":
        ex = _ex(r["extra"])
        if not (ex.get("pcReal") or (ex.get("ocr") or {}).get("box")):
            # ảnh camera gửi chỉ có chữ TẬP LÁI (chưa cắt được biển thật): không hiện như ảnh biển
            raise HTTPException(404, "Chưa cắt được biển thật của xe tập lái")
        if not f.exists():
            raise HTTPException(404, "Chưa có ảnh biển số")
        return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    if not f.exists():
        bx = _auto_box(uid) if _PIL else None
        if bx:
            try:
                _crop_to(uid, *bx)
            except HTTPException:
                pass
    if not f.exists():
        raise HTTPException(404, "Chưa có ảnh biển số")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-store"})  # ảnh có thể đổi khi cắt lại: không để trình duyệt tích lũy bản cũ


@app.post("/api/platecrop/{uid}")
def platecrop_set(uid: str, b: CropBody, u=Depends(need(2))):
    _crop_to(uid, b.x, b.y, b.w, b.h)
    r = q("select plate,extra from events where uid=?", (uid,), one=True)
    if r and r["plate"] == "TAPLAI":  # ảnh người dùng khoanh là ảnh biển thật
        ex = _ex(r["extra"])
        ex["pcReal"] = 1
        c = sqlite3.connect(DB)
        try:
            c.execute("update events set extra=? where uid=?", (json.dumps(ex, ensure_ascii=False), uid))
            c.commit()
        finally:
            c.close()
    if r and r["plate"] == "TAPLAI" and plateocr.OK:  # xe tập lái: đọc biển thật trên vùng vừa khoanh
        ex = _ex(q("select extra from events where uid=?", (uid,), one=True)["extra"])
        p, raw = plateocr.read_jpeg(_pcrop_file(uid)[1].read_bytes(), plate_prior())
        if p and ex.get("realSrc") != "tay":
            c = sqlite3.connect(DB)
            try:
                _learner_link(c, uid, ex, p, "ocr-cắt tay")
                c.commit()
            finally:
                c.close()
        return {"ok": True, "plate": p}
    return {"ok": True}


def _crop_to(uid, bx, by, bw, bh):
    if not _PIL:
        raise HTTPException(501, "Máy chủ chưa cài Pillow (pip install Pillow)")
    src, _ = _ensure_shot(uid)
    if not src or not src.exists():
        raise HTTPException(404, "Không lấy được ảnh toàn cảnh của sự kiện (VMS không còn ảnh / bản ghi)")
    x, y = max(0.0, min(bx, 1.0)), max(0.0, min(by, 1.0))
    w, h = max(0.0, min(bw, 1.0 - x)), max(0.0, min(bh, 1.0 - y))
    if w < 0.005 or h < 0.005:
        raise HTTPException(400, "Vùng chọn quá nhỏ")
    d, f = _pcrop_file(uid)
    d.mkdir(exist_ok=True)
    with _PIL.open(src) as im:
        im = im.convert("RGB")
        W, H = im.size
        c = im.crop((round(x * W), round(y * H), round((x + w) * W), round((y + h) * H)))
        if c.width < 480:  # phóng lên cho dễ đọc
            k = 480 / c.width
            c = c.resize((480, max(1, round(c.height * k))), _PIL.Resampling.LANCZOS)
        c.save(f, "JPEG", quality=92)


@app.delete("/api/platecrop/{uid}")
def platecrop_del(uid: str, u=Depends(need(2))):
    _pcrop_file(uid)[1].unlink(missing_ok=True)
    return {"ok": True}



# ---------- Ảnh kèm cảnh báo ANPR trong Milestone: GET /alarms/{id}/snapshots (có thể gồm ảnh cận biển số do camera gửi) ----------
ASNAP = {}


def _asnap_dir():
    return SHOTS / "a"


def _asnap_file(uid, i):
    return _asnap_dir() / f"{hashlib.sha1(uid.encode()).hexdigest()[:20]}_{i}.jpg"


def _asnaps(uid):
    t = ASNAP.get(uid)
    if t and time.time() - t[0] < 600:
        return t[1]
    out = {"status": 0, "items": [], "err": ""}
    if not milestone.GUID.fullmatch(uid):
        out["err"] = "Mã cảnh báo không hợp lệ"
        return out
    try:
        st, b = CL.call("GET", f"/alarms/{uid}/snapshots", timeout=15)
        out["status"] = st
        if st >= 400:
            out["err"] = b[:200].decode("utf8", "ignore")
        else:
            import base64
            for i, x in enumerate(milestone.arr(json.loads(b or b"[]"))):
                if not isinstance(x, dict):
                    continue
                it = {"i": i, "w": x.get("width"), "h": x.get("height"), "bytes": x.get("sizeInBytes"), "off": x.get("timeOffset"),
                      "overlay": x.get("hasOverlay"), "path": x.get("path") or "", "source": x.get("source") or "", "has": False}
                img = x.get("image")
                if isinstance(img, str) and len(img) > 100:
                    try:
                        raw = milestone._shrink(base64.b64decode(img.split(",", 1)[-1]), 1280, 78)
                        _asnap_dir().mkdir(parents=True, exist_ok=True)
                        _asnap_file(uid, i).write_bytes(raw)
                        it["has"] = True
                        it["bytes"] = len(raw)
                        if _PIL:
                            with _PIL.open(io.BytesIO(raw)) as im:
                                it["w"], it["h"] = im.size
                    except Exception as e:
                        it["err"] = str(e)[:80]
                out["items"].append(it)
    except Exception as e:
        out["err"] = str(e)[:200]
    ASNAP[uid] = (time.time(), out)
    if len(ASNAP) > 2000:
        ASNAP.pop(next(iter(ASNAP)))
    return out


@app.get("/api/alarmsnaps/{uid}")
def alarmsnaps(uid: str, u=Depends(need(1))):
    return _asnaps(uid)


@app.get("/api/alarmsnap/{uid}/{i}")
def alarmsnap(uid: str, i: int, u=Depends(need(1))):
    f = _asnap_file(uid, i)
    if not f.exists():
        _asnaps(uid)
    if not f.exists():
        raise HTTPException(404, "Không có ảnh")
    return FileResponse(f, media_type="image/jpeg", headers=IMM)



@app.get("/api/frame/{cam}")
def frame(cam: str, ts: float = 0, u=Depends(need(1))):
    if not milestone.GUID.fullmatch(cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    if ts:  # ảnh đã ghi (JpegGet 4 MP) nặng với Recording Server: tối đa 3 yêu cầu cùng lúc
        if not FRAME_SEM.acquire(timeout=4):
            raise HTTPException(503, "Máy chủ đang bận lấy ảnh, thử lại sau")
    try:
        img = CL.frame(cam, ts or None)
    except milestone.MSError as e:
        raise HTTPException(502, str(e))
    finally:
        if ts:
            FRAME_SEM.release()
    if not img:
        raise HTTPException(404, "Không có hình tại thời điểm này")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})  # khung hình xem lại: mỗi khung một địa chỉ, không lưu để khỏi phình bộ nhớ đệm trình duyệt


LIVE = {"n": 0}
PASS_GAP = max(5, int(os.getenv("PASS_GAP", "60")))  # giây: ảnh cùng camera + cùng biển số trong khoảng này tính là một lượt


GRID = {"n": 0}


@app.get("/api/grid/stream")
async def grid_stream(req: Request, u=Depends(need(1))):
    """Một luồng duy nhất cho cả lưới camera (tránh mở 22 kết nối riêng, trình duyệt chỉ cho khoảng 6 kết nối/máy chủ).
    Khung gửi: [36 byte mã camera][4 byte độ dài][ảnh JPEG]. Camera nào có ảnh cũ nhất được lấy trước, tối đa 5 yêu cầu song song
    để không làm nghẽn Recording Server. Camera lỗi được thử lại sau 8 giây."""
    if GRID["n"] >= 3:
        raise HTTPException(429, "Quá nhiều lưới đang mở")
    ids = [c["id"] for c in CL.cams if c["enabled"]]
    last, hold, busy = {i: 0.0 for i in ids}, {i: 0.0 for i in ids}, set()
    q = asyncio.Queue(maxsize=6)

    async def fetch(cid):
        try:
            img = await asyncio.to_thread(CL.grab, cid, 12)
        except Exception:
            img = None
        now = time.time()
        if img:
            last[cid] = now
            CL.snaps[cid] = (now, img)
            CL.fails[cid] = 0
            CL.lasterr[cid] = ""
            await q.put((cid, img))
        else:
            hold[cid] = now + 8
            last[cid] = now
        busy.discard(cid)

    async def producer():
        while True:
            now = time.time()
            cand = [i for i in ids if i not in busy and hold[i] <= now]
            if len(busy) < 5 and cand:
                cid = min(cand, key=lambda i: last[i])
                busy.add(cid)
                asyncio.create_task(fetch(cid))
            else:
                await asyncio.sleep(0.01)

    async def gen():
        GRID["n"] += 1
        task = asyncio.create_task(producer())
        try:
            while not await req.is_disconnected():
                try:
                    cid, img = await asyncio.wait_for(q.get(), 1.0)
                except asyncio.TimeoutError:
                    continue
                yield cid.encode()[:36].ljust(36) + len(img).to_bytes(4, "big") + img
        finally:
            task.cancel()
            GRID["n"] -= 1
    return StreamingResponse(gen(), media_type="application/octet-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/live/{cam}")
async def live(cam: str, req: Request, fps: int = 25, u=Depends(need(1))):
    """Luồng MJPEG trực tiếp (multipart/x-mixed-replace). fps tối đa 50: yêu cầu ảnh gối đầu (tối đa 4 yêu cầu song song, 6 khi trên 25 hình/giây)
    để đạt tốc độ cao; tốc độ thật phụ thuộc Milestone và camera. Từ 13 hình/giây giới hạn 4 luồng cùng lúc, trên 25 hình/giây giới hạn 2 luồng."""
    if not milestone.GUID.fullmatch(cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    fps = max(1, min(fps, 50))
    if LIVE["n"] >= (12 if fps <= 12 else (4 if fps <= 25 else 2)):
        raise HTTPException(429, "Quá nhiều luồng trực tiếp cùng lúc")
    period = 1.0 / fps

    async def grab():
        try:
            return await asyncio.to_thread(CL.frame, cam, None)
        except Exception:
            return None

    async def gen():
        LIVE["n"] += 1
        bad = 0
        pend = []
        nxt = time.time()
        cur, last_h = period, None  # cur: khoảng cách giữa hai yêu cầu, tự giãn ra khi camera phát chậm hơn tốc độ hỏi
        try:
            while not await req.is_disconnected():
                now = time.time()
                if len(pend) < (4 if fps <= 25 else 6) and now >= nxt:
                    pend.append(asyncio.create_task(grab()))
                    nxt = max(nxt + cur, now - cur)
                if pend and pend[0].done():
                    img = pend.pop(0).result()
                    if img:
                        bad = 0
                        CL.snaps[cam] = (time.time(), img)  # đang có hình trực tiếp thì camera chắc chắn online
                        CL.fails[cam] = 0
                        h = hash(img)
                        if h == last_h:  # camera chưa có khung hình mới: không gửi lặp, hỏi thưa lại
                            cur = min(cur * 1.3, 0.3)
                            continue
                        last_h, cur = h, max(period, cur * 0.7)
                        yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(img)).encode() + b"\r\n\r\n" + img + b"\r\n"
                    else:
                        bad += 1
                        if bad >= 10:
                            return
                        await asyncio.sleep(1)
                else:
                    await asyncio.sleep(0.005)
        finally:
            for t in pend:
                t.cancel()
            LIVE["n"] -= 1
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------- Xem trực tiếp bằng WebRTC (video H.264 gốc từ Milestone, mượt và nhẹ hơn nhiều so với ảnh JPEG liên tục) ----------
# CamDash chỉ làm trung gian trao đổi thông tin kết nối (signaling) với API Gateway; hình ảnh đi thẳng từ máy Milestone tới trình duyệt.
# Trình duyệt phải tới được máy Milestone qua mạng (cùng mạng LAN, hoặc có STUN/TURN khai báo trong RTC_ICE_SERVERS).
SID = re.compile(r"[0-9a-fA-F-]{8,64}")


RTC_LOG = []  # nhật ký các lần trình duyệt mở WebRTC gần nhất, xem tại /api/diag/rtc


def rtc_log(**k):
    RTC_LOG.append({"t": time.strftime("%H:%M:%S"), **k})
    del RTC_LOG[:-60]


def _rtc(method, path, body=None):
    try:
        st, b = CL.call(method, path, body, timeout=15)
    except milestone.MSError as e:
        rtc_log(goi=f"{method} {path}", loi=str(e)[:200])
        raise HTTPException(502, str(e))
    rtc_log(goi=f"{method} {path}", http=st, tra=b[:300].decode("utf8", "ignore") if st >= 400 or "iceCandidates" in path else f"{len(b)} byte")
    if st >= 400:
        raise HTTPException(502 if st >= 500 else 400, f"Milestone WebRTC: HTTP {st} {b[:200].decode('utf8', 'ignore')}")
    try:
        return json.loads(b or b"{}")
    except Exception:
        return {"raw": b.decode("utf8", "ignore")}


@app.get("/api/rtc/config")
def rtc_config(u=Depends(need(1))):
    try:
        ice = json.loads(os.getenv("RTC_ICE_SERVERS", "") or "[]")
    except Exception:
        ice = []
    # Milestone Web Client (XProtect Mobile server, mặc định cổng 8081): để trống thì trình duyệt tự dùng máy chủ đang mở Dashboard, cổng 8081
    return {"enabled": os.getenv("RTC_ENABLED", "1") != "0", "iceServers": ice if isinstance(ice, list) else [],
            "webClient": os.getenv("MS_WEBCLIENT_URL", "").strip()}


class RtcNew(BaseModel):
    cam: str
    stream: str = ""


@app.post("/api/rtc/session")
def rtc_new(b: RtcNew, u=Depends(need(1))):
    if not milestone.GUID.fullmatch(b.cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    body = {"deviceId": b.cam, "includeAudio": False}
    if b.stream and milestone.GUID.fullmatch(b.stream):
        body["streamId"] = b.stream
    try:
        return _rtc("POST", "/webRTC/session", body)
    except HTTPException as e:
        if e.status_code != 400:
            raise
        body.pop("deviceId")
        body.pop("includeAudio")
        body["cameraId"] = b.cam  # Milestone 2025 R1 trở về trước dùng cameraId
        return _rtc("POST", "/webRTC/session", body)


class RtcAns(BaseModel):
    answerSDP: str


@app.patch("/api/rtc/session/{sid}")
def rtc_answer(sid: str, b: RtcAns, u=Depends(need(1))):
    if not SID.fullmatch(sid):
        raise HTTPException(400, "Mã phiên không hợp lệ")
    body = {"sessionId": sid, "answerSDP": b.answerSDP}
    try:
        return _rtc("PATCH", f"/webRTC/session/{sid}", body)
    except HTTPException as e:  # một số bản API Gateway nhận answer bằng PUT /webRTC/session (theo mẫu JavaScript của Milestone)
        try:
            return _rtc("PUT", "/webRTC/session", body)
        except HTTPException:
            raise e


class RtcIce(BaseModel):
    candidates: list


@app.post("/api/rtc/ice/{sid}")
def rtc_ice_post(sid: str, b: RtcIce, u=Depends(need(1))):
    if not SID.fullmatch(sid):
        raise HTTPException(400, "Mã phiên không hợp lệ")
    return _rtc("POST", f"/webRTC/iceCandidates/{sid}", {"sessionId": sid, "candidates": [str(x) for x in b.candidates][:50]})


@app.get("/api/rtc/ice/{sid}")
def rtc_ice_get(sid: str, u=Depends(need(1))):
    if not SID.fullmatch(sid):
        raise HTTPException(400, "Mã phiên không hợp lệ")
    return _rtc("GET", f"/webRTC/iceCandidates/{sid}")


class RtcLog(BaseModel):
    msg: str


@app.post("/api/rtc/log")
def rtc_client_log(b: RtcLog, u=Depends(need(1))):
    rtc_log(trinhDuyet=b.msg[:300], nguoiDung=u["username"])
    return {"ok": True}


@app.get("/api/diag/rtc")
def diag_rtc(cam: str = "", u=Depends(need(3))):
    """Kiểm tra WebRTC phía Milestone: tạo thử một phiên, xem offer SDP (codec), ứng viên ICE máy Milestone đưa ra."""
    out = {"milestone": CL.base, "restPrefix": CL.rest, "nhatKyTrinhDuyet": RTC_LOG[-40:], "buoc": []}
    cams = [c for c in CL.cams if c.get("enabled")]
    c = next((x for x in cams if x["id"] == cam), None) or next((x for x in cams if x.get("status") == "online"), None) or (cams[0] if cams else None)
    if not c:
        out["loi"] = "Chưa có camera"
        return out
    out["camera"] = {"id": c["id"], "ten": c.get("shortName") or c.get("name")}

    def step(name, method, path, body=None):
        try:
            st, b = CL.call(method, path, body, timeout=15)
        except Exception as e:
            out["buoc"].append({"buoc": name, "loi": str(e)[:300]})
            return None, None
        txt = b.decode("utf8", "ignore")
        try:
            j = json.loads(b or b"{}")
        except Exception:
            j = None
        out["buoc"].append({"buoc": name, "http": st, "khoa": list(j.keys()) if isinstance(j, dict) else None,
                            "noiDung": txt[:400] if st >= 400 or not isinstance(j, dict) else None})
        return st, j

    st, j = step("Tạo phiên (deviceId)", "POST", "/webRTC/session", {"deviceId": c["id"], "includeAudio": False})
    if not st or st >= 400:
        st, j = step("Tạo phiên (cameraId, bản Milestone cũ)", "POST", "/webRTC/session", {"cameraId": c["id"]})
    if isinstance(j, dict) and st and st < 400:
        sid = j.get("sessionId") or j.get("SessionId")
        offer = j.get("offerSDP") or j.get("OfferSDP") or ""
        out["sessionId"] = sid
        out["offerDang"] = "JSON (type+sdp)" if offer.strip().startswith("{") else ("SDP thô" if offer.startswith("v=") else "khác")
        sdp = offer
        try:
            sdp = json.loads(offer).get("sdp", offer)
        except Exception:
            pass
        out["offerCodec"] = re.findall(r"a=rtpmap:\d+ ([A-Za-z0-9-]+)/", sdp)[:12]
        out["offerMedia"] = re.findall(r"m=\w+ [^\r\n]*", sdp)[:4]
        out["offerUngVien"] = re.findall(r"a=candidate:[^\r\n]*", sdp)[:8]
        if sid:
            time.sleep(1.5)
            st2, j2 = step("Lấy ứng viên ICE của Milestone", "GET", f"/webRTC/iceCandidates/{sid}")
            if isinstance(j2, dict):
                cs = j2.get("candidates") or j2.get("Candidates") or []
                out["ungVienMilestone"] = [str(x)[:220] for x in cs][:10]
    return out


# ---------- Xem trực tiếp bằng direct streaming của Milestone Mobile server (fMP4 H.264 gốc), chuyển tiếp qua cổng của CamDash ----------
FMP4 = {"n": 0}


@app.get("/api/fmp4/{cam}")
def fmp4(cam: str, w: int = 1920, h: int = 1080, u=Depends(need(1))):
    if not milestone.GUID.fullmatch(cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    if FMP4["n"] >= int(os.getenv("FMP4_MAX", "8")):
        raise HTTPException(429, "Quá nhiều luồng video đang mở")
    try:
        # kích thước xin: adaptive streaming của Mobile server chọn luồng nhỏ nhất mà vẫn bằng hoặc lớn hơn cỡ này
        vid, bo, _ = MOB.open(cam, max(160, min(w, 3840)), max(90, min(h, 2160)))
    except mobile.MobileError as e:
        raise HTTPException(502, str(e))
    it = MOB.frames(vid, bo)

    def gen():
        FMP4["n"] += 1
        n = sz = 0
        t0 = time.time()
        try:
            for _, data in it:
                if data:
                    n += 1
                    sz += len(data)
                    if n in (1, 25) or n % 250 == 0:
                        MOB._log(luong=cam[:8], khung=n, kb=sz // 1024, giay=round(time.time() - t0, 1), hop=mobile.boxes(data, 4))
                    yield data
        except mobile.MobileError as e:
            MOB._log(luong=cam[:8], loi=str(e)[:200], khung=n, giay=round(time.time() - t0, 1))
            return
        finally:
            FMP4["n"] -= 1
            MOB._log(luong=cam[:8], dong=True, khung=n, giay=round(time.time() - t0, 1))
            MOB.close(vid)
    return StreamingResponse(gen(), media_type="video/mp4", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


GRIDV = {"n": 0}


@app.get("/api/grid/fmp4")
def grid_fmp4(w: int = 640, h: int = 360, u=Depends(need(1))):
    """Lưới camera bằng video gốc Milestone: MỘT kết nối HTTP chở luồng fMP4 của mọi camera (trình duyệt chỉ mở được khoảng 6 kết nối
    cùng lúc tới một máy chủ). Khung gửi: [36 byte mã camera][4 byte độ dài][dữ liệu fMP4]; độ dài 0 = camera đó không mở được video gốc.
    Kích thước nhỏ (640x360) để Mobile server chọn luồng phụ của camera nếu đã cấu hình nhiều luồng và bật adaptive streaming."""
    if GRIDV["n"] >= 2:
        raise HTTPException(429, "Quá nhiều lưới video đang mở")
    import queue
    ids = [c["id"] for c in CL.cams if c.get("enabled")]
    qq = queue.Queue(maxsize=600)
    stop = threading.Event()
    w, h = max(160, min(w, 1920)), max(90, min(h, 1080))

    def put(cid, data):
        try:
            qq.put((cid, data), timeout=10)
            return True
        except queue.Full:
            return False

    def worker(cid):
        vid = None
        try:
            vid, bo, _ = MOB.open(cid, w, h, 25)
            for _, data in MOB.frames(vid, bo, stop=stop.is_set):
                if stop.is_set():
                    break
                if data and not put(cid, data):
                    break
        except Exception as e:
            MOB._log(luoi=cid[:8], loi=str(e)[:160])
        finally:
            if vid:
                MOB.close(vid)
            if not stop.is_set():
                put(cid, b"")  # báo trình duyệt: ô này dùng ảnh thay thế

    def gen():
        GRIDV["n"] += 1
        ts = [threading.Thread(target=worker, args=(cid,), daemon=True) for cid in ids]
        for i, t in enumerate(ts):
            t.start()
            if i % 4 == 3:
                time.sleep(0.2)  # mở dần, không dồn lệnh vào Mobile server
        try:
            while True:
                try:
                    cid, data = qq.get(timeout=2)
                except queue.Empty:
                    if not any(t.is_alive() for t in ts):
                        return
                    continue
                yield cid.encode()[:36].ljust(36) + len(data).to_bytes(4, "big") + data
        finally:
            stop.set()
            GRIDV["n"] -= 1
    return StreamingResponse(gen(), media_type="application/octet-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/diag/mobile")
def diag_mobile(cam: str = "", u=Depends(need(3))):
    """Kiểm tra direct streaming: đăng nhập Mobile server, mở luồng fMP4 một camera, đọc vài khung đầu."""
    out = {"mobileServer": MOB.url(), "buoc": []}
    cams = [c for c in CL.cams if c.get("enabled")]
    c = next((x for x in cams if x["id"] == cam), None) or next((x for x in cams if x.get("status") == "online"), None) or (cams[0] if cams else None)
    if not c:
        return {**out, "loi": "Chưa có camera"}
    out["camera"] = {"id": c["id"], "ten": c.get("shortName") or c.get("name")}
    try:
        MOB.ensure()
        out["dangNhap"] = MOB.info
        vid, bo, o = MOB.open(c["id"])
        out["requestStream"] = o
        fr = []
        t0 = time.time()
        try:
            for h, data in MOB.frames(vid, bo, stop=lambda: time.time() - t0 > 8):
                fr.append({"dauThoiGian": h["ts"], "kichThuoc": h["size"], "tieuDe": h["hs"], "co": h["flags"],
                           "hopMP4": mobile.boxes(data), "dau": data[:16].hex()})
                if len(fr) >= 6:
                    break
        finally:
            MOB.close(vid)
        out["khung"] = fr
        out["soKhungTrong8Giay"] = len(fr)
    except Exception as e:
        out["loi"] = str(e)[:400]
    out["nhatKy"] = MOB.log[-20:]
    return out


@app.get("/api/plates/search")
def plate_search(plate: str = "", kind: str = "all", cam: str = "", start: float = 0, end: float = 0, limit: int = 3000, u=Depends(need(1))):
    key = re.sub(r"[\s.\-]", "", plate.upper())
    if key and is_learner(key):
        key = "TAPLAI"
    end = end or time.time() + 60
    start = start or end - 86400
    if key == "TAPLAI":  # mọi xe tập lái: lượt đọc ra chữ TẬP LÁI và lượt biển thật đã ghép với nó
        where, a = ["plate!=''", "(plate='TAPLAI' or extra like ?)", "ts between ? and ?"], ['%"tlFrom"%', start, end]
    else:
        where, a = ["plate!=''", "(plate like ? or (plate='TAPLAI' and extra like ?))", "ts between ? and ?"], ["%" + key + "%", '%"realPlate": "%' + key + '%', start, end]
    if kind == "car":
        where.append("cat in ('car','vehicle')")
    elif kind == "bike":
        where.append("cat='bike'")
    if cam:
        where.append("cam=?")
        a.append(cam)
    rows = q("select uid,ts,cam,cat,plate,shot,extra from events where " + " and ".join(where) + " order by ts desc limit ?", tuple(a) + (max(100, min(limit, 20000)),))
    total = q("select count(*) c from events where " + " and ".join(where), tuple(a), one=True)["c"]
    rows = rows[::-1]
    cams = {c["id"]: c for c in CL.cams}
    out, count = [], {}
    for r in rows:
        c = cams.get(r["cam"], {})
        out.append({"uid": r["uid"], "ts": r["ts"], "plate": r["plate"], "cat": r["cat"], "cam": r["cam"],
                    "camName": c.get("name", "Camera không rõ"), "lat": c.get("lat"), "lng": c.get("lng"), "shot": bool(r["shot"]),
                    "extra": json.loads(r["extra"] or "{}") if r["extra"] else {}})
        e = count.setdefault(r["plate"], {"plate": r["plate"], "count": 0, "cat": r["cat"]})
        e["count"] += 1
    return {"plates": sorted(count.values(), key=lambda x: -x["count"]), "sightings": out, "total": total}


# ---------- Thiết bị, bảo hành, bảo trì ----------
class Dev(BaseModel):
    install: str = ""
    warranty: str = ""
    serial: str = ""
    vendor: str = ""
    cycle: int = 0
    last_maint: str = ""
    next_maint: str = ""
    note: str = ""


class Maint(BaseModel):
    day: str
    who: str = ""
    what: str = ""


def need_cam(cam):
    if not re.fullmatch(r"(rs-)?[0-9a-fA-F-]{8,40}", cam):
        raise HTTPException(400, "Mã thiết bị không hợp lệ")


@app.get("/api/devices")
def devices(u=Depends(need(1))):
    meta = {r["cam"]: dict(r) for r in q("select * from devmeta")}
    return [{**c, **{k: v for k, v in meta.get(c["id"], {}).items() if k != "cam"}} for c in CL.cameras_dto()]


@app.put("/api/devices/{cam}")
def put_device(cam: str, b: Dev, u=Depends(need(2))):
    need_cam(cam)
    q("insert or replace into devmeta values(?,?,?,?,?,?,?,?,?)",
      (cam, b.install, b.warranty, b.serial[:80], b.vendor[:120], max(0, b.cycle), b.last_maint, b.next_maint, b.note[:2000]))
    return {"ok": True}


@app.get("/api/devices/{cam}/maint")
def maint_list(cam: str, u=Depends(need(1))):
    need_cam(cam)
    return [dict(r) for r in q("select day,who,what from maintlog where cam=? order by day desc,id desc", (cam,))]


@app.post("/api/devices/{cam}/maint")
def add_maint(cam: str, b: Maint, u=Depends(need(2))):
    need_cam(cam)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", b.day):
        raise HTTPException(400, "Ngày bảo trì không hợp lệ")
    q("insert into maintlog(cam,day,who,what) values(?,?,?,?)", (cam, b.day, b.who[:80], b.what[:500]))
    q("insert or ignore into devmeta(cam) values(?)", (cam,))
    q("update devmeta set last_maint=? where cam=?", (b.day, cam))
    nxt, m = "", q("select cycle from devmeta where cam=?", (cam,), one=True)
    if m and m["cycle"]:
        y, mo, d = map(int, b.day.split("-"))
        t = mo - 1 + m["cycle"]
        nxt = f"{y + t // 12:04d}-{t % 12 + 1:02d}-{min(d, 28):02d}"
        q("update devmeta set next_maint=? where cam=?", (nxt, cam))
    return {"next": nxt}


@app.post("/api/boost")
def boost(sec: float = 2, u=Depends(need(1))):
    """Trình duyệt đang mở lưới camera: tạm chụp ảnh nhanh hơn (1 đến 5 giây/vòng) trong 40 giây."""
    CL.boost = (time.time() + 40, max(1.0, min(sec, 10.0)))
    return {"ok": True}


@app.get("/api/snapshot/{cid}")
def snapshot(cid: str, u=Depends(need(1))):
    img = CL.snapshot(cid)
    if not img:
        raise HTTPException(404, "Chưa có ảnh")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})



# ---------- Camera: số thứ tự, vị trí/hướng ghi đè, lớp, khu vực ----------
LAYERS = {"traffic": "Đường giao thông", "residential": "Khu dân cư", "school": "Trường học",
          "government": "Cơ quan, UBND", "key_area": "Khu vực trọng điểm"}
_nat = lambda t: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", t)]
_ai_cache = [0, set()]


def ai_cams():
    """Camera đã từng sinh sự kiện biển số/xe/người: coi là camera AI (ngoài việc khớp từ khóa trong tên)."""
    if time.time() - _ai_cache[0] > 60:
        _ai_cache[1] = {r["cam"] for r in q("select distinct cam from events where cam!='' and (plate!='' or cat in ('car','bike','person','fire','vehicle'))")}
        _ai_cache[0] = time.time()
    return _ai_cache[1]


def cam_numbers():
    """Gán số thứ tự ổn định cho từng camera. Nếu tên bắt đầu bằng '12.' thì dùng đúng số đó khi còn trống."""
    meta = {r["cam"]: dict(r) for r in q("select * from cammeta")}
    used = {m["num"] for m in meta.values() if m["num"]}
    new = [c for c in CL.cams if c["id"] not in meta or not meta[c["id"]]["num"]]
    new.sort(key=lambda c: _nat(c["name"]))
    for c in new:
        m = re.match(r"\s*(\d{1,3})\s*[.\-)]\s", c["name"])
        n = int(m.group(1)) if m and int(m.group(1)) not in used else 0
        if not n:
            n = 1
            while n in used:
                n += 1
        used.add(n)
        q("insert or ignore into cammeta(cam,num) values(?,?)", (c["id"], n))
        q("update cammeta set num=? where cam=? and (num is null or num=0)", (n, c["id"]))
        meta.setdefault(c["id"], {})["num"] = n
    return {k: v for k, v in meta.items()}


def cams_all():
    meta = cam_numbers()
    online = {c["id"]: c for c in CL.cameras_dto()}
    ai = ai_cams()
    out = []
    for c in CL.cams:
        m = meta.get(c["id"], {})
        short = re.sub(r"^\s*\d{1,3}\s*[.\-)]\s+", "", c["name"]) or c["name"]
        num = m.get("num") or 0
        olat, olng = c.get("lat"), c.get("lng")
        has_o = olat is not None and olng is not None and not (olat == 0 and olng == 0)
        custom = m.get("lat") is not None and m.get("lng") is not None
        lat, lng = (m["lat"], m["lng"]) if custom else ((olat, olng) if has_o else (None, None))
        depth0 = c.get("depth")
        depth0 = depth0 if depth0 and 5 <= depth0 <= 500 else 60
        is_ai = bool(m["ai"]) if m.get("ai") is not None else (c["ai"] or c["id"] in ai)
        layer = m.get("layer") or ("traffic" if is_ai else "residential")
        d = online.get(c["id"], {})
        out.append({
            "id": num, "guid": c["id"], "code": f"CAM-MS-{num:02d}", "name": f"{num}. {short}", "shortName": short,
            "type": "ai" if is_ai else "normal", "layer": layer, "layerName": LAYERS.get(layer, layer),
            "zone": m.get("zone") or short, "noPos": lat is None, "lat": lat, "lng": lng,
            "dir": round(m["dir"] if m.get("dir") is not None else (c.get("dir") or 0)),
            "fov": round(m["fov"] if m.get("fov") is not None else (c.get("fov") or 60)),
            "range": round(m["depth"] if m.get("depth") is not None else depth0),
            "origin": {"lat": olat if has_o else None, "lng": olng if has_o else None, "dir": round(c.get("dir") or 0),
                       "fov": round(c.get("fov") or 60), "range": round(depth0)},
            "custom": custom, "status": "online" if d.get("online", False) else "offline",
            "enabled": c["enabled"], "lastSeen": d.get("lastSeen"), "lastErr": d.get("lastErr", ""), "why": d.get("why", ""), "fails": d.get("fails", 0), "storage": d.get("storage"), "recCfg": d.get("recCfg", {}), "model": c.get("model", ""), "addr": c.get("addr", ""),
            "bw": None, "recorded": None, "stream": None, "scene": "highway" if is_ai else "village"})
    out.sort(key=lambda x: x["id"])
    return out


@app.get("/api/cams")
def get_cams(u=Depends(need(1))):
    return {"cameras": cams_all(), "layers": LAYERS, "ms": CL.status()}


class CamPatch(BaseModel):
    lat: float | None = None
    lng: float | None = None
    dir: float | None = None
    fov: float | None = None
    range: float | None = None
    layer: str | None = None
    zone: str | None = None
    ai: bool | None = None
    clear_ai: bool = False


@app.put("/api/cams/{cam}")
def patch_cam(cam: str, b: CamPatch, u=Depends(need(2))):
    if not milestone.GUID.fullmatch(cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    if b.layer is not None and b.layer not in LAYERS:
        raise HTTPException(400, "Lớp bản đồ không hợp lệ")
    for v, lo, hi, nm in ((b.lat, -90, 90, "Vĩ độ"), (b.lng, -180, 180, "Kinh độ"), (b.dir, -360, 720, "Hướng"),
                          (b.fov, 1, 360, "Góc nhìn"), (b.range, 1, 5000, "Tầm xa")):
        if v is not None and not lo <= v <= hi:
            raise HTTPException(400, f"{nm} ngoài khoảng cho phép")
    cam_numbers()
    q("insert or ignore into cammeta(cam) values(?)", (cam,))
    for col, val in (("lat", b.lat), ("lng", b.lng), ("dir", b.dir), ("fov", b.fov), ("depth", b.range),
                     ("layer", b.layer), ("zone", (b.zone or "")[:120] if b.zone is not None else None)):
        if val is not None:
            q(f"update cammeta set {col}=? where cam=?", (val, cam))
    if b.ai is not None:
        q("update cammeta set ai=? where cam=?", (int(b.ai), cam))
    if b.clear_ai:
        q("update cammeta set ai=null where cam=?", (cam,))
    return {"ok": True}


@app.delete("/api/cams/{cam}/pos")
def reset_cam_pos(cam: str, u=Depends(need(2))):
    if not milestone.GUID.fullmatch(cam):
        raise HTTPException(400, "Mã camera không hợp lệ")
    q("update cammeta set lat=null,lng=null,dir=null,fov=null,depth=null where cam=?", (cam,))
    return {"ok": True}


@app.get("/api/diag/cams")
def diag_cams(u=Depends(need(2))):
    """Chẩn đoán trạng thái từng camera: mở trong trình duyệt đang đăng nhập, gửi nội dung này cho người hỗ trợ."""
    now = time.time()
    def age(t):
        return None if not t else round(now - t, 1)
    rows = []
    for c in CL.cams:
        ok, why = CL.verdict(c)
        sn = CL.snaps.get(c["id"])
        rows.append({"name": c["name"], "enabled": c["enabled"], "online": bool(CL.is_online(c)), "why": why, "fails": CL.fails.get(c["id"], 0),
                     "giayTuAnhCuoi": age(sn[0] if sn else None), "nguonAnh": "bản ghi (live không có hình)" if CL.grab_rec.get(c["id"]) and now - CL.grab_rec[c["id"]] < 60 else "trực tiếp", "giayTuSuKienCuoi": age(CL.last_evt.get(c["id"])),
                     "wsState": CL.ws_decide(c["id"]), "ai": bool(c.get("ai")), "diaChi": c.get("addr", ""), "thuCong": CL.probe.get(c["id"]), "loiCuoi": (CL.lasterr.get(c["id"]) or "")[:160]})
    return {"version": VERSION, "connected": CL.connected, "snapSupported": CL.snap_supported, "giayTuVongKiemTraCuoi": age(getattr(CL, "cyc_at", None)), "giayTuLanDocSuKienCuoi": age(getattr(CL, "ev_at", None)), "suKienMsg": getattr(CL, "ev_msg", ""), "canhBaoMoiSeq": getattr(CL, "seq", 0),
            "overload": max(0, round(CL.overload_until - now, 1)), "wsOk": CL.ws.get("ok"), "wsLoaiMat": len(CL.ws_off), "cameras": rows}


# ---------- Lịch sử mất kết nối ----------
_state = {}


def monitor_loop():
    """Mỗi 15 giây so sánh trạng thái từng camera, ghi lại các lần mất kết nối để thống kê 90 ngày."""
    time.sleep(20)
    if not q("select 1 from kv where k='camlog_since'", one=True):
        kv_set("camlog_since", time.time())
    for r in q("select cam from camlog where t1 is null"):
        _state[r["cam"]] = False
    while True:
        try:
            if CL.connected and CL.cams:
                now = time.time()
                for c in CL.cameras_dto():
                    on, was = bool(c["online"]), _state.get(c["id"], True)
                    if was and not on:
                        q("insert into camlog(cam,t0) values(?,?)", (c["id"], now))
                    elif on and not was:
                        q("update camlog set t1=? where cam=? and t1 is null", (now, c["id"]))
                    _state[c["id"]] = on
                q("delete from camlog where t0<?", (now - 91 * 86400,))
        except Exception as e:
            print("monitor:", e)
        time.sleep(15)


@app.get("/api/camlog")
def camlog(u=Depends(need(1))):
    now = time.time()
    since = max(now - 90 * 86400, float(kv_get("camlog_since", now)))
    span = max(now - since, 60)
    nums = {c["guid"]: c for c in cams_all()}
    out = []
    for cam, c in nums.items():
        rows = q("select t0,t1 from camlog where cam=? and t0>=?", (cam, now - 90 * 86400))
        down = sum((r["t1"] or now) - max(r["t0"], since) for r in rows)
        out.append({"name": c["shortName"], "count": len(rows), "down": round(down),
                    "uptime": round(max(0, 100 - down * 100 / span), 1), "last": max((r["t0"] for r in rows), default=0)})
    out.sort(key=lambda x: (-x["count"], -x["down"]))
    return {"since": since, "items": out}


# ---------- Danh sách thiết bị (đầu ghi + camera) cho bảo hành, bảo trì ----------
def dev_rows():
    meta = {r["cam"]: dict(r) for r in q("select * from devmeta")}
    logs = {}
    for r in q("select cam,day,who,what from maintlog order by day desc,id desc"):
        logs.setdefault(r["cam"], []).append({"date": r["day"], "person": r["who"], "content": r["what"]})
    cams = cams_all()

    def base(i, nvr, name, model, ok, sub):
        m = meta.get(i, {})
        return {"id": i, "isNvr": nvr, "name": name, "model": model, "status": "Hoạt động" if ok else "Mất kết nối",
                "ok": ok, "subStatus": sub, "installDate": m.get("install") or "", "warrantyEnd": m.get("warranty") or "",
                "serial": m.get("serial") or "", "vendor": m.get("vendor") or "", "cycle": m.get("cycle") or 6,
                "lastMaint": m.get("last_maint") or "", "nextMaint": m.get("next_maint") or "", "note": m.get("note") or "",
                "logs": logs.get(i, [])}
    out = []
    for rs in CL.rservers:
        mine = [c for c in CL.cams if c.get("rec") == rs["id"]] or (CL.cams if len(CL.rservers) == 1 else [])
        ids = {c["id"] for c in mine}
        on = sum(1 for c in cams if c["guid"] in ids and c["status"] == "online")
        out.append(base("rs-" + rs["id"], True, rs["name"] + (f" ({rs['host']})" if rs["host"] else ""),
                        f"Recording Server • {len(ids)} kênh camera", CL.connected, f"{on}/{len(ids)} camera trực tuyến"))
    for c in cams:
        nm = c["shortName"] + (f" ({c['addr']})" if c["addr"] and c["addr"] not in c["shortName"] else "")
        out.append(base(c["guid"], False, nm, c["model"] or "Chưa có model (nhập ở ghi chú)", c["status"] == "online",
                        "1/1 camera trực tuyến" if c["status"] == "online" else "0/1 camera trực tuyến"))
    return out



# ---------- Cài lên màn hình chính điện thoại (PWA): manifest + biểu tượng ----------
ICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="96" fill="#0a132b"/>'
            '<circle cx="256" cy="256" r="150" fill="#b91c1c" stroke="#f59e0b" stroke-width="14"/>'
            '<polygon points="256,126 285,215 380,215 303,270 332,360 256,305 180,360 209,270 132,215 227,215" fill="#facc15"/></svg>')


def _icon_png(size):
    import zlib
    # PNG tối giản: nền xanh đậm, hình tròn đỏ viền vàng, sao vàng (vẽ bằng toán học, không cần thư viện ảnh)
    cx = cy = size / 2
    rows = []
    pts = [(0, -.29), (.056, -.114), (.24, -.114), (.09, -.01), (.152, .176), (0, .07), (-.152, .176), (-.09, -.01), (-.24, -.114), (-.056, -.114)]
    poly = [(cx + x * size * 1.0, cy + y * size * 1.0) for x, y in pts]
    def inside(px, py):
        c = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, yi = poly[i]; xj, yj = poly[j]
            if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                c = not c
            j = i
        return c
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            d = ((x - cx) ** 2 + (y - cy) ** 2) ** .5
            col = (10, 19, 43)
            if d < size * .30:
                col = (185, 28, 28)
                if inside(x, y):
                    col = (250, 204, 21)
            elif d < size * .32:
                col = (245, 158, 11)
            row += bytes(col)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


ICONS = {}


@app.get("/manifest.webmanifest")
def pwa_manifest():
    return Response(json.dumps({"name": "CamDash - Giám sát camera", "short_name": "CamDash", "start_url": "/", "display": "standalone",
                                "background_color": "#0a132b", "theme_color": "#0a132b", "lang": "vi",
                                "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                                          {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
                                          {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]}), media_type="application/manifest+json")


@app.get("/icon.svg")
def pwa_icon_svg():
    return Response(ICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/icon-{size}.png")
def pwa_icon_png(size: int):
    if size not in (180, 192, 512):
        raise HTTPException(404)
    if size not in ICONS:
        ICONS[size] = _icon_png(size)
    return Response(ICONS[size], media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


# ---------- Thông tin máy chủ Milestone + luồng từng camera (bấm vào góc trên lưới camera) ----------
SRVC = {"t": 0, "run": False, "cams": {}, "rs": None}


def _srv_refresh():
    try:
        rs = None
        try:
            lst = milestone.arr(CL.jget("/recordingServers"))
            rs = lst[0] if lst else None
        except Exception:
            pass
        def one(c):
            row = {"streams": []}
            try:
                st, b = CL.call("GET", f"/cameras/{c['id']}/settings", timeout=15)
                sett = milestone.arr(json.loads(b or b"[]")) if st < 400 else []
                refs = {}
                st2, b2 = CL.call("GET", f"/cameras/{c['id']}/streams", timeout=15)
                if st2 < 400:
                    for it in milestone.arr(json.loads(b2 or b"[]")):
                        for x in it.get("stream") or []:
                            refs[str(x.get("streamReferenceId", "")).upper()] = x
                for x in (sett[0].get("stream") if sett else None) or []:
                    r = refs.get(str(x.get("streamReferenceId", "")).upper(), {})
                    row["streams"].append({"name": x.get("displayName") or "", "codec": str(x.get("codec") or "").upper(),
                                           "res": x.get("resolution") or "", "fps": x.get("FPS"), "kbps": x.get("targetBitrate"),
                                           "rec": bool(r.get("recordTo")) and r.get("recordTo") not in ("", "00000000-0000-0000-0000-000000000000"),
                                           "live": bool(r.get("liveDefault"))})
            except Exception as e:
                row["err"] = str(e)[:80]
            return c["id"], row
        with milestone.ThreadPoolExecutor(2) as ex:
            res = dict(ex.map(one, list(CL.cams)))
        SRVC.update(t=time.time(), cams=res, rs=rs)
    finally:
        SRVC["run"] = False


@app.get("/api/ms/server")
def ms_server(pill: int = 0, u=Depends(need(1))):
    if not pill and time.time() - SRVC["t"] > 600 and not SRVC["run"]:  # ô nhỏ ở góc không kích hoạt đọc cấu hình luồng, chỉ khi mở bảng
        SRVC["run"] = True
        threading.Thread(target=_srv_refresh, daemon=True).start()
    rs = SRVC["rs"] or {}
    cams = cams_all()
    on = sum(1 for c in cams if c["status"] == "online")
    ds = drives()
    rows = []
    for c in sorted(cams, key=lambda x: x["id"]):
        r = SRVC["cams"].get(c["guid"], {})
        rows.append({"num": c["id"], "name": c["shortName"], "online": c["status"] == "online", "streams": r.get("streams", []), "err": r.get("err", "")})
    return {"name": rs.get("displayName") or rs.get("name") or "", "host": rs.get("hostName") or "", "port": rs.get("portNumber"),
            "version": rs.get("version") or "", "tz": rs.get("timeZoneName") or "", "connected": CL.connected, "error": CL.error,
            "online": on, "total": len(cams), "bw": DRV["bw"], "disks": [{**d, "free": round(d["total"] - d["used"], 1)} for d in ds],
            "recording": CL.storage, "cams": rows, "loading": SRVC["t"] == 0, "ts": time.time()}


@app.get("/api/devlist")
def devlist(u=Depends(need(1))):
    return dev_rows()


@app.post("/api/devices/copyall")
def dev_copy_all(b: Dev, u=Depends(need(2))):
    """Chép ngày lắp, bảo hành, nhà cung cấp, chu kỳ, bảo trì gần nhất cho mọi thiết bị (giữ nguyên số serial và ghi chú)."""
    ids = [d["id"] for d in dev_rows()]
    for i in ids:
        old = q("select serial,note from devmeta where cam=?", (i,), one=True)
        q("insert or replace into devmeta values(?,?,?,?,?,?,?,?,?)",
          (i, b.install, b.warranty, old["serial"] if old else "", b.vendor[:120], max(0, b.cycle), b.last_maint,
           b.next_maint, old["note"] if old else ""))
    return {"ok": True, "count": len(ids)}


# ---------- Báo cáo thống kê ----------
# Biển số Việt Nam hợp lệ (đã bỏ dấu chấm, gạch): 2 số mã tỉnh + 1-2 chữ cái seri + 4-6 số. VD 37A12345, 37B156891, 29LD12345
PLATE_OK = re.compile(r"\d{2}[A-ZĐ]{1,2}\d{4,6}")

# Mã biển số xe theo tỉnh, thành (tên trước sáp nhập 2025; mã biển vẫn giữ nguyên)
PLATE_PROV = {"11": "Cao Bằng", "12": "Lạng Sơn", "14": "Quảng Ninh", "15": "Hải Phòng", "16": "Hải Phòng", "17": "Thái Bình", "18": "Nam Định",
              "19": "Phú Thọ", "20": "Thái Nguyên", "21": "Yên Bái", "22": "Tuyên Quang", "23": "Hà Giang", "24": "Lào Cai", "25": "Lai Châu",
              "26": "Sơn La", "27": "Điện Biên", "28": "Hòa Bình", "29": "Hà Nội", "30": "Hà Nội", "31": "Hà Nội", "32": "Hà Nội", "33": "Hà Nội",
              "34": "Hải Dương", "35": "Ninh Bình", "36": "Thanh Hóa", "37": "Nghệ An", "38": "Hà Tĩnh", "40": "Hà Nội", "41": "TP. Hồ Chí Minh",
              "43": "Đà Nẵng", "47": "Đắk Lắk", "48": "Đắk Nông", "49": "Lâm Đồng", "50": "TP. Hồ Chí Minh", "51": "TP. Hồ Chí Minh",
              "52": "TP. Hồ Chí Minh", "53": "TP. Hồ Chí Minh", "54": "TP. Hồ Chí Minh", "55": "TP. Hồ Chí Minh", "56": "TP. Hồ Chí Minh",
              "57": "TP. Hồ Chí Minh", "58": "TP. Hồ Chí Minh", "59": "TP. Hồ Chí Minh", "60": "Đồng Nai", "61": "Bình Dương", "62": "Long An",
              "63": "Tiền Giang", "64": "Vĩnh Long", "65": "Cần Thơ", "66": "Đồng Tháp", "67": "An Giang", "68": "Kiên Giang", "69": "Cà Mau",
              "70": "Tây Ninh", "71": "Bến Tre", "72": "Bà Rịa - Vũng Tàu", "73": "Quảng Bình", "74": "Quảng Trị", "75": "Thừa Thiên Huế",
              "76": "Quảng Ngãi", "77": "Bình Định", "78": "Phú Yên", "79": "Khánh Hòa", "81": "Gia Lai", "82": "Kon Tum", "83": "Sóc Trăng",
              "84": "Trà Vinh", "85": "Ninh Thuận", "86": "Bình Thuận", "88": "Vĩnh Phúc", "89": "Hưng Yên", "90": "Hà Nam", "92": "Quảng Nam",
              "93": "Bình Phước", "94": "Bạc Liêu", "95": "Hậu Giang", "97": "Bắc Kạn", "98": "Bắc Giang", "99": "Bắc Ninh"}


@app.get("/api/reports")
def reports(start: float, end: float, tz: int = 0, cam: str = "", group: str = "day", u=Depends(need(1))):
    """tz = số phút lệch múi giờ của trình duyệt (getTimezoneOffset). Gom theo ngày/giờ/tuần/tháng giờ địa phương."""
    if end <= start or end - start > 400 * 86400:
        raise HTTPException(400, "Khoảng thời gian không hợp lệ (tối đa 400 ngày)")
    sql, a = ("select ts,cam,cat,plate,extra from events where ts>=? and ts<? and cat in ('car','bike','vehicle')"
              " and coalesce(extra,'') not like '%\"dup\": 1%'", [start, end])
    if cam:
        sql += " and cam=?"
        a.append(cam)
    rows = q(sql, tuple(a))
    off = -tz * 60
    import datetime as _dt
    def local(ts): return _dt.datetime.fromtimestamp(ts + off, _dt.timezone.utc)
    def key(ts):
        d = local(ts)
        if group == "hour":
            return d.strftime("%d/%m %Hh")
        if group == "week":
            d = d - _dt.timedelta(days=d.weekday())
            return "Tuần " + d.strftime("%d/%m")
        if group == "month":
            return d.strftime("%m/%Y")
        return d.strftime("%d/%m")
    series, cams, peak, types, top = {}, {}, [0] * 24, {"car": 0, "bike": 0}, {}
    names = {c["guid"]: c for c in cams_all()}
    plates = bad = 0
    vtypes, prov, colors, weekday, parts, night = {}, {}, {}, [0] * 7, {"day": 0, "evening": 0, "night": 0}, {}
    for r in rows:
        lt = local(r["ts"])
        k = key(r["ts"])
        s_ = series.setdefault(k, {"k": k, "t": r["ts"], "car": 0, "bike": 0, "plate": 0})
        ck = "bike" if r["cat"] == "bike" else "car"  # vehicle (chưa rõ loại) gộp vào ô tô/phương tiện
        s_[ck] += 1
        types[ck] += 1
        peak[lt.hour] += 1
        weekday[lt.weekday()] += 1
        parts["day" if 6 <= lt.hour < 18 else "evening" if 18 <= lt.hour < 22 else "night"] += 1
        c = cams.setdefault(r["cam"], {"car": 0, "bike": 0, "plate": 0, "bad": 0, "dir": {}})
        c[ck] += 1
        try:
            ex = json.loads(r["extra"] or "{}") if r["extra"] else {}
        except Exception:
            ex = {}
        vt = ex.get("vt") or ("Xe máy" if ck == "bike" else "Ô tô (chưa rõ loại)")
        vtypes[vt] = vtypes.get(vt, 0) + 1
        if ex.get("color"):
            colors[ex["color"]] = colors.get(ex["color"], 0) + 1
        dv = str(ex.get("dir", "")).strip()
        if dv in ("0", "1"):
            c["dir"][dv] = c["dir"].get(dv, 0) + 1
        pl = r["plate"] or ""
        if pl == "TAPLAI" and ex.get("realPlate") and PLATE_OK.fullmatch(ex["realPlate"]):
            pl = ex["realPlate"]  # xe tập lái đã đọc lại được biển thật (OCR / ghép / nhập tay)
        if pl and not PLATE_OK.fullmatch(pl):  # có chữ nhưng không đúng dạng biển số VN (TAPLAI, 999999...): đọc sai
            bad += 1
            c["bad"] += 1
            pl = ""
        if pl:
            plates += 1
            c["plate"] += 1
            s_["plate"] += 1
            t = top.setdefault(pl, {"plate": pl, "count": 0, "cams": set(), "last": 0, "first": r["ts"]})
            t["count"] += 1
            t["cams"].add(r["cam"])
            t["last"] = max(t["last"], r["ts"])
            t["first"] = min(t["first"], r["ts"])
            m = re.match(r"(\d{2})[A-ZĐ]", pl)
            if m:
                prov[m.group(1)] = prov.get(m.group(1), 0) + 1
            if lt.hour < 5:  # đêm khuya 0h-5h
                n_ = night.setdefault(pl, {"plate": pl, "count": 0, "cams": set(), "last": 0})
                n_["count"] += 1
                n_["cams"].add(r["cam"])
                n_["last"] = max(n_["last"], r["ts"])
    total = len(rows)
    days = max(1, round((end - start) / 86400))
    on = [c for c in names.values() if c["status"] == "online"]
    since = max(start, float(kv_get("camlog_since", start)))
    down = sum((x["t1"] or time.time()) - max(x["t0"], since) for x in q("select t0,t1 from camlog where t0>=?", (start,)))
    # từng camera: số lần mất kết nối và thời gian mất trong kỳ
    now_ = time.time()
    cup = {}
    for x in q("select cam,t0,t1 from camlog where t0<? and (t1 is null or t1>?)", (end, start)):
        a0, a1 = max(x["t0"], start), min(x["t1"] or now_, end)
        if a1 > a0:
            e = cup.setdefault(x["cam"], {"n": 0, "down": 0.0})
            e["n"] += 1
            e["down"] += a1 - a0
    span = max(60.0, min(end, now_) - max(start, since))
    camup = sorted([{"name": c["shortName"], "status": c["status"], "n": cup.get(g, {}).get("n", 0), "down": round(cup.get(g, {}).get("down", 0)),
                     "avail": round(max(0.0, 100 - cup.get(g, {}).get("down", 0) * 100 / span), 1)} for g, c in names.items()],
                   key=lambda x: (x["avail"], -x["n"]))
    # kỳ liền trước cùng độ dài, để so sánh
    pa = [start - (end - start), start]
    psql = ("select count(*) n, sum(cat='bike') b, sum(length(plate) between 7 and 10 and (plate glob '[0-9][0-9][A-Z][0-9]*' or plate glob '[0-9][0-9][A-Z][A-Z][0-9]*')) p, sum(plate!='') pt "
            "from events where ts>=? and ts<? and cat in ('car','bike','vehicle') and coalesce(extra,'') not like '%\"dup\": 1%'")
    if cam:
        psql += " and cam=?"
        pa.append(cam)
    pr = q(psql, tuple(pa), one=True)
    prev = {"total": pr["n"] or 0, "bike": pr["b"] or 0, "car": (pr["n"] or 0) - (pr["b"] or 0), "plates": pr["p"] or 0, "read": pr["pt"] or 0}
    avail = 100.0
    if names:
        avail = max(0.0, 100 - down * 100 / (max(end - since, 60) * len(names)))
    return {"total": total, "car": types["car"], "bike": types["bike"], "plates": plates, "badPlates": bad, "perDay": round(total / days),
            "series": sorted(series.values(), key=lambda x: x["t"]),
            "cams": sorted([{"id": names[k]["id"] if k in names else 0, "name": names[k]["shortName"] if k in names else "Camera không rõ",
                             "model": (next((c.get("model", "") for c in CL.cams if c["id"] == k), "") or ""),
                             **v} for k, v in cams.items()], key=lambda x: -(x["car"] + x["bike"])),
            "peak": peak, "types": [{"label": "Xe máy", "n": types["bike"]}, {"label": "Ô tô", "n": types["car"]}],
            "top": sorted([{"plate": t["plate"], "count": t["count"], "cams": len(t["cams"]), "last": t["last"]}
                           for t in top.values()], key=lambda x: -x["count"])[:10],
            "camsWithData": len(cams), "camsTotal": len(names), "avail": round(avail, 1),
            "vtypes": sorted([{"label": k, "n": v} for k, v in vtypes.items()], key=lambda x: -x["n"]),
            "colors": sorted([{"label": k, "n": v} for k, v in colors.items()], key=lambda x: -x["n"]),
            "prov": sorted([{"code": k, "name": PLATE_PROV.get(k, "Không rõ"), "n": v} for k, v in prov.items()], key=lambda x: -x["n"]),
            "weekday": weekday, "parts": parts, "prev": prev, "camup": camup,
            "multi": sorted([{"plate": t["plate"], "count": t["count"], "cams": len(t["cams"]), "first": t["first"], "last": t["last"]}
                             for t in top.values() if len(t["cams"]) >= 3], key=lambda x: (-x["cams"], -x["count"]))[:20],
            "night": sorted([{"plate": t["plate"], "count": t["count"], "cams": len(t["cams"]), "last": t["last"]}
                             for t in night.values() if t["count"] >= 2], key=lambda x: -x["count"])[:20] if LEVEL[u["role"]] >= 2 else [],
            "firstEvent": (q("select min(ts) m from events", one=True)["m"] or 0)}


# ---------- Sao lưu và khôi phục ----------
BK = re.compile(r"camdash-backup-\d{8}-\d{6}(-\d+)?\.tar\.gz")


def make_backup():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name, n = f"camdash-backup-{stamp}.tar.gz", 1
    while (BACKDIR / name).exists():
        n += 1
        name = f"camdash-backup-{stamp}-{n}.tar.gz"
    tmp = BACKDIR / (name + ".db")
    src, dst = sqlite3.connect(DB), sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        with tarfile.open(BACKDIR / (name + ".part"), "w:gz") as t:
            t.add(tmp, arcname="dashboard.db")
            info = json.dumps({"version": VERSION, "time": time.time()}).encode()
            ti = tarfile.TarInfo("info.json")
            ti.size = len(info)
            t.addfile(ti, io.BytesIO(info))
        (BACKDIR / (name + ".part")).replace(BACKDIR / name)
    finally:
        tmp.unlink(missing_ok=True)
    return name


def backup_list():
    out = []
    for f in BACKDIR.glob("camdash-backup-*.tar.gz"):
        if BK.fullmatch(f.name):
            st = f.stat()
            out.append({"file": f.name, "ts": st.st_mtime, "size": st.st_size})
    return sorted(out, key=lambda x: -x["ts"])


def prune_backups():
    keep = max(1, int(cfg_get("backup", {}).get("keep", 90) or 90))
    for b in backup_list()[keep:]:
        (BACKDIR / b["file"]).unlink(missing_ok=True)


def cfg_get(key, default=None):
    r = q("select v from kv where k='config'", one=True)
    return (json.loads(r["v"]) if r else {}).get(key, default)


def backup_loop():
    time.sleep(30)
    while True:
        try:
            c = cfg_get("backup", {}) or {}
            mode, last = c.get("mode", "daily"), kv_get("backup_last", 0)
            now = time.time()
            lt = time.localtime(now)
            due = (mode == "6h" and now - last > 6 * 3600) or \
                  (mode == "daily" and lt.tm_hour >= 2 and time.strftime("%Y%m%d", time.localtime(last)) != time.strftime("%Y%m%d", lt))
            if due:
                make_backup()
                kv_set("backup_last", now)
                prune_backups()
        except Exception as e:
            print("backup:", e)
        time.sleep(60)


def bk_info():
    lst = backup_list()
    return {"items": lst, "dir": str(BACKDIR), "free": shutil.disk_usage(BACKDIR).free,
            "total": sum(x["size"] for x in lst)}


@app.get("/api/backups")
def backups(u=Depends(need(3))):
    return bk_info()


@app.post("/api/backups")
def new_backup(u=Depends(need(3))):
    name = make_backup()
    kv_set("backup_last", time.time())
    prune_backups()
    return {"file": name, **bk_info()}


def bk_path(name):
    if not BK.fullmatch(name) or not (BACKDIR / name).exists():
        raise HTTPException(404, "Không có bản sao lưu này")
    return BACKDIR / name


@app.get("/api/backups/{name}")
def dl_backup(name: str, u=Depends(need(3))):
    return FileResponse(bk_path(name), media_type="application/gzip", filename=name)


@app.delete("/api/backups/{name}")
def del_backup(name: str, u=Depends(need(3))):
    bk_path(name).unlink()
    return bk_info()


@app.post("/api/backups/{name}/restore")
def restore_backup(name: str, u=Depends(need(3))):
    """Khôi phục DB từ bản sao lưu. Tự tạo thêm một bản 'trước khi khôi phục' để quay lại được."""
    f = bk_path(name)
    tmp = BACKDIR / "restore.tmp.db"
    try:
        with tarfile.open(f, "r:gz") as t:
            m = t.getmember("dashboard.db")
            if m.size > 4 * 1024 ** 3:
                raise HTTPException(400, "File sao lưu quá lớn")
            with t.extractfile(m) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
        chk = sqlite3.connect(tmp)
        try:
            ok = chk.execute("select count(*) from users").fetchone()[0] > 0
        finally:
            chk.close()
        if not ok:
            raise HTTPException(400, "Bản sao lưu không có tài khoản nào, không thể khôi phục")
        make_backup()
        src, dst = sqlite3.connect(tmp), sqlite3.connect(DB)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    except (tarfile.TarError, KeyError, sqlite3.DatabaseError):
        raise HTTPException(400, "File sao lưu hỏng hoặc không đúng định dạng")
    finally:
        tmp.unlink(missing_ok=True)
    CL.reset()
    return {"ok": True}


# ---------- Thông tin công khai cho màn hình đăng nhập + phiên bản ----------
@app.get("/api/public")
def public():
    b = cfg_get("brand", {}) or {}
    return {"brand": {k: b.get(k, "") for k in ("software", "org", "title", "left", "right", "lscale", "hscale")}, "version": VERSION}


@app.get("/api/version")
def version(u=Depends(need(1))):
    return {"version": VERSION, "ms": CL.status(), "cameras": len(CL.cams),
            "events": q("select count(*) c from events", one=True)["c"]}


# ---------- Cập nhật phiên bản ----------
# Mô hình an toàn: container KHÔNG tự dựng lại chính nó. Nút trên dashboard chỉ:
#   - /api/update/check : hỏi version.json trên máy chủ cập nhật của bạn, so với bản đang chạy
#   - /api/update/apply : ghi file yêu cầu vào UPDDIR (bind-mount ra máy chủ)
#   - /api/update/status: đọc tiến trình do script ngoài (updater) ghi lại
# Việc git pull + build + up -d + kiểm thử + rollback do script updater chạy TRÊN MÁY CHỦ thực hiện.
def _vt(s):
    out = []
    for p in str(s or "").split("."):
        n = "".join(ch for ch in p if ch.isdigit())
        out.append(int(n) if n else 0)
    return tuple(out)


def _upd_status():
    f = UPDDIR / "status.json"
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            pass
    return {"state": "idle", "msg": "", "ts": 0, "version": ""}


@app.get("/api/update/status")
def update_status(u=Depends(need(1))):
    return _upd_status()


@app.get("/api/update/check")
def update_check(u=Depends(need(3))):
    cur = VERSION
    cfg = cfg_get("update", {}) or {}
    host = (cfg.get("host") or "").strip()
    port = str(cfg.get("port") or "").strip()
    out = {"current": cur, "status": _upd_status()}
    if not host:
        out["error"] = "Chưa cấu hình máy chủ cập nhật"
        return out
    url = "https://" + host + ((":" + port) if port else "") + "/camdash/version.json"
    out["url"] = url
    try:
        ctx = ssl._create_unverified_context() if os.getenv("UPDATE_INSECURE") == "1" else None
        req = urllib.request.Request(url, headers={"User-Agent": "CamDash/" + cur})
        with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
            data = json.loads(r.read().decode("utf-8"))
        latest = str(data.get("version") or "").strip()
        out.update(latest=latest, notes=str(data.get("notes") or ""),
                   newer=bool(latest) and _vt(latest) > _vt(cur))
    except Exception as e:
        out["error"] = "Không kết nối được máy chủ cập nhật: " + str(e)
    return out


class UpdApply(BaseModel):
    version: str = ""


@app.post("/api/update/apply")
def update_apply(b: UpdApply, u=Depends(need(3))):
    st = _upd_status()
    if st.get("state") in ("requested", "pulling", "building", "starting", "testing"):
        raise HTTPException(409, "Đang có một tiến trình cập nhật đang chạy")
    UPDDIR.mkdir(parents=True, exist_ok=True)
    req = {"version": b.version.strip(), "by": u["username"], "ts": time.time()}
    (UPDDIR / "request.json").write_text(json.dumps(req, ensure_ascii=False), "utf-8")
    (UPDDIR / "status.json").write_text(json.dumps(
        {"state": "requested", "msg": "Đã gửi yêu cầu. Máy chủ sẽ cập nhật trong giây lát.",
         "ts": time.time(), "version": b.version.strip()}, ensure_ascii=False), "utf-8")
    return {"ok": True}


# ---------- Bản đồ offline (.pmtiles vector) ----------
def kv_get(k, default):
    r = q("select v from kv where k=?", (k,), one=True)
    return json.loads(r["v"]) if r else default


def kv_set(k, v):
    q("insert or replace into kv values(?,?)", (k, json.dumps(v)))


def pm_bbox(path):
    with open(path, "rb") as f:
        b = f.read(127)
    if len(b) < 127 or b[:7] != b"PMTiles" or b[7] != 3:
        raise ValueError("Không phải file PMTiles phiên bản 3")
    if b[99] != 1:
        raise ValueError("Cần bản đồ vector (MVT), không nhận bản đồ ảnh")
    return ",".join(f"{v / 1e7:.4f}" for v in struct.unpack_from("<iiii", b, 102))


def install_map(code, tmp, name, version, size, sha):
    try:
        bbox = pm_bbox(tmp)
    except ValueError as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, str(e))
    tmp.replace(MAPDIR / (code + ".pmtiles"))
    old = q("select active,name from maps where code=?", (code,), one=True)
    none_active = not q("select 1 from maps where active=1", one=True)
    q("insert or replace into maps values(?,?,?,?,?,?,?)",
      (code, name or (old["name"] if old else code), version, size, bbox, sha,
       1 if (old and old["active"]) or none_active else 0))


def map_file(code):
    f = MAPDIR / (code + ".pmtiles")
    if not CODE.fullmatch(code) or not f.exists():
        raise HTTPException(404, "Không có bản đồ này")
    return FileResponse(f, media_type="application/octet-stream")


@app.get("/api/maps")
def maps(u=Depends(need(1))):
    return [dict(r) for r in q("select * from maps order by name")]


@app.put("/api/maps/{code}")
async def put_map(code: str, req: Request, name: str = "", version: str = "", u=Depends(need(3))):
    if not CODE.fullmatch(code):
        raise HTTPException(400, "Mã bản đồ: chữ thường không dấu, số, gạch ngang, 2-40 ký tự")
    tmp = MAPDIR / (code + ".part")
    h, n = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in req.stream():
                n += len(chunk)
                if n > MAX_MAP:
                    raise HTTPException(413, "File bản đồ quá lớn")
                f.write(chunk)
                h.update(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    install_map(code, tmp, name.strip()[:80], version.strip()[:40], n, h.hexdigest())
    return {"ok": True}


class Nm(BaseModel):
    name: str = ""
    code: str = ""


@app.post("/api/maps/{code}/rename")
def rename_map(code: str, b: Nm, u=Depends(need(3))):
    q("update maps set name=? where code=?", (b.name.strip()[:80], code))
    return {"ok": True}


@app.delete("/api/maps/{code}")
def del_map(code: str, u=Depends(need(3))):
    if not CODE.fullmatch(code):
        raise HTTPException(404)
    was = q("select active from maps where code=?", (code,), one=True)
    (MAPDIR / (code + ".pmtiles")).unlink(missing_ok=True)
    q("delete from maps where code=?", (code,))
    if was and was["active"]:
        q("update maps set active=1 where code=(select code from maps limit 1)")
    return {"ok": True}


@app.post("/api/mapactive")
def map_active(b: Nm, u=Depends(need(3))):
    q("update maps set active=(code=?)", (b.code,))
    return {"ok": True}


# --- dịch vụ bản đồ trực tuyến (mặc định TẮT, chỉ bật khi có giấy phép/máy chủ riêng) ---
def _env(k):
    return os.getenv(k, "").strip()


@app.get("/api/mapservices")
def map_services(u=Depends(need(1))):
    """Cho giao diện biết dịch vụ bản đồ trực tuyến nào được bật trong .env.
    Để trống = tắt. Không trỏ vào máy chủ công cộng của OpenStreetMap hoặc Esri khi bán thương mại."""
    return {
        "tile": _env("MAP_TILE_URL"),            # ô nền dự phòng khi chưa có file .pmtiles
        "tileAttr": _env("MAP_TILE_ATTRIBUTION") or "© OpenStreetMap contributors",
        "sat": _env("SATELLITE_TILE_URL"),       # ảnh vệ tinh (cần giấy phép của nhà cung cấp)
        "satAttr": _env("SATELLITE_ATTRIBUTION"),
        "geo": _env("GEOCODER_URL").rstrip("/"), # máy chủ tương thích Nominatim (tự dựng hoặc trả phí)
    }


@app.get("/mapfile/{code}.pmtiles")
def mapfile(code: str, u=Depends(need(1))):
    return map_file(code)


# --- chia sẻ bản đồ cho máy khác ---
class Share(BaseModel):
    enabled: bool = False
    key: str = ""


@app.get("/api/mapshare")
def get_share(u=Depends(need(3))):
    return kv_get("mapshare", {"enabled": False, "key": ""})


@app.put("/api/mapshare")
def put_share(b: Share, u=Depends(need(3))):
    d = {"enabled": b.enabled, "key": b.key.strip() or secrets.token_urlsafe(15)}
    kv_set("mapshare", d)
    return d


def share_ok(req, key):
    c = kv_get("mapshare", {})
    k = req.headers.get("x-key") or key
    if not (c.get("enabled") and c.get("key") and k and hmac.compare_digest(k, c["key"])):
        raise HTTPException(403, "Sai khóa hoặc máy này không chia sẻ bản đồ")


@app.get("/mapcatalog")
def catalog(req: Request, key: str = ""):
    share_ok(req, key)
    return [{k: r[k] for k in ("code", "name", "version", "size", "sha", "bbox")}
            for r in q("select * from maps")]


@app.get("/mapcatalog/{code}")
def catalog_dl(code: str, req: Request, key: str = ""):
    share_ok(req, key)
    return map_file(code)


# --- cập nhật từ máy chủ bản đồ của công ty ---
class Src(BaseModel):
    url: str = ""
    key: str = ""


@app.get("/api/mapsource")
def get_src(u=Depends(need(3))):
    c = kv_get("mapsrc", {})
    return {"url": c.get("url", ""), "hasKey": bool(c.get("key"))}


@app.put("/api/mapsource")
def put_src(b: Src, u=Depends(need(3))):
    if b.url and not re.match(r"https?://", b.url):
        raise HTTPException(400, "Địa chỉ phải bắt đầu bằng http:// hoặc https://")
    old = kv_get("mapsrc", {})
    kv_set("mapsrc", {"url": b.url.strip().rstrip("/"), "key": b.key.strip() or old.get("key", "")})
    return {"ok": True}


def src_open(path):
    c = kv_get("mapsrc", {})
    if not c.get("url"):
        raise HTTPException(400, "Chưa nhập địa chỉ máy chủ bản đồ")
    ctx = ssl._create_unverified_context() if os.getenv("MS_INSECURE") == "1" else None
    req = urllib.request.Request(c["url"] + path, headers={"X-Key": c.get("key", "")})
    try:
        return urllib.request.urlopen(req, timeout=15, context=ctx)
    except Exception as e:
        raise HTTPException(400, f"Không kết nối được máy chủ bản đồ: {e}")


@app.post("/api/mapsource/check")
def src_check(u=Depends(need(3))):
    with src_open("") as r:
        cat = json.load(r)
    mine = {r["code"]: r["sha"] for r in q("select code,sha from maps")}
    return [{**m, "status": "new" if m["code"] not in mine else ("same" if mine[m["code"]] == m["sha"] else "update")}
            for m in cat]


@app.post("/api/mapsource/pull/{code}")
def src_pull(code: str, u=Depends(need(3))):
    if not CODE.fullmatch(code):
        raise HTTPException(400, "Mã không hợp lệ")
    with src_open("") as r:
        meta = next((m for m in json.load(r) if m["code"] == code), None)
    if not meta:
        raise HTTPException(404, "Máy chủ không có bản đồ này")
    tmp, h, n = MAPDIR / (code + ".part"), hashlib.sha256(), 0
    try:
        with src_open("/" + code) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                n += len(chunk)
                if n > MAX_MAP:
                    raise HTTPException(413, "File bản đồ quá lớn")
                f.write(chunk)
                h.update(chunk)
        if h.hexdigest() != meta["sha"]:
            raise HTTPException(400, "Mã SHA-256 không khớp, file bị lỗi khi tải")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    install_map(code, tmp, meta["name"], meta["version"], n, meta["sha"])
    return {"ok": True}


# Thư viện giao diện đóng gói sẵn (Tailwind, Leaflet, protomaps-leaflet, Lucide, font) để chạy offline
from fastapi.staticfiles import StaticFiles
_STATIC = BASE / "static"
if _STATIC.is_dir():
    app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/healthz")
def healthz():
    return {"ok": True, "version": VERSION}



_IDX = {"m": 0, "etag": "", "raw": b"", "gz": b""}


@app.get("/")
def index(req: Request):
    """Trang chính: nén gzip (375 KB xuống khoảng 90 KB) và dùng ETag, lần sau chỉ kiểm tra 304."""
    f = BASE / "dashboard.html"
    m = f.stat().st_mtime
    if _IDX["m"] != m:
        import gzip
        raw = f.read_bytes()
        _IDX.update(m=m, raw=raw, gz=gzip.compress(raw, 6), etag='"' + hashlib.md5(raw).hexdigest() + '"')
    h = {"ETag": _IDX["etag"], "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    if req.headers.get("if-none-match") == _IDX["etag"]:
        return Response(status_code=304, headers=h)
    if "gzip" in req.headers.get("accept-encoding", ""):
        return Response(_IDX["gz"], media_type="text/html; charset=utf-8", headers={**h, "Content-Encoding": "gzip"})
    return Response(_IDX["raw"], media_type="text/html; charset=utf-8", headers=h)
