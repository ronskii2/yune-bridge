import os
import ssl


def _ca_bundle() -> None:
    path = os.environ.get("SSL_CERT_FILE") or ""
    if path and (path == os.environ.get("YUNE_CA_BUNDLE") or not os.path.exists(path)):
        del os.environ["SSL_CERT_FILE"]
    os.environ.pop("YUNE_CA_BUNDLE", None)
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    paths = ssl.get_default_verify_paths()
    if paths.cafile or (paths.capath and os.path.isdir(paths.capath)
                        and any(n.endswith(".0") for n in os.listdir(paths.capath))):
        return
    try:
        import certifi
    except ImportError:
        return
    os.environ["SSL_CERT_FILE"] = os.environ["YUNE_CA_BUNDLE"] = certifi.where()


_ca_bundle()


def _steady_malloc() -> None:
    import sys
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6")
        libc.mallopt(-3, 1024 * 1024)
        libc.mallopt(-8, 2)
    except (OSError, AttributeError):
        pass


_steady_malloc()
