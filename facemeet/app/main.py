"""FaceMeet — photos d'événement retrouvées par reconnaissance faciale."""
import hashlib
import hmac
import io
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import config, db, faces

Image.MAX_IMAGE_PIXELS = 150_000_000
STATIC = Path(__file__).parent / "static"
ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
MEDIA = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}

sessions = URLSafeTimedSerializer(config.SECRET, salt="session")
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="faces")


# ───────────────────────────── utilitaires ─────────────────────────────
def now() -> float:
    return time.time()


def hash_pw(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return salt.hex() + "$" + h.hex()


def check_pw(password: str, stored: str) -> bool:
    salt, h = stored.split("$")
    cand = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
    return hmac.compare_digest(cand.hex(), h)


def event_dir(event_id: int) -> Path:
    return config.EVENTS_DIR / str(event_id)


def orig_path(event_id: int, photo_id: int, ext: str) -> Path:
    return event_dir(event_id) / "orig" / f"{photo_id}.{ext}"


def thumb_path(event_id: int, photo_id: int) -> Path:
    return event_dir(event_id) / "thumbs" / f"{photo_id}.jpg"


def safe_name(name: str) -> str:
    name = Path(name or "photo").name
    name = re.sub(r"[^\w.\- ]", "_", name, flags=re.UNICODE).strip(" .") or "photo"
    return name[:120]


class Limiter:
    """Limiteur de débit en mémoire (par clé), fenêtre glissante."""

    def __init__(self, max_hits: int, window: int):
        self.max, self.window, self.hits, self.lock = max_hits, window, defaultdict(deque), threading.Lock()

    def check(self, key: str):
        t = now()
        with self.lock:
            q = self.hits[key]
            while q and q[0] < t - self.window:
                q.popleft()
            if len(q) >= self.max:
                raise HTTPException(429, "Trop de tentatives, réessayez dans quelques minutes.")
            q.append(t)


search_limiter = Limiter(20, 600)
code_limiter = Limiter(10, 600)
login_limiter = Limiter(10, 600)


def client_key(request: Request) -> str:
    return request.client.host if request.client else "?"


# ───────────────────────────── traitement des photos ─────────────────────────────
def process_photo(photo_id: int):
    c = db.conn()
    row = c.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
    if not row:
        return
    try:
        path = orig_path(row["event_id"], photo_id, row["ext"])
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        thumb = im.copy()
        thumb.thumbnail((900, 900))
        tp = thumb_path(row["event_id"], photo_id)
        tp.parent.mkdir(parents=True, exist_ok=True)
        thumb.save(tp, "JPEG", quality=82)
        det = im.copy()
        det.thumbnail((2200, 2200))
        arr = np.asarray(det)[:, :, ::-1].copy()  # RGB -> BGR
        found = faces.extract(arr)
        with db.tx() as t:
            # la photo a pu être supprimée pendant le traitement
            if not t.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone():
                return
            t.executemany(
                "INSERT INTO faces(photo_id,event_id,embedding,bbox,score) VALUES (?,?,?,?,?)",
                [(photo_id, row["event_id"], f["embedding"].tobytes(), json.dumps(f["bbox"]), f["score"]) for f in found])
            t.execute("UPDATE photos SET status='done', width=?, height=?, n_faces=?, error=NULL WHERE id=?",
                      (w, h, len(found), photo_id))
    except Exception as e:  # noqa: BLE001
        db.conn().execute("UPDATE photos SET status='error', error=? WHERE id=?", (str(e)[:200], photo_id))
    finally:
        faces.invalidate(row["event_id"])


def purge_event(event_id: int):
    faces.invalidate(event_id)
    db.conn().execute("DELETE FROM events WHERE id=?", (event_id,))  # cascade : photos, visages, tickets
    shutil.rmtree(event_dir(event_id), ignore_errors=True)


def janitor_loop():
    while True:
        try:
            c = db.conn()
            for r in c.execute("SELECT id FROM events WHERE expires_at<?", (now(),)).fetchall():
                purge_event(r["id"])
            c.execute("DELETE FROM tickets WHERE expires_at<?", (now(),))
        except Exception as e:  # noqa: BLE001
            print("janitor:", e)
        time.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    threading.Thread(target=faces.warmup, daemon=True).start()
    for r in db.conn().execute("SELECT id FROM photos WHERE status='pending'").fetchall():
        worker.submit(process_photo, r["id"])
    threading.Thread(target=janitor_loop, daemon=True).start()
    yield


app = FastAPI(title="FaceMeet", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    if not request.url.path.startswith("/api/docs"):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; form-action 'self'; frame-ancestors 'none'")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ───────────────────────────── authentification photographe ─────────────────────────────
class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)
    name: Optional[str] = Field(default=None, max_length=100)


def set_session(resp: Response, uid: int):
    resp.set_cookie("fm_session", sessions.dumps({"uid": uid}), httponly=True, samesite="lax",
                    secure=config.COOKIE_SECURE, max_age=14 * 86400)


def current_user(request: Request):
    tok = request.cookies.get("fm_session")
    if tok:
        try:
            uid = sessions.loads(tok, max_age=14 * 86400)["uid"]
            row = db.conn().execute("SELECT id,email,name FROM photographers WHERE id=?", (uid,)).fetchone()
            if row:
                return dict(row)
        except BadSignature:
            pass
    raise HTTPException(401, "Non connecté")


@app.post("/api/auth/register")
def register(body: Credentials, request: Request, response: Response):
    if not config.ALLOW_REGISTER:
        raise HTTPException(403, "Les inscriptions sont fermées.")
    login_limiter.check("reg" + client_key(request))
    email = body.email.strip().lower()
    try:
        cur = db.conn().execute("INSERT INTO photographers(email,name,pw_hash,created_at) VALUES (?,?,?,?)",
                                (email, (body.name or email.split("@")[0]).strip(), hash_pw(body.password), now()))
    except Exception:
        raise HTTPException(409, "Un compte existe déjà avec cet e-mail.")
    set_session(response, cur.lastrowid)
    return {"ok": True}


@app.post("/api/auth/login")
def login(body: Credentials, request: Request, response: Response):
    login_limiter.check("log" + client_key(request))
    row = db.conn().execute("SELECT * FROM photographers WHERE email=?", (body.email.strip().lower(),)).fetchone()
    if not row or not check_pw(body.password, row["pw_hash"]):
        raise HTTPException(401, "E-mail ou mot de passe incorrect.")
    set_session(response, row["id"])
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie("fm_session")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return user


# ───────────────────────────── événements (photographe) ─────────────────────────────
class EventIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    event_date: Optional[str] = Field(default=None, max_length=20)
    retention_days: int = Field(default=config.DEFAULT_RETENTION_DAYS, ge=1, le=365)
    access_code: Optional[str] = Field(default=None, max_length=40)


def event_out(r, with_counts=True):
    d = {"id": r["id"], "name": r["name"], "event_date": r["event_date"], "token": r["token"],
         "access_code": r["access_code"], "retention_days": r["retention_days"],
         "expires_at": r["expires_at"], "searches": r["searches"]}
    if with_counts:
        s = db.conn().execute(
            "SELECT COUNT(*) n, COALESCE(SUM(status='done'),0) done, COALESCE(SUM(status='pending'),0) pending, "
            "COALESCE(SUM(status='error'),0) errors, COALESCE(SUM(n_faces),0) faces, COALESCE(SUM(hidden),0) reported "
            "FROM photos WHERE event_id=?", (r["id"],)).fetchone()
        d.update(photos=s["n"], done=s["done"], pending=s["pending"], errors=s["errors"], faces=s["faces"],
                 reported=s["reported"])
    return d


def own_event(event_id: int, user=Depends(current_user)):
    r = db.conn().execute("SELECT * FROM events WHERE id=? AND photographer_id=?", (event_id, user["id"])).fetchone()
    if not r:
        raise HTTPException(404, "Événement introuvable")
    return r


@app.get("/api/events")
def list_events(user=Depends(current_user)):
    rows = db.conn().execute("SELECT * FROM events WHERE photographer_id=? ORDER BY created_at DESC",
                             (user["id"],)).fetchall()
    return [event_out(r) for r in rows]


@app.post("/api/events")
def create_event(body: EventIn, user=Depends(current_user)):
    token = secrets.token_urlsafe(9)
    code = (body.access_code or "").strip() or None
    t = now()
    cur = db.conn().execute(
        "INSERT INTO events(photographer_id,name,event_date,token,access_code,retention_days,created_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (user["id"], body.name.strip(), body.event_date, token, code, body.retention_days, t,
         t + body.retention_days * 86400))
    return event_out(db.conn().execute("SELECT * FROM events WHERE id=?", (cur.lastrowid,)).fetchone())


@app.get("/api/events/{event_id}")
def get_event(ev=Depends(own_event)):
    return event_out(ev)


@app.patch("/api/events/{event_id}")
def update_event(body: EventIn, ev=Depends(own_event)):
    code = (body.access_code or "").strip() or None
    db.conn().execute("UPDATE events SET name=?, event_date=?, access_code=?, retention_days=?, expires_at=? WHERE id=?",
                      (body.name.strip(), body.event_date, code, body.retention_days,
                       ev["created_at"] + body.retention_days * 86400, ev["id"]))
    return event_out(db.conn().execute("SELECT * FROM events WHERE id=?", (ev["id"],)).fetchone())


@app.delete("/api/events/{event_id}")
def delete_event(ev=Depends(own_event)):
    purge_event(ev["id"])
    return {"ok": True}


# ───────────────────────────── photos (photographe) ─────────────────────────────
@app.post("/api/events/{event_id}/photos")
def upload_photos(files: list[UploadFile] = File(...), ev=Depends(own_event)):
    if len(files) > 50:
        raise HTTPException(400, "50 fichiers maximum par envoi.")
    results = []
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    (event_dir(ev["id"]) / "orig").mkdir(parents=True, exist_ok=True)
    for up in files:
        name = safe_name(up.filename)
        tmp = Path(tempfile.mkstemp(dir=event_dir(ev["id"]), suffix=".part")[1])
        try:
            h, size = hashlib.sha256(), 0
            with open(tmp, "wb") as out:
                while chunk := up.file.read(1 << 20):
                    size += len(chunk)
                    if size > limit:
                        raise ValueError(f"fichier > {config.MAX_UPLOAD_MB} Mo")
                    h.update(chunk)
                    out.write(chunk)
            try:
                with Image.open(tmp) as im:
                    fmt = im.format
                    im.verify()
            except Exception:
                raise ValueError("image illisible")
            if fmt not in ALLOWED_FORMATS:
                raise ValueError("format non supporté (JPEG, PNG ou WebP)")
            ext = ALLOWED_FORMATS[fmt]
            try:
                cur = db.conn().execute(
                    "INSERT INTO photos(event_id,filename,ext,sha256,created_at) VALUES (?,?,?,?,?)",
                    (ev["id"], name, ext, h.hexdigest(), now()))
            except Exception:
                results.append({"name": name, "ok": False, "reason": "doublon (déjà envoyée)"})
                continue
            pid = cur.lastrowid
            shutil.move(tmp, orig_path(ev["id"], pid, ext))
            worker.submit(process_photo, pid)
            results.append({"name": name, "ok": True, "id": pid})
        except ValueError as e:
            results.append({"name": name, "ok": False, "reason": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results}


@app.get("/api/events/{event_id}/photos")
def list_photos(offset: int = 0, limit: int = 200, ev=Depends(own_event)):
    rows = db.conn().execute(
        "SELECT id,filename,status,error,n_faces,hidden FROM photos WHERE event_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (ev["id"], min(limit, 500), offset)).fetchall()
    return [dict(r) for r in rows]


def get_photo(ev, photo_id):
    r = db.conn().execute("SELECT * FROM photos WHERE id=? AND event_id=?", (photo_id, ev["id"])).fetchone()
    if not r:
        raise HTTPException(404, "Photo introuvable")
    return r


@app.get("/api/events/{event_id}/photos/{photo_id}/thumb")
def owner_thumb(photo_id: int, ev=Depends(own_event)):
    p = get_photo(ev, photo_id)
    tp = thumb_path(ev["id"], p["id"])
    if not tp.exists():
        raise HTTPException(404, "Miniature en cours de création")
    return FileResponse(tp, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.delete("/api/events/{event_id}/photos/{photo_id}")
def delete_photo(photo_id: int, ev=Depends(own_event)):
    p = get_photo(ev, photo_id)
    db.conn().execute("DELETE FROM photos WHERE id=?", (p["id"],))
    orig_path(ev["id"], p["id"], p["ext"]).unlink(missing_ok=True)
    thumb_path(ev["id"], p["id"]).unlink(missing_ok=True)
    faces.invalidate(ev["id"])
    return {"ok": True}


@app.post("/api/events/{event_id}/photos/{photo_id}/restore")
def restore_photo(photo_id: int, ev=Depends(own_event)):
    p = get_photo(ev, photo_id)
    db.conn().execute("UPDATE photos SET hidden=0 WHERE id=?", (p["id"],))
    faces.invalidate(ev["id"])
    return {"ok": True}


@app.post("/api/events/{event_id}/retry")
def retry_failed(ev=Depends(own_event)):
    rows = db.conn().execute("SELECT id FROM photos WHERE event_id=? AND status='error'", (ev["id"],)).fetchall()
    for r in rows:
        db.conn().execute("UPDATE photos SET status='pending' WHERE id=?", (r["id"],))
        worker.submit(process_photo, r["id"])
    return {"retried": len(rows)}


# ───────────────────────────── côté participant ─────────────────────────────
def public_event(token: str):
    r = db.conn().execute("SELECT * FROM events WHERE token=? AND expires_at>?", (token, now())).fetchone()
    if not r:
        raise HTTPException(404, "Événement introuvable ou expiré")
    return r


def check_code(ev, code: Optional[str], request: Request):
    if ev["access_code"]:
        code_limiter.check(f"{client_key(request)}:{ev['id']}")
        if not hmac.compare_digest((code or "").strip().lower().encode(), ev["access_code"].lower().encode()):
            raise HTTPException(403, "Code d'accès incorrect.")


@app.get("/api/public/events/{token}")
def public_info(token: str):
    ev = public_event(token)
    ph = db.conn().execute("SELECT name FROM photographers WHERE id=?", (ev["photographer_id"],)).fetchone()
    n = db.conn().execute("SELECT COUNT(*) FROM photos WHERE event_id=? AND status='done'", (ev["id"],)).fetchone()[0]
    return {"name": ev["name"], "event_date": ev["event_date"], "needs_code": bool(ev["access_code"]),
            "photographer": ph["name"], "photos": n, "expires_at": ev["expires_at"]}


def decode_selfie(up: UploadFile) -> np.ndarray:
    data = up.file.read(15 * 1024 * 1024 + 1)
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "Selfie trop volumineux.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1280, 1280))
        return np.asarray(im)[:, :, ::-1].copy()
    except Exception:
        raise HTTPException(400, "Image illisible.")


@app.post("/api/public/events/{token}/search")
def public_search(token: str, request: Request, selfies: list[UploadFile] = File(...),
                  consent: bool = Form(False), code: Optional[str] = Form(None)):
    ev = public_event(token)
    check_code(ev, code, request)
    if not consent:
        raise HTTPException(400, "Votre consentement est nécessaire pour comparer votre visage.")
    if not 1 <= len(selfies) <= 3:
        raise HTTPException(400, "Envoyez entre 1 et 3 selfies.")
    search_limiter.check(f"{client_key(request)}:{ev['id']}")
    embeddings = []
    for up in selfies:
        img = decode_selfie(up)  # le selfie reste en mémoire : jamais écrit sur disque
        try:
            embeddings.append(faces.selfie_embedding(img))
        except faces.NoFace:
            raise HTTPException(422, "Aucun visage détecté. Placez votre visage de face, bien éclairé.")
        except faces.MultipleFaces:
            raise HTTPException(422, "Plusieurs visages détectés. Envoyez un selfie où vous êtes seul(e).")
        except faces.LowQuality:
            raise HTTPException(422, "Visage trop petit ou flou. Rapprochez-vous et reprenez la photo.")
    matches = faces.search(ev["id"], embeddings, config.MATCH_THRESHOLD)
    ids = [pid for pid, _ in matches]
    ticket = secrets.token_urlsafe(24)
    db.conn().execute("INSERT INTO tickets(token,event_id,photo_ids,expires_at) VALUES (?,?,?,?)",
                      (ticket, ev["id"], json.dumps(ids), now() + config.TICKET_TTL_HOURS * 3600))
    db.conn().execute("UPDATE events SET searches=searches+1 WHERE id=?", (ev["id"],))
    names = {r["id"]: r["filename"] for r in db.conn().execute(
        f"SELECT id,filename FROM photos WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)}
    return {"ticket": ticket, "ttl_hours": config.TICKET_TTL_HOURS,
            "photos": [{"id": pid, "filename": names.get(pid, ""), "confidence": round(s, 3)} for pid, s in matches]}


def allowed_ids(ev, ticket: str) -> set[int]:
    r = db.conn().execute("SELECT photo_ids FROM tickets WHERE token=? AND event_id=? AND expires_at>?",
                          (ticket or "", ev["id"], now())).fetchone()
    if not r:
        raise HTTPException(403, "Session expirée : relancez la recherche avec votre selfie.")
    return set(json.loads(r["photo_ids"]))


def public_photo(ev, photo_id: int, t: str):
    if photo_id not in allowed_ids(ev, t):
        raise HTTPException(404, "Photo introuvable")
    p = db.conn().execute("SELECT * FROM photos WHERE id=? AND event_id=? AND hidden=0",
                          (photo_id, ev["id"])).fetchone()
    if not p:
        raise HTTPException(404, "Photo introuvable")
    return p


@app.get("/api/public/events/{token}/photos/{photo_id}/thumb")
def public_thumb(token: str, photo_id: int, t: str):
    ev = public_event(token)
    p = public_photo(ev, photo_id, t)
    return FileResponse(thumb_path(ev["id"], p["id"]), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/public/events/{token}/photos/{photo_id}/download")
def public_download(token: str, photo_id: int, t: str):
    ev = public_event(token)
    p = public_photo(ev, photo_id, t)
    return FileResponse(orig_path(ev["id"], p["id"], p["ext"]), media_type=MEDIA[p["ext"]],
                        filename=p["filename"], headers={"Cache-Control": "private, no-store"})


@app.post("/api/public/events/{token}/download")
def public_zip(token: str, t: str = Form(...), ids: str = Form("")):
    ev = public_event(token)
    allowed = allowed_ids(ev, t)
    try:
        wanted = [int(i) for i in ids.split(",") if i] if ids else sorted(allowed)
    except ValueError:
        raise HTTPException(400, "Sélection invalide")
    wanted = [i for i in wanted if i in allowed][:config.MAX_ZIP_PHOTOS]
    if not wanted:
        raise HTTPException(400, "Aucune photo sélectionnée")
    rows = db.conn().execute(
        f"SELECT * FROM photos WHERE event_id=? AND hidden=0 AND id IN ({','.join('?' * len(wanted))}) ORDER BY id",
        [ev["id"], *wanted]).fetchall()
    tmp = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    used = set()
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # JPEG déjà compressé
        for p in rows:
            name = p["filename"]
            if name in used:
                name = f"{p['id']}_{name}"
            used.add(name)
            z.write(orig_path(ev["id"], p["id"], p["ext"]), name)
    size = tmp.tell()
    tmp.seek(0)

    def stream():
        try:
            while chunk := tmp.read(1 << 20):
                yield chunk
        finally:
            tmp.close()

    fname = re.sub(r"[^\w\-]", "_", ev["name"])[:40] or "photos"
    return StreamingResponse(stream(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{fname}_mes_photos.zip"',
                                      "Content-Length": str(size), "Cache-Control": "no-store"})


@app.post("/api/public/events/{token}/photos/{photo_id}/report")
def public_report(token: str, photo_id: int, t: str = Form(...)):
    """Un participant demande le retrait d'une photo : elle est immédiatement exclue de toutes les recherches."""
    ev = public_event(token)
    p = public_photo(ev, photo_id, t)
    db.conn().execute("UPDATE photos SET hidden=1 WHERE id=?", (p["id"],))
    faces.invalidate(ev["id"])
    return {"ok": True}


# ───────────────────────────── pages statiques ─────────────────────────────
@app.get("/", include_in_schema=False)
def page_home():
    return FileResponse(STATIC / "index.html")


@app.get("/photographe", include_in_schema=False)
def page_photographer():
    return FileResponse(STATIC / "photographer.html")


@app.get("/e/{token}", include_in_schema=False)
def page_event(token: str):
    return FileResponse(STATIC / "event.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
