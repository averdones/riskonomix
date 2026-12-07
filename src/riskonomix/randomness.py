"""Versioned process/event keys; execution order never determines random inputs."""

import hashlib
import json

import numpy as np

RNG_NAMESPACE = "simulation-rng-v1"


def seed_for(seed: int, *keys: object) -> int:
    payload = json.dumps([RNG_NAMESPACE, seed, *keys], separators=(",", ":")).encode()
    return int.from_bytes(hashlib.blake2b(payload, digest_size=16).digest(), "little")


def rng_for(seed: int, *keys: object) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(seed_for(seed, *keys)))


def uniform(seed: int, *keys: object) -> float:
    # 53-bit conversion is specified explicitly, independent of Python hash salt.
    return ((seed_for(seed, *keys) >> 75) + 0.5) / 2**53
