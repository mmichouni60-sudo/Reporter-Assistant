"""Offline license verification using an owner-controlled Ed25519 trust anchor."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
import base64
import binascii
import json
import os
from pathlib import Path
import re
import secrets

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
# Fixed trust anchor in the licensed release, not configurable by env or API.
# The owner installs ONLY their public PEM at this path, outside Git until enrolled.
PUBLIC_KEY_PATH = ROOT / "app" / "license_public.pem"
DEFAULT_LICENSE_PATH = ROOT / "data" / "license.json"
PRODUCT = "Reporter-Assistant"
FIELDS = {"version", "product", "license_id", "customer", "max_active_users", "issued_on", "valid_until"}
MAX_FILE = 16_384


class LicenseError(Exception):
    pass


def utc_today():
    return datetime.now(timezone.utc).date()


def canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Invalid date")
    return date.fromisoformat(value)


@dataclass(frozen=True)
class License:
    license_id: str
    customer: str
    max_active_users: int
    issued_on: str
    valid_until: str | None

    def public(self, active_users):
        return {"mode": "licensed", "license_id": self.license_id, "customer": self.customer,
                "max_active_users": self.max_active_users, "active_users": active_users,
                "available_users": max(0, self.max_active_users-active_users),
                "over_limit": active_users > self.max_active_users, "valid_until": self.valid_until}


def validate_payload(payload, today=None):
    today = today or utc_today()
    try:
        if not isinstance(payload, dict) or set(payload) != FIELDS:
            raise ValueError
        if type(payload["version"]) is not int or payload["version"] != 1 or payload["product"] != PRODUCT:
            raise ValueError
        license_id = payload["license_id"]
        customer = payload["customer"]
        maximum = payload["max_active_users"]
        if not isinstance(license_id, str) or not re.fullmatch(r"[0-9a-f]{32}", license_id):
            raise ValueError
        if not isinstance(customer, str) or not 1 <= len(customer.strip()) <= 120 or any(ord(c)<32 for c in customer):
            raise ValueError
        if type(maximum) is not int or not 1 <= maximum <= 100_000:
            raise ValueError
        issued = _date(payload["issued_on"])
        expires = _date(payload["valid_until"]) if payload["valid_until"] is not None else None
        if expires is not None and expires < issued:
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise LicenseError("ساختار لایسنس معتبر نیست.") from exc
    if issued > today or (expires is not None and today > expires):
        raise LicenseError("لایسنس خارج از بازه اعتبار است.")
    return License(license_id, customer, maximum, payload["issued_on"], payload["valid_until"])


def new_payload(customer, maximum, valid_until=None, today=None):
    today = today or utc_today()
    payload = {"version":1,"product":PRODUCT,"license_id":secrets.token_hex(16),
               "customer":customer.strip(), "max_active_users":maximum,
               "issued_on":today.isoformat(),"valid_until":valid_until}
    validate_payload(payload, today)
    return payload


def signed_document(private_key, payload):
    validate_payload(payload)
    return canonical({"payload":payload, "signature":base64.b64encode(private_key.sign(canonical(payload))).decode("ascii")}) + b"\n"


def _read_bounded(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_FILE+1)
    if len(raw) > MAX_FILE:
        raise ValueError("File too large")
    return raw


def verify_document(raw, public_pem, today=None):
    try:
        if len(raw) > MAX_FILE or len(public_pem) > MAX_FILE:
            raise ValueError
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if not isinstance(parsed, dict) or set(parsed) != {"payload","signature"} or not isinstance(parsed["signature"], str):
            raise ValueError
        signature = base64.b64decode(parsed["signature"], validate=True)
        if len(signature) != 64:
            raise ValueError
        key = serialization.load_pem_public_key(public_pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
        key.verify(signature, canonical(parsed["payload"]))
    except (InvalidSignature, UnsupportedAlgorithm, ValueError, TypeError, OverflowError, UnicodeError, binascii.Error, RecursionError) as exc:
        raise LicenseError("امضای لایسنس معتبر نیست.") from exc
    return validate_payload(parsed["payload"], today)


def runtime_license(env=None, *, required=False, today=None):
    env = os.environ if env is None else env
    mode = env.get("REPORT_LICENSE_MODE", "development").strip().lower()
    if mode not in ("development", "required"):
        raise LicenseError("تنظیم لایسنس معتبر نیست.")
    # An enrolled release cannot disable licensing by changing REPORT_LICENSE_MODE.
    if not required and mode == "development" and not PUBLIC_KEY_PATH.exists():
        return None
    if not PUBLIC_KEY_PATH.is_file():
        raise LicenseError("کلید عمومی صادرکننده لایسنس نصب نشده است.")
    source = Path(env.get("REPORT_LICENSE_FILE", "").strip() or DEFAULT_LICENSE_PATH).expanduser()
    try:
        return verify_document(_read_bounded(source), _read_bounded(PUBLIC_KEY_PATH), today)
    except LicenseError:
        raise
    except (OSError, ValueError) as exc:
        raise LicenseError("فایل لایسنس معتبر در دسترس نیست.") from exc
