"""Bounded recovery of the managed QQ service; never reset a QQ session."""
import logging
from logging.handlers import RotatingFileHandler
import threading
import time
from ..config import DATA_DIR

_lock = threading.Lock()
_last_attempt = 0.0
_running = False
_last_state = None
_logger = logging.getLogger('zhiyan.connection')


def record(status, error=False):
    global _last_state
    state = (str(status), bool(error))
    with _lock:
        if state == _last_state:
            return
        try:
            if not _logger.handlers:
                handler = RotatingFileHandler(DATA_DIR / 'connection.log', maxBytes=512_000,
                                              backupCount=2, encoding='utf-8')
                handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
                _logger.addHandler(handler)
                _logger.setLevel(logging.INFO)
                _logger.propagate = False
            _logger.info('status=%s has_error=%s', *state)
            _last_state = state
        except OSError:
            pass  # Diagnostics must never interrupt receiving messages.


def request():
    global _last_attempt, _running
    from . import qq_native
    if qq_native.autostart_blocked():
        return False
    with _lock:
        if _running or (_last_attempt and time.monotonic() - _last_attempt < 180):
            return False
        _last_attempt = time.monotonic()
        _running = True

    def recover():
        global _running
        try:
            from . import qq_exporter_runtime
            # start() preserves a running container and existing login state.
            qq_exporter_runtime.start()
        except Exception:
            record('自动连接暂缓，稍后重试', True)
        finally:
            with _lock:
                _running = False

    threading.Thread(target=recover, name='qq-connection-recovery', daemon=True).start()
    return True
