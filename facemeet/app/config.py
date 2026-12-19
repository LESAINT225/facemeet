"""Configuration (variables d'environnement)."""
import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.environ.get("FACEMEET_DATA", Path(__file__).resolve().parent.parent / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "facemeet.db"
EVENTS_DIR = DATA_DIR / "events"
EVENTS_DIR.mkdir(exist_ok=True)

# Secret de signature des sessions : fourni par l'environnement ou généré une fois et persisté.
_secret_file = DATA_DIR / "secret.key"
if os.environ.get("FACEMEET_SECRET"):
    SECRET = os.environ["FACEMEET_SECRET"]
else:
    if not _secret_file.exists():
        _secret_file.write_text(secrets.token_hex(32))
        _secret_file.chmod(0o600)
    SECRET = _secret_file.read_text().strip()

# Seuil de similarité cosinus (ArcFace). Plus haut = moins de faux positifs, plus de photos manquées.
MATCH_THRESHOLD = float(os.environ.get("FACEMEET_THRESHOLD", "0.40"))
DET_SIZE = int(os.environ.get("FACEMEET_DET_SIZE", "960"))
MAX_UPLOAD_MB = int(os.environ.get("FACEMEET_MAX_UPLOAD_MB", "40"))
DEFAULT_RETENTION_DAYS = int(os.environ.get("FACEMEET_RETENTION_DAYS", "30"))
ALLOW_REGISTER = os.environ.get("FACEMEET_ALLOW_REGISTER", "1") == "1"
COOKIE_SECURE = os.environ.get("FACEMEET_COOKIE_SECURE", "0") == "1"
TICKET_TTL_HOURS = 6
MAX_ZIP_PHOTOS = 400
