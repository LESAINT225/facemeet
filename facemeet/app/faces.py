"""Détection de visages + embeddings (InsightFace buffalo_l / ArcFace) et index de recherche par événement."""
import threading
from collections import defaultdict

import numpy as np

from . import db
from .config import DET_SIZE

_app = None
_load_lock = threading.Lock()
_infer_lock = threading.Lock()  # une inférence à la fois (CPU)


class NoFace(Exception):
    pass


class MultipleFaces(Exception):
    pass


class LowQuality(Exception):
    pass


def _model():
    global _app
    if _app is None:
        with _load_lock:
            if _app is None:
                from insightface.app import FaceAnalysis
                app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"],
                                   allowed_modules=["detection", "recognition"])
                app.prepare(ctx_id=-1, det_size=(DET_SIZE, DET_SIZE))
                _app = app
    return _app


def warmup():
    _model()


def _run(img_bgr: np.ndarray):
    with _infer_lock:
        return _model().get(img_bgr)


def extract(img_bgr: np.ndarray, min_score=0.5, min_px=24):
    """Tous les visages exploitables d'une photo d'événement."""
    h, w = img_bgr.shape[:2]
    out = []
    for f in _run(img_bgr):
        x1, y1, x2, y2 = [float(v) for v in f.bbox]
        if f.det_score < min_score or (x2 - x1) < min_px:
            continue
        out.append({
            "embedding": f.normed_embedding.astype(np.float32),
            "bbox": [x1 / w, y1 / h, x2 / w, y2 / h],
            "score": float(f.det_score),
        })
    return out


def selfie_embedding(img_bgr: np.ndarray) -> np.ndarray:
    """Embedding du visage principal d'un selfie ; refuse les images ambiguës ou de mauvaise qualité."""
    faces = _run(img_bgr)
    if not faces:
        raise NoFace()
    def area(f):
        x1, y1, x2, y2 = f.bbox
        return (x2 - x1) * (y2 - y1)
    faces = sorted(faces, key=area, reverse=True)
    best = faces[0]
    if len(faces) > 1 and area(faces[1]) > 0.45 * area(best):
        raise MultipleFaces()
    if best.det_score < 0.6 or (best.bbox[2] - best.bbox[0]) < 80:
        raise LowQuality()
    return best.normed_embedding.astype(np.float32)


# ---------- index de recherche (matrice d'embeddings par événement, invalidée à chaque changement) ----------
_versions = defaultdict(int)
_cache = {}
_cache_lock = threading.Lock()


def invalidate(event_id: int):
    with _cache_lock:
        _versions[event_id] += 1


def _index(event_id: int):
    with _cache_lock:
        ver = _versions[event_id]
        hit = _cache.get(event_id)
        if hit and hit[0] == ver:
            return hit[1], hit[2]
    rows = db.conn().execute(
        "SELECT f.photo_id, f.embedding FROM faces f JOIN photos p ON p.id=f.photo_id "
        "WHERE f.event_id=? AND p.hidden=0 AND p.status='done'", (event_id,)).fetchall()
    if rows:
        mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        pids = np.array([r["photo_id"] for r in rows])
    else:
        mat, pids = np.zeros((0, 512), np.float32), np.zeros(0, int)
    with _cache_lock:
        _cache[event_id] = (ver, mat, pids)
    return mat, pids


def search(event_id: int, queries: list[np.ndarray], threshold: float):
    """Retourne [(photo_id, similarité max)] triés par photo_id, pour les photos contenant le visage recherché."""
    mat, pids = _index(event_id)
    if len(mat) == 0:
        return []
    sims = (mat @ np.vstack(queries).T).max(axis=1)
    best = {}
    for pid, s in zip(pids, sims):
        if s >= threshold and s > best.get(int(pid), -1):
            best[int(pid)] = float(s)
    return sorted(best.items())
