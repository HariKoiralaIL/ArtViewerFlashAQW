#!/usr/bin/env python3

import subprocess
import tempfile
import os
import re
from pathlib import Path
from typing import Optional, Dict, Tuple, Callable

_log: Callable[[str], None] = print


def set_logger(log_fn: Callable[[str], None]) -> None:
    global _log
    _log = log_fn


class LinkageSWFExtractor:
    def __init__(self, swfextract_path: str, swfdump_path: str):
        self.swfextract_path = swfextract_path
        self.swfdump_path = swfdump_path
        
    def get_linkage_map(self, swf_path: str) -> Dict[str, int]:
        linkage_map = {}
        try:
            result = subprocess.run(
                [self.swfdump_path, swf_path],
                capture_output=True,
                text=True,
                timeout=10
            )
            lines = result.stdout.split('\n')
            for line in lines:
                match = re.search(r'exports\s+(\d+)\s+as\s+"([^"]+)"', line)
                if match:
                    char_id = int(match.group(1))
                    linkage_name = match.group(2)
                    linkage_map[linkage_name] = char_id
                    _log(f"  [SWFExtractor] Found: {linkage_name} -> ID {char_id}")
            return linkage_map
        except Exception as e:
            _log(f"ERROR [SWFExtractor] getting linkage map: {e}")
            return {}
    
    def get_swf_dimensions(self, swf_path_or_bytes) -> Tuple[int, int]:
        try:
            if isinstance(swf_path_or_bytes, bytes):
                with tempfile.NamedTemporaryFile(suffix='.swf', delete=False) as tmp:
                    tmp.write(swf_path_or_bytes)
                    tmp_path = tmp.name
                result = subprocess.run(
                    [self.swfdump_path, tmp_path],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                os.unlink(tmp_path)
            else:
                result = subprocess.run(
                    [self.swfdump_path, swf_path_or_bytes],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
            width = 550
            height = 400
            for line in result.stdout.split('\n'):
                if 'Movie width:' in line:
                    match = re.search(r'Movie width:\s+([\d.]+)', line)
                    if match:
                        width = int(float(match.group(1)))
                elif 'Movie height:' in line:
                    match = re.search(r'Movie height:\s+([\d.]+)', line)
                    if match:
                        height = int(float(match.group(1)))
            return (width, height)
        except Exception as e:
            _log(f"ERROR [SWFExtractor] getting dimensions: {e}")
            return (550, 400)
    
    def extract_linkage_to_bytes(self, swf_path: str, linkage_name: str) -> Optional[bytes]:
        try:
            linkage_map = self.get_linkage_map(swf_path)
            if linkage_name not in linkage_map:
                _log(f"! WARNING [SWFExtractor] Linkage '{linkage_name}' not found in exports")
                return None
            char_id = linkage_map[linkage_name]
            _log(f"  [SWFExtractor] Extracting {linkage_name} (ID: {char_id})")
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_swf = Path(temp_dir) / f"{linkage_name}.swf"
                result = subprocess.run(
                    [self.swfextract_path, '-m', str(char_id), swf_path, '-o', str(temp_swf)],
                    capture_output=True,
                    text=True,
                    timeout=10
                )
                if result.returncode != 0 or not temp_swf.exists():
                    _log(f"  [SWFExtractor] -m flag failed, trying -i flag...")
                    result = subprocess.run(
                        [self.swfextract_path, '-i', str(char_id), swf_path, '-o', str(temp_swf)],
                        capture_output=True,
                        text=True,
                        timeout=10
                    )
                if result.returncode != 0:
                    _log(f"ERROR [SWFExtractor] swfextract failed: {result.stderr}")
                    return None
                if not temp_swf.exists():
                    _log(f"ERROR [SWFExtractor] output file not created")
                    return None
                with open(temp_swf, 'rb') as f:
                    swf_bytes = f.read()
                _log(f"  [SWFExtractor] Extracted {len(swf_bytes)} bytes for {linkage_name}")
                return swf_bytes
        except Exception as e:
            _log(f"ERROR [SWFExtractor] extracting {linkage_name}: {e}")
            import traceback
            traceback.print_exc()
            return None