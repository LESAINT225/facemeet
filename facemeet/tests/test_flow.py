"""Test de bout en bout : photographe → upload → indexation → selfie participant → téléchargement."""
import io, os, tempfile, time, zipfile

os.environ["FACEMEET_DATA"] = tempfile.mkdtemp()

import numpy as np
import pytest
from fastapi.testclient import TestClient
from insightface.data import get_image
from PIL import Image

from app import faces
from app.main import app


def jpeg(arr_rgb) -> bytes:
    b = io.BytesIO(); Image.fromarray(arr_rgb).save(b, "JPEG", quality=92); return b.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def imgs():
    full = np.asarray(Image.open(get_image("t1").__class__ and "/dev/null") if False else Image.fromarray(get_image("t1")[:, :, ::-1]))
    bgr = get_image("t1")
    fs = sorted(faces._run(bgr), key=lambda f: f.bbox[0])  # de gauche à droite
    assert len(fs) >= 5, f"visages détectés: {len(fs)}"
    def crop(f, margin=1.2):
        x1, y1, x2, y2 = f.bbox; w, h = x2 - x1, y2 - y1; cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        s = max(w, h) * margin
        a, b, c, d = int(max(cx - s, 0)), int(max(cy - s, 0)), int(cx + s), int(cy + s)
        return full[b:d, a:c]
    # selfie de la personne la plus à gauche, et photo « de l'événement » où elle est absente (on masque sa zone)
    left = fs[0]
    masked = full.copy(); x1, y1, x2, y2 = [int(v) for v in left.bbox]
    pad = int((x2 - x1) * 0.6); masked[max(y1 - pad, 0):y2 + pad, max(x1 - pad, 0):x2 + pad] = 128
    return {"full": full, "selfie": crop(left), "masked": masked, "right": crop(fs[-1], 3.0), "n": len(fs)}


def test_full_flow(client, imgs):
    r = client.post("/api/auth/register", json={"email": "p@ex.fr", "password": "motdepasse1", "name": "Studio Test"})
    assert r.status_code == 200
    assert client.get("/api/me").json()["name"] == "Studio Test"

    ev = client.post("/api/events", json={"name": "Gala <b>2026</b>", "access_code": "CODE42", "retention_days": 7}).json()
    eid, tok = ev["id"], ev["token"]

    files = [("files", ("groupe.jpg", jpeg(imgs["full"]), "image/jpeg")),
             ("files", ("sans_elle.jpg", jpeg(imgs["masked"]), "image/jpeg")),
             ("files", ("notimage.jpg", b"pas une image", "image/jpeg"))]
    res = client.post(f"/api/events/{eid}/photos", files=files).json()["results"]
    assert [x["ok"] for x in res] == [True, True, False]
    # doublon refusé
    dup = client.post(f"/api/events/{eid}/photos", files=[files[0]]).json()["results"][0]
    assert not dup["ok"] and "doublon" in dup["reason"]

    for _ in range(120):  # attendre l'indexation
        st = client.get(f"/api/events/{eid}").json()
        if st["pending"] == 0: break
        time.sleep(0.5)
    assert st["done"] == 2 and st["errors"] == 0 and st["faces"] >= imgs["n"], st

    # --- côté participant
    pub = client.get(f"/api/public/events/{tok}").json()
    assert pub["needs_code"] and pub["photos"] == 2
    selfie = ("selfies", ("s.jpg", jpeg(imgs["selfie"]), "image/jpeg"))
    base = f"/api/public/events/{tok}/search"
    assert client.post(base, files=[selfie], data={"consent": "true", "code": "mauvais"}).status_code == 403
    assert client.post(base, files=[selfie], data={"consent": "false", "code": "CODE42"}).status_code == 400
    r = client.post(base, files=[selfie], data={"consent": "true", "code": "code42"})
    assert r.status_code == 200, r.text
    out = r.json()
    names = {p["filename"] for p in out["photos"]}
    print("matches:", out["photos"])
    assert names == {"groupe.jpg"}, "doit trouver la photo où la personne figure, et pas celle où elle est masquée"
    assert out["photos"][0]["confidence"] > 0.5

    t, pid = out["ticket"], out["photos"][0]["id"]
    assert client.get(f"/api/public/events/{tok}/photos/{pid}/thumb", params={"t": t}).headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/public/events/{tok}/photos/{pid}/thumb", params={"t": "faux"}).status_code == 403
    other = [p["id"] for p in client.get(f"/api/events/{eid}/photos").json() if p["filename"] == "sans_elle.jpg"][0]
    assert client.get(f"/api/public/events/{tok}/photos/{other}/download", params={"t": t}).status_code == 404  # hors ticket

    dl = client.get(f"/api/public/events/{tok}/photos/{pid}/download", params={"t": t})
    assert dl.status_code == 200 and dl.content[:2] == b"\xff\xd8"
    z = client.post(f"/api/public/events/{tok}/download", data={"t": t, "ids": f"{pid},{other}"})
    zf = zipfile.ZipFile(io.BytesIO(z.content)); assert zf.namelist() == ["groupe.jpg"]  # `other` filtré

    # selfie sans visage / plusieurs visages
    blank = ("selfies", ("b.jpg", jpeg(np.full((300, 300, 3), 200, np.uint8)), "image/jpeg"))
    assert client.post(base, files=[blank], data={"consent": "true", "code": "CODE42"}).status_code == 422
    group = ("selfies", ("g.jpg", jpeg(imgs["full"]), "image/jpeg"))
    assert client.post(base, files=[group], data={"consent": "true", "code": "CODE42"}).status_code == 422

    # signalement → exclue des recherches suivantes
    assert client.post(f"/api/public/events/{tok}/photos/{pid}/report", data={"t": t}).status_code == 200
    again = client.post(base, files=[selfie], data={"consent": "true", "code": "CODE42"}).json()
    assert again["photos"] == []
    client.post(f"/api/events/{eid}/photos/{pid}/restore")
    assert len(client.post(base, files=[selfie], data={"consent": "true", "code": "CODE42"}).json()["photos"]) == 1

    # le selfie n'est stocké nulle part
    data_dir = os.environ["FACEMEET_DATA"]
    for root, _, fs in os.walk(data_dir):
        for f in fs:
            assert "selfie" not in f

    # isolation entre photographes
    c2 = TestClient(app)
    c2.post("/api/auth/register", json={"email": "autre@ex.fr", "password": "motdepasse2"})
    assert c2.get(f"/api/events/{eid}").status_code == 404
    assert c2.delete(f"/api/events/{eid}").status_code == 404
    assert TestClient(app).get("/api/events").status_code == 401

    # suppression complète
    assert client.delete(f"/api/events/{eid}").status_code == 200
    assert client.get(f"/api/public/events/{tok}").status_code == 404
    assert not os.path.exists(os.path.join(data_dir, "events", str(eid)))
