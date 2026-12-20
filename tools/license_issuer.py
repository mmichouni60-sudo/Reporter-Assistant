"""OWNER ONLY: create encrypted Ed25519 key pair and signed license documents.

Never install the private key or this owner tool on a customer's deployment.
"""
import argparse
import getpass
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.licensing import ROOT, LicenseError, new_payload, signed_document, verify_document


def exclusive_write(path, data, mode=0o600):
    path = Path(path).resolve()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def generate(private_path, public_path, password):
    private_path, public_path = Path(private_path).resolve(), Path(public_path).resolve()
    if private_path.is_relative_to(ROOT) or private_path == public_path or public_path.exists() or private_path.exists():
        raise LicenseError("Choose new key files; private key must be outside the repository.")
    if len(password) < 12:
        raise LicenseError("Use a strong passphrase of at least 12 characters.")
    key = Ed25519PrivateKey.generate()
    private_bytes = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.BestAvailableEncryption(password.encode("utf-8")))
    public_bytes = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    exclusive_write(private_path, private_bytes)
    try:
        exclusive_write(public_path, public_bytes, 0o644)
    except BaseException:
        private_path.unlink(missing_ok=True)
        raise


def issue(private_path, password, customer, max_users, expires, output):
    private_path = Path(private_path).resolve()
    if private_path.is_relative_to(ROOT):
        raise LicenseError("Private key must be outside the repository.")
    key = serialization.load_pem_private_key(private_path.read_bytes(), password=password.encode("utf-8"))
    if not isinstance(key, Ed25519PrivateKey):
        raise LicenseError("Owner key is not Ed25519.")
    payload = new_payload(customer, max_users, expires)
    document = signed_document(key, payload)
    verify_document(document, key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    exclusive_write(output, document)
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    gen = subs.add_parser("generate")
    gen.add_argument("--private-key", required=True, type=Path)
    gen.add_argument("--public-key", required=True, type=Path)
    sign = subs.add_parser("issue")
    sign.add_argument("--private-key", required=True, type=Path)
    sign.add_argument("--customer", required=True)
    sign.add_argument("--max-users", required=True, type=int)
    sign.add_argument("--expires", help="Inclusive UTC YYYY-MM-DD; omit for permanent")
    sign.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        password = getpass.getpass("Owner private-key passphrase: ")
        if args.action == "generate":
            if password != getpass.getpass("Confirm passphrase: "):
                raise LicenseError("Passphrases differ.")
            generate(args.private_key, args.public_key, password)
            print("Encrypted private key and public key created. Keep private key offline.")
        else:
            payload = issue(args.private_key, password, args.customer, args.max_users, args.expires, args.output)
            print("Signed license created:", payload["license_id"])
    except (LicenseError, OSError, TypeError, ValueError) as exc:
        # Fixed operator error; no private key, passphrase or decrypted contents.
        parser.exit(1, (str(exc) if isinstance(exc, LicenseError) else "License operation failed. Check paths, key and passphrase.")+"\n")


if __name__ == "__main__":
    main()
