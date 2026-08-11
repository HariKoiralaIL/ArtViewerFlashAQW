#!/usr/bin/env python3

"""
Skills Viewer Module - Using character.swf with SkillLoader AS3
Loads extracted linkages centered via ActionScript
"""

import os
import sys
import base64
import subprocess
import re
import tempfile
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QUrl
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
                             QPushButton, QFrame, QScrollArea, QWidget,
                             QGridLayout, QSizePolicy, QFileDialog,
                             QMessageBox)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineSettings


def resource_path(relative_path):
    """Get absolute path to resource, works for dev and for PyInstaller"""
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


class SkillItem:
    """Represents a single skill icon or animation"""
    def __init__(self, linkage: str, frame_count: int, is_animation: bool):
        self.linkage = linkage
        self.frame_count = frame_count
        self.is_animation = is_animation


class FullSizeSkillViewer(QDialog):
    """Full-size viewer for a single skill using character.swf"""
    
    def __init__(self, skill_item: SkillItem, swf_path: str, http_port: int, parent=None):
        super().__init__(parent)
        self.skill_item = skill_item
        self.swf_path = swf_path
        self.local_port = http_port
        self.extracted_swf_base64 = None
        self.init_ui()
    
    def init_ui(self):
        self.setWindowTitle(f"Skill Viewer: {self.skill_item.linkage}")
        self.setMinimumSize(900, 750)
        self.setStyleSheet("background-color: #2B2B2B;")
        
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)
        
        header_layout = QHBoxLayout()
        
        title = QLabel(self.skill_item.linkage)
        title.setStyleSheet("font-size: 24px; font-weight: bold; color: #00FF00;")
        header_layout.addWidget(title)
        
        header_layout.addStretch()
        
        type_color = "#FF9944" if self.skill_item.is_animation else "#44FF44"
        type_text = "🎬 Animation" if self.skill_item.is_animation else "📷 Icon"
        type_label = QLabel(f"{type_text} ({self.skill_item.frame_count} frames)")
        type_label.setStyleSheet(f"""
            color: {type_color};
            font-size: 16px;
            font-weight: bold;
            padding: 8px 16px;
            background-color: #1a1a1a;
            border: 2px solid {type_color};
            border-radius: 6px;
        """)
        header_layout.addWidget(type_label)
        
        layout.addLayout(header_layout)
        
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setStyleSheet("background-color: #00FF00; max-height: 2px;")
        layout.addWidget(separator)
        
        self.status_label = QLabel("⏳ Extracting linkage...")
        self.status_label.setStyleSheet("""
            color: #FFD700;
            font-size: 12px;
            padding: 8px;
            background-color: rgba(255,215,0,0.1);
            border-radius: 4px;
        """)
        layout.addWidget(self.status_label)
        
        web_container = QFrame()
        web_container.setStyleSheet("""
            background-color: #000000;
            border: 3px solid #00FF00;
            border-radius: 8px;
        """)
        web_layout = QVBoxLayout(web_container)
        web_layout.setContentsMargins(0, 0, 0, 0)
        
        from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
        
        profile = QWebEngineProfile.defaultProfile()
        
        class ConsoleLoggingPage(QWebEnginePage):
            def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
                level_names = {0: "INFO", 1: "WARNING", 2: "ERROR"}
                level_str = level_names.get(level, "UNKNOWN")
                print(f"[Browser {level_str}] {message}")
        
        page = ConsoleLoggingPage(profile, self)
        
        self.web_view = QWebEngineView()
        self.web_view.setPage(page)
        self.web_view.setMinimumSize(850, 550)
        
        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        
        web_layout.addWidget(self.web_view)
        layout.addWidget(web_container)
        
        controls_layout = QHBoxLayout()
        
        self.export_btn = QPushButton("💾 Export Linkage as SWF")
        self.export_btn.setStyleSheet("""
            QPushButton {
                background-color: #0066CC;
                color: white;
                font-weight: bold;
                border: 2px solid #0088FF;
                border-radius: 6px;
                padding: 10px 20px;
                font-size: 14px;
            }
            QPushButton:hover { background-color: #0088FF; }
            QPushButton:disabled { background-color: #555555; border-color: #777777; }
        """)
        self.export_btn.clicked.connect(self.export_linkage)
        self.export_btn.setEnabled(False)
        controls_layout.addWidget(self.export_btn)
        
        controls_layout.addStretch()
        
        close_btn = QPushButton("✖ Close (ESC)")
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: #555555;
                color: white;
                font-weight: bold;
                border: 2px solid #777777;
                border-radius: 6px;
                padding: 10px 20px;
                font-size: 14px;
            }
            QPushButton:hover { background-color: #666666; }
        """)
        close_btn.clicked.connect(self.close)
        controls_layout.addWidget(close_btn)
        
        layout.addLayout(controls_layout)
        self.setLayout(layout)
        
        QTimer.singleShot(100, self.extract_and_load)
        
        esc = QShortcut(Qt.Key.Key_Escape, self)
        esc.activated.connect(self.close)
    
    def extract_and_load(self):
        """Extract linkage and load in character viewer"""
        try:
            from linkage_swf_extractor import LinkageSWFExtractor
            
            tools_dir = Path(resource_path("tools"))
            swfextract_path = tools_dir / "swfextract.exe"
            swfdump_path = tools_dir / "swfdump.exe"
            
            if not swfextract_path.exists():
                self.status_label.setText("swfextract.exe not found")
                self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
                return
            
            extractor = LinkageSWFExtractor(str(swfextract_path), str(swfdump_path))
            self.status_label.setText(f"Extracting {self.skill_item.linkage}...")
            
            swf_bytes = extractor.extract_linkage_to_bytes(self.swf_path, self.skill_item.linkage)
            
            if not swf_bytes:
                self.status_label.setText("Failed to extract")
                self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
                return
            
            self.extracted_swf_base64 = base64.b64encode(swf_bytes).decode('utf-8')
            
            self.status_label.setText(f"Extracted {len(swf_bytes):,} bytes")
            self.status_label.setStyleSheet("color: #44FF44; font-size: 12px; padding: 8px;")
            self.export_btn.setEnabled(True)
            
            self.load_ruffle()
            
        except Exception as e:
            print(f"[FullSizeViewer] Error: {str(e)}")
            import traceback
            traceback.print_exc()
            self.status_label.setText(f"Error: {str(e)}")
            self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
    
    def load_ruffle(self):
        if not self.extracted_swf_base64:
            return
        try:
            self.web_view.loadFinished.disconnect()
        except:
            pass
        
        def on_load_finished(ok):
            print(f"[FullSizeViewer] Load finished: {ok}")
            
            if not ok:
                print("[FullSizeViewer] ERROR: Page failed to load!")
                self.status_label.setText("Failed to load player.html")
                self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
                return
            
            print("[FullSizeViewer] Page loaded, waiting for scripts to execute...")
            QTimer.singleShot(2000, self.check_script_ready)
        
        self.web_view.loadFinished.connect(on_load_finished)
        
        url = QUrl(f"http://localhost:{self.local_port}/ruffle/skills_player.html")
        print(f"[FullSizeViewer] Loading: {url.toString()}")
        self.web_view.setUrl(url)

    def check_script_ready(self, retry_count=0):
        max_retries = 15
        
        check_script = """
        (function() {
            var status = {
                loadSingleSkill: typeof window.loadSingleSkill,
                player: typeof player,
                ruffle: typeof window.RufflePlayer
            };
            console.log('[DEBUG] Script status:', status);
            return status.loadSingleSkill + '|' + status.player + '|' + status.ruffle;
        })();
        """
        
        def on_check(result):
            print(f"[FullSizeViewer] Script check {retry_count + 1}: {result}")
            
            if result and 'function|object' in result:
                print("[FullSizeViewer] Scripts ready, injecting skill...")
                self.status_label.setText("Player ready, loading skill...")
                self.status_label.setStyleSheet("color: #44FF44; font-size: 12px; padding: 8px;")
                QTimer.singleShot(2000, lambda: self._inject_skill())
            elif retry_count < max_retries:
                print(f"[FullSizeViewer] Scripts not ready, retrying in 1s...")
                QTimer.singleShot(1000, lambda: self.check_script_ready(retry_count + 1))
            else:
                print("[FullSizeViewer] ERROR: Scripts never became ready")
                self.status_label.setText("Player initialization timeout")
                self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
        
        self.web_view.page().runJavaScript(check_script, on_check)
    

    def _inject_skill(self, retry_count=0):
        """Call the AS3 function to load the skill"""
        max_retries = 5
        
        script = f"""
        (function() {{
            console.log('[SkillViewer] Injecting skill: {self.skill_item.linkage}');
            
            if (typeof window.loadSingleSkill !== 'function') {{
                console.error('[SkillViewer] loadSingleSkill not found');
                return 'not_ready';
            }}
            
            if (typeof player === 'undefined' || !player) {{
                console.error('[SkillViewer] player not found');
                return 'not_ready';
            }}
            
            try {{
                console.log('[SkillViewer] Calling loadSingleSkill...');
                var result = window.loadSingleSkill('{self.extracted_swf_base64}', '{self.skill_item.linkage}');
                console.log('[SkillViewer] Result:', result);
                return result ? 'success' : 'failed';
            }} catch(e) {{
                console.error('[SkillViewer] Exception:', e.message);
                return 'error: ' + e.message;
            }}
        }})();
        """
        
        def callback(result):
            print(f"[FullSizeViewer] Inject result: {result}")
            
            if result == 'not_ready' and retry_count < max_retries:
                print(f"[FullSizeViewer] Not ready, retrying...")
                QTimer.singleShot(1000, lambda: self._inject_skill(retry_count + 1))
            elif result == 'success':
                self.status_label.setText("Skill loaded successfully!")
                self.status_label.setStyleSheet("color: #44FF44; font-size: 12px; padding: 8px;")
            elif 'error' in str(result):
                self.status_label.setText(f"{result}")
                self.status_label.setStyleSheet("color: #FF4444; font-size: 12px; padding: 8px;")
            else:
                self.status_label.setText(f"Load failed: {result}")
                self.status_label.setStyleSheet("color: #FF9944; font-size: 12px; padding: 8px;")
        
        self.web_view.page().runJavaScript(script, callback)

    
    def export_linkage(self):
        if not self.extracted_swf_base64:
            return
        
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Linkage", f"{self.skill_item.linkage}.swf", "SWF files (*.swf)"
        )
        
        if file_path:
            try:
                with open(file_path, 'wb') as f:
                    f.write(base64.b64decode(self.extracted_swf_base64))
                QMessageBox.information(self, "Success", f"Exported to:\n{file_path}")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Export failed:\n{str(e)}")
    
    def closeEvent(self, event):
        super().closeEvent(event)


class SkillSlot(QFrame):
    clicked = pyqtSignal(str)
    
    def __init__(self, skill_item: SkillItem, parent=None):
        super().__init__(parent)
        self.skill_item = skill_item
        self.init_ui()
    
    def init_ui(self):
        self.setFixedSize(140, 160)
        
        if self.skill_item.is_animation:
            border_color = "#FF6B00"
            bg_color = "#2A1F10"
        else:
            border_color = "#00FF00"
            bg_color = "#1F2A10"
        
        self.setStyleSheet(f"""
            SkillSlot {{
                background-color: {bg_color};
                border: 3px solid {border_color};
                border-radius: 8px;
            }}
            SkillSlot:hover {{
                border-color: yellow;
                background-color: #3A3A20;
            }}
        """)
        
        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        
        preview = QFrame()
        preview.setFixedSize(120, 80)
        preview.setStyleSheet(f"background-color: #1a1a1a; border: 2px solid {border_color}; border-radius: 4px;")
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        
        icon = "🎬" if self.skill_item.is_animation else "📷"
        icon_label = QLabel(icon)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setStyleSheet(f"color: {border_color}; font-size: 32px; border: none;")
        preview_layout.addWidget(icon_label)
        
        layout.addWidget(preview, 0, Qt.AlignmentFlag.AlignCenter)
        
        name_label = QLabel(self.skill_item.linkage)
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_label.setWordWrap(True)
        name_label.setStyleSheet("color: white; font-size: 11px; font-weight: bold; border: none; padding: 4px;")
        layout.addWidget(name_label)
        
        type_text = f"{'🎬 Anim' if self.skill_item.is_animation else '📷 Icon'} ({self.skill_item.frame_count}f)"
        type_label = QLabel(type_text)
        type_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        type_label.setStyleSheet(f"""
            color: {'#FF9944' if self.skill_item.is_animation else '#44FF44'};
            font-size: 10px;
            font-weight: bold;
            border: none;
        """)
        layout.addWidget(type_label)
        
        self.setLayout(layout)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
    
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.skill_item.linkage)
        super().mousePressEvent(event)


class SkillsViewerWindow(QDialog):
    def __init__(self, linkage_extractor, http_port, parent=None):
        super().__init__(parent)
        self.linkage_extractor = linkage_extractor
        self.http_port = http_port
        self.current_swf_path = None
        self.skill_items = []
        self.skill_slots = []
        self.init_ui()
        
    def init_ui(self):
        self.setWindowTitle("Skills Viewer - Press F9 to open file")
        self.setMinimumSize(900, 700)
        self.setStyleSheet("background-color: #2B2B2B;")
        
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)
        
        header_layout = QHBoxLayout()
        
        title = QLabel("SKILLS VIEWER")
        title.setStyleSheet("font-size: 28px; font-weight: bold; color: #00FF00;")
        header_layout.addWidget(title)
        
        header_layout.addStretch()
        
        self.open_button = QPushButton("📂 Open Skill SWF (F9)")
        self.open_button.setStyleSheet("""
            QPushButton {
                background-color: #00AA00;
                color: white;
                font-weight: bold;
                border: 2px solid #00FF00;
                border-radius: 6px;
                padding: 10px 20px;
                font-size: 14px;
            }
            QPushButton:hover { background-color: #00CC00; }
        """)
        self.open_button.clicked.connect(self.open_skill_file)
        header_layout.addWidget(self.open_button)
        
        layout.addLayout(header_layout)
        
        self.info_label = QLabel("No file loaded. Press F9 to open a skill SWF file.")
        self.info_label.setStyleSheet("""
            color: #AAAAAA;
            font-size: 13px;
            padding: 8px;
            background-color: #1a1a1a;
            border: 1px solid #444444;
            border-radius: 4px;
        """)
        layout.addWidget(self.info_label)
        
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("""
            QScrollArea { border: 2px solid #00FF00; background-color: #1a1a1a; }
            QScrollBar:vertical { background-color: #2B2B2B; width: 12px; }
            QScrollBar::handle:vertical { background-color: #00FF00; border-radius: 6px; }
        """)
        
        self.grid_widget = QWidget()
        self.grid_layout = QGridLayout(self.grid_widget)
        self.grid_layout.setSpacing(15)
        self.grid_layout.setContentsMargins(15, 15, 15, 15)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        
        scroll.setWidget(self.grid_widget)
        layout.addWidget(scroll)
        
        footer = QLabel("💡 Orange = Animation | Green = Icon | Click to view full size | ESC to close")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet("color: #666666; font-size: 11px; padding: 8px;")
        layout.addWidget(footer)
        
        self.setLayout(layout)
        
        QShortcut(Qt.Key.Key_F9, self).activated.connect(self.open_skill_file)
        QShortcut(Qt.Key.Key_Escape, self).activated.connect(self.close)
    
    def open_skill_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Skill SWF File", "", "SWF files (*.swf);;All files (*.*)"
        )
        
        if file_path:
            self.load_skill_file(file_path)
    
    def load_skill_file(self, swf_path: str):
        try:
            print(f"[SkillsViewer] Loading: {swf_path}")
            
            with open(swf_path, 'rb') as f:
                swf_data = f.read()
            
            self.current_swf_path = swf_path
            
            if not self.linkage_extractor:
                QMessageBox.critical(self, "Error", "Linkage extractor not available.")
                return
            
            linkages = self.linkage_extractor.extract_linkages(swf_path)
            
            if not linkages:
                QMessageBox.warning(self, "No Linkages", f"No linkages found in:\n{os.path.basename(swf_path)}")
                return
            
            print(f"[SkillsViewer] Found {len(linkages)} linkages")
            
            self.skill_items = []
            for linkage in linkages:
                frame_count = self.count_frames_for_linkage(swf_path, linkage)
                is_animation = frame_count > 1
                
                skill_item = SkillItem(linkage, frame_count, is_animation)
                self.skill_items.append(skill_item)
                
                print(f"[SkillsViewer]   {linkage}: {frame_count} frames ({'animation' if is_animation else 'icon'})")
            
            self.skill_items.sort(key=lambda x: (x.is_animation, -x.frame_count if x.is_animation else 0, x.linkage))
            
            self.update_info_label()
            self.populate_grid()
            
        except Exception as e:
            print(f"[SkillsViewer] Error: {str(e)}")
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Error", f"Failed to load:\n{str(e)}")
    
    def count_frames_for_linkage(self, swf_path: str, linkage: str) -> int:
        try:
            tools_dir = Path(resource_path("tools"))
            swfdump_path = tools_dir / "swfdump.exe"
            
            if not swfdump_path.exists():
                print(f"[SkillsViewer] swfdump.exe not found")
                return 1
            
            result = subprocess.run(
                [str(swfdump_path), swf_path],
                capture_output=True,
                text=True,
                timeout=10
            )
            
            lines = result.stdout.split('\n')
            
            char_id = None
            for line in lines:
                match = re.search(r'exports\s+(\d+)\s+as\s+"' + re.escape(linkage) + r'"', line)
                if match:
                    char_id = match.group(1)
                    break
            
            if not char_id:
                return 1
            
            in_sprite = False
            max_frame = 0
            depth = 0
            
            for line in lines:
                if f"DEFINESPRITE defines id {char_id}" in line:
                    in_sprite = True
                    continue
                
                if not in_sprite:
                    continue
                
                if "DEFINESPRITE" in line and f"defines id {char_id}" not in line:
                    depth += 1
                    continue
                
                if "SHOWFRAME" in line and depth == 0:
                    match = re.search(r'SHOWFRAME\s+([\d\-]+)', line)
                    if match:
                        frame_str = match.group(1)
                        if '-' in frame_str:
                            parts = frame_str.split('-')
                            end_frame = int(parts[1])
                            max_frame = max(max_frame, end_frame)
                        else:
                            frame_num = int(frame_str)
                            max_frame = max(max_frame, frame_num)
                
                if "END" in line:
                    if depth == 0:
                        break
                    else:
                        depth -= 1
            
            if max_frame == 0:
                max_frame = 1
            
            return max_frame
            
        except Exception as e:
            print(f"[SkillsViewer] Error counting frames: {str(e)}")
            return 1
    
    def update_info_label(self):
        if not self.skill_items:
            self.info_label.setText("No skills found.")
            return
        
        file_name = os.path.basename(self.current_swf_path)
        icon_count = sum(1 for item in self.skill_items if not item.is_animation)
        anim_count = sum(1 for item in self.skill_items if item.is_animation)
        
        text = f"📁 {file_name} | 📷 {icon_count} Icons | 🎬 {anim_count} Animations | Total: {len(self.skill_items)}"
        self.info_label.setText(text)
    
    def populate_grid(self):
        for slot in self.skill_slots:
            slot.setParent(None)
        self.skill_slots.clear()
        
        cols = 5
        
        for i, skill_item in enumerate(self.skill_items):
            row = i // cols
            col = i % cols
            
            slot = SkillSlot(skill_item)
            slot.clicked.connect(self.on_skill_clicked)
            
            self.grid_layout.addWidget(slot, row, col)
            self.skill_slots.append(slot)
    
    def on_skill_clicked(self, linkage: str):
        print(f"[SkillsViewer] Clicked: {linkage}")
        
        skill_item = next((item for item in self.skill_items if item.linkage == linkage), None)
        
        if skill_item:
            viewer = FullSizeSkillViewer(skill_item, self.current_swf_path, self.http_port, self)
            viewer.exec()