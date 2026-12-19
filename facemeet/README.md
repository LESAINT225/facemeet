# FaceMeet

Les photographes déposent leurs photos d'un événement ; chaque participant prend un selfie et ne récupère **que** les photos où il apparaît.

## Lancer

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8000          # puis http://localhost:8000
# ou : docker build -t facemeet . && docker run -p 8000:8000 -v facemeet:/data facemeet
```
Le modèle (InsightFace *buffalo_l*, ~280 Mo) est téléchargé au premier démarrage. Tourne sur CPU ; ~1 s/photo par cœur.
La caméra du navigateur exige **HTTPS** (sauf sur localhost) : placez l'app derrière un reverse proxy TLS (Caddy, Nginx…).

## Parcours
1. **Photographe** `/photographe` : crée un compte, crée un événement (nom, date, code d'accès, durée de conservation), uploade les photos par lots (glisser-déposer, doublons ignorés). Les visages sont indexés en arrière-plan.
2. Il partage le **lien** `/e/<token>` + le **code d'accès** aux participants (mail, QR code, billetterie…).
3. **Participant** : ouvre le lien, coche le consentement, prend 1 à 3 selfies (caméra ou fichier) → voit ses photos → les télécharge (une par une ou ZIP, pleine résolution).

## Architecture
| Fichier | Rôle |
|---|---|
| `app/main.py` | API FastAPI (auth, événements, upload, recherche, ZIP, signalement, purge automatique) |
| `app/faces.py` | Détection + embeddings 512-d ArcFace, index en mémoire par événement, similarité cosinus |
| `app/db.py` | SQLite (WAL) : photographes, événements, photos, visages, tickets |
| `app/static/` | Front sans dépendance (HTML/JS/CSS) ; CSP stricte, aucun script inline |
| `tests/test_flow.py` | Test de bout en bout (`pytest`) |

Stockage : `data/` (base SQLite, `events/<id>/orig|thumbs`, `secret.key`). À sauvegarder.

## Configuration (variables d'environnement)
`FACEMEET_DATA` (dossier de données) · `FACEMEET_SECRET` · `FACEMEET_THRESHOLD` (défaut 0.40) · `FACEMEET_DET_SIZE` (960) · `FACEMEET_MAX_UPLOAD_MB` (40) · `FACEMEET_RETENTION_DAYS` (30) · `FACEMEET_ALLOW_REGISTER` (1) · `FACEMEET_COOKIE_SECURE` (mettre 1 en HTTPS).

**Seuil** : 0.40 par défaut. Mesures : deux personnes différentes ≤ 0.20 ; même visage flou/sombre/compressé/penché ≥ 0.83. Montez à 0.45 si vous voyez des faux positifs, baissez à 0.35 si des photos manquent (profils, lunettes).

## Vie privée / RGPD — à lire avant la mise en production
Un gabarit facial est une **donnée biométrique (art. 9 RGPD)** ; ce qui est en place :
- **Consentement explicite** du participant avant chaque recherche ; le selfie n'est **jamais écrit sur disque**, ni son empreinte.
- **Pas de galerie publique** : un participant ne voit que les photos reconnues pour lui (ticket serveur de 6 h).
- **Code d'accès** par événement + limitation de débit (20 recherches / 10 min / IP) contre l'usage du site pour traquer une personne avec une photo volée.
- **Purge automatique** de l'événement (photos, empreintes) à expiration ; suppression manuelle immédiate possible.
- **Signalement** : un participant peut retirer une photo des recherches en un clic ; le photographe la rétablit ou la supprime.

Reste à votre charge : informer les personnes photographiées (billetterie, affichage à l'entrée), tenir le registre des traitements, réaliser une AIPD, rédiger la politique de confidentialité et désigner le responsable de traitement. Les personnes qui figurent sur les photos sans être participantes n'ont pas donné leur consentement : leurs empreintes sont indexées — c'est le point juridique à valider avec votre DPO/avocat avant ouverture publique.

## Pistes d'évolution
Postgres + pgvector et stockage S3 pour passer à l'échelle · file de tâches (Celery/RQ) + GPU · filigrane sur les aperçus et téléchargement payant (Stripe) · détection de « vivacité » du selfie · HEIC · QR code de l'événement · e-mail « vos photos sont prêtes ».
