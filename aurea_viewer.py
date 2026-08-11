#!/usr/bin/env python3

import sys
import os
import json
import base64
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from http.server import HTTPServer, SimpleHTTPRequestHandler
import threading
import concurrent.futures

from PyQt6.QtCore import (Qt, QUrl, pyqtSlot, QObject, QTimer, 
                          pyqtSignal)
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QLabel, QPushButton, QFrame,
                             QFileDialog, QMessageBox, QScrollArea, QDialog,
                             QListWidget, QSizePolicy, QCheckBox)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineSettings, QWebEngineProfile
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage

from swf_linkage_extractor import SwfLinkageExtractorSync
from skills_viewer import SkillsViewerWindow
from linkage_cache import LinkageCache
from aurea_logger import AureaLogger

def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


class EquipmentData:
    def __init__(self):
        self.full_path: str = ""
        self.file_name: str = ""
        self.used_linkage: str = ""
        self.gender: str = "M"
        self.all_linkages: List[str] = []
        self.is_color_custom: bool = False
        self.is_monster: bool = False


class SilentPage(QWebEnginePage):
    def javaScriptConsoleMessage(self, level, msg, line, src):
        if any(x in msg for x in ('AudioContext', 'goo.gl', 'Sandboxing', 'autoplay')):
            return
        if level.value >= 2:  # 0=Info, 1=Warning, 2=Error
            self._aurea_log(f"[JS ERROR] {msg}")
    
    def set_log(self, log_fn):
        self._aurea_log = log_fn

class JavaScriptBridge(QObject):
    show_overlay = pyqtSignal()
    hide_overlay = pyqtSignal()
    png_captured = pyqtSignal(str, int, int)
    json_saved = pyqtSignal(str)
    cc_check_result = pyqtSignal(str, bool)
    item_cleared = pyqtSignal(str)
    as3_trace = pyqtSignal(str)
    
    @pyqtSlot(str)
    def handleMessage(self, json_str: str):
        try:
            data = json.loads(json_str)
            msg_type = data.get('type', '')
            if msg_type == 'dragEnter':
                self.show_overlay.emit()
            elif msg_type == 'dragLeave':
                self.hide_overlay.emit()
            elif msg_type == 'capturePng':
                self.png_captured.emit(data.get('imageData',''), data.get('width',0), data.get('height',0))
            elif msg_type == 'saveJson':
                self.json_saved.emit(data.get('jsonData',''))
            elif msg_type == 'ccCheckResult':
                self.cc_check_result.emit(data.get('slotType',''), data.get('isCC', False))
            elif msg_type == 'itemCleared':
                self.item_cleared.emit(data.get('slotType',''))
            elif msg_type == 'trace':
                if hasattr(self, 'as3_log'):
                    self.as3_log(data.get('message', ''))
        except Exception as e:
            print(f"[Bridge] Error: {e}")
            import traceback; traceback.print_exc()


class LinkageSelectionDialog(QDialog):
    def __init__(self, linkages: List[str], current_linkage: str, slot_type: str, parent=None):
        super().__init__(parent)
        self.selected_linkage = ""
        self.init_ui(linkages, current_linkage, slot_type)
        
    def init_ui(self, linkages, current_linkage, slot_type):
        self.setWindowTitle("Select Linkage")
        self.setFixedSize(600, 400)
        self.setStyleSheet("""
            QDialog { background-color: #2B2B2B; }
            QLabel { color: white; }
            QListWidget { background-color: #3F3F46; color: white; border: 2px solid #00FF00; font-size: 14px; }
            QListWidget::item:selected { background-color: #00AA00; }
            QListWidget::item:hover { background-color: #555555; }
            QPushButton { color: white; font-weight: bold; border: 2px solid; padding: 8px; min-width: 100px; min-height: 35px; }
        """)
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        title = QLabel("Select Linkage Name")
        title.setStyleSheet("font-size: 20px; font-weight: bold; color: #00FF00;")
        layout.addWidget(title)
        subtitle = QLabel(f"Select linkage for {slot_type}:")
        subtitle.setStyleSheet("font-size: 14px; color: #AAAAAA; margin: 10px 0 15px 0;")
        layout.addWidget(subtitle)
        self.list_widget = QListWidget()
        for linkage in linkages:
            self.list_widget.addItem(linkage)
        if current_linkage and current_linkage in linkages:
            items = self.list_widget.findItems(current_linkage, Qt.MatchFlag.MatchExactly)
            if items:
                self.list_widget.setCurrentItem(items[0])
        elif linkages:
            self.list_widget.setCurrentRow(0)
        self.list_widget.itemSelectionChanged.connect(self.on_selection_changed)
        layout.addWidget(self.list_widget)
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.ok_button = QPushButton("OK")
        self.ok_button.setStyleSheet("background-color: #00AA00; border-color: #00FF00;")
        self.ok_button.clicked.connect(self.accept)
        self.ok_button.setEnabled(self.list_widget.currentItem() is not None)
        btn_layout.addWidget(self.ok_button)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setStyleSheet("background-color: #555555; border-color: #AAAAAA;")
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)
        self.setLayout(layout)
    
    def on_selection_changed(self):
        self.ok_button.setEnabled(self.list_widget.currentItem() is not None)
    
    def accept(self):
        current = self.list_widget.currentItem()
        if current:
            self.selected_linkage = current.text()
            super().accept()


class EquipmentInfoWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_ui()
        
    def init_ui(self):
        self.setWindowTitle("Equipment Information")
        self.setMinimumSize(700, 600)
        self.setStyleSheet("""
            QDialog { background-color: #2B2B2B; }
            QLabel { color: #AAAAAA; }
            QFrame { border: 2px solid #00FF00; padding: 15px; margin: 5px; }
        """)
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        title = QLabel("EQUIPMENT INFORMATION")
        title.setStyleSheet("font-size: 24px; font-weight: bold; color: #00FF00; margin-bottom: 20px;")
        layout.addWidget(title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background-color: transparent; }")
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        self.info_labels = {}
        for slot in ["Armor", "Weapon", "Helm", "Cape", "Hair", "Title", "Ground", "Pet"]:
            frame = QFrame()
            fl = QVBoxLayout(frame)
            sl = QLabel(slot.upper())
            sl.setStyleSheet("font-size: 18px; font-weight: bold; color: #FFD700;")
            fl.addWidget(sl)
            il = QLabel("Not equipped")
            il.setWordWrap(True)
            il.setStyleSheet("font-size: 14px; color: #AAAAAA; margin-top: 10px;")
            fl.addWidget(il)
            self.info_labels[slot] = il
            scroll_layout.addWidget(frame)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        footer = QLabel("Press 4 or ESC to close")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet("font-size: 12px; color: #666666; margin-top: 20px;")
        layout.addWidget(footer)
        self.setLayout(layout)
        
    def update_equipment_info(self, slot_type, file_name, used_linkage, all_linkages):
        if slot_type not in self.info_labels:
            return
        info = f"File: {file_name}\n\nUsed Linkage: {used_linkage}\n\nAll Linkages ({len(all_linkages)}):\n"
        info += "\n".join(all_linkages[:20])
        if len(all_linkages) > 20:
            info += f"\n... and {len(all_linkages) - 20} more"
        self.info_labels[slot_type].setText(info)
    
    def clear_equipment_info(self, slot_type):
        if slot_type in self.info_labels:
            self.info_labels[slot_type].setText("Not equipped")
    
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_1, Qt.Key.Key_Escape):
            self.hide()
            self.parent().info_bar.show()
            self.parent().right_sidebar.show()
        else:
            super().keyPressEvent(event)


class EquipmentSlot(QFrame):
    file_dropped = pyqtSignal(str, str)
    clear_requested = pyqtSignal(str)
    edit_requested = pyqtSignal(str)
    
    def __init__(self, slot_type: str, parent=None):
        super().__init__(parent)
        self.slot_type = slot_type
        self.init_ui()
        self.setAcceptDrops(True)
        
    def init_ui(self):
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(100, 180)
        self.setStyleSheet("""
            EquipmentSlot { background-color: #3F3F46; border: 4px solid #00FF00; border-radius: 8px; }
            EquipmentSlot:hover { border-color: yellow; }
        """)
        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.label = QLabel(self.slot_type.upper())
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet("color: white; font-size: 16px; font-weight: bold; border: none; padding: 4px;")
        layout.addWidget(self.label)
        self.item_text = QLabel("Drop .swf")
        self.item_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.item_text.setWordWrap(True)
        self.item_text.setStyleSheet("color: #AAAAAA; font-size: 13px; border: none; padding: 8px; min-height: 60px;")
        layout.addWidget(self.item_text, 1)
        self.edit_button = QPushButton("Edit")
        self.edit_button.setMinimumSize(70, 26)
        self.edit_button.setStyleSheet("""
            QPushButton { background-color: #555555; color: white; border: 2px solid #00FF00; border-radius: 4px; font-size: 12px; font-weight: bold; }
            QPushButton:hover { background-color: #666666; }
            QPushButton:pressed { background-color: #444444; }
        """)
        self.edit_button.clicked.connect(lambda: self.edit_requested.emit(self.slot_type))
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_layout.addWidget(self.edit_button)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        self.cc_label = QLabel("CC: ?")
        self.cc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cc_label.setStyleSheet("color: #AAAAAA; font-size: 12px; font-weight: bold; border: none; padding: 4px;")
        layout.addWidget(self.cc_label)
        self.setLayout(layout)
    
    def update_item(self, item_name):
        self.item_text.setText(item_name)
        self.item_text.setStyleSheet("color: lime; font-size: 12px; font-weight: bold; border: none; padding: 8px; min-height: 60px;")
    
    def clear_item(self):
        self.item_text.setText("Drop .swf")
        self.item_text.setStyleSheet("color: #AAAAAA; font-size: 13px; font-weight: normal; border: none; padding: 8px; min-height: 60px;")
        self.cc_label.setText("CC: ?")
        self.cc_label.setStyleSheet("color: #AAAAAA; font-size: 12px; font-weight: bold; border: none; padding: 4px;")
    
    def update_cc_status(self, is_cc):
        self.cc_label.setText("CC: Yes" if is_cc else "CC: No")
        color = "lime" if is_cc else "red"
        self.cc_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: bold; border: none; padding: 4px;")
    
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if urls and urls[0].toLocalFile().lower().endswith('.swf'):
                event.acceptProposedAction()
                self.setStyleSheet("EquipmentSlot { background-color: #3F3F46; border: 6px solid yellow; }")
    
    def dragLeaveEvent(self, event):
        self.setStyleSheet("EquipmentSlot { background-color: #3F3F46; border: 4px solid #00FF00; }")
    
    def dropEvent(self, event):
        self.setStyleSheet("EquipmentSlot { background-color: #3F3F46; border: 4px solid #00FF00; }")
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if urls:
                fp = urls[0].toLocalFile()
                if fp.lower().endswith('.swf'):
                    self.file_dropped.emit(self.slot_type, fp)
                    event.acceptProposedAction()
    
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.clear_requested.emit(self.slot_type)
        super().mouseReleaseEvent(event)


class OverlayWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_ui()
        self.setAcceptDrops(True)
        
    def init_ui(self):
        self.setStyleSheet("background-color: rgba(0, 0, 0, 180);")
        layout = QVBoxLayout()
        layout.setContentsMargins(40, 40, 102, 40)
        layout.setSpacing(20)
        layout.addStretch(1)
        title = QLabel("DRAG & DROP .SWF FILES")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 42px; font-weight: bold; color: #00FF00; margin: 10px;")
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(title)
        subtitle = QLabel("Press 1 or ESC to close")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("font-size: 20px; color: #AAAAAA; margin-bottom: 20px;")
        subtitle.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(subtitle)
        slots_widget = QWidget()
        slots_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        slots_layout = QHBoxLayout(slots_widget)
        slots_layout.setSpacing(15)
        slots_layout.setContentsMargins(0, 0, 0, 0)
        self.slots = {}
        for slot_type in ["Hair", "Helm", "Armor", "Cape", "Weapon", "Title", "Ground", "Pet"]:
            slot = EquipmentSlot(slot_type)
            slot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.slots[slot_type] = slot
            slots_layout.addWidget(slot)
        layout.addWidget(slots_widget, 3)
        layout.addStretch(1)
        self.setLayout(layout)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
    def dropEvent(self, event):
        event.accept()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.equipped_items: Dict[str, EquipmentData] = {}
        self.pending_cc_checks: Dict[str, bool] = {}
        self.loading_items: set = set()
        self.info_window: Optional[EquipmentInfoWindow] = None
        self.skills_window: Optional[SkillsViewerWindow] = None
        self.local_port = 19082
        self.cache_hits = 0
        self.cache_misses = 0
        
        self._logger = AureaLogger(Path.cwd() / "logs")
        self.log = self._logger.log

        import linkage_cache as _lc_mod
        import linkage_swf_extractor as _lse_mod
        import swf_linkage_extractor as _sle_mod        
        _lc_mod.set_logger(self._logger.log)
        _lse_mod.set_logger(self._logger.log)
        _sle_mod.set_logger(self._logger.log)

        self.linkage_cache = LinkageCache("linkage_cache.db")
        # Auto-resize state
        self.auto_resize_enabled = False
        self.auto_resize_baseline_scale: float = 5.0

        swfdump_path = Path(resource_path("tools")) / "swfdump.exe"
        if swfdump_path.exists():
            self.linkage_extractor = SwfLinkageExtractorSync(str(swfdump_path))
            self.log(f"OK SwfLinkageExtractor initialized with: {swfdump_path}")
        else:
            self.linkage_extractor = None
            self.log(f"! WARNING: swfdump.exe not found at: {swfdump_path}")

        self.init_ui()

        self.bridge.as3_log = self._logger.as3

        self.start_http_server()
        self.check_required_files()
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self._pending_timers: Dict[str, list] = {}
        self.log("OK Aurea Tester Loaded - 1:equip, 2:PNG, 3:save JSON, 4:info, 5:load JSON")
        self.log(f"OK LinkageCache initialized: {self.linkage_cache.get_stats().get('total_entries', 0)} entries")


    def _is_monster_swf(self, all_linkages: List[str]) -> bool:
        import re
        BODY_PART_SUFFIXES = re.compile(
            r'[MF](Head|Chest|Hip|Shoulder|Hand|Thigh|Shin|Foot|FootIdle|Robe|RobeBack)$',
            re.IGNORECASE
        )
        if not all_linkages:
            return False
        armor_parts_found = sum(
            1 for l in all_linkages if BODY_PART_SUFFIXES.search(l)
        )
        
        return armor_parts_found <= 2

    def _get_root_linkages(self, all_linkages: List[str]) -> List[str]:
        import re
        BODY_PARTS = [
            "Hip", "Chest", "Hand", "Head", "Foot", "Shin", "Thigh",
            "Shoulder", "Robe", "Back", "Cape", "Arm", "Leg", "Torso",
            "Neck", "Wing", "Belt", "Sleeve", "Body", "Hair", "Face",
            "Ear", "Eye", "Tail", "Claw", "Knee", "Elbow", "Wrist",
            "Ankle", "Helm", "Hood", "Hat", "Crown", "Mask", "Jaw", "Waist",
        ]
        implicit_pat = re.compile(
            r'^(.+?)[MF](' + '|'.join(BODY_PARTS) + r')(\w*)$'
        )
        clean = [l for l in all_linkages if "_fla" not in l.lower()]
        if not clean:
            return list(all_linkages)
        roots: set = set()
        parts: set = set()
        for linkage in clean:
            if '.' in linkage:
                roots.add(linkage.split('.')[0])
                parts.add(linkage)
        for candidate in clean:
            for other in clean:
                if other != candidate and (
                    other.startswith(candidate + 'M') or
                    other.startswith(candidate + 'F')
                ):
                    roots.add(candidate)
                    break
        for linkage in clean:
            if linkage in roots:
                continue
            for root in roots:
                if linkage.startswith(root + 'M') or linkage.startswith(root + 'F'):
                    parts.add(linkage)
                    break
        unclassified = [l for l in clean if l not in roots and l not in parts]
        for linkage in unclassified:
            m = implicit_pat.match(linkage)
            if m:
                roots.add(m.group(1))
                parts.add(linkage)
        leftovers = [l for l in clean if l not in roots and l not in parts]
        result = sorted(roots) + leftovers
        if not result:
            result = clean or list(all_linkages)
        return result

    def filter_linkages_for_slot(self, slot_type: str, all_linkages: List[str]) -> List[str]:
        filtered = self._get_root_linkages(all_linkages)
        if len(filtered) != len(all_linkages):
            self.log(
                f"  {slot_type} linkage filter: {len(all_linkages)} raw "
                f"-> {len(filtered)} root(s): {', '.join(filtered)}"
            )
        return filtered


    _AUTO_RESIZE_JS = """
(async function() {
    try {
        const api = player.ruffle();
        const MARGIN     = 0.08;
        const baseline   = __BASELINE__;
        const shrinkOnly = __SHRINK_ONLY__;

        // Measure twice with a gap, take the larger reading for stability
        await new Promise(r => setTimeout(r, 400));
        const b1 = api.callExternalInterface('getCharacterBounds');

        await new Promise(r => setTimeout(r, 300));
        const b2 = api.callExternalInterface('getCharacterBounds');

        const b = (b1 && b2)
            ? (b1.width * b1.height >= b2.width * b2.height ? b1 : b2)
            : (b1 || b2);

        if (!b || b.width <= 0 || b.height <= 0) {
            console.log('[AutoResize] no bounds returned, skipping');
            return;
        }

        const stageW       = b.stageW || 1920;
        const stageH       = b.stageH || 1080;
        const currentScale = b.currentScale || baseline;
        const factor       = baseline / currentScale;
        const normW        = b.width  * factor;
        const normH        = b.height * factor;
        const targetW      = stageW * (1 - 2 * MARGIN);
        const targetH      = stageH * (1 - 2 * MARGIN);

        const ratio    = Math.min(targetW / normW, targetH / normH);
        const newScale = Math.max(baseline * ratio, baseline * 0.10);

        // Never exceed the user's baseline scale
        if (shrinkOnly && newScale > baseline) {
            console.log('[AutoResize] capped at baseline: ' + baseline);
            api.callExternalInterface('setCharacterScale', baseline);
            return;
        }

        console.log('[AutoResize] normW=' + normW.toFixed(0) + ' normH=' + normH.toFixed(0)
                  + ' ratio=' + ratio.toFixed(3) + ' current=' + currentScale.toFixed(3)
                  + ' => new=' + newScale.toFixed(3));

        api.callExternalInterface('setCharacterScale', newScale);

    } catch(err) {
        console.error('[AutoResize] error:', err);
    }
})();
"""

    def _trigger_auto_resize(self, delay_ms: int = 1000, shrink_only: bool = True):
        if not self.auto_resize_enabled:
            return
        js = (self._AUTO_RESIZE_JS
              .replace('__BASELINE__', str(self.auto_resize_baseline_scale))
              .replace('__SHRINK_ONLY__', 'true' if shrink_only else 'false'))
        QTimer.singleShot(delay_ms, lambda: self.web_view.page().runJavaScript(js))

    def on_auto_resize_toggled(self, state: int):
        enabled = (state == Qt.CheckState.Checked.value)
        self.auto_resize_enabled = enabled
        self.log(f">>> Auto-Resize Stage: {'ENABLED' if enabled else 'DISABLED'}")
        if enabled:
            self.log(f"  Baseline scale: {self.auto_resize_baseline_scale}")
            self._trigger_auto_resize(delay_ms=300, shrink_only=False)
        else:
            js = f"""
(async function() {{
    try {{
        await new Promise(r => setTimeout(r, 100));
        const api = player.ruffle();
        api.callExternalInterface('setCharacterScale', {self.auto_resize_baseline_scale});
        console.log('[AutoResize] restored baseline {self.auto_resize_baseline_scale}');
    }} catch(e) {{ console.error('[AutoResize] restore error:', e); }}
}})();
"""
            self.web_view.page().runJavaScript(js)


    def reapply_colors_to_slot(self, slot_type: str):
        try:
            if slot_type not in self.equipped_items:
                return
            if not self.equipped_items[slot_type].is_color_custom:
                self.log(f"  {slot_type} is not CC, skipping color reapply")
                return
            self.log(f">>> Reapplying colors to {slot_type}...")
            self.web_view.page().runJavaScript(f"reapplyColorsToSlot('{slot_type}')")
            self.log(f"  OK Color reapply triggered for {slot_type}")
        except Exception as e:
            self.log(f"  ! Error reapplying colors to {slot_type}: {e}")
    
    def check_required_files(self):
        ruffle_dir = Path(resource_path("ruffle"))
        missing_files = []
        if not ruffle_dir.exists():
            missing_files.append("ruffle/ directory")
        elif not (ruffle_dir / "player.html").exists():
            missing_files.append("ruffle/player.html")
        if not Path(resource_path("character.swf")).exists():
            missing_files.append("character.swf")
        if missing_files:
            msg = "Missing required files:\n\n" + "\n".join(f"  - {f}" for f in missing_files)
            msg += "\n\nPlease copy these from your WPF application directory."
            self.log(f"! WARNING: Missing files: {', '.join(missing_files)}")
            QMessageBox.warning(self, "Missing Files", msg)
    
    
    def init_ui(self):
        self.setWindowTitle("Aurea Tester - Press 1 to equip")
        self.setGeometry(100, 100, 1152, 648)
        self.setStyleSheet("background-color: black;")
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.info_bar = QFrame()
        self.info_bar.setFixedHeight(50)
        self.info_bar.setStyleSheet("QFrame { background-color: #1a1a1a; border-bottom: 2px solid #00FF00; padding: 6px 10px; }")
        info_layout = QHBoxLayout(self.info_bar)
        info_layout.setContentsMargins(10, 4, 10, 4)
        info_layout.setSpacing(20)
        for key, desc in [("1","Drag & Drop / Edit"),("2","Capture PNG"),("3","Save JSON"),
                           ("4","Equipment Info"),("5","Load JSON"),("9","Skills Viewer")]:
            kl = QLabel(key)
            kl.setStyleSheet("color: #00FF00; font-weight: bold; font-size: 12px; padding: 2px 6px; background-color: #2a2a2a; border: 1px solid #00FF00; border-radius: 3px;")
            kl.setFixedWidth(32)
            kl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dl = QLabel(desc)
            dl.setStyleSheet("color: #aaaaaa; font-size: 11px;")
            info_layout.addWidget(kl)
            info_layout.addWidget(dl)
        info_layout.addStretch()

        self.auto_resize_checkbox = QCheckBox("Auto-Resize Stage")
        self.auto_resize_checkbox.setChecked(False)
        self.auto_resize_checkbox.setToolTip(
            "Automatically adjusts character scale so everything\n"
            "(including large pets, capes, titles) fits on screen.\n"
            "Scale is relative to your current manual zoom."
        )
        self.auto_resize_checkbox.setStyleSheet("""
            QCheckBox {
                color: #00FF00;
                font-size: 11px;
                font-weight: bold;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 14px;
                height: 14px;
                border: 2px solid #00FF00;
                border-radius: 3px;
                background-color: #2a2a2a;
            }
            QCheckBox::indicator:checked {
                background-color: #00AA00;
            }
            QCheckBox::indicator:hover {
                border-color: #66FF66;
            }
        """)
        self.auto_resize_checkbox.stateChanged.connect(self.on_auto_resize_toggled)
        info_layout.addWidget(self.auto_resize_checkbox)

        layout.addWidget(self.info_bar)

        main_content = QHBoxLayout()
        main_content.setSpacing(0)
        main_content.setContentsMargins(0, 0, 0, 0)
        
        self.web_view = QWebEngineView()
        silent_page = SilentPage(self.web_view)
        silent_page.set_log(self._logger.log)
        self.web_view.setPage(silent_page)
        
        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.FocusOnNavigationEnabled, False)
        QWebEngineProfile.defaultProfile().setHttpCacheMaximumSize(100 * 1024 * 1024)
        main_content.addWidget(self.web_view)

        self.right_sidebar = QFrame()
        self.right_sidebar.setFixedWidth(60)
        self.right_sidebar.setStyleSheet("QFrame { background-color: #1a1a1a; border-left: 2px solid #00FF00; }")
        sb_layout = QVBoxLayout(self.right_sidebar)
        sb_layout.setContentsMargins(8, 20, 8, 20)
        sb_layout.setSpacing(12)
        cc_title = QLabel("CC")
        cc_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cc_title.setStyleSheet("color: #00FF00; font-size: 11px; font-weight: bold; padding: 4px;")
        sb_layout.addWidget(cc_title)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("background-color: #555555; max-height: 1px;")
        sb_layout.addWidget(sep)
        self.cc_status_labels = {}
        for slot_type in ["Hair", "Helm", "Armor", "Cape", "Weapon", "Title", "Ground", "Pet"]:
            lbl = QLabel(slot_type[0])
            lbl.setFixedSize(40, 40)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("color: #555555; font-size: 14px; font-weight: bold; background-color: #2a2a2a; border: 2px solid #555555; border-radius: 4px;")
            lbl.setToolTip(f"{slot_type}: Not equipped")
            self.cc_status_labels[slot_type] = lbl
            sb_layout.addWidget(lbl)
        sb_layout.addStretch()
        main_content.addWidget(self.right_sidebar)
        layout.addLayout(main_content)

        self.bridge = JavaScriptBridge()
        self.bridge.show_overlay.connect(self.show_overlay_from_js)
        self.bridge.hide_overlay.connect(self.hide_overlay_from_js)
        self.bridge.png_captured.connect(self.handle_png_capture)
        self.bridge.json_saved.connect(self.handle_json_save)
        self.bridge.cc_check_result.connect(self.handle_cc_check_result)
        self.bridge.item_cleared.connect(self.handle_item_cleared)
        self.channel = QWebChannel()
        self.channel.registerObject('pyBridge', self.bridge)
        self.web_view.page().setWebChannel(self.channel)

        self.overlay = OverlayWidget(central)
        self.overlay.hide()
        for slot in self.overlay.slots.values():
            slot.file_dropped.connect(self.on_file_dropped)
            slot.clear_requested.connect(self.clear_slot)
            slot.edit_requested.connect(self.edit_slot)

        self.setup_shortcuts()
        self.web_view.page().loadFinished.connect(self.on_page_loaded)
        self.web_view.setUrl(QUrl(f"http://localhost:{self.local_port}/ruffle/player.html"))
        self.log("OK WebView loaded with hardware acceleration enabled")
    
    def update_cache_stats_display(self):
        self._logger._full.debug(f"Cache stats: {self.cache_hits} hits, {self.cache_misses} misses")
    
    def setup_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key.Key_0), self).activated.connect(self.clear_all_slots)
        QShortcut(QKeySequence(Qt.Key.Key_1), self).activated.connect(self.toggle_overlay)
        QShortcut(QKeySequence(Qt.Key.Key_4), self).activated.connect(self.show_info_window)
        QShortcut(QKeySequence(Qt.Key.Key_5), self).activated.connect(self.load_json_file)
        QShortcut(QKeySequence(Qt.Key.Key_9), self).activated.connect(self.show_skills_viewer)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(self.handle_escape)
    
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.overlay and self.overlay.isVisible():
            self.overlay.setGeometry(self.centralWidget().rect())
    
    def show_skills_viewer(self):
        if not self.skills_window or not self.skills_window.isVisible():
            self.skills_window = SkillsViewerWindow(self.linkage_extractor, self.local_port, self)
            self.skills_window.show()
            self.log(">>> Skills viewer window opened")
        else:
            self.skills_window.activateWindow()
    
    def toggle_overlay(self):
        if self.overlay.isVisible():
            self.overlay.hide()
            self.info_bar.show()
            self.right_sidebar.show()
            self.log(">>> F1: Overlay CLOSED")
        else:
            self.overlay.setGeometry(self.centralWidget().rect())
            self.overlay.show()
            self.overlay.raise_()
            self.info_bar.hide()
            self.right_sidebar.hide()
            self.log(">>> F1: Overlay OPEN")
    
    def handle_escape(self):
        if self.overlay.isVisible():
            self.overlay.hide()
            self.info_bar.show()
            self.right_sidebar.show()
            self.log(">>> ESC: Overlay closed")
        elif self.isFullScreen():
            self.showNormal()
    
    def show_info_window(self):
        if not self.info_window or not self.info_window.isVisible():
            self.info_window = EquipmentInfoWindow(self)
            for slot_type, data in self.equipped_items.items():
                self.info_window.update_equipment_info(slot_type, data.file_name, data.used_linkage, data.all_linkages)
            self.info_window.show()
        else:
            self.info_window.activateWindow()
    
    def on_page_loaded(self, ok):
        if ok:
            qwebchannel_js = """
                new QWebChannel(qt.webChannelTransport, function(channel) {
                    window.pyBridge = channel.objects.pyBridge;
                    window.chrome = window.chrome || {};
                    window.chrome.webview = window.chrome.webview || {};
                    window.chrome.webview.postMessage = function(msg) {
                        window.pyBridge.handleMessage(JSON.stringify(msg));
                    };
                    const origGetContext = HTMLCanvasElement.prototype.getContext;
                    HTMLCanvasElement.prototype.getContext = function(type, attributes) {
                        if (type === 'webgl' || type === 'webgl2' || type === 'experimental-webgl') {
                            attributes = attributes || {};
                            attributes.preserveDrawingBuffer = true;
                        }
                        return origGetContext.call(this, type, attributes);
                    };
                });
            """
            self.web_view.page().runJavaScript(qwebchannel_js)
            self.log("OK Page loaded successfully")
    
    def show_overlay_from_js(self):
        self.overlay.setGeometry(self.centralWidget().rect())
        self.overlay.show()
        self.overlay.raise_()
    
    def hide_overlay_from_js(self):
        pass
    
    def handle_png_capture(self, base64_data: str, width: int, height: int):
        try:
            image_bytes = base64.b64decode(base64_data)
            captures_dir = Path.cwd() / "captures"
            captures_dir.mkdir(exist_ok=True)
            fp = captures_dir / f"character_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.png"
            fp.write_bytes(image_bytes)
            self.log(f"OK PNG saved: {fp.name} ({len(image_bytes)} bytes)")
            QMessageBox.information(self, "PNG Captured", f"Character captured!\n\nSaved to:\n{fp}")
        except Exception as e:
            self.log(f"ERROR saving PNG: {e}")
            QMessageBox.critical(self, "Error", f"Error saving PNG:\n{e}")
    
    def handle_json_save(self, json_data: str):
        try:
            data = json.loads(json_data)
            data['equipment'] = {
                st: {'fullPath': eq.full_path, 'fileName': eq.file_name,
                     'linkage': eq.used_linkage, 'gender': eq.gender}
                for st, eq in self.equipped_items.items()
            }
            saved_dir = Path.cwd() / "saved"
            saved_dir.mkdir(exist_ok=True)
            fp = saved_dir / f"character_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json"
            fp.write_text(json.dumps(data, indent=2), encoding='utf-8')
            self.log(f"OK JSON saved: {fp.name}")
            QMessageBox.information(self, "JSON Saved", f"Character saved!\n\nSaved to:\n{fp}")
        except Exception as e:
            self.log(f"ERROR saving JSON: {e}")
            QMessageBox.critical(self, "Error", f"Error saving JSON:\n{e}")
    
    def update_cc_status_bar(self, slot_type: str, is_cc: bool):
        if slot_type in self.cc_status_labels:
            lbl = self.cc_status_labels[slot_type]
            if is_cc:
                lbl.setStyleSheet("color: white; font-size: 14px; font-weight: bold; background-color: #00AA00; border: 2px solid #00FF00; border-radius: 4px;")
                lbl.setToolTip(f"{slot_type}: Color Custom (CC)")
            else:
                lbl.setStyleSheet("color: white; font-size: 14px; font-weight: bold; background-color: #AA0000; border: 2px solid #FF0000; border-radius: 4px;")
                lbl.setToolTip(f"{slot_type}: Not Color Custom")
    
    def clear_cc_status_bar(self, slot_type: str):
        if slot_type in self.cc_status_labels:
            lbl = self.cc_status_labels[slot_type]
            lbl.setStyleSheet("color: #555555; font-size: 14px; font-weight: bold; background-color: #2a2a2a; border: 2px solid #555555; border-radius: 4px;")
            lbl.setToolTip(f"{slot_type}: Not equipped")
    
    def handle_cc_check_result(self, slot_type: str, is_cc: bool):
        self.log(f">>> CC check result: {slot_type} = {is_cc}")
        if slot_type not in self.equipped_items:
            self.log(f"  ! Item was cleared, ignoring CC result")
            return
        self.equipped_items[slot_type].is_color_custom = is_cc
        if slot_type in self.overlay.slots:
            self.overlay.slots[slot_type].update_cc_status(is_cc)
        self.update_cc_status_bar(slot_type, is_cc)
    
    def handle_item_cleared(self, slot_type: str):
        self.log(f"Flash cleared item: {slot_type}")
        if slot_type in self.loading_items:
            self.log(f"  ! Ignoring clear - currently loading new {slot_type}")
            return
        if slot_type in self.equipped_items:
            del self.equipped_items[slot_type]
        if slot_type in self.overlay.slots:
            self.overlay.slots[slot_type].clear_item()
        self.clear_cc_status_bar(slot_type)
        if self.info_window and self.info_window.isVisible():
            self.info_window.clear_equipment_info(slot_type)
        self._trigger_auto_resize(delay_ms=1200, shrink_only=False)
    
    def on_file_dropped(self, slot_type: str, file_path: str):
        self.log(f">>> Dropped on: {slot_type} -- {file_path}")
        self.load_equipment(slot_type, file_path)
        self.overlay.hide()
        self.info_bar.show()
        self.right_sidebar.show()
    
    def _cancel_slot_timers(self, slot_type: str):
        for t in self._pending_timers.get(slot_type, []):
            t.stop()
        self._pending_timers[slot_type] = []
    
    def load_equipment(self, slot_type: str, swf_path: str):
        self._cancel_slot_timers(slot_type)
        self.loading_items.add(slot_type)
        self.log(f">>> Loading {slot_type}...")

        file_name = os.path.basename(swf_path)

        cached_linkages = self.linkage_cache.get_linkages(swf_path)
        if cached_linkages is not None:
            self.cache_hits += 1
            self.update_cache_stats_display()
            self.log(f"  OK CACHE HIT: {len(cached_linkages)} linkages")
        else:
            self.cache_misses += 1
            self.update_cache_stats_display()
            self.log(f"  CACHE MISS: Extracting linkages...")

        def do_work_in_thread():
            with open(swf_path, 'rb') as f:
                swf_data = f.read()
            b64 = base64.b64encode(swf_data).decode('utf-8')

            if cached_linkages is not None:
                return b64, cached_linkages

            linkages = []
            if self.linkage_extractor:
                try:
                    linkages = self.linkage_extractor.extract_linkages(swf_path)
                    self.log(f"  Found {len(linkages)} linkages: {', '.join(linkages[:5])}")
                except Exception as ex:
                    self.log(f"  ! Linkage extraction failed: {ex}")
            return b64, linkages

        future = self._executor.submit(do_work_in_thread)

        def check_future():
            if not future.done():
                QTimer.singleShot(50, check_future)
                return
            try:
                base64_data, all_linkages = future.result()
            except Exception as e:
                self.loading_items.discard(slot_type)
                self.log(f"ERROR loading {slot_type}: {e}")
                QMessageBox.critical(self, "Error", f"Error loading equipment:\n{e}")
                return

            if cached_linkages is None and all_linkages:
                self.linkage_cache.store_linkages(swf_path, all_linkages)

            self._finish_load_equipment(slot_type, swf_path, file_name, base64_data, all_linkages)

        QTimer.singleShot(0, check_future)
    
    def _finish_load_equipment(self, slot_type: str, swf_path: str, file_name: str,
                                base64_data: str, all_linkages: list):
        try:
            linkage_name = None
            if self.linkage_extractor and all_linkages:
                try:
                    linkage_name = self.linkage_extractor.get_linkage_with_user_choice(swf_path, slot_type)
                    self.log(f"  Selected linkage: {linkage_name}")
                except Exception as ex:
                    self.log(f"  ! Linkage selection failed: {ex}")

            if not linkage_name:
                linkage_name = os.path.splitext(file_name)[0]
                if not all_linkages:
                    all_linkages = [linkage_name]
                self.log(f"  Using filename fallback: {linkage_name}")

            gender = "M"
            if slot_type == "Armor" and self.linkage_extractor and all_linkages:
                detected = self.linkage_extractor.detect_original_gender(all_linkages)
                if detected == "female":
                    gender = "F"
                elif "_F.swf" in file_name:
                    gender = "F"
                self.log(f"  Detected gender: {gender}")

            walk_type = ""

            eq_data = EquipmentData()
            eq_data.full_path = swf_path
            eq_data.file_name = file_name
            eq_data.used_linkage = linkage_name
            eq_data.gender = gender
            eq_data.all_linkages = all_linkages
            self.equipped_items[slot_type] = eq_data

            if slot_type in self.overlay.slots:
                self.overlay.slots[slot_type].update_item(linkage_name)
            if self.info_window and self.info_window.isVisible():
                self.info_window.update_equipment_info(slot_type, file_name, linkage_name, all_linkages)

            is_monster = (slot_type == "Armor" and self._is_monster_swf(all_linkages))
            eq_data.is_monster = is_monster

            if is_monster:
                self.log(f"  Detected as MONSTER/STANDALONE SWF")
                self.call_ruffle_function("loadMonster", base64_data, linkage_name, gender, walk_type)
                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].label.setText(f"{slot_type.upper()}\n[Monster]")
            else:
                self.call_ruffle_function(f"load{slot_type}", base64_data, linkage_name, gender, walk_type)

            resize_delay = 1000 if (is_monster or slot_type == "Pet") else 500

            def finish_loading():
                self.check_item_cc(slot_type)
                t = QTimer()
                t.setSingleShot(True)
                t.timeout.connect(lambda: self.reapply_colors_to_slot(slot_type))
                self._pending_timers.setdefault(slot_type, []).append(t)
                t.start(250)
                self.loading_items.discard(slot_type)
                self.log(f"  OK Finished loading {slot_type}")
                self._trigger_auto_resize(delay_ms=resize_delay)

            t = QTimer()
            t.setSingleShot(True)
            t.timeout.connect(finish_loading)
            self._pending_timers.setdefault(slot_type, []).append(t)
            t.start(800)

            self.log(f"OK Loaded {slot_type}: {linkage_name} (gender: {gender})")

        except Exception as e:
            self.loading_items.discard(slot_type)
            self.log(f"ERROR loading {slot_type}: {e}")
            QMessageBox.critical(self, "Error", f"Error loading equipment:\n{e}")    
    
    def call_ruffle_function(self, function_name: str, base64_data: str, linkage_name: str, gender: str = "M", walk_type: str = ""):
        try:
            base64_data = base64_data.replace("'", "\\'")
            linkage_name = linkage_name.replace("'", "\\'")
            if function_name == "loadHair":
                script = f"callGame('{function_name}','{base64_data}','{linkage_name}','{gender}')"
            elif function_name == "loadArmor":
                script = f"callGame('{function_name}','{base64_data}','{linkage_name}','{gender}','{walk_type}')"
            elif function_name == "loadTitle":
                script = f"callGame('{function_name}','{base64_data}','{linkage_name}')"
            else:
                script = f"callGame('{function_name}','{base64_data}','{linkage_name}')"
            self._logger._full.debug(f"Running JS: {script[:100]}...")
            self.web_view.page().runJavaScript(script)
            self.log(f"OK {function_name}: {linkage_name}")
        except Exception as e:
            self.log(f"ERROR calling {function_name}: {e}")
    
    def check_item_cc(self, slot_type: str):
        try:
            self.web_view.page().runJavaScript(f"checkItemIsCC('{slot_type}')")
            self.log(f">>> Checking CC status for: {slot_type}")
        except Exception as e:
            self.log(f"ERROR checking CC for {slot_type}: {e}")
    
    def clear_slot(self, slot_type: str):
        self.loading_items.add(slot_type)
        self.web_view.setEnabled(False)
        try:
            self.web_view.page().runJavaScript("callGame('stopWalk')")
            
            def do_clear():
                try:
                    if slot_type == "Armor" and slot_type in self.equipped_items and self.equipped_items[slot_type].is_monster:
                        self.web_view.page().runJavaScript(f"callGame('clearMonster')")
                        if slot_type in self.overlay.slots:
                            self.overlay.slots[slot_type].label.setText(slot_type.upper())
                    else:
                        self.web_view.page().runJavaScript(f"callGame('clear{slot_type}')")
                    self.equipped_items.pop(slot_type, None)
                    if slot_type in self.overlay.slots:
                        self.overlay.slots[slot_type].clear_item()
                    self.clear_cc_status_bar(slot_type)
                    if self.info_window and self.info_window.isVisible():
                        self.info_window.clear_equipment_info(slot_type)
                    self.log(f"OK Cleared: {slot_type}")
                    self._trigger_auto_resize(delay_ms=1200, shrink_only=False)
                except Exception as e:
                    self.log(f"ERROR clearing {slot_type}: {e}")
                finally:
                    QTimer.singleShot(150, lambda: self.web_view.setEnabled(True))
                    self.loading_items.discard(slot_type)
            
            QTimer.singleShot(80, do_clear)
            
        except Exception as e:
            self.log(f"ERROR in clear_slot {slot_type}: {e}")
            self.loading_items.discard(slot_type)
    
    def clear_all_slots(self):
        self.log(">>> Key 0: Clearing all slots")
        self.loading_items.clear()
        self.web_view.setEnabled(False)
        
        self.web_view.page().runJavaScript("callGame('stopWalk')")
        
        def do_clear_all():
            slot_types = ["Hair", "Helm", "Armor", "Cape", "Weapon", "Ground", "Pet", "Title"]
            for slot_type in slot_types:
                if slot_type == "Armor" and slot_type in self.equipped_items and self.equipped_items[slot_type].is_monster:
                    self.web_view.page().runJavaScript("callGame('clearMonster')")
                    if slot_type in self.overlay.slots:
                        self.overlay.slots[slot_type].label.setText(slot_type.upper())
                else:
                    self.web_view.page().runJavaScript(f"callGame('clear{slot_type}')")
            
            for slot_type in slot_types:
                self.equipped_items.pop(slot_type, None)
                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].clear_item()
                self.clear_cc_status_bar(slot_type)
                if self.info_window and self.info_window.isVisible():
                    self.info_window.clear_equipment_info(slot_type)
            
            self.log("OK All slots cleared")
            self._trigger_auto_resize(delay_ms=1200, shrink_only=False)
            
            QTimer.singleShot(150, lambda: self.web_view.setEnabled(True))
        
        QTimer.singleShot(80, do_clear_all)
    
    def edit_slot(self, slot_type: str):
        if slot_type not in self.equipped_items:
            QMessageBox.information(self, "No Equipment",
                f"No equipment in {slot_type} slot.\n\nDrop a .swf file first!")
            return

        eq_data = self.equipped_items[slot_type]

        if not eq_data.all_linkages:
            QMessageBox.warning(self, "No Linkages",
                f"No linkages found for this equipment.\n\nFile: {eq_data.file_name}")
            return

        display_linkages = self.filter_linkages_for_slot(slot_type, eq_data.all_linkages)
        self.log(f">>> Edit {slot_type}: {len(eq_data.all_linkages)} total "
                f"-> {len(display_linkages)} shown in dialog")

        dialog = LinkageSelectionDialog(display_linkages, eq_data.used_linkage, slot_type, self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            new_linkage = dialog.selected_linkage
            self.log(f">>> User selected linkage: {new_linkage} for {slot_type}")
            eq_data.used_linkage = new_linkage
            self.loading_items.add(slot_type)

            with open(eq_data.full_path, 'rb') as f:
                swf_data = f.read()
            base64_data = base64.b64encode(swf_data).decode('utf-8')

            if slot_type == "Armor":
                import re
                BODY_PART_SUFFIXES = re.compile(
                    r'[MF](Head|Chest|Hip|Shoulder|Hand|Thigh|Shin|Foot|FootIdle|Robe|RobeBack)$',
                    re.IGNORECASE
                )
                chosen_is_monster = not BODY_PART_SUFFIXES.search(new_linkage)
                
                swf_is_monster = self._is_monster_swf(eq_data.all_linkages)
                is_monster = chosen_is_monster and swf_is_monster
                eq_data.is_monster = is_monster
                self.log(f"  Re-evaluated is_monster={is_monster} for linkage '{new_linkage}'")
            else:
                is_monster = False

            if is_monster:
                self.web_view.page().runJavaScript("callGame('clearArmor')")
                self.log(f"  Loading as MONSTER: {new_linkage}")
                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].label.setText(f"{slot_type.upper()}\n[Monster]")
                resize_delay = 2000
            else:
                self.web_view.page().runJavaScript("callGame('clearMonster')")
                self.log(f"  Loading as ARMOR: {new_linkage}")
                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].label.setText(slot_type.upper())
                resize_delay = 500

            def do_load():
                if is_monster:
                    self.call_ruffle_function("loadMonster", base64_data, new_linkage, eq_data.gender)
                else:
                    self.call_ruffle_function(f"load{slot_type}", base64_data, new_linkage, eq_data.gender)

                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].update_item(new_linkage)
                if self.info_window and self.info_window.isVisible():
                    self.info_window.update_equipment_info(slot_type, eq_data.file_name, new_linkage, eq_data.all_linkages)

                def finish_edit():
                    self.check_item_cc(slot_type)
                    QTimer.singleShot(250, lambda: self.reapply_colors_to_slot(slot_type))
                    self.loading_items.discard(slot_type)
                    self.log(f"  OK Finished editing {slot_type}")
                    self._trigger_auto_resize(delay_ms=resize_delay)

                QTimer.singleShot(800, finish_edit)
                self.log(f"OK Updated {slot_type} linkage to: {new_linkage}")

            QTimer.singleShot(300, do_load)
                      
    
    def load_json_file(self):
        saved_dir = Path.cwd() / "saved"
        saved_dir.mkdir(exist_ok=True)
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Load Character JSON", str(saved_dir), "JSON files (*.json);;All files (*.*)")
        if not file_path:
            return
        try:
            self.log(f"OK Loading JSON from: {os.path.basename(file_path)}")
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            for slot_type in list(self.equipped_items.keys()):
                self.clear_slot(slot_type)
            QTimer.singleShot(500, lambda: self._continue_json_load(data, file_path))
        except json.JSONDecodeError as e:
            QMessageBox.critical(self, "Invalid JSON", f"The file is not a valid JSON file:\n{e}")
        except Exception as e:
            self.log(f"ERROR loading JSON: {e}")
            import traceback; traceback.print_exc()
            QMessageBox.critical(self, "Error Loading Character", f"An error occurred:\n{e}")
    
    def _continue_json_load(self, data: dict, file_path: str):
        try:
            equipment_data = data.get('equipment', {})
            if not equipment_data:
                QMessageBox.warning(self, "No Equipment Data", "This JSON file doesn't contain equipment data.")
                return

            loaded_count = 0
            missing_files = []
            loaded_slots = []

            for slot_type, eq_info in equipment_data.items():
                swf_path = eq_info.get('fullPath', '')
                if not os.path.exists(swf_path):
                    self.log(f"  ! File not found: {swf_path}")
                    missing_files.append(f"{slot_type}: {os.path.basename(swf_path)}")
                    continue

                self.loading_items.add(slot_type)
                file_name = eq_info.get('fileName', os.path.basename(swf_path))
                self.log(f"  Loading {slot_type}: {file_name}")

                with open(swf_path, 'rb') as f:
                    swf_data = f.read()
                base64_data = base64.b64encode(swf_data).decode('utf-8')
                linkage_name = eq_info.get('linkage', '')
                gender = eq_info.get('gender', 'M')

                all_linkages = self.linkage_cache.get_linkages(swf_path)
                if all_linkages is not None:
                    self.cache_hits += 1
                    self.update_cache_stats_display()
                else:
                    self.cache_misses += 1
                    self.update_cache_stats_display()
                    all_linkages = []
                    if self.linkage_extractor:
                        try:
                            all_linkages = self.linkage_extractor.extract_linkages(swf_path)
                            self.linkage_cache.store_linkages(swf_path, all_linkages)
                        except Exception as ex:
                            self.log(f"    ! Linkage extraction failed: {ex}")

                if not all_linkages:
                    all_linkages = [linkage_name] if linkage_name else []

                eq_data = EquipmentData()
                eq_data.full_path = swf_path
                eq_data.file_name = file_name
                eq_data.used_linkage = linkage_name
                eq_data.gender = gender
                eq_data.all_linkages = all_linkages
                self.equipped_items[slot_type] = eq_data

                if slot_type in self.overlay.slots:
                    self.overlay.slots[slot_type].update_item(linkage_name)
                if self.info_window and self.info_window.isVisible():
                    self.info_window.update_equipment_info(slot_type, file_name, linkage_name, all_linkages)

                self.call_ruffle_function(f"load{slot_type}", base64_data, linkage_name, gender)
                loaded_slots.append(slot_type)
                loaded_count += 1

            json_str = json.dumps(data)
            self.web_view.page().runJavaScript(f"loadCharacterJson({json.dumps(json_str)})")

            base_delay = 1200
            for index, slot_type in enumerate(loaded_slots):
                delay = base_delay + (index * 300)
                def _check(st=slot_type):
                    self.log(f">>> Checking CC for loaded item: {st}")
                    self.check_item_cc(st)
                    self.loading_items.discard(st)
                QTimer.singleShot(delay, _check)

            total_settle = base_delay + (len(loaded_slots) * 300) + 800
            QTimer.singleShot(total_settle, lambda: self._trigger_auto_resize(delay_ms=0, shrink_only=False))

            self.log(f"OK JSON loaded: {loaded_count} items equipped")
            msg = f"Successfully loaded character!\n\n{loaded_count} items equipped"
            if missing_files:
                msg += f"\n\nMissing files ({len(missing_files)}):\n" + "\n".join(missing_files)
            QMessageBox.information(self, "Character Loaded", msg)

        except Exception as e:
            self.log(f"ERROR continuing JSON load: {e}")
            import traceback; traceback.print_exc()
            QMessageBox.critical(self, "Error Loading Character", f"An error occurred:\n{e}")
  
    def start_http_server(self):
        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=resource_path("."), **kwargs)
            def log_message(self, format, *args):
                pass
            def end_headers(self):
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', '*')
                self.send_header('Cache-Control', 'public, max-age=3600')
                super().end_headers()

        def run_server():
            try:
                with HTTPServer(('localhost', self.local_port), Handler) as httpd:
                    self.log(f"OK HTTP server started on port {self.local_port}")
                    httpd.serve_forever()
            except OSError as e:
                if e.errno in (48, 10048):
                    self.local_port = 8081
                    with HTTPServer(('localhost', self.local_port), Handler) as httpd:
                        self.log(f"OK HTTP server started on port {self.local_port}")
                        httpd.serve_forever()
                else:
                    raise

        threading.Thread(target=run_server, daemon=True).start()
    
    def closeEvent(self, event):
        self.linkage_cache.close()
        self.log(f"OK Closing - cache: {self.cache_hits} hits, {self.cache_misses} misses")
        event.accept()


def main():
    os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = (
        '--enable-gpu-rasterization --enable-zero-copy '
        '--disable-gpu-driver-bug-workarounds --ignore-gpu-blocklist '
        '--enable-accelerated-2d-canvas --disable-smooth-scrolling'
    )
    os.environ['QTWEBENGINE_DISABLE_SANDBOX'] = '1'
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()