"""SLH-DSA (FIPS 205), parameter set SLH-DSA-SHAKE-256s, pure Python, standard library only.

Used to sign bridge releases: the signature rests only on the hash function (SHAKE256), so it survives any break of
elliptic curves or lattices. Verification runs in the bridge (fast: ~10^4 hash calls); signing (keygen/sign) runs
on the owner's device, offline from the server (sign_release.py). Checked against NIST ACVP vectors
(scripts/bridge/test_slhdsa.py).
"""
from __future__ import annotations

import hashlib
import os

# SLH-DSA-SHAKE-256s (FIPS 205, table 2)
N, H, D, HP, A, K, LGW, M = 32, 64, 8, 8, 14, 22, 4, 47
W = 1 << LGW
LEN1 = (8 * N + LGW - 1) // LGW          # 64
LEN2 = 3                                  # floor(log2(LEN1*(W-1))/LGW) + 1 for n=32, w=16
LEN = LEN1 + LEN2                         # 67
SIG_LEN = N + K * (1 + A) * N + (H + D * LEN) * N   # 29792
PK_LEN = 2 * N
SK_LEN = 4 * N

WOTS_HASH, WOTS_PK, TREE, FORS_TREE, FORS_ROOTS, WOTS_PRF, FORS_PRF = range(7)


def _shake(*parts: bytes, n: int = N) -> bytes:
    h = hashlib.shake_256()
    for p in parts:
        h.update(p)
    return h.digest(n)


class _Adrs:
    __slots__ = ("b",)

    def __init__(self, b: bytes | bytearray = bytes(32)):
        self.b = bytearray(b)

    def copy(self) -> "_Adrs":
        return _Adrs(self.b)

    def set_layer(self, x: int) -> None:
        self.b[0:4] = x.to_bytes(4, "big")

    def set_tree(self, x: int) -> None:
        self.b[4:16] = x.to_bytes(12, "big")

    def set_type(self, t: int) -> None:          # also zeroes the last 12 bytes (FIPS 205: setTypeAndClear)
        self.b[16:20] = t.to_bytes(4, "big")
        self.b[20:32] = bytes(12)

    def set_keypair(self, x: int) -> None:
        self.b[20:24] = x.to_bytes(4, "big")

    def keypair(self) -> int:
        return int.from_bytes(self.b[20:24], "big")

    def set_chain(self, x: int) -> None:          # = setTreeHeight
        self.b[24:28] = x.to_bytes(4, "big")

    set_tree_height = set_chain

    def set_hash(self, x: int) -> None:           # = setTreeIndex
        self.b[28:32] = x.to_bytes(4, "big")

    set_tree_index = set_hash

    def tree_index(self) -> int:
        return int.from_bytes(self.b[28:32], "big")


def _F(pk_seed: bytes, adrs: _Adrs, m: bytes) -> bytes:
    return _shake(pk_seed, adrs.b, m)


_H = _T = _F


def _prf(pk_seed: bytes, sk_seed: bytes, adrs: _Adrs) -> bytes:
    return _shake(pk_seed, adrs.b, sk_seed)


def _base_2b(x: bytes, b: int, out_len: int) -> list[int]:
    i, bits, total, out = 0, 0, 0, []
    for _ in range(out_len):
        while bits < b:
            total = (total << 8) | x[i]
            i += 1
            bits += 8
        bits -= b
        out.append((total >> bits) & ((1 << b) - 1))
    return out


def _chain(x: bytes, i: int, s: int, pk_seed: bytes, adrs: _Adrs) -> bytes:
    for j in range(i, i + s):
        adrs.set_hash(j)
        x = _F(pk_seed, adrs, x)
    return x


def _msg_digits(m: bytes) -> list[int]:
    msg = _base_2b(m, LGW, LEN1)
    csum = sum(W - 1 - d for d in msg) << ((8 - ((LEN2 * LGW) % 8)) % 8)
    return msg + _base_2b(csum.to_bytes((LEN2 * LGW + 7) // 8, "big"), LGW, LEN2)


def _wots_pkgen(sk_seed: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    sk_adrs = adrs.copy()
    sk_adrs.set_type(WOTS_PRF)
    sk_adrs.set_keypair(adrs.keypair())
    tmp = []
    for i in range(LEN):
        sk_adrs.set_chain(i)
        sk = _prf(pk_seed, sk_seed, sk_adrs)
        adrs.set_chain(i)
        tmp.append(_chain(sk, 0, W - 1, pk_seed, adrs))
    pk_adrs = adrs.copy()
    pk_adrs.set_type(WOTS_PK)
    pk_adrs.set_keypair(adrs.keypair())
    return _T(pk_seed, pk_adrs, b"".join(tmp))


def _wots_sign(m: bytes, sk_seed: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    digits = _msg_digits(m)
    sk_adrs = adrs.copy()
    sk_adrs.set_type(WOTS_PRF)
    sk_adrs.set_keypair(adrs.keypair())
    sig = []
    for i, d in enumerate(digits):
        sk_adrs.set_chain(i)
        sk = _prf(pk_seed, sk_seed, sk_adrs)
        adrs.set_chain(i)
        sig.append(_chain(sk, 0, d, pk_seed, adrs))
    return b"".join(sig)


def _wots_pk_from_sig(sig: bytes, m: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    digits = _msg_digits(m)
    tmp = []
    for i, d in enumerate(digits):
        adrs.set_chain(i)
        tmp.append(_chain(sig[i * N:(i + 1) * N], d, W - 1 - d, pk_seed, adrs))
    pk_adrs = adrs.copy()
    pk_adrs.set_type(WOTS_PK)
    pk_adrs.set_keypair(adrs.keypair())
    return _T(pk_seed, pk_adrs, b"".join(tmp))


def _xmss_node(sk_seed: bytes, i: int, z: int, pk_seed: bytes, adrs: _Adrs) -> bytes:
    if z == 0:
        adrs.set_type(WOTS_HASH)
        adrs.set_keypair(i)
        return _wots_pkgen(sk_seed, pk_seed, adrs)
    left = _xmss_node(sk_seed, 2 * i, z - 1, pk_seed, adrs)
    right = _xmss_node(sk_seed, 2 * i + 1, z - 1, pk_seed, adrs)
    adrs.set_type(TREE)
    adrs.set_tree_height(z)
    adrs.set_tree_index(i)
    return _H(pk_seed, adrs, left + right)


def _xmss_sign(m: bytes, sk_seed: bytes, idx: int, pk_seed: bytes, adrs: _Adrs) -> bytes:
    auth = [_xmss_node(sk_seed, (idx >> j) ^ 1, j, pk_seed, adrs) for j in range(HP)]
    adrs.set_type(WOTS_HASH)
    adrs.set_keypair(idx)
    return _wots_sign(m, sk_seed, pk_seed, adrs) + b"".join(auth)


def _xmss_pk_from_sig(idx: int, sig: bytes, m: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    adrs.set_type(WOTS_HASH)
    adrs.set_keypair(idx)
    sig_wots, auth = sig[:LEN * N], sig[LEN * N:]
    node = _wots_pk_from_sig(sig_wots, m, pk_seed, adrs)
    adrs.set_type(TREE)
    adrs.set_tree_index(idx)
    for k in range(HP):
        adrs.set_tree_height(k + 1)
        a = auth[k * N:(k + 1) * N]
        if (idx >> k) & 1 == 0:
            adrs.set_tree_index(adrs.tree_index() // 2)
            node = _H(pk_seed, adrs, node + a)
        else:
            adrs.set_tree_index((adrs.tree_index() - 1) // 2)
            node = _H(pk_seed, adrs, a + node)
    return node


def _ht_sign(m: bytes, sk_seed: bytes, pk_seed: bytes, idx_tree: int, idx_leaf: int) -> bytes:
    adrs = _Adrs()
    adrs.set_tree(idx_tree)
    sig = _xmss_sign(m, sk_seed, idx_leaf, pk_seed, adrs)
    out = [sig]
    root = _xmss_pk_from_sig(idx_leaf, sig, m, pk_seed, adrs)
    for j in range(1, D):
        idx_leaf = idx_tree & ((1 << HP) - 1)
        idx_tree >>= HP
        adrs.set_layer(j)
        adrs.set_tree(idx_tree)
        sig = _xmss_sign(root, sk_seed, idx_leaf, pk_seed, adrs)
        out.append(sig)
        if j < D - 1:
            root = _xmss_pk_from_sig(idx_leaf, sig, root, pk_seed, adrs)
    return b"".join(out)


def _ht_verify(m: bytes, sig: bytes, pk_seed: bytes, idx_tree: int, idx_leaf: int, pk_root: bytes) -> bool:
    adrs = _Adrs()
    adrs.set_tree(idx_tree)
    step = (HP + LEN) * N
    node = _xmss_pk_from_sig(idx_leaf, sig[:step], m, pk_seed, adrs)
    for j in range(1, D):
        idx_leaf = idx_tree & ((1 << HP) - 1)
        idx_tree >>= HP
        adrs.set_layer(j)
        adrs.set_tree(idx_tree)
        node = _xmss_pk_from_sig(idx_leaf, sig[j * step:(j + 1) * step], node, pk_seed, adrs)
    return node == pk_root


def _fors_sk(sk_seed: bytes, pk_seed: bytes, adrs: _Adrs, idx: int) -> bytes:
    sk_adrs = adrs.copy()
    sk_adrs.set_type(FORS_PRF)
    sk_adrs.set_keypair(adrs.keypair())
    sk_adrs.set_tree_index(idx)
    return _prf(pk_seed, sk_seed, sk_adrs)


def _fors_node(sk_seed: bytes, i: int, z: int, pk_seed: bytes, adrs: _Adrs) -> bytes:
    if z == 0:
        sk = _fors_sk(sk_seed, pk_seed, adrs, i)
        adrs.set_tree_height(0)
        adrs.set_tree_index(i)
        return _F(pk_seed, adrs, sk)
    left = _fors_node(sk_seed, 2 * i, z - 1, pk_seed, adrs)
    right = _fors_node(sk_seed, 2 * i + 1, z - 1, pk_seed, adrs)
    adrs.set_tree_height(z)
    adrs.set_tree_index(i)
    return _H(pk_seed, adrs, left + right)


def _fors_sign(md: bytes, sk_seed: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    out = []
    for i, idx in enumerate(_base_2b(md, A, K)):
        out.append(_fors_sk(sk_seed, pk_seed, adrs, (i << A) + idx))
        for j in range(A):
            s = (idx >> j) ^ 1
            out.append(_fors_node(sk_seed, (i << (A - j)) + s, j, pk_seed, adrs))
    return b"".join(out)


def _fors_pk_from_sig(sig: bytes, md: bytes, pk_seed: bytes, adrs: _Adrs) -> bytes:
    roots = []
    step = (A + 1) * N
    for i, idx in enumerate(_base_2b(md, A, K)):
        part = sig[i * step:(i + 1) * step]
        adrs.set_tree_height(0)
        adrs.set_tree_index((i << A) + idx)
        node = _F(pk_seed, adrs, part[:N])
        auth = part[N:]
        for j in range(A):
            adrs.set_tree_height(j + 1)
            a = auth[j * N:(j + 1) * N]
            if (idx >> j) & 1 == 0:
                adrs.set_tree_index(adrs.tree_index() // 2)
                node = _H(pk_seed, adrs, node + a)
            else:
                adrs.set_tree_index((adrs.tree_index() - 1) // 2)
                node = _H(pk_seed, adrs, a + node)
        roots.append(node)
    pk_adrs = adrs.copy()
    pk_adrs.set_type(FORS_ROOTS)
    pk_adrs.set_keypair(adrs.keypair())
    return _T(pk_seed, pk_adrs, b"".join(roots))


def _split_digest(digest: bytes) -> tuple[bytes, int, int]:
    ka = (K * A + 7) // 8
    th = (H - HP + 7) // 8
    tl = (HP + 7) // 8
    md = digest[:ka]
    idx_tree = int.from_bytes(digest[ka:ka + th], "big") % (1 << (H - HP))
    idx_leaf = int.from_bytes(digest[ka + th:ka + th + tl], "big") % (1 << HP)
    return md, idx_tree, idx_leaf


def keygen(seed: bytes | None = None) -> tuple[bytes, bytes]:
    """(secret key 128 B, public key 64 B). seed = SK.seed‖SK.prf‖PK.seed (96 B) for tests; default — os.urandom."""
    seed = seed or os.urandom(3 * N)
    sk_seed, sk_prf, pk_seed = seed[:N], seed[N:2 * N], seed[2 * N:3 * N]
    adrs = _Adrs()
    adrs.set_layer(D - 1)
    root = _xmss_node(sk_seed, 0, HP, pk_seed, adrs)
    return sk_seed + sk_prf + pk_seed + root, pk_seed + root


def _sign_internal(m: bytes, sk: bytes, addrnd: bytes | None) -> bytes:
    sk_seed, sk_prf, pk_seed, pk_root = (sk[i * N:(i + 1) * N] for i in range(4))
    opt = addrnd if addrnd is not None else pk_seed
    r = _shake(sk_prf, opt, m)
    md, idx_tree, idx_leaf = _split_digest(_shake(r, pk_seed, pk_root, m, n=M))
    adrs = _Adrs()
    adrs.set_tree(idx_tree)
    adrs.set_type(FORS_TREE)
    adrs.set_keypair(idx_leaf)
    sig_fors = _fors_sign(md, sk_seed, pk_seed, adrs)
    pk_fors = _fors_pk_from_sig(sig_fors, md, pk_seed, adrs)
    return r + sig_fors + _ht_sign(pk_fors, sk_seed, pk_seed, idx_tree, idx_leaf)


def _verify_internal(m: bytes, sig: bytes, pk: bytes) -> bool:
    if len(sig) != SIG_LEN or len(pk) != PK_LEN:
        return False
    pk_seed, pk_root = pk[:N], pk[N:]
    r = sig[:N]
    fors_len = K * (1 + A) * N
    sig_fors, sig_ht = sig[N:N + fors_len], sig[N + fors_len:]
    md, idx_tree, idx_leaf = _split_digest(_shake(r, pk_seed, pk_root, m, n=M))
    adrs = _Adrs()
    adrs.set_tree(idx_tree)
    adrs.set_type(FORS_TREE)
    adrs.set_keypair(idx_leaf)
    pk_fors = _fors_pk_from_sig(sig_fors, md, pk_seed, adrs)
    return _ht_verify(pk_fors, sig_ht, pk_seed, idx_tree, idx_leaf, pk_root)


def _pure(m: bytes, ctx: bytes) -> bytes:
    if len(ctx) > 255:
        raise ValueError("context longer than 255 bytes")
    return b"\x00" + bytes([len(ctx)]) + ctx + m


def sign(m: bytes, sk: bytes, ctx: bytes = b"", addrnd: bytes | None = None, deterministic: bool = False) -> bytes:
    """Pure SLH-DSA signature (FIPS 205 Alg. 22); hedged with fresh randomness unless deterministic."""
    if len(sk) != SK_LEN:
        raise ValueError("bad secret key length")
    if addrnd is None and not deterministic:
        addrnd = os.urandom(N)
    return _sign_internal(_pure(m, ctx), sk, addrnd)


def verify(m: bytes, sig: bytes, pk: bytes, ctx: bytes = b"") -> bool:
    """Pure SLH-DSA verification (FIPS 205 Alg. 24)."""
    if len(ctx) > 255:
        return False
    return _verify_internal(_pure(m, ctx), sig, pk)
