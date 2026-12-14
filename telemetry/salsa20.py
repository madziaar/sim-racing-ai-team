"""Salsa20/20 w czystym Pythonie — bez zaleznosci zewnetrznych.

Potrzebny, bo GT7 szyfruje caly pakiet telemetrii Salsa20 z kluczem, ktory jest
na stale w grze. Implementacja jest wprost z opisu Bernsteina (wersja 20 rund).
"""

from __future__ import annotations

import struct

_MASK = 0xFFFFFFFF


def _rotl(value: int, shift: int) -> int:
    return ((value << shift) | (value >> (32 - shift))) & _MASK


def _double_round(x: list[int]) -> None:
    # runda kolumnowa
    x[4] ^= _rotl((x[0] + x[12]) & _MASK, 7)
    x[8] ^= _rotl((x[4] + x[0]) & _MASK, 9)
    x[12] ^= _rotl((x[8] + x[4]) & _MASK, 13)
    x[0] ^= _rotl((x[12] + x[8]) & _MASK, 18)

    x[9] ^= _rotl((x[5] + x[1]) & _MASK, 7)
    x[13] ^= _rotl((x[9] + x[5]) & _MASK, 9)
    x[1] ^= _rotl((x[13] + x[9]) & _MASK, 13)
    x[5] ^= _rotl((x[1] + x[13]) & _MASK, 18)

    x[14] ^= _rotl((x[10] + x[6]) & _MASK, 7)
    x[2] ^= _rotl((x[14] + x[10]) & _MASK, 9)
    x[6] ^= _rotl((x[2] + x[14]) & _MASK, 13)
    x[10] ^= _rotl((x[6] + x[2]) & _MASK, 18)

    x[3] ^= _rotl((x[15] + x[11]) & _MASK, 7)
    x[7] ^= _rotl((x[3] + x[15]) & _MASK, 9)
    x[11] ^= _rotl((x[7] + x[3]) & _MASK, 13)
    x[15] ^= _rotl((x[11] + x[7]) & _MASK, 18)

    # runda wierszowa
    x[1] ^= _rotl((x[0] + x[3]) & _MASK, 7)
    x[2] ^= _rotl((x[1] + x[0]) & _MASK, 9)
    x[3] ^= _rotl((x[2] + x[1]) & _MASK, 13)
    x[0] ^= _rotl((x[3] + x[2]) & _MASK, 18)

    x[6] ^= _rotl((x[5] + x[4]) & _MASK, 7)
    x[7] ^= _rotl((x[6] + x[5]) & _MASK, 9)
    x[4] ^= _rotl((x[7] + x[6]) & _MASK, 13)
    x[5] ^= _rotl((x[4] + x[7]) & _MASK, 18)

    x[11] ^= _rotl((x[10] + x[9]) & _MASK, 7)
    x[8] ^= _rotl((x[11] + x[10]) & _MASK, 9)
    x[9] ^= _rotl((x[8] + x[11]) & _MASK, 13)
    x[10] ^= _rotl((x[9] + x[8]) & _MASK, 18)

    x[12] ^= _rotl((x[15] + x[14]) & _MASK, 7)
    x[13] ^= _rotl((x[12] + x[15]) & _MASK, 9)
    x[14] ^= _rotl((x[13] + x[12]) & _MASK, 13)
    x[15] ^= _rotl((x[14] + x[13]) & _MASK, 18)


_SIGMA = struct.unpack("<4I", b"expand 32-byte k")


def keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    """Strumien klucza Salsa20/20. Klucz 32 B, nonce 8 B."""
    if len(key) != 32:
        raise ValueError("klucz Salsa20 musi miec 32 bajty")
    if len(nonce) != 8:
        raise ValueError("nonce Salsa20 musi miec 8 bajtow")

    k = struct.unpack("<8I", key)
    n = struct.unpack("<2I", nonce)
    out = bytearray()
    counter = 0
    while len(out) < length:
        state = [
            _SIGMA[0], k[0], k[1], k[2],
            k[3], _SIGMA[1], n[0], n[1],
            counter & _MASK, (counter >> 32) & _MASK, _SIGMA[2], k[4],
            k[5], k[6], k[7], _SIGMA[3],
        ]
        x = list(state)
        for _ in range(10):
            _double_round(x)
        out += struct.pack("<16I", *[(x[i] + state[i]) & _MASK for i in range(16)])
        counter += 1
    return bytes(out[:length])


def xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """Szyfrowanie i deszyfrowanie to ta sama operacja."""
    stream = keystream(key, nonce, len(data))
    return bytes(a ^ b for a, b in zip(data, stream))
