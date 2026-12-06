"""Restore the private Arthur instruction using the owner's existing recovery key.

Run from a private directory: python restore_instruction.py /path/to/recovery-key.txt
Requires the cryptography package. Keep the restored instruction off public GitHub.
"""
import base64
import hashlib
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

key = base64.urlsafe_b64decode(Path(sys.argv[1]).read_text().splitlines()[0])
encrypted = Path(__file__).with_name("Arthur_Instruction_R5.5.4.aesgcm").read_bytes()
body = AESGCM(key).decrypt(encrypted[:12], encrypted[12:], b"LivingWaterAI/Arthur/Instruction/R5.5.4")
if hashlib.sha256(body).hexdigest() != "fa0470de3f3aedbb2dd5d2059a1099d2f8d46ed908f7c03d0743f6269b45c2b4":
    raise SystemExit("SHA-256 mismatch")
with open("Arthur_Instruction_R5.5.4.txt", "xb") as out:
    out.write(body)
