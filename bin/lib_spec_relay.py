#!/usr/bin/env python3
"""lib_spec_relay.py — encrypted private spec relay (Milestone 2).

Transport-agnostic: `seal` turns a spec file into one authenticated bundle the
sender moves by any channel (chat, mail, USB); `unpack` turns it back into spec
text. This module never opens a socket and has no dependency beyond the stdlib
and the `openssl` command.

Bundle format (four lines, ASCII, LF endings):

  1  magic      "llms-spec-relay-v1"
  2  header     canonical JSON (sorted keys, no spaces): version, kdf{name,
                hash, iterations}, salt, iv, cipher, mac, sender, spec_name,
                spec_sha256
  3  ciphertext base64 of AES-256-CTR(spec bytes)
  4  tag        base64 of HMAC-SHA256(mac_key, lines 1-3 including newlines)

Keys: PBKDF2-HMAC-SHA256(passphrase, salt, iterations) -> 64 bytes; the first
32 encrypt (AES-256-CTR through `openssl enc`), the last 32 authenticate.
Encrypt-then-MAC: nothing is decrypted before the tag verifies.

Failure taxonomy (all RelayError subclasses; all write nothing):
  BundleFormatError        not a relay bundle, bad base64 or JSON, missing fields
  UnsupportedVersionError  bundle version this tool does not implement
  WeakKdfError             KDF iterations outside [MIN_ITERATIONS, MAX_ITERATIONS]
  RelayAuthError           tag mismatch: altered bytes OR a wrong passphrase

A tampered bundle and a wrong passphrase both fail the tag and are
indistinguishable by design; the tool never guesses which one happened.

Passphrase source: a file or an interactive prompt, NEVER an environment
variable (incident E5) and never argv. The derived key and IV reach openssl as
hex argv, which `ps` can show for the lifetime of that call: documented and
accepted, because the passphrase itself never leaves this process.
"""
from __future__ import annotations

import base64
import binascii
import getpass
import hashlib
import hmac
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BUNDLE_VERSION = 1
MAGIC_PREFIX = "llms-spec-relay-v"
MAGIC = f"{MAGIC_PREFIX}{BUNDLE_VERSION}"
KDF_NAME = "pbkdf2-hmac-sha256"
KDF_HASH = "sha256"
MIN_ITERATIONS = 200_000
DEFAULT_ITERATIONS = 210_000
MAX_ITERATIONS = 5_000_000  # a hostile header must not be able to pin the CPU
SALT_BYTES = 16
IV_BYTES = 16
KEY_BYTES = 32
CIPHER = "aes-256-ctr"
MAC_NAME = "hmac-sha256"
MAX_SENDER_CHARS = 128
MAX_BUNDLE_BYTES = 4 * 1024 * 1024
OPENSSL = "openssl"
PROMPT = getpass.getpass  # tests replace this


class RelayError(RuntimeError):
    """Typed relay failure. Nothing is written when it is raised."""


class BundleFormatError(RelayError):
    """The bytes are not a well-formed bundle."""


class UnsupportedVersionError(RelayError):
    """The bundle declares a version (or algorithm) this tool does not implement."""


class WeakKdfError(RelayError):
    """The KDF parameters are below the floor this tool accepts."""


class RelayAuthError(RelayError):
    """Tag mismatch: the bundle was altered, or the passphrase is wrong."""


@dataclass(frozen=True)
class BundleHeader:
    version: int
    iterations: int
    salt: bytes
    iv: bytes
    sender: str
    spec_name: str
    spec_sha256: str

    def to_dict(self) -> dict[str, object]:
        return {"version": self.version, "iterations": self.iterations,
                "salt": self.salt.hex(), "iv": self.iv.hex(), "sender": self.sender,
                "spec_name": self.spec_name, "spec_sha256": self.spec_sha256}


# ---------------------------------------------------------------- keys

def require_passphrase(passphrase: str) -> None:
    if not passphrase:
        raise RelayError("passphrase is empty")


def derive_keys(passphrase: str, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    """Returns (encryption_key, mac_key). Refuses iterations below the floor."""
    if iterations < MIN_ITERATIONS:
        raise WeakKdfError(f"kdf iterations {iterations} are below the minimum {MIN_ITERATIONS}")
    if iterations > MAX_ITERATIONS:
        raise WeakKdfError(f"kdf iterations {iterations} are above the maximum {MAX_ITERATIONS}")
    material = hashlib.pbkdf2_hmac(KDF_HASH, passphrase.encode("utf-8"), salt, iterations,
                                   dklen=2 * KEY_BYTES)
    return material[:KEY_BYTES], material[KEY_BYTES:]


# ---------------------------------------------------------------- openssl

def _openssl(direction: str, key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-256-CTR through the openssl binary. The key and IV are hex argv; the data is stdin."""
    command = [OPENSSL, "enc", f"-{CIPHER}", f"-{direction}", "-K", key.hex(), "-iv", iv.hex()]
    try:
        proc = subprocess.run(command, input=data, capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise RelayError("openssl not found on PATH: the relay needs the openssl command") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()[-200:]
        raise RelayError(f"openssl {direction} failed with exit {proc.returncode}: {detail}")
    return proc.stdout


# ---------------------------------------------------------------- encode / decode

def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: bytes) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BundleFormatError(f"invalid base64: {exc}") from exc


def _header_json(header: dict[str, object]) -> bytes:
    return json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class ParsedBundle:
    header: BundleHeader
    mac_input: bytes
    ciphertext: bytes
    tag: bytes


def _parse_header(line: bytes) -> BundleHeader:
    try:
        data = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleFormatError(f"header is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise BundleFormatError("header must be a JSON object")
    version = data.get("version")
    if version != BUNDLE_VERSION:
        raise UnsupportedVersionError(f"header version {version!r} is not supported; this tool implements {BUNDLE_VERSION}")
    for key in ("kdf", "salt", "iv", "cipher", "mac", "sender", "spec_name", "spec_sha256"):
        if key not in data:
            raise BundleFormatError(f"header field '{key}' is missing")
    if data["cipher"] != CIPHER or data["mac"] != MAC_NAME:
        raise BundleFormatError(f"bundle declares cipher {data['cipher']!r} / mac {data['mac']!r}; this tool implements {CIPHER} / {MAC_NAME}")
    kdf = data["kdf"]
    if not isinstance(kdf, dict) or kdf.get("name") != KDF_NAME or kdf.get("hash") != KDF_HASH:
        raise BundleFormatError(f"bundle declares kdf {kdf!r}; this tool implements {KDF_NAME}")
    iterations = kdf.get("iterations")
    if not isinstance(iterations, int) or isinstance(iterations, bool):
        raise BundleFormatError("kdf.iterations must be an integer")
    for key in ("salt", "iv", "sender", "spec_name", "spec_sha256"):
        if not isinstance(data[key], str):
            raise BundleFormatError(f"header field '{key}' must be a string")
    salt = _unb64(data["salt"].encode("ascii"))
    iv = _unb64(data["iv"].encode("ascii"))
    if len(salt) != SALT_BYTES or len(iv) != IV_BYTES:
        raise BundleFormatError(f"salt must be {SALT_BYTES} bytes and iv {IV_BYTES} bytes")
    return BundleHeader(version=BUNDLE_VERSION, iterations=iterations, salt=salt, iv=iv,
                        sender=data["sender"], spec_name=data["spec_name"], spec_sha256=data["spec_sha256"])


def parse_bundle(bundle: bytes) -> ParsedBundle:
    """Structural check only: no key derivation, no decryption. Raises typed errors."""
    if len(bundle) > MAX_BUNDLE_BYTES:
        raise BundleFormatError(f"bundle is {len(bundle)} bytes; the limit is {MAX_BUNDLE_BYTES}")
    lines = bundle.replace(b"\r\n", b"\n").split(b"\n")
    while lines and lines[-1] == b"":
        lines.pop()
    if len(lines) != 4:
        raise BundleFormatError(f"expected 4 lines (magic, header, ciphertext, tag), got {len(lines)}")
    magic = lines[0].decode("ascii", "replace")
    if not magic.startswith(MAGIC_PREFIX):
        raise BundleFormatError("not a spec relay bundle (missing magic line)")
    if magic != MAGIC:
        raise UnsupportedVersionError(f"bundle format {magic!r} is not supported; this tool reads {MAGIC}")
    header = _parse_header(lines[1])
    mac_input = b"\n".join(lines[:3]) + b"\n"
    return ParsedBundle(header=header, mac_input=mac_input,
                        ciphertext=_unb64(lines[2]), tag=_unb64(lines[3]))


# ---------------------------------------------------------------- public API

def seal(spec_path: str | Path, passphrase: str, sender: str = "",
         iterations: int = DEFAULT_ITERATIONS) -> bytes:
    """Bundle bytes for the spec at spec_path. Random salt and IV on every call."""
    path = Path(spec_path)
    if not path.is_file():
        raise RelayError(f"spec not found: {path.name}")
    if len(sender) > MAX_SENDER_CHARS:
        raise RelayError(f"sender label is longer than {MAX_SENDER_CHARS} characters")
    require_passphrase(passphrase)
    plain = path.read_bytes()
    salt, iv = os.urandom(SALT_BYTES), os.urandom(IV_BYTES)
    enc_key, mac_key = derive_keys(passphrase, salt, iterations)
    ciphertext = _openssl("e", enc_key, iv, plain)
    header = {
        "version": BUNDLE_VERSION,
        "kdf": {"name": KDF_NAME, "hash": KDF_HASH, "iterations": iterations},
        "salt": _b64(salt), "iv": _b64(iv), "cipher": CIPHER, "mac": MAC_NAME,
        "sender": sender, "spec_name": path.name,
        "spec_sha256": hashlib.sha256(plain).hexdigest(),
    }
    mac_input = b"\n".join([MAGIC.encode("ascii"), _header_json(header), _b64(ciphertext).encode("ascii")]) + b"\n"
    tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    return mac_input + _b64(tag).encode("ascii") + b"\n"


def unpack(bundle: bytes, passphrase: str) -> tuple[str, BundleHeader]:
    """Verify, decrypt and return (spec text, header). Raises before any output on failure."""
    require_passphrase(passphrase)
    parsed = parse_bundle(bundle)
    enc_key, mac_key = derive_keys(passphrase, parsed.header.salt, parsed.header.iterations)
    expected = hmac.new(mac_key, parsed.mac_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, parsed.tag):
        raise RelayAuthError("bundle authentication failed: bytes were altered or the passphrase is wrong")
    plain = _openssl("d", enc_key, parsed.header.iv, parsed.ciphertext)
    if hashlib.sha256(plain).hexdigest() != parsed.header.spec_sha256:
        raise RelayAuthError("decrypted text does not match the spec sha256 in the header")
    try:
        return plain.decode("utf-8"), parsed.header
    except UnicodeDecodeError as exc:
        raise BundleFormatError("decrypted spec is not UTF-8 text") from exc


def open_bundle(bundle: bytes, passphrase: str) -> str:
    """Spec text from bundle bytes. See unpack for the typed failures."""
    return unpack(bundle, passphrase)[0]


# ---------------------------------------------------------------- passphrase input

def _passphrase_from_file(path: Path) -> str:
    if not path.is_file():
        raise RelayError(f"passphrase file not found: {path}")
    try:
        secret = path.read_bytes().decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError:  # replacing the bytes would let two different files open the same bundle
        raise RelayError(f"passphrase file is not text: {path.name} (make one with: openssl rand -base64 32)") from None
    if not secret:
        raise RelayError(f"passphrase file is empty: {path.name}")
    return secret


def _passphrase_from_prompt(confirm: bool) -> str:
    try:
        first = PROMPT("Relay passphrase: ")
        if confirm and PROMPT("Repeat passphrase: ") != first:
            raise RelayError("passphrases do not match")
    except EOFError as exc:
        raise RelayError("no terminal available for the passphrase prompt: pass --passphrase-file") from exc
    require_passphrase(first)
    return first


def read_passphrase(path: str | Path | None, confirm: bool = False) -> str:
    """From a file, or from a terminal prompt. Never from the environment (incident E5)."""
    if path is not None:
        return _passphrase_from_file(Path(path))
    stdin = sys.stdin
    if stdin is None or not stdin.isatty():
        raise RelayError("passphrase required: pass --passphrase-file FILE, or run in a terminal to be prompted")
    return _passphrase_from_prompt(confirm)
