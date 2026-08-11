import logging
import sys
from pathlib import Path
from datetime import datetime

class AureaLogger:
    """
    Routes log output to 3 files + filtered console.
    
    Files:
      aurea_errors.log   - ERROR + CRITICAL only
      aurea_warnings.log - WARNING + ERROR + CRITICAL
      aurea_full.log     - everything (DEBUG+)
    
    Console: WARNING+ only (quiet by default)
    """
    
    _AS3_NOISE = {
        "handleAnimEvent",
        "AnimEvent Walk exists",
        "AnimEvent null",
        "setCharacterScale",
        "getCharacterBounds",
        "bounds: w=",
        "currentScale=",
    }
    
    def __init__(self, log_dir: Path):
        log_dir.mkdir(exist_ok=True)
        ts = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        
        fmt = logging.Formatter('[%(asctime)s] %(levelname)-8s %(message)s',
                                datefmt='%H:%M:%S')
        
        self._full = logging.getLogger('aurea.full')
        self._full.setLevel(logging.DEBUG)
        fh = logging.FileHandler(log_dir / f'aurea_full_{ts}.log', encoding='utf-8')
        fh.setFormatter(fmt)
        self._full.addHandler(fh)
        self._full.propagate = False
        
        self._warn = logging.getLogger('aurea.warn')
        self._warn.setLevel(logging.WARNING)
        wh = logging.FileHandler(log_dir / f'aurea_warnings_{ts}.log', encoding='utf-8')
        wh.setFormatter(fmt)
        self._warn.addHandler(wh)
        self._warn.propagate = False
        
        self._err = logging.getLogger('aurea.err')
        self._err.setLevel(logging.ERROR)
        eh = logging.FileHandler(log_dir / f'aurea_errors_{ts}.log', encoding='utf-8')
        eh.setFormatter(fmt)
        self._err.addHandler(eh)
        self._err.propagate = False
        
        self._console = logging.getLogger('aurea.console')
        self._console.setLevel(logging.DEBUG)
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(logging.Formatter('[%(asctime)s] %(message)s', datefmt='%H:%M:%S'))
        self._console.addHandler(ch)
        self._console.propagate = False
    
    def _is_as3_noise(self, msg: str) -> bool:
        return any(n in msg for n in self._AS3_NOISE)
    
    def _classify(self, msg: str) -> int:
        """Return logging level based on message content."""
        mu = msg.upper()
        if 'ERROR' in mu or 'EXCEPTION' in mu or 'CRITICAL' in mu:
            return logging.ERROR
        if ('WARNING' in mu or 'WARN' in mu or '! ' in msg
                or 'MISSING' in mu or 'FAILED' in mu or 'NOT FOUND' in mu):
            return logging.WARNING
        return logging.DEBUG
    
    def log(self, message: str, level: int | None = None):
        """Main entry point - replaces the old self.log() calls."""
        if level is None:
            level = self._classify(message)
        
        self._full.log(level, message)
        
        if level >= logging.ERROR:
            self._err.error(message)
        if level >= logging.WARNING:
            self._warn.warning(message)
        
        is_noise = self._is_as3_noise(message)
        is_as3 = '[mcSkel]' in message or 'AS3' in message
        
        if level >= logging.WARNING:
            self._console.log(level, message)
        elif not is_noise and not is_as3 and level >= logging.DEBUG:
            if any(k in message for k in ('OK ', '>>> ', 'Cache', 'Loaded', 'Cleared', 'JSON')):
                self._console.info(message)
    
    def as3(self, message: str):
        """Dedicated path for AS3 trace messages - full log only, never console."""
        clean = message
        for prefix in ('[AS3 TRACE] ', '[AS3 TRACE]', 'logFromAS3'):
            clean = clean.replace(prefix, '').strip()
        
        level = self._classify(clean)
        self._full.log(level, f'[AS3] {clean}')
        
        if level >= logging.WARNING:
            self._warn.warning(f'[AS3] {clean}')
        if level >= logging.ERROR:
            self._err.error(f'[AS3] {clean}')

        if level >= logging.ERROR:
            self._console.error(f'[AS3] {clean}')
    
    def error(self, message: str):
        self.log(message, logging.ERROR)
    
    def warning(self, message: str):
        self.log(message, logging.WARNING)
    
    def info(self, message: str):
        self.log(message, logging.INFO)
    
    def debug(self, message: str):
        self.log(message, logging.DEBUG)