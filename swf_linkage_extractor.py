import os
import re
import asyncio
from pathlib import Path
from typing import List, Optional, Dict, Callable

SWFDUMP_TIMEOUT = 30

_log: Callable[[str], None] = print

def set_logger(log_fn: Callable[[str], None]) -> None:
    global _log
    _log = log_fn


class SwfLinkageExtractor:
    _linkage_cache: Dict[str, List[str]] = {}
    
    def __init__(self, swfdump_path: str):
        self.swfdump_path = swfdump_path
        self.body_parts = ["Hip", "Chest", "Hand", "Head", "Foot", "Shin", 
                          "Thigh", "Shoulder", "Robe", "Back"]
    
    @classmethod
    def clear_cache(cls):
        cls._linkage_cache.clear()
    
    def _debug(self, message: str):
        _log(f"  [SWFExtractor] {message}")
    
    def _get_cache_key(self, file_path: str) -> str:
        file_info = Path(file_path)
        if not file_info.exists():
            return file_path
        mtime = file_info.stat().st_mtime
        size = file_info.stat().st_size
        return f"{file_path}_{mtime}_{size}"
    
    def _get_clean_filename(self, file_path: str) -> str:
        basename = Path(file_path).stem
        match = re.match(r'^(.+?)\s*\[.+\]$', basename)
        if match:
            return match.group(1).strip()
        return basename
    
    def _calculate_similarity(self, s1: str, s2: str) -> float:
        s1 = s1.lower()
        s2 = s2.lower()
        max_len = max(len(s1), len(s2))
        if max_len == 0:
            return 1.0
        distance = self._levenshtein_distance(s1, s2)
        return 1.0 - (distance / max_len)
    
    def _levenshtein_distance(self, s1: str, s2: str) -> int:
        if len(s1) < len(s2):
            return self._levenshtein_distance(s2, s1)
        if len(s2) == 0:
            return len(s1)
        previous_row = range(len(s2) + 1)
        for i, c1 in enumerate(s1):
            current_row = [i + 1]
            for j, c2 in enumerate(s2):
                insertions = previous_row[j + 1] + 1
                deletions = current_row[j] + 1
                substitutions = previous_row[j] + (c1 != c2)
                current_row.append(min(insertions, deletions, substitutions))
            previous_row = current_row
        return previous_row[-1]
    
    def _find_linkage_by_filename(self, linkages: List[str], filename: str) -> Optional[str]:
        if not filename or not linkages:
            return None
        self._debug(f"Looking for filename match: '{filename}'")
        normalized_filename = filename
        for suffix in ["Latest", "New", "Updated", "Final", "V2", "V3"]:
            normalized_filename = re.sub(suffix, "", normalized_filename, flags=re.IGNORECASE)
        normalized_filename = normalized_filename.strip()
        non_fla_linkages = [
            l for l in linkages 
            if "_fla" not in l.lower() and not l.lower().startswith("mchead")
        ]
        for linkage in non_fla_linkages:
            if linkage.lower() == filename.lower() or linkage.lower() == normalized_filename.lower():
                self._debug(f"  Exact match found: {linkage}")
                return linkage
        fuzzy_matches = []
        for linkage in non_fla_linkages:
            similarity = self._calculate_similarity(normalized_filename, linkage)
            if similarity >= 0.7:
                fuzzy_matches.append((linkage, similarity))
        if fuzzy_matches:
            fuzzy_matches.sort(key=lambda x: x[1], reverse=True)
            self._debug(f"  Fuzzy match found: {fuzzy_matches[0][0]} (similarity: {fuzzy_matches[0][1]:.2f})")
            return fuzzy_matches[0][0]
        for linkage in non_fla_linkages:
            if normalized_filename.lower() in linkage.lower() or linkage.lower() in normalized_filename.lower():
                self._debug(f"  Contains match found: {linkage}")
                return linkage
        self._debug("  No filename match found")
        return None
    
    def _parse_swfdump_output(self, output: str) -> List[str]:
        linkages = []
        lines = output.split('\n')
        for line in lines:
            match1 = re.search(r'exports\s+\d+\s+as\s+"([^"]+)"', line)
            if match1:
                linkage = match1.group(1)
                linkages.append(linkage)
                self._debug(f"Found linkage: {linkage}")
                continue
            match2 = re.search(r'exports\s+\d+\s+as\s+(\S+)', line)
            if match2:
                linkage = match2.group(1)
                linkages.append(linkage)
                self._debug(f"Found linkage (alt): {linkage}")
        if not linkages:
            self._debug("No linkages found in output")
        return linkages

    async def _kill_process(self, process):
        try:
            process.kill()
        except Exception:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            pass

    async def extract_linkages(self, swf_path: str) -> List[str]:
        if not os.path.exists(swf_path):
            self._debug(f"SWF file not found: {swf_path}")
            return []
        cache_key = self._get_cache_key(swf_path)
        if cache_key in self._linkage_cache:
            self._debug(f"Using cached linkages for: {os.path.basename(swf_path)}")
            return self._linkage_cache[cache_key]
        if not os.path.exists(self.swfdump_path):
            self._debug(f"swfdump.exe not found at: {self.swfdump_path}")
            return []
        process = None
        try:
            self._debug(f"Running swfdump on: {swf_path}")
            process = await asyncio.create_subprocess_exec(
                self.swfdump_path,
                swf_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            output_lines = []
            in_symbol_class = False
            line_count = 0
            while True:
                try:
                    line_bytes = await asyncio.wait_for(
                        process.stdout.readline(),
                        timeout=SWFDUMP_TIMEOUT
                    )
                except asyncio.TimeoutError:
                    self._debug(f"swfdump timed out after {SWFDUMP_TIMEOUT}s on: {os.path.basename(swf_path)}")
                    await self._kill_process(process)
                    process = None
                    break
                if not line_bytes:
                    break
                line = line_bytes.decode('utf-8', errors='ignore').strip()
                line_count += 1
                if "SYMBOLCLASS" in line:
                    in_symbol_class = True
                if in_symbol_class:
                    output_lines.append(line)
                    if (line.strip().startswith("[") 
                            and "SYMBOLCLASS" not in line 
                            and "exports" not in line):
                        in_symbol_class = False
                        await self._kill_process(process)
                        process = None
                        break
            if process is not None:
                await self._kill_process(process)
            output_text = '\n'.join(output_lines)
            linkages = self._parse_swfdump_output(output_text)
            self._debug(f"Found {len(linkages)} linkages for {os.path.basename(swf_path)}")
            self._linkage_cache[cache_key] = linkages
            return linkages
        except Exception as ex:
            self._debug(f"Error extracting linkages: {str(ex)}")
            if process is not None:
                await self._kill_process(process)
            return []
    
    async def get_linkage_with_user_choice(self, swf_path: str, slot_type: str) -> str:
        self._debug(f"GetLinkageWithUserChoice: {os.path.basename(swf_path)}, slot: {slot_type}")
        linkages = await self.extract_linkages(swf_path)
        if not linkages:
            self._debug("No linkages extracted, using filename fallback")
            return self._get_clean_filename(swf_path)
        self._debug(f"Extracted {len(linkages)} linkages, determining best for: {slot_type}")
        if slot_type.lower() not in ["armor", "hair"]:
            clean_filename = self._get_clean_filename(swf_path)
            filename_match = self._find_linkage_by_filename(linkages, clean_filename)
            if filename_match:
                self._debug(f"Found filename match: {filename_match}")
                return filename_match
        best_linkage = self.determine_best_linkage(linkages, slot_type)
        self._debug(f"Best linkage: {best_linkage}")
        if len(linkages) == 1:
            return best_linkage or linkages[0]
        if best_linkage:
            return best_linkage
        return linkages[0]
    
    def determine_best_linkage(self, linkages: List[str], slot_type: str) -> Optional[str]:
        if not linkages:
            return None
        slot_lower = slot_type.lower()
        if slot_lower in ["armor", "hair"]:
            return self._determine_armor_linkage(linkages)
        elif slot_lower in ["helm", "helms"]:
            return self._determine_helm_linkage(linkages, slot_type)
        elif slot_lower in ["cape", "capes"]:
            return self._determine_generic_linkage(linkages, ["Back", "Cape", "Cloak"], is_entity=False)
        elif slot_lower in ["weapon", "weapons"]:
            return self._determine_generic_linkage(linkages, ["Weapon", "Sword", "Blade", "Staff", "Bow", "Gun", "Axe", "Hammer", "Dagger", "Spear", "Mace", "Wand", "Scythe", "Whip", "Gauntlet"], is_entity=False)
        elif slot_lower == "ground":
            return self._determine_generic_linkage(linkages, ["Ground", "Floor", "Aura", "Effect"], is_entity=False)
        elif slot_lower in ["pet", "pets"]:
            return self._determine_generic_linkage(linkages, ["Pet", "Companion", "Animal", "Creature", "Familiar"], is_entity=True)
        elif slot_lower in ["entity", "monster"]:
            return self._determine_generic_linkage(linkages, ["Monster", "Entity", "Enemy", "Boss", "NPC", "Creature"], is_entity=True)
        else:
            return self._determine_generic_linkage(linkages, None, is_entity=False)
    
    def _determine_helm_linkage(self, linkages: List[str], slot_type: str) -> str:
        if not linkages:
            return ""
        filtered = [l for l in linkages if "_fla" not in l.lower()]
        anti_patterns = ["dontbuy", "owner", "jeru", "trick", "xx", "test", "debug",
                        "Male_Face", "Female_Face", "_Base", "_Shade", "Symbol"]
        filtered = [l for l in filtered if not any(p.lower() in l.lower() for p in anti_patterns)]
        if not filtered:
            return linkages[0] if linkages else ""
        prefix_groups = {}
        for link in filtered:
            for length in range(3, min(9, len(link) + 1)):
                prefix = link[:length].lower()
                if prefix not in prefix_groups:
                    prefix_groups[prefix] = []
                prefix_groups[prefix].append(link)
        best_prefix_items = [(p, l) for p, l in prefix_groups.items() if len(l) >= 2]
        if best_prefix_items:
            best_prefix_items.sort(key=lambda x: (len(x[1]), len(x[0])), reverse=True)
            prefix, candidates = best_prefix_items[0]
            best_match = max(candidates, key=len)
            self._debug(f"Selected helm (common prefix '{prefix}'): {best_match}")
            return best_match
        helm_keywords = ["Head", "Helm", "Hat", "Helmet", "Crown", "Mask", "Hood", "Cap"]
        keyword_pattern = "(" + "|".join(re.escape(k) for k in helm_keywords) + ")"
        keyword_matches = [l for l in filtered if re.search(keyword_pattern, l, re.IGNORECASE)]
        keyword_matches.sort(key=len, reverse=True)
        if keyword_matches:
            self._debug(f"Selected helm (keyword): {keyword_matches[0]}")
            return keyword_matches[0]
        longest_match = max(filtered, key=len)
        self._debug(f"Selected helm (longest): {longest_match}")
        return longest_match
    
    def _determine_generic_linkage(self, linkages: List[str], keywords: Optional[List[str]], is_entity: bool) -> str:
        if not linkages:
            return ""

        is_pet_or_entity = is_entity or (
            keywords and any(k.lower() in ["pet", "companion", "animal", "creature", "familiar"] for k in keywords)
        )

        filtered = [l for l in linkages if "_fla" not in l.lower() and "_backhair" not in l.lower()]
        filtered = [l for l in filtered if not re.search(r'(_Style|_Main|Button|Icon|UI)$', l, re.IGNORECASE)]
        filtered = [l for l in filtered
                if not re.match(r'^(Male|Female)(Head|Nose|Eye|Mouth|Ear|Hair|Body|Arm|Leg|Torso|Face)$', l, re.IGNORECASE)
                and not re.match(r'^(Base|Generic|Default|Template)', l, re.IGNORECASE)]

        if is_pet_or_entity:
            filtered = [l for l in filtered if not l.lower().startswith("mchead")]

        if is_entity:
            filtered = [l for l in filtered if not re.match(r'^mc[A-Z]', l, re.IGNORECASE)]

        sorted_by_length = sorted(filtered, key=len, reverse=True)

        if keywords and sorted_by_length:
            keyword_pattern = "(" + "|".join(re.escape(k) for k in keywords) + ")"
            preferred = [l for l in sorted_by_length if re.search(keyword_pattern, l, re.IGNORECASE)]
            if preferred:
                self._debug(f"Selected (keyword): {preferred[0]}")
                return preferred[0]

        if sorted_by_length:
            self._debug(f"Selected (longest): {sorted_by_length[0]}")
            return sorted_by_length[0]

        non_mchead = [l for l in linkages if not l.lower().startswith("mchead")]
        fallback = non_mchead[0] if non_mchead else linkages[0]
        self._debug(f"Selected (fallback): {fallback}")
        return fallback
    
    def _determine_armor_linkage(self, linkages: List[str]) -> str:
        if not linkages:
            return ""
        filtered = [l for l in linkages if "_fla" not in l.lower()]
        filtered = [l for l in filtered if not l.lower().startswith("mchead")]
        if not filtered:
            return linkages[0] if linkages else ""
        prefix_counts = {}
        for link in filtered:
            for part in self.body_parts:
                pattern = rf'^(.+?)[MF]{re.escape(part)}(Idle)?$'
                match = re.match(pattern, link, re.IGNORECASE)
                if match:
                    prefix = match.group(1)
                    if prefix:
                        prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
                    break
        if prefix_counts:
            best_prefix = max(prefix_counts.items(), key=lambda x: x[1])
            self._debug(f"Selected armor prefix: {best_prefix[0]} (score: {best_prefix[1]})")
            return best_prefix[0]
        fallback = filtered[0]
        self._debug(f"No prefix pattern matched, using: {fallback}")
        return fallback
    
    def detect_original_gender(self, linkages: List[str]) -> Optional[str]:
        if not linkages:
            return None
        male_count = 0
        female_count = 0
        for linkage in linkages:
            for part in self.body_parts:
                if re.search(rf'M{re.escape(part)}(Idle)?$', linkage, re.IGNORECASE):
                    male_count += 1
                    break
                if re.search(rf'F{re.escape(part)}(Idle)?$', linkage, re.IGNORECASE):
                    female_count += 1
                    break
        self._debug(f"Gender detection: Male={male_count}, Female={female_count}")
        if male_count > female_count:
            return "male"
        if female_count > male_count:
            return "female"
        return None


class SwfLinkageExtractorSync:
    def __init__(self, swfdump_path: str):
        self.extractor = SwfLinkageExtractor(swfdump_path)
    
    def extract_linkages(self, swf_path: str) -> List[str]:
        return asyncio.run(self.extractor.extract_linkages(swf_path))
    
    def get_linkage_with_user_choice(self, swf_path: str, slot_type: str) -> str:
        return asyncio.run(self.extractor.get_linkage_with_user_choice(swf_path, slot_type))
    
    def determine_best_linkage(self, linkages: List[str], slot_type: str) -> Optional[str]:
        return self.extractor.determine_best_linkage(linkages, slot_type)
    
    def detect_original_gender(self, linkages: List[str]) -> Optional[str]:
        return self.extractor.detect_original_gender(linkages)
    
    @classmethod
    def clear_cache(cls):
        SwfLinkageExtractor.clear_cache()