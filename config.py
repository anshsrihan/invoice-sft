"""Local configuration for the Invoice Generator.

Set any of the INVOICE_SELLER_* environment variables to pre-fill your own
business details.  The form keeps these values editable for each invoice.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(BASE_DIR, "invoice_state.db")
SECRET_KEY_PATH = os.path.join(BASE_DIR, ".secret_key")
BACKUP_DIR = os.getenv("INVOICE_BACKUP_DIR") or os.path.join(BASE_DIR, "backups")
BACKUP_RETENTION_COUNT = max(1, int(os.getenv("INVOICE_BACKUP_KEEP", "30")))
PDF_STORAGE_DIR = os.getenv("INVOICE_PDF_DIR") or os.path.join(BASE_DIR, "stored_pdfs")
IDLE_TIMEOUT_SECONDS = int(os.getenv("INVOICE_IDLE_TIMEOUT", "0"))


def get_or_create_secret_key(secret_path: str | Path = SECRET_KEY_PATH) -> str:
    """Return env SECRET_KEY or load/generate a persistent local secret key."""
    env_key = os.getenv("INVOICE_SECRET_KEY") or os.getenv("FLASK_SECRET_KEY")
    if env_key:
        return env_key

    path = Path(secret_path)
    if path.is_file():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing

    generated = secrets.token_hex(32)
    path.write_text(generated, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return generated


SECRET_KEY = os.getenv("INVOICE_SECRET_KEY") or os.getenv("FLASK_SECRET_KEY")
ALLOW_REGISTRATION = os.getenv("INVOICE_ALLOW_REGISTRATION", "").strip().lower() in {"1", "true", "yes"}
SESSION_COOKIE_SECURE = os.getenv("INVOICE_SECURE_COOKIES", "").strip().lower() in {"1", "true", "yes"}
REMEMBER_COOKIE_DAYS = max(1, int(os.getenv("INVOICE_REMEMBER_DAYS", "60")))
MIN_PASSWORD_LENGTH = 8
MAX_INVOICE_NO_LENGTH = 16
INVOICE_TEMPLATE_VERSION = "v1"

GST_RATES = ("0", "5", "12", "18", "28")

# GST state/UT codes.  The code lets validators check that a supplied GSTIN
# agrees with the state selected on the form.
GST_STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}

STATE_TO_CODE = {name: code for code, name in GST_STATES.items()}

SELLER_DEFAULTS = {
    "name": os.getenv("INVOICE_SELLER_NAME", ""),
    "address": os.getenv("INVOICE_SELLER_ADDRESS", ""),
    "state": os.getenv("INVOICE_SELLER_STATE", ""),
    "gstin": os.getenv("INVOICE_SELLER_GSTIN", "").upper(),
    "phone": os.getenv("INVOICE_SELLER_PHONE", ""),
    "email": os.getenv("INVOICE_SELLER_EMAIL", ""),
}
