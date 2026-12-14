#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
مُشَجِّر (Mushajjir) — برنامج خفيف لصناعة المخططات التعليمية والتشجير العربي
Lightweight Arabic Educational Diagram & Tree Editor for Linux / GNOME (GTK4 + Cairo + Pango).

Features:
  - Native Arabic RTL & Tashkeel (diacritics) shaping via Pango + HarfBuzz + Cairo
  - Bidirectional Tree Branching (تشجير من الأعلى والأسفل، أو من اليمين واليسار)
  - Multi-line support (Enter for new lines) in both box titles and braced examples/notes
  - Hybrid Smart Auto-Layout (Tidy Tree, Vertical TB & Horizontal RL) + Free Positioning Mode
  - Smart dynamic branch routing when dragging nodes freely above or below their parent
  - Magnetic alignment snap guides when dragging boxes freely
  - First-class Curly Braces (الأقواس الحاصرة) for examples/annotations
  - Box shapes: Rectangle, Rounded, Dashed Rounded (إطار متقطّع), and Borderless
  - Fine control over vertical/horizontal box padding, minimum height, brace height & spacing
  - Resizable & collapsible split pane (Gtk.Paned) between inspector and canvas
  - Two drawing styles: Hand-drawn / Sketchy (يدوي) & Clean Geometric (هندسي)
  - Custom free-floating boxes & arbitrary cross-links/arrows between any two nodes
  - Crisp vector export to SVG, PDF, and high-DPI PNG (white, transparent, or dark background)
  - Full Undo/Redo, JSON (.msh) save/load, Dark Mode GNOME UI + Paper Preview toggle
  - Built-in CLI export & GNOME desktop launcher installer (--install-desktop)

Void Linux (x86_64-musl) dependencies:
  doas xbps-install -S python3 python3-gobject python3-cairo gtk4 pango
"""

from __future__ import annotations

import argparse
import copy
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402


APP_NAME = "مُشَجِّر"
APP_ID = "org.mushajjir.App"
APP_VERSION = "1.8.0"

# Preferred Arabic fonts in priority order
PREFERRED_ARABIC_FONTS = [
    "Amiri",
    "Scheherazade New",
    "Noto Naskh Arabic",
    "Vazirmatn",
    "Noto Sans Arabic",
    "Noto Kufi Arabic",
    "Traditional Arabic",
    "DejaVu Sans",
]

# Curated soft academic fill swatches: (name_ar, hex_light, hex_dark)
COLOR_SWATCHES = [
    ("شفاف (افتراضي)", "", ""),
    ("ورقي دافئ", "#FDF6E3", "#2A261E"),
    ("أزرق سماوي", "#EBF4FF", "#1C2838"),
    ("أخضر هادئ", "#ECFDF3", "#192D24"),
    ("عنبر فاتح", "#FEF3C7", "#332917"),
    ("وردي ناعم", "#FCE7F3", "#331D29"),
    ("بنفسجي خفيف", "#F3E8FF", "#281F36"),
    ("رمادي فاتح (طباعة)", "#F3F4F6", "#23262B"),
    ("رمادي متوسط (طباعة)", "#E5E7EB", "#30353D"),
    ("رمادي داكن (طباعة)", "#D1D5DB", "#3D444E"),
]

# Auto-color themes by tree depth: key -> (label_ar, [fill_idx_per_depth...])
DEPTH_THEMES = {
    "academic": ("أكاديمي ملون", [2, 1, 3, 4, 5, 6]),
    "paper": ("ورقي دافئ", [1, 4, 3, 2, 0]),
    "print_bw": ("طباعة أبيض وأسود", [9, 8, 7, 0]),
    "clear": ("شفاف للجميع", [0]),
}

# Book / print page frame presets: key -> (label_ar, usable_width_mm, usable_height_mm)
# Uses ~14mm margins on each side for typical book typesetting (converted to px at 96 DPI: 3.7795 px/mm)
PAGE_FRAMES_MM = {
    "none": ("بدون إطار صفحة", 0.0, 0.0),
    "A5": ("A5 كتاب صغير (عرض 120 مم)", 120.0, 182.0),
    "B5": ("B5 كتاب قياسي (عرض 144 مم)", 144.0, 218.0),
    "A4": ("A4 عمودي (عرض 174 مم)", 174.0, 261.0),
    "A4-landscape": ("A4 أفقي (عرض 261 مم)", 261.0, 174.0),
}
MM_TO_PX = 96.0 / 25.4


def hex_to_rgb(hex_color: str) -> Tuple[float, float, float]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (0.0, 0.0, 0.0)
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def detect_default_arabic_font() -> str:
    """Detect the best installed Arabic font via fc-list, falling back cleanly."""
    try:
        out = subprocess.check_output(
            ["fc-list", ":lang=ar", "family"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        installed = set()
        for line in out.splitlines():
            for part in line.split(","):
                name = part.strip()
                if name:
                    installed.add(name)
        for preferred in PREFERRED_ARABIC_FONTS:
            if preferred in installed:
                return preferred
        if installed:
            return sorted(installed)[0]
    except Exception:
        pass
    return "Noto Naskh Arabic"


def list_installed_fonts() -> List[str]:
    """Return sorted list of installed font families, prioritizing Arabic fonts."""
    fonts = set()
    try:
        out = subprocess.check_output(
            ["fc-list", ":lang=ar", "family"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        for line in out.splitlines():
            for part in line.split(","):
                name = part.strip()
                if name:
                    fonts.add(name)
    except Exception:
        pass
    ordered = [f for f in PREFERRED_ARABIC_FONTS if f in fonts]
    rest = sorted(f for f in fonts if f not in ordered)
    result = ordered + rest
    return result if result else ["Noto Naskh Arabic", "DejaVu Sans", "Sans"]


# =============================================================================
# 1. DATA MODEL
# =============================================================================

@dataclass
class Node:
    id: str
    title: str
    note: str = ""  # Multi-line text under/above/beside curly brace
    parent_id: Optional[str] = None
    co_parent_id: Optional[str] = None  # Optional second parent ID (الأصل الثاني)
    children: List[str] = field(default_factory=list)
    shape: str = "rect"  # "rect", "rounded", "dashed", "none"
    fill_idx: int = 0  # Index into COLOR_SWATCHES
    is_free: bool = False  # True if independent free-floating box (not part of tree)
    free_pos: Optional[List[float]] = None  # [x, y] center if manually placed/dragged
    show_brace: bool = True  # Draw curly brace when note is non-empty
    branch_side: str = "down"  # "down" (تحت/يسار) or "up" (فوق/يمين)
    collapsed: bool = False  # True to fold/hide descendants temporarily
    leaf_cols: int = 0  # 0 = standard row; >=2 arranges leaf children in a neat grid
    seed: int = 0  # Deterministic seed for hand-drawn sketchy rendering

    # Transient computed layout fields (not serialized)
    x: float = 0.0
    y: float = 0.0
    w: float = 80.0
    h: float = 34.0
    note_w: float = 0.0
    note_h: float = 0.0
    total_w: float = 80.0
    total_h: float = 34.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "note": self.note,
            "parent_id": self.parent_id,
            "co_parent_id": self.co_parent_id,
            "children": list(self.children),
            "shape": self.shape,
            "fill_idx": self.fill_idx,
            "is_free": self.is_free,
            "free_pos": list(self.free_pos) if self.free_pos is not None else None,
            "show_brace": self.show_brace,
            "branch_side": self.branch_side,
            "collapsed": self.collapsed,
            "leaf_cols": self.leaf_cols,
            "seed": self.seed,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Node":
        return cls(
            id=d["id"],
            title=d.get("title", ""),
            note=d.get("note", ""),
            parent_id=d.get("parent_id"),
            co_parent_id=d.get("co_parent_id"),
            children=list(d.get("children", [])),
            shape=d.get("shape", "rect"),
            fill_idx=int(d.get("fill_idx", 0)),
            is_free=bool(d.get("is_free", False)),
            free_pos=list(d["free_pos"]) if d.get("free_pos") is not None else None,
            show_brace=bool(d.get("show_brace", True)),
            branch_side=d.get("branch_side", "down"),
            collapsed=bool(d.get("collapsed", False)),
            leaf_cols=int(d.get("leaf_cols", 0)),
            seed=int(d.get("seed", abs(hash(d["id"])) % 100000)),
        )


@dataclass
class CustomLink:
    id: str
    src_id: str
    dst_id: str
    label: str = ""
    dashed: bool = False
    arrow: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CustomLink":
        return cls(
            id=d["id"],
            src_id=d["src_id"],
            dst_id=d["dst_id"],
            label=d.get("label", ""),
            dashed=bool(d.get("dashed", False)),
            arrow=bool(d.get("arrow", True)),
        )


@dataclass
class DiagramSettings:
    direction: str = "vertical"  # "vertical" (TB/BT, RTL siblings) or "horizontal" (RL/LR)
    style: str = "sketchy"  # "sketchy" (يدوي) or "clean" (هندسي)
    connector: str = "orthogonal"  # "orthogonal", "curved", "straight"
    show_arrows: bool = False
    emphasize_root: bool = True  # Highlight root node(s) with double frame & bold larger title
    root_arrows: bool = True  # Draw outward arrowheads on branches leaving root node(s)
    font_family: str = field(default_factory=detect_default_arabic_font)
    font_size: int = 18
    note_font_size: int = 15
    h_gap: float = 24.0
    v_gap: float = 42.0
    box_pad_x: float = 16.0
    box_pad_y: float = 6.0
    min_box_h: float = 28.0
    brace_height: float = 14.0
    line_spacing: float = 4.0
    line_width: float = 2.0
    max_box_w: float = 0.0  # 0 = no auto-wrap; >0 wraps box & note text automatically (px)
    page_frame: str = "none"  # "none", "A5", "B5", "A4", "A4-landscape"


    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "DiagramSettings":
        return cls(
            direction=d.get("direction", "vertical"),
            style=d.get("style", "sketchy"),
            connector=d.get("connector", "orthogonal"),
            show_arrows=bool(d.get("show_arrows", False)),
            emphasize_root=bool(d.get("emphasize_root", True)),
            root_arrows=bool(d.get("root_arrows", True)),
            font_family=d.get("font_family", detect_default_arabic_font()),
            font_size=int(d.get("font_size", 18)),
            note_font_size=int(d.get("note_font_size", 15)),
            h_gap=float(d.get("h_gap", 24.0)),
            v_gap=float(d.get("v_gap", 42.0)),
            box_pad_x=float(d.get("box_pad_x", 16.0)),
            box_pad_y=float(d.get("box_pad_y", 6.0)),
            min_box_h=float(d.get("min_box_h", 28.0)),
            brace_height=float(d.get("brace_height", 14.0)),
            line_spacing=float(d.get("line_spacing", 4.0)),
            line_width=float(d.get("line_width", 2.0)),
            max_box_w=float(d.get("max_box_w", 0.0)),
            page_frame=str(d.get("page_frame", "none")),
        )


def get_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "mushajjir" / "config.json"


def get_autosave_path() -> Path:
    return get_config_path().parent / "autosave.json"


_AR_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def normalize_arabic_search(text: str) -> str:
    """Normalize Arabic text for diacritic-insensitive and hamza-tolerant search."""
    s = _AR_DIACRITICS_RE.sub("", text or "")
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
    s = s.replace("ى", "ي").replace("ة", "ه")
    return " ".join(s.lower().split())

def load_user_config() -> dict:
    path = get_config_path()
    try:
        if path.is_file():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_user_config(config: dict) -> bool:
    path = get_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def get_default_diagram_settings(config: Optional[dict] = None) -> DiagramSettings:
    cfg = config if config is not None else load_user_config()
    saved = cfg.get("default_settings")
    if isinstance(saved, dict):
        return DiagramSettings.from_dict(saved)
    return DiagramSettings()


class Diagram:
    def __init__(self, settings: Optional[DiagramSettings] = None) -> None:
        self.nodes: Dict[str, Node] = {}
        self.root_ids: List[str] = []
        self.links: List[CustomLink] = []
        self.settings: DiagramSettings = settings if settings is not None else DiagramSettings()

    def new_id(self) -> str:
        return uuid.uuid4().hex[:8]

    def add_node(
        self,
        title: str,
        parent_id: Optional[str] = None,
        note: str = "",
        is_free: bool = False,
        free_pos: Optional[List[float]] = None,
        shape: str = "rect",
        fill_idx: int = 0,
        branch_side: Optional[str] = None,
        co_parent_id: Optional[str] = None,
    ) -> Node:
        nid = self.new_id()
        # Inherit parent's branch_side if not explicitly provided
        if branch_side is None:
            if parent_id and parent_id in self.nodes and self.nodes[parent_id].parent_id is not None:
                resolved_side = self.nodes[parent_id].branch_side
            else:
                resolved_side = "down"
        else:
            resolved_side = branch_side

        resolved_co_parent: Optional[str] = None
        if (
            not is_free
            and parent_id
            and parent_id in self.nodes
            and co_parent_id
            and co_parent_id in self.nodes
            and co_parent_id != parent_id
        ):
            resolved_co_parent = co_parent_id

        node = Node(
            id=nid,
            title=title,
            note=note,
            parent_id=None if is_free else parent_id,
            co_parent_id=resolved_co_parent,
            is_free=is_free,
            free_pos=free_pos,
            shape=shape,
            fill_idx=fill_idx,
            branch_side=resolved_side,
            seed=random.randint(1, 999999),
        )
        self.nodes[nid] = node
        if is_free:
            pass
        elif parent_id and parent_id in self.nodes:
            self.nodes[parent_id].children.append(nid)
        else:
            self.root_ids.append(nid)
        return node

    def set_co_parent(self, nid: str, co_parent_id: Optional[str]) -> bool:
        """Attach or clear a second parent (الأصل الثاني) for an existing tree node."""
        if nid not in self.nodes:
            return False
        node = self.nodes[nid]
        if node.is_free:
            return False
        if co_parent_id is None:
            node.co_parent_id = None
            node.free_pos = None
            return True
        if node.parent_id is None or node.parent_id not in self.nodes:
            return False
        if co_parent_id not in self.nodes or co_parent_id == nid or co_parent_id == node.parent_id:
            return False
        if co_parent_id in self.collect_subtree_ids(nid):
            return False
        node.co_parent_id = co_parent_id
        node.free_pos = None
        return True

    def add_shared_child(
        self,
        parent1_id: str,
        parent2_id: str,
        title: str = "فرع مشترك",
        note: str = "",
        branch_side: Optional[str] = None,
    ) -> Optional[Node]:
        """Add a child node belonging to two parents simultaneously."""
        if (
            parent1_id == parent2_id
            or parent1_id not in self.nodes
            or parent2_id not in self.nodes
        ):
            return None
        p1, p2 = self.nodes[parent1_id], self.nodes[parent2_id]
        # Preserve RTL sibling/root order so primary parent is the earlier one in the list
        if p1.parent_id == p2.parent_id:
            seq = self.nodes[p1.parent_id].children if (p1.parent_id and p1.parent_id in self.nodes) else self.root_ids
            if parent1_id in seq and parent2_id in seq and seq.index(parent2_id) < seq.index(parent1_id):
                parent1_id, parent2_id = parent2_id, parent1_id
        return self.add_node(
            title,
            parent_id=parent1_id,
            co_parent_id=parent2_id,
            note=note,
            branch_side=branch_side,
        )

    def set_subtree_side(self, nid: str, side: str) -> None:
        """Flip a node and its entire subtree to 'up' or 'down', clearing stale free_pos."""
        if nid not in self.nodes:
            return
        node = self.nodes[nid]
        node.branch_side = side
        node.free_pos = None
        for cid in node.children:
            self.set_subtree_side(cid, side)

    def delete_node(self, nid: str) -> None:
        if nid not in self.nodes:
            return
        node = self.nodes[nid]
        subtree_ids = set(self.collect_subtree_ids(nid))
        for cid in list(node.children):
            cnode = self.nodes.get(cid)
            if (
                cnode is not None
                and cnode.co_parent_id
                and cnode.co_parent_id in self.nodes
                and cnode.co_parent_id not in subtree_ids
            ):
                # Promote shared child to its surviving co-parent instead of deleting it
                surviving = self.nodes[cnode.co_parent_id]
                if cid in node.children:
                    node.children.remove(cid)
                cnode.parent_id = surviving.id
                cnode.co_parent_id = None
                if cid not in surviving.children:
                    surviving.children.append(cid)
            else:
                self.delete_node(cid)
        if node.parent_id and node.parent_id in self.nodes:
            parent = self.nodes[node.parent_id]
            if nid in parent.children:
                parent.children.remove(nid)
        if nid in self.root_ids:
            self.root_ids.remove(nid)
        self.links = [lk for lk in self.links if lk.src_id != nid and lk.dst_id != nid]
        del self.nodes[nid]
        for other in self.nodes.values():
            if other.co_parent_id == nid:
                other.co_parent_id = None

    def move_sibling(self, nid: str, delta: int) -> bool:
        """Reorder a node among its same-side siblings (delta = -1 right/up, +1 left/down)."""
        node = self.nodes.get(nid)
        if not node or node.is_free:
            return False
        lst = self.nodes[node.parent_id].children if node.parent_id else self.root_ids
        if nid not in lst:
            return False
        same_side = [cid for cid in lst if cid in self.nodes and self.nodes[cid].branch_side == node.branch_side]
        s_idx = same_side.index(nid)
        target_s_idx = s_idx + delta
        if 0 <= target_s_idx < len(same_side):
            other_id = same_side[target_s_idx]
            i1, i2 = lst.index(nid), lst.index(other_id)
            lst[i1], lst[i2] = lst[i2], lst[i1]
            return True
        return False

    def add_link(self, src_id: str, dst_id: str, label: str = "") -> Optional[CustomLink]:
        if src_id == dst_id or src_id not in self.nodes or dst_id not in self.nodes:
            return None
        for lk in self.links:
            if lk.src_id == src_id and lk.dst_id == dst_id:
                return lk
        lk = CustomLink(id=self.new_id(), src_id=src_id, dst_id=dst_id, label=label)
        self.links.append(lk)
        return lk

    def get_link(self, link_id: Optional[str]) -> Optional[CustomLink]:
        if not link_id:
            return None
        for lk in self.links:
            if lk.id == link_id:
                return lk
        return None

    def delete_link(self, link_id: str) -> bool:
        before = len(self.links)
        self.links = [lk for lk in self.links if lk.id != link_id]
        return len(self.links) < before

    def clear_links_for_node(self, nid: str) -> int:
        before = len(self.links)
        self.links = [lk for lk in self.links if lk.src_id != nid and lk.dst_id != nid]
        return before - len(self.links)

    def has_links_for_node(self, nid: str) -> bool:
        return any(lk.src_id == nid or lk.dst_id == nid for lk in self.links)

    def collect_subtree_ids(self, nid: str) -> List[str]:
        if nid not in self.nodes:
            return []
        result: List[str] = []
        visited = set()

        def dfs(curr: str) -> None:
            if curr in visited or curr not in self.nodes:
                return
            visited.add(curr)
            result.append(curr)
            for cid in self.nodes[curr].children:
                dfs(cid)

        dfs(nid)
        return result

    def serialize_subtree(self, nid: str) -> Optional[dict]:
        ids = self.collect_subtree_ids(nid)
        if not ids:
            return None
        id_set = set(ids)
        nodes_data = [self.nodes[i].to_dict() for i in ids]
        links_data = [
            lk.to_dict()
            for lk in self.links
            if lk.src_id in id_set and lk.dst_id in id_set
        ]
        return {
            "root_id": nid,
            "nodes": nodes_data,
            "links": links_data,
        }

    def paste_subtree(
        self,
        payload: dict,
        target_parent_id: Optional[str] = None,
        free_offset: Tuple[float, float] = (32.0, 32.0),
    ) -> Optional[Node]:
        raw_nodes = payload.get("nodes") or []
        orig_root_id = payload.get("root_id")
        if not raw_nodes or not orig_root_id:
            return None

        id_map: Dict[str, str] = {nd["id"]: self.new_id() for nd in raw_nodes}
        if orig_root_id not in id_map:
            return None

        new_nodes: Dict[str, Node] = {}
        for nd in raw_nodes:
            cloned = Node.from_dict(nd)
            old_id = cloned.id
            cloned.id = id_map[old_id]
            cloned.seed = random.randint(1, 999999)
            cloned.children = [id_map[c] for c in cloned.children if c in id_map]
            if old_id == orig_root_id:
                cloned.parent_id = None
                cloned.co_parent_id = None
            else:
                cloned.parent_id = id_map.get(cloned.parent_id)
                mapped_co = id_map.get(cloned.co_parent_id) if cloned.co_parent_id else None
                cloned.co_parent_id = (
                    mapped_co if (mapped_co and mapped_co != cloned.parent_id and mapped_co != cloned.id) else None
                )
                if not cloned.is_free:
                    cloned.free_pos = None
            new_nodes[cloned.id] = cloned

        root_node = new_nodes[id_map[orig_root_id]]
        if root_node.is_free:
            root_node.parent_id = None
            if root_node.free_pos is not None:
                root_node.free_pos = [
                    float(root_node.free_pos[0]) + free_offset[0],
                    float(root_node.free_pos[1]) + free_offset[1],
                ]
        else:
            root_node.free_pos = None
            if target_parent_id and target_parent_id in self.nodes and not self.nodes[target_parent_id].is_free:
                parent = self.nodes[target_parent_id]
                root_node.parent_id = parent.id
                parent.children.append(root_node.id)
                if parent.parent_id is not None:
                    # Inherit parent's branch_side across pasted subtree
                    target_side = parent.branch_side
                    for n in new_nodes.values():
                        n.branch_side = target_side
            else:
                root_node.parent_id = None
                self.root_ids.append(root_node.id)

        for nid, node in new_nodes.items():
            self.nodes[nid] = node

        for ld in payload.get("links") or []:
            src = id_map.get(ld.get("src_id", ""))
            dst = id_map.get(ld.get("dst_id", ""))
            if src and dst and src != dst:
                lk = CustomLink(
                    id=self.new_id(),
                    src_id=src,
                    dst_id=dst,
                    label=ld.get("label", ""),
                    dashed=bool(ld.get("dashed", False)),
                    arrow=bool(ld.get("arrow", True)),
                )
                self.links.append(lk)

        return root_node

    def reparent_node(self, nid: str, new_parent_id: Optional[str]) -> bool:
        if nid not in self.nodes:
            return False
        if new_parent_id == nid:
            return False
        if new_parent_id is not None:
            if new_parent_id not in self.nodes:
                return False
            if new_parent_id in self.collect_subtree_ids(nid):
                return False

        node = self.nodes[nid]
        if node.parent_id and node.parent_id in self.nodes:
            old_parent = self.nodes[node.parent_id]
            if nid in old_parent.children:
                old_parent.children.remove(nid)
        if nid in self.root_ids:
            self.root_ids.remove(nid)

        node.is_free = False
        node.parent_id = new_parent_id
        if new_parent_id is None or node.co_parent_id == new_parent_id:
            node.co_parent_id = None

        if new_parent_id is not None:
            new_parent = self.nodes[new_parent_id]
            if nid not in new_parent.children:
                new_parent.children.append(nid)
            side = new_parent.branch_side if new_parent.parent_id is not None else "down"
            self.set_subtree_side(nid, side)
        else:
            self.root_ids.append(nid)
            self.set_subtree_side(nid, "down")
        return True

    def reset_all_free_positions(self) -> None:
        """Snap all tree nodes back to automatic tidy layout (keeps independent free boxes)."""
        for node in self.nodes.values():
            if not node.is_free:
                node.free_pos = None

    def is_node_visible(self, nid: str) -> bool:
        curr = self.nodes.get(nid)
        if curr is None:
            return False
        seen = set()
        pid = curr.parent_id
        while pid and pid not in seen and pid in self.nodes:
            seen.add(pid)
            parent = self.nodes[pid]
            if parent.collapsed:
                return False
            pid = parent.parent_id
        return True

    def count_hidden_descendants(self, nid: str) -> int:
        if nid not in self.nodes:
            return 0
        return max(0, len(self.collect_subtree_ids(nid)) - 1)

    def expand_ancestors(self, nid: str) -> bool:
        changed = False
        curr = self.nodes.get(nid)
        seen = set()
        while curr and curr.parent_id and curr.parent_id not in seen and curr.parent_id in self.nodes:
            seen.add(curr.parent_id)
            parent = self.nodes[curr.parent_id]
            if parent.collapsed:
                parent.collapsed = False
                changed = True
            curr = parent
        return changed

    def get_node_depth(self, nid: str, _seen: Optional[set] = None) -> int:
        curr = self.nodes.get(nid)
        if not curr:
            return 0
        seen = set(_seen) if _seen is not None else set()
        if nid in seen:
            return 0
        seen.add(nid)
        d1 = (
            1 + self.get_node_depth(curr.parent_id, seen)
            if (curr.parent_id and curr.parent_id in self.nodes and curr.parent_id not in seen)
            else 0
        )
        d2 = (
            1 + self.get_node_depth(curr.co_parent_id, seen)
            if (curr.co_parent_id and curr.co_parent_id in self.nodes and curr.co_parent_id not in seen)
            else 0
        )
        return max(d1, d2)

    def apply_depth_theme(self, theme_key: str) -> None:
        if theme_key not in DEPTH_THEMES:
            return
        _label, palette = DEPTH_THEMES[theme_key]
        if not palette:
            return
        for nid, node in self.nodes.items():
            depth = self.get_node_depth(nid)
            node.fill_idx = palette[min(depth, len(palette) - 1)]

    def get_siblings(self, nid: str) -> List[str]:
        node = self.nodes.get(nid)
        if not node:
            return []
        if node.parent_id and node.parent_id in self.nodes:
            return [c for c in self.nodes[node.parent_id].children if c in self.nodes and self.is_node_visible(c)]
        if node.id in self.root_ids:
            return [r for r in self.root_ids if r in self.nodes and self.is_node_visible(r)]
        return [nid]

    def get_nodes_at_depth(self, depth: int) -> List[str]:
        return [
            nid
            for nid in self.nodes
            if self.is_node_visible(nid) and not self.nodes[nid].is_free and self.get_node_depth(nid) == depth
        ]

    def to_dict(self) -> dict:
        return {
            "version": APP_VERSION,
            "settings": self.settings.to_dict(),
            "root_ids": list(self.root_ids),
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "links": [lk.to_dict() for lk in self.links],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Diagram":
        diag = cls()
        diag.settings = DiagramSettings.from_dict(data.get("settings", {}))
        diag.root_ids = list(data.get("root_ids", []))
        for nd in data.get("nodes", []):
            node = Node.from_dict(nd)
            diag.nodes[node.id] = node
        for ld in data.get("links", []):
            diag.links.append(CustomLink.from_dict(ld))
        return diag

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load_json(cls, path: str) -> "Diagram":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


@dataclass
class DiagramTab:
    id: str
    diagram: Diagram
    current_file: Optional[str] = None
    undo_stack: List[dict] = field(default_factory=list)
    redo_stack: List[dict] = field(default_factory=list)
    selected_id: Optional[str] = None
    selected_link_id: Optional[str] = None
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    dirty: bool = False
    is_starter: bool = False
    view_initialized: bool = False
    title_fallback: str = "مخطط جديد"

    def display_name(self) -> str:
        if self.current_file:
            return Path(self.current_file).name
        return self.title_fallback


def create_starter_diagram(settings: Optional[DiagramSettings] = None) -> Diagram:
    """Create the classic Arabic grammar 'أقسام الاسم' diagram as the starter template."""
    d = Diagram(settings=settings)
    root = d.add_node("الاسم")
    root.seed = 101

    zahir = d.add_node("ظاهر", parent_id=root.id, note="الله، ربّ")
    zahir.seed = 202

    mubham = d.add_node("مبهم", parent_id=root.id)
    mubham.seed = 303

    damir = d.add_node("ضمير", parent_id=mubham.id)
    damir.seed = 404
    muttasil = d.add_node("متّصل", parent_id=damir.id, note="ـت، ك، ـه")
    muttasil.seed = 505
    munfasil = d.add_node("منفصل", parent_id=damir.id, note="هو، أنت، إيّاك")
    munfasil.seed = 606

    mawsul = d.add_node("اسم موصول", parent_id=mubham.id, note="الذي، اللاتي، مَن")
    mawsul.seed = 707

    ishara = d.add_node("اسم إشارة", parent_id=mubham.id, note="هذا، أولئك")
    ishara.seed = 808

    shart = d.add_node("اسم شرط", parent_id=mubham.id, note="مَن، أينما")
    shart.seed = 909

    istifham = d.add_node("اسم استفهام", parent_id=mubham.id, note="ما؟ أين؟")
    istifham.seed = 1010

    return d


_TAG_COLOR_RE = re.compile(r"\[c(\d+)\]")
_TAG_SHAPE_RE = re.compile(r"\{(rect|rounded|dashed|none)\}")
_TAG_GRID_RE = re.compile(r"\[grid=(\d+)\]")
_TAG_COPARENT_RE = re.compile(r"\[\+([^\]]+)\]")
_LINK_LINE_RE = re.compile(r"^(.+?)\s*(--?>)\s*(.+?)(?:\s*:\s*(.*))?$")


def parse_outline_text(text: str, settings: Optional[DiagramSettings] = None) -> Diagram:
    """
    Parse an indented Arabic/Unicode outline into a Diagram.
    Supports:
      - Indentation (2 spaces or Tab=4 spaces) & optional bullets (- * • – — +)
      - 'Title | Note' with \n for multi-line and \n---\n for note dividers
      - Optional extended tags:
          * '^ ' prefix for upward/rightward bidirectional branch
          * '[c0]'..'[c9]' for background color swatch
          * '{rect}', '{rounded}', '{dashed}', '{none}' for box shape
          * '[grid=2]' or '[grid=3]' to arrange leaf children in a neat grid
          * 'Source -> Target : Label' (or '-->' for dashed) for custom cross-links
    """
    diag = Diagram(settings=settings)
    stack: List[Tuple[int, str, Optional[str]]] = []
    bullet_prefixes = ("- ", "* ", "• ", "– ", "— ", "+ ")
    pending_links: List[Tuple[str, str, str, bool]] = []
    pending_coparents: List[Tuple[str, str]] = []

    def _find_node_by_title(query_t: str) -> Optional[str]:
        qt = query_t.strip()
        if not qt:
            return None
        qnorm = normalize_arabic_search(qt)
        for nid_i, n_i in diag.nodes.items():
            if n_i.title.replace("\n", " ").strip() == qt:
                return nid_i
        for nid_i, n_i in diag.nodes.items():
            if normalize_arabic_search(n_i.title.replace("\n", " ").strip()) == qnorm:
                return nid_i
        return None

    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        expanded = raw_line.expandtabs(4)
        stripped = expanded.lstrip(" ")
        indent = len(expanded) - len(stripped)

        for bp in bullet_prefixes:
            if stripped.startswith(bp):
                stripped = stripped[len(bp):].lstrip(" ")
                break
        if not stripped:
            continue

        # Cross-link syntax: Source -> Target [: Label] or Source --> Target [: Label]
        if "|" not in stripped and ("->" in stripped):
            m_lk = _LINK_LINE_RE.match(stripped)
            if m_lk:
                src_t = m_lk.group(1).strip()
                arrow_op = m_lk.group(2)
                dst_t = m_lk.group(3).strip()
                lbl = (m_lk.group(4) or "").strip()
                if src_t and dst_t:
                    pending_links.append((src_t, dst_t, lbl, arrow_op == "-->"))
                    continue

        # Dual-parent group header shorthand: "Parent1 + Parent2" when both already exist
        if (
            "|" not in stripped
            and " + " in stripped
            and not stripped.startswith("^")
            and not _TAG_COPARENT_RE.search(stripped)
            and not _TAG_COLOR_RE.search(stripped)
            and not _TAG_SHAPE_RE.search(stripped)
            and not _TAG_GRID_RE.search(stripped)
        ):
            left_p, right_p = stripped.split(" + ", 1)
            p1_id = _find_node_by_title(left_p)
            p2_id = _find_node_by_title(right_p)
            if p1_id and p2_id and p1_id != p2_id:
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                stack.append((indent, p1_id, p2_id))
                continue

        branch_side = "down"
        if stripped.startswith("^"):
            rest = stripped[1:].lstrip(" ")
            if rest:
                branch_side = "up"
                stripped = rest

        if "|" in stripped:
            left, right = stripped.split("|", 1)
            title = left.strip()
            note = right.strip().replace("\\n", "\n")
        else:
            title = stripped.strip()
            note = ""

        fill_idx = 0
        m_col = _TAG_COLOR_RE.search(title)
        if m_col:
            idx = int(m_col.group(1))
            if 0 <= idx < len(COLOR_SWATCHES):
                fill_idx = idx
            title = _TAG_COLOR_RE.sub("", title)

        shape = "rect"
        m_sh = _TAG_SHAPE_RE.search(title)
        if m_sh:
            shape = m_sh.group(1)
            title = _TAG_SHAPE_RE.sub("", title)

        leaf_cols = 0
        m_gr = _TAG_GRID_RE.search(title)
        if m_gr:
            gc = int(m_gr.group(1))
            if 2 <= gc <= 6:
                leaf_cols = gc
            title = _TAG_GRID_RE.sub("", title)

        co_parent_title: Optional[str] = None
        m_cp = _TAG_COPARENT_RE.search(title)
        if m_cp:
            co_parent_title = m_cp.group(1).strip()
            title = _TAG_COPARENT_RE.sub("", title)

        title = " ".join(title.split()).replace("\\n", "\n").strip()
        if not title:
            continue

        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent_id = stack[-1][1] if stack else None
        stack_co_parent_id = stack[-1][2] if stack else None
        node = diag.add_node(
            title,
            parent_id=parent_id,
            co_parent_id=stack_co_parent_id,
            note=note,
            shape=shape,
            fill_idx=fill_idx,
            branch_side=branch_side if parent_id is not None else "down",
        )
        node.leaf_cols = leaf_cols
        if co_parent_title:
            pending_coparents.append((node.id, co_parent_title))
        stack.append((indent, node.id, None))

    # Resolve co-parents and cross-links by exact or normalized title
    if (pending_links or pending_coparents) and diag.nodes:
        exact_map: Dict[str, str] = {}
        norm_map: Dict[str, str] = {}
        for nid, n in diag.nodes.items():
            clean_t = n.title.replace("\n", " ").strip()
            exact_map.setdefault(clean_t, nid)
            norm_map.setdefault(normalize_arabic_search(clean_t), nid)

        for cid, co_t in pending_coparents:
            co_id = exact_map.get(co_t) or norm_map.get(normalize_arabic_search(co_t))
            if co_id:
                diag.set_co_parent(cid, co_id)

        for src_t, dst_t, lbl, is_dashed in pending_links:
            sid = exact_map.get(src_t) or norm_map.get(normalize_arabic_search(src_t))
            did = exact_map.get(dst_t) or norm_map.get(normalize_arabic_search(dst_t))
            if sid and did and sid != did:
                lk = diag.add_link(sid, did, label=lbl)
                if lk is not None:
                    lk.dashed = is_dashed

    return diag


def diagram_to_outline_text(diagram: Diagram) -> str:
    """Serialize a Diagram back to indented Mushajjir outline text (round-trip)."""
    lines: List[str] = []
    visited = set()

    def fmt_node(nid: str, depth: int) -> None:
        if nid in visited or nid not in diagram.nodes:
            return
        visited.add(nid)
        node = diagram.nodes[nid]
        indent = "  " * depth
        prefix = "^ " if (node.parent_id is not None and node.branch_side == "up") else ""
        title_esc = node.title.replace("\n", "\\n").strip()
        tags: List[str] = []
        if 0 < node.fill_idx < len(COLOR_SWATCHES):
            tags.append(f"[c{node.fill_idx}]")
        if node.shape and node.shape != "rect":
            tags.append(f"{{{node.shape}}}")
        if node.leaf_cols >= 2:
            tags.append(f"[grid={node.leaf_cols}]")
        if node.co_parent_id and node.co_parent_id in diagram.nodes:
            co_t = diagram.nodes[node.co_parent_id].title.replace("\n", " ").strip()
            if co_t:
                tags.append(f"[+{co_t}]")
        tag_str = (" " + " ".join(tags)) if tags else ""
        if node.note.strip():
            note_esc = node.note.strip().replace("\n", "\\n")
            lines.append(f"{indent}{prefix}{title_esc}{tag_str} | {note_esc}")
        else:
            lines.append(f"{indent}{prefix}{title_esc}{tag_str}")
        for cid in node.children:
            fmt_node(cid, depth + 1)

    for rid in diagram.root_ids:
        fmt_node(rid, 0)
    # Include any free boxes as top-level roots at the end
    for nid, node in diagram.nodes.items():
        if nid not in visited:
            fmt_node(nid, 0)

    if diagram.links:
        lines.append("")
        for lk in diagram.links:
            if lk.src_id in diagram.nodes and lk.dst_id in diagram.nodes:
                st = diagram.nodes[lk.src_id].title.replace("\n", " ").strip()
                dt = diagram.nodes[lk.dst_id].title.replace("\n", " ").strip()
                op = "-->" if lk.dashed else "->"
                if lk.label.strip():
                    lines.append(f"{st} {op} {dt} : {lk.label.strip()}")
                else:
                    lines.append(f"{st} {op} {dt}")

    return "\n".join(lines)


# =============================================================================
# 2. TEXT MEASUREMENT & BIDIRECTIONAL HYBRID TIDY-TREE LAYOUT ENGINE
# =============================================================================

BRACE_GAP = 5.0
MIN_BOX_W = 68.0
NOTE_DIVIDER_HEIGHT = 12.0
NOTE_DIVIDER_MIN_W = 36.0


def format_multiline(text: str) -> str:
    return text.replace("\\n", "\n")


def _is_divider_line(line: str) -> bool:
    s = line.strip()
    return len(s) >= 3 and set(s) == {"-"}


def parse_note_segments(note_text: str) -> List[Tuple[str, str]]:
    """Split note text into ('text', chunk) and ('divider', '') segments on '---' lines."""
    normalized = format_multiline(note_text.strip())
    if not normalized:
        return []
    segments: List[Tuple[str, str]] = []
    buf: List[str] = []
    for line in normalized.split("\n"):
        if _is_divider_line(line):
            if buf:
                segments.append(("text", "\n".join(buf)))
                buf = []
            segments.append(("divider", ""))
        else:
            buf.append(line)
    if buf:
        segments.append(("text", "\n".join(buf)))
    return segments


def make_pango_layout(
    cr: cairo.Context,
    text: str,
    font_family: str,
    font_size: int,
    bold: bool = False,
    line_spacing: float = 4.0,
    max_width: float = 0.0,
) -> Pango.Layout:
    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription()
    desc.set_family(font_family)
    desc.set_size(int(font_size * Pango.SCALE))
    if bold:
        desc.set_weight(Pango.Weight.SEMIBOLD)
    layout.set_font_description(desc)
    layout.set_alignment(Pango.Alignment.CENTER)
    layout.set_auto_dir(True)
    layout.set_spacing(int(max(0.0, line_spacing) * Pango.SCALE))
    if max_width and max_width > 20.0:
        layout.set_width(int(max_width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_text(format_multiline(text), -1)
    return layout


def get_tight_extents(layout: Pango.Layout) -> Tuple[float, float, float, float]:
    """
    Return (x_offset, y_offset, width, height) using ink extents when available
    so Arabic fonts with tall logical line-boxes don't create excessive vertical whitespace.
    """
    ink, logical = layout.get_pixel_extents()
    if ink.width > 0 and ink.height > 0:
        w = max(float(ink.width), float(logical.width))
        h = float(ink.height)
        return (float(logical.x), float(ink.y), w, h)
    return (float(logical.x), float(logical.y), float(logical.width), float(logical.height))


def node_visual_extents(node: Node, direction: str) -> Tuple[float, float, float, float]:
    """Return (x0, y0, x1, y1) covering the node box AND its braced note on the proper side."""
    if direction == "vertical":
        nx0 = node.x - node.total_w / 2.0
        nx1 = node.x + node.total_w / 2.0
        if node.branch_side == "up":
            ny1 = node.y + node.h / 2.0
            ny0 = ny1 - node.total_h
        else:
            ny0 = node.y - node.h / 2.0
            ny1 = ny0 + node.total_h
        return (nx0, ny0, nx1, ny1)
    else:
        ny0 = node.y - node.total_h / 2.0
        ny1 = node.y + node.total_h / 2.0
        if node.branch_side == "up":
            nx0 = node.x - node.w / 2.0
            nx1 = nx0 + node.total_w
        else:
            nx1 = node.x + node.w / 2.0
            nx0 = nx1 - node.total_w
        return (nx0, ny0, nx1, ny1)


class LayoutEngine:
    """Computes tight Arabic text sizes, bidirectional tidy tree layout, and magnetic snap guides."""

    def __init__(self) -> None:
        self._measure_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 16, 16)
        self._measure_cr = cairo.Context(self._measure_surface)

    def measure_text(
        self,
        text: str,
        font_family: str,
        font_size: int,
        bold: bool = False,
        line_spacing: float = 4.0,
        max_width: float = 0.0,
    ) -> Tuple[float, float]:
        if not text:
            return (0.0, 0.0)
        layout = make_pango_layout(
            self._measure_cr,
            text,
            font_family,
            font_size,
            bold=bold,
            line_spacing=line_spacing,
            max_width=max_width,
        )
        _ox, _oy, w, h = get_tight_extents(layout)
        return (w, h)

    def measure_note(
        self,
        note_text: str,
        font_family: str,
        font_size: int,
        line_spacing: float = 4.0,
        max_width: float = 0.0,
    ) -> Tuple[float, float]:
        segments = parse_note_segments(note_text)
        if not segments:
            return (0.0, 0.0)
        max_w = 0.0
        total_h = 0.0
        for kind, content in segments:
            if kind == "divider":
                max_w = max(max_w, NOTE_DIVIDER_MIN_W)
                total_h += NOTE_DIVIDER_HEIGHT
            else:
                w, h = self.measure_text(
                    content,
                    font_family,
                    font_size,
                    bold=False,
                    line_spacing=line_spacing,
                    max_width=max_width,
                )
                max_w = max(max_w, w)
                total_h += h
        return (max_w, total_h)

    def layout(self, diagram: Diagram) -> None:
        s = diagram.settings
        wrap_w = max(0.0, s.max_box_w - s.box_pad_x * 2.0) if s.max_box_w > 40.0 else 0.0
        note_wrap_w = max(0.0, s.max_box_w * 1.15) if s.max_box_w > 40.0 else 0.0
        for node in diagram.nodes.values():
            is_emph_root = s.emphasize_root and (node.parent_id is None) and (not node.is_free)
            title_fs = (s.font_size + 2) if is_emph_root else s.font_size
            extra_pad = 4.0 if is_emph_root else 0.0
            tw, th = self.measure_text(
                node.title or " ",
                s.font_family,
                title_fs,
                bold=is_emph_root,
                line_spacing=s.line_spacing,
                max_width=wrap_w,
            )
            node.w = max(MIN_BOX_W, tw + (s.box_pad_x + extra_pad) * 2.0)
            node.h = max(s.min_box_h + extra_pad * 1.5, th + (s.box_pad_y + extra_pad) * 2.0)
            if node.note.strip():
                nw, nh = self.measure_note(
                    node.note,
                    s.font_family,
                    s.note_font_size,
                    line_spacing=s.line_spacing,
                    max_width=note_wrap_w,
                )
                node.note_w = nw
                node.note_h = nh
            else:
                node.note_w = 0.0
                node.note_h = 0.0

            if s.direction == "vertical":
                node.total_w = max(node.w, node.note_w + 8.0)
                extra_h = (
                    (s.brace_height + BRACE_GAP + node.note_h)
                    if (node.note.strip() and node.show_brace)
                    else ((BRACE_GAP + node.note_h) if node.note.strip() else 0.0)
                )
                node.total_h = node.h + extra_h
            else:
                extra_w = (
                    (s.brace_height + BRACE_GAP + node.note_w)
                    if (node.note.strip() and node.show_brace)
                    else ((BRACE_GAP + node.note_w) if node.note.strip() else 0.0)
                )
                node.total_w = node.w + extra_w
                node.total_h = max(node.h, node.note_h + 6.0)

        if s.direction == "vertical":
            self._layout_vertical(diagram)
        else:
            self._layout_horizontal(diagram)

        for node in diagram.nodes.values():
            if node.free_pos is not None:
                node.x = float(node.free_pos[0])
                node.y = float(node.free_pos[1])

    def _layout_vertical(self, diagram: Diagram) -> None:
        """Bidirectional vertical tidy tree with dual-parent (co-parent) centering & RTL siblings."""
        s = diagram.settings
        subtree_w: Dict[str, float] = {}

        # Collect dual-parent (shared) child groups: (frozenset({p1, p2}), side) -> [child_ids]
        shared_groups: Dict[Tuple[frozenset, str], List[str]] = {}
        shared_child_ids = set()
        for c in diagram.nodes.values():
            if (
                not c.is_free
                and c.parent_id in diagram.nodes
                and c.co_parent_id in diagram.nodes
                and c.co_parent_id != c.parent_id
            ):
                p1 = diagram.nodes[c.parent_id]
                p2 = diagram.nodes[c.co_parent_id]
                if not p1.collapsed and not p2.collapsed:
                    side = "up" if c.branch_side == "up" else "down"
                    key = (frozenset({p1.id, p2.id}), side)
                    shared_groups.setdefault(key, []).append(c.id)
                    shared_child_ids.add(c.id)

        def split_children(nid: str) -> Tuple[List[str], List[str]]:
            node = diagram.nodes[nid]
            if node.collapsed:
                return ([], [])
            valid = [c for c in node.children if c in diagram.nodes and c not in shared_child_ids]
            down = [c for c in valid if diagram.nodes[c].branch_side != "up"]
            up = [c for c in valid if diagram.nodes[c].branch_side == "up"]
            return (down, up)

        def is_leaf_grid(node: Node, children_ids: List[str]) -> bool:
            if node.leaf_cols < 2 or len(children_ids) <= node.leaf_cols:
                return False
            for cid in children_ids:
                cn = diagram.nodes[cid]
                if not cn.collapsed and any(gc in diagram.nodes for gc in cn.children):
                    return False
            return True

        def group_sequence(seq: List[str]) -> List[tuple]:
            items: List[tuple] = []
            i = 0
            while i < len(seq):
                if i + 1 < len(seq):
                    a, b = seq[i], seq[i + 1]
                    pair = frozenset({a, b})
                    d_sh = shared_groups.get((pair, "down"), [])
                    u_sh = shared_groups.get((pair, "up"), [])
                    if d_sh or u_sh:
                        items.append(("pair", a, b, d_sh, u_sh))
                        i += 2
                        continue
                items.append(("single", seq[i]))
                i += 1
            return items

        pair_meta: Dict[Tuple[str, str], Tuple[float, float, float, float, float, float]] = {}

        def calc_seq_width(seq: List[str], item_gap: float) -> float:
            items = group_sequence(seq)
            if not items:
                return 0.0
            total = 0.0
            for idx, item in enumerate(items):
                if item[0] == "single":
                    total += calc_width(item[1])
                else:
                    _, a, b, d_sh, u_sh = item
                    total += calc_pair_width(a, b, d_sh, u_sh)
                if idx + 1 < len(items):
                    total += item_gap
            return total

        def calc_pair_width(a: str, b: str, d_sh: List[str], u_sh: List[str]) -> float:
            wa = calc_width(a)
            wb = calc_width(b)
            a_down, a_up = split_children(a)
            b_down, b_up = split_children(b)
            dw_sh = calc_seq_width(d_sh, s.h_gap) if d_sh else 0.0
            uw_sh = calc_seq_width(u_sh, s.h_gap) if u_sh else 0.0
            gap_between = s.h_gap
            if d_sh and (a_down or b_down):
                gap_between = max(gap_between, dw_sh + s.h_gap)
            if u_sh and (a_up or b_up):
                gap_between = max(gap_between, uw_sh + s.h_gap)
            parents_span = wa + gap_between + wb
            pair_w = max(parents_span, dw_sh, uw_sh)
            pair_meta[(a, b)] = (wa, wb, gap_between, pair_w, dw_sh, uw_sh)
            return pair_w

        def calc_width(nid: str) -> float:
            if nid in subtree_w:
                return subtree_w[nid]
            node = diagram.nodes[nid]
            down, up = split_children(nid)
            w = node.total_w
            if down:
                if is_leaf_grid(node, down):
                    cols = node.leaf_cols
                    col_widths = [0.0] * cols
                    for idx, cid in enumerate(down):
                        cw = calc_width(cid)
                        col_widths[idx % cols] = max(col_widths[idx % cols], cw)
                    dw = sum(col_widths) + s.h_gap * (cols - 1)
                else:
                    dw = calc_seq_width(down, s.h_gap)
                w = max(w, dw)
            if up:
                uw = calc_seq_width(up, s.h_gap)
                w = max(w, uw)
            subtree_w[nid] = w
            return w

        laid_out_shared = set()

        def assign_seq(seq: List[str], center_x: float, anchor_y: float, growing_up: bool, item_gap: float) -> None:
            items = group_sequence(seq)
            if not items:
                return
            total_w = calc_seq_width(seq, item_gap)
            cur_right = center_x + total_w / 2.0
            for item in items:
                if item[0] == "single":
                    cid = item[1]
                    cw = subtree_w[cid]
                    assign_node(cid, cur_right - cw, anchor_y, growing_up=growing_up)
                    cur_right -= cw + item_gap
                else:
                    _, a, b, d_sh, u_sh = item
                    wa, wb, gap_between, pair_w, _dw_sh, _uw_sh = pair_meta[(a, b)]
                    left_x = cur_right - pair_w
                    pair_cx = left_x + pair_w / 2.0
                    parents_span = wa + gap_between + wb
                    a_left = pair_cx + parents_span / 2.0 - wa
                    b_left = pair_cx - parents_span / 2.0
                    assign_node(a, a_left, anchor_y, growing_up=growing_up)
                    assign_node(b, b_left, anchor_y, growing_up=growing_up)
                    na, nb = diagram.nodes[a], diagram.nodes[b]
                    mid_x = (na.x + nb.x) / 2.0
                    if d_sh:
                        _, _, _, a_bot = node_visual_extents(na, "vertical")
                        _, _, _, b_bot = node_visual_extents(nb, "vertical")
                        assign_seq(d_sh, mid_x, max(a_bot, b_bot) + s.v_gap, growing_up=False, item_gap=s.h_gap)
                        laid_out_shared.add((frozenset({a, b}), "down"))
                    if u_sh:
                        _, a_top, _, _ = node_visual_extents(na, "vertical")
                        _, b_top, _, _ = node_visual_extents(nb, "vertical")
                        assign_seq(u_sh, mid_x, min(a_top, b_top) - s.v_gap, growing_up=True, item_gap=s.h_gap)
                        laid_out_shared.add((frozenset({a, b}), "up"))
                    cur_right -= pair_w + item_gap

        def assign_node(nid: str, left_x: float, anchor_y: float, growing_up: bool) -> None:
            node = diagram.nodes[nid]
            w = subtree_w[nid]
            node.x = left_x + w / 2.0
            if growing_up:
                node.y = anchor_y - node.h / 2.0
            else:
                node.y = anchor_y + node.h / 2.0

            down, up = split_children(nid)

            if down:
                _, _, _, ny1 = node_visual_extents(node, "vertical")
                child_top = ny1 + s.v_gap
                if is_leaf_grid(node, down):
                    cols = node.leaf_cols
                    col_widths = [0.0] * cols
                    for idx, cid in enumerate(down):
                        col_widths[idx % cols] = max(col_widths[idx % cols], subtree_w[cid])
                    grid_total = sum(col_widths) + s.h_gap * (cols - 1)
                    row_gap = max(14.0, s.v_gap * 0.45)
                    cur_y = child_top
                    for r_start in range(0, len(down), cols):
                        row_ids = down[r_start : r_start + cols]
                        row_h = max(diagram.nodes[c].total_h for c in row_ids)
                        cur_right = node.x + grid_total / 2.0
                        for col_i, cid in enumerate(row_ids):
                            col_w = col_widths[col_i]
                            cn = diagram.nodes[cid]
                            cn.x = cur_right - col_w / 2.0
                            cn.y = cur_y + cn.h / 2.0
                            cur_right -= col_w + s.h_gap
                        cur_y += row_h + row_gap
                else:
                    assign_seq(down, node.x, child_top, growing_up=False, item_gap=s.h_gap)
                    if not up:
                        first_c = diagram.nodes[down[0]]
                        last_c = diagram.nodes[down[-1]]
                        node.x = (first_c.x + last_c.x) / 2.0

            if up:
                _, ny0, _, _ = node_visual_extents(node, "vertical")
                child_bottom = ny0 - s.v_gap
                assign_seq(up, node.x, child_bottom, growing_up=True, item_gap=s.h_gap)
                if not down:
                    first_c = diagram.nodes[up[0]]
                    last_c = diagram.nodes[up[-1]]
                    node.x = (first_c.x + last_c.x) / 2.0

        valid_roots = [r for r in diagram.root_ids if r in diagram.nodes]
        if not valid_roots:
            return
        root_gap = s.h_gap * 2.5
        calc_seq_width(valid_roots, root_gap)
        assign_seq(valid_roots, 0.0, 0.0, growing_up=False, item_gap=root_gap)

        # Lay out any remaining non-adjacent co-parent groups centered between their two parents
        for (pair_set, side), cids in shared_groups.items():
            if (pair_set, side) in laid_out_shared or not cids:
                continue
            p_ids = list(pair_set)
            pa, pb = diagram.nodes[p_ids[0]], diagram.nodes[p_ids[1]]
            calc_seq_width(cids, s.h_gap)
            mid_x = (pa.x + pb.x) / 2.0
            if side == "up":
                _, a_top, _, _ = node_visual_extents(pa, "vertical")
                _, b_top, _, _ = node_visual_extents(pb, "vertical")
                assign_seq(cids, mid_x, min(a_top, b_top) - s.v_gap, growing_up=True, item_gap=s.h_gap)
            else:
                _, _, _, a_bot = node_visual_extents(pa, "vertical")
                _, _, _, b_bot = node_visual_extents(pb, "vertical")
                assign_seq(cids, mid_x, max(a_bot, b_bot) + s.v_gap, growing_up=False, item_gap=s.h_gap)

    def _layout_horizontal(self, diagram: Diagram) -> None:
        """Bidirectional horizontal mushajjar with dual-parent (co-parent) centering."""
        s = diagram.settings
        subtree_h: Dict[str, float] = {}
        level_gap = max(s.v_gap, 56.0)
        sib_gap = max(s.h_gap * 0.8, 14.0)

        shared_groups: Dict[Tuple[frozenset, str], List[str]] = {}
        shared_child_ids = set()
        for c in diagram.nodes.values():
            if (
                not c.is_free
                and c.parent_id in diagram.nodes
                and c.co_parent_id in diagram.nodes
                and c.co_parent_id != c.parent_id
            ):
                p1 = diagram.nodes[c.parent_id]
                p2 = diagram.nodes[c.co_parent_id]
                if not p1.collapsed and not p2.collapsed:
                    side = "up" if c.branch_side == "up" else "down"
                    key = (frozenset({p1.id, p2.id}), side)
                    shared_groups.setdefault(key, []).append(c.id)
                    shared_child_ids.add(c.id)

        def split_children(nid: str) -> Tuple[List[str], List[str]]:
            node = diagram.nodes[nid]
            if node.collapsed:
                return ([], [])
            valid = [c for c in node.children if c in diagram.nodes and c not in shared_child_ids]
            left = [c for c in valid if diagram.nodes[c].branch_side != "up"]
            right = [c for c in valid if diagram.nodes[c].branch_side == "up"]
            return (left, right)

        def group_sequence(seq: List[str]) -> List[tuple]:
            items: List[tuple] = []
            i = 0
            while i < len(seq):
                if i + 1 < len(seq):
                    a, b = seq[i], seq[i + 1]
                    pair = frozenset({a, b})
                    l_sh = shared_groups.get((pair, "down"), [])
                    r_sh = shared_groups.get((pair, "up"), [])
                    if l_sh or r_sh:
                        items.append(("pair", a, b, l_sh, r_sh))
                        i += 2
                        continue
                items.append(("single", seq[i]))
                i += 1
            return items

        pair_meta: Dict[Tuple[str, str], Tuple[float, float, float, float]] = {}

        def calc_seq_height(seq: List[str], item_gap: float) -> float:
            items = group_sequence(seq)
            if not items:
                return 0.0
            total = 0.0
            for idx, item in enumerate(items):
                if item[0] == "single":
                    total += calc_height(item[1])
                else:
                    _, a, b, l_sh, r_sh = item
                    total += calc_pair_height(a, b, l_sh, r_sh)
                if idx + 1 < len(items):
                    total += item_gap
            return total

        def calc_pair_height(a: str, b: str, l_sh: List[str], r_sh: List[str]) -> float:
            ha = calc_height(a)
            hb = calc_height(b)
            a_left, a_right = split_children(a)
            b_left, b_right = split_children(b)
            lh_sh = calc_seq_height(l_sh, sib_gap) if l_sh else 0.0
            rh_sh = calc_seq_height(r_sh, sib_gap) if r_sh else 0.0
            gap_between = sib_gap
            if l_sh and (a_left or b_left):
                gap_between = max(gap_between, lh_sh + sib_gap)
            if r_sh and (a_right or b_right):
                gap_between = max(gap_between, rh_sh + sib_gap)
            parents_span = ha + gap_between + hb
            pair_h = max(parents_span, lh_sh, rh_sh)
            pair_meta[(a, b)] = (ha, hb, gap_between, pair_h)
            return pair_h

        def calc_height(nid: str) -> float:
            if nid in subtree_h:
                return subtree_h[nid]
            node = diagram.nodes[nid]
            left, right = split_children(nid)
            h = node.total_h
            if left:
                lh = calc_seq_height(left, sib_gap)
                h = max(h, lh)
            if right:
                rh = calc_seq_height(right, sib_gap)
                h = max(h, rh)
            subtree_h[nid] = h
            return h

        laid_out_shared = set()

        def assign_seq(seq: List[str], anchor_x: float, center_y: float, growing_right: bool, item_gap: float) -> None:
            items = group_sequence(seq)
            if not items:
                return
            total_h = calc_seq_height(seq, item_gap)
            cur_top = center_y - total_h / 2.0
            for item in items:
                if item[0] == "single":
                    cid = item[1]
                    ch = subtree_h[cid]
                    assign_node(cid, anchor_x, cur_top, growing_right=growing_right)
                    cur_top += ch + item_gap
                else:
                    _, a, b, l_sh, r_sh = item
                    ha, hb, gap_between, pair_h = pair_meta[(a, b)]
                    pair_cy = cur_top + pair_h / 2.0
                    parents_span = ha + gap_between + hb
                    a_top = pair_cy - parents_span / 2.0
                    b_top = a_top + ha + gap_between
                    assign_node(a, anchor_x, a_top, growing_right=growing_right)
                    assign_node(b, anchor_x, b_top, growing_right=growing_right)
                    na, nb = diagram.nodes[a], diagram.nodes[b]
                    mid_y = (na.y + nb.y) / 2.0
                    if l_sh:
                        a_nx0, _, _, _ = node_visual_extents(na, "horizontal")
                        b_nx0, _, _, _ = node_visual_extents(nb, "horizontal")
                        assign_seq(l_sh, min(a_nx0, b_nx0) - level_gap, mid_y, growing_right=False, item_gap=sib_gap)
                        laid_out_shared.add((frozenset({a, b}), "down"))
                    if r_sh:
                        _, _, a_nx1, _ = node_visual_extents(na, "horizontal")
                        _, _, b_nx1, _ = node_visual_extents(nb, "horizontal")
                        assign_seq(r_sh, max(a_nx1, b_nx1) + level_gap, mid_y, growing_right=True, item_gap=sib_gap)
                        laid_out_shared.add((frozenset({a, b}), "up"))
                    cur_top += pair_h + item_gap

        def assign_node(nid: str, anchor_x: float, top_y: float, growing_right: bool) -> None:
            node = diagram.nodes[nid]
            h = subtree_h[nid]
            node.y = top_y + h / 2.0
            if growing_right:
                node.x = anchor_x + node.w / 2.0
            else:
                node.x = anchor_x - node.w / 2.0

            left, right = split_children(nid)

            if left:
                nx0, _, _, _ = node_visual_extents(node, "horizontal")
                child_right = nx0 - level_gap
                assign_seq(left, child_right, node.y, growing_right=False, item_gap=sib_gap)
                if not right:
                    first_c = diagram.nodes[left[0]]
                    last_c = diagram.nodes[left[-1]]
                    node.y = (first_c.y + last_c.y) / 2.0

            if right:
                _, _, nx1, _ = node_visual_extents(node, "horizontal")
                child_left = nx1 + level_gap
                assign_seq(right, child_left, node.y, growing_right=True, item_gap=sib_gap)
                if not left:
                    first_c = diagram.nodes[right[0]]
                    last_c = diagram.nodes[right[-1]]
                    node.y = (first_c.y + last_c.y) / 2.0

        valid_roots = [r for r in diagram.root_ids if r in diagram.nodes]
        if not valid_roots:
            return
        root_gap = sib_gap * 3.0
        total_h = calc_seq_height(valid_roots, root_gap)
        assign_seq(valid_roots, 0.0, total_h / 2.0, growing_right=False, item_gap=root_gap)

        for (pair_set, side), cids in shared_groups.items():
            if (pair_set, side) in laid_out_shared or not cids:
                continue
            p_ids = list(pair_set)
            pa, pb = diagram.nodes[p_ids[0]], diagram.nodes[p_ids[1]]
            calc_seq_height(cids, sib_gap)
            mid_y = (pa.y + pb.y) / 2.0
            if side == "up":
                _, _, a_nx1, _ = node_visual_extents(pa, "horizontal")
                _, _, b_nx1, _ = node_visual_extents(pb, "horizontal")
                assign_seq(cids, max(a_nx1, b_nx1) + level_gap, mid_y, growing_right=True, item_gap=sib_gap)
            else:
                a_nx0, _, _, _ = node_visual_extents(pa, "horizontal")
                b_nx0, _, _, _ = node_visual_extents(pb, "horizontal")
                assign_seq(cids, min(a_nx0, b_nx0) - level_gap, mid_y, growing_right=False, item_gap=sib_gap)

    def get_bounds(self, diagram: Diagram, margin: float = 40.0) -> Tuple[float, float, float, float]:
        if not diagram.nodes:
            return (-200.0, -150.0, 400.0, 300.0)
        s = diagram.settings
        min_x = float("inf")
        min_y = float("inf")
        max_x = float("-inf")
        max_y = float("-inf")
        for n in diagram.nodes.values():
            if not diagram.is_node_visible(n.id):
                continue
            nx0, ny0, nx1, ny1 = node_visual_extents(n, s.direction)
            min_x = min(min_x, nx0)
            min_y = min(min_y, ny0)
            max_x = max(max_x, nx1)
            max_y = max(max_y, ny1)
        return (min_x - margin, min_y - margin, (max_x - min_x) + margin * 2, (max_y - min_y) + margin * 2)

    @staticmethod
    def compute_snap(
        diagram: Diagram, moving_id: str, raw_x: float, raw_y: float, threshold: float = 9.0
    ) -> Tuple[float, float, List[Tuple[str, float, float, float]]]:
        moving = diagram.nodes.get(moving_id)
        if not moving:
            return (raw_x, raw_y, [])

        best_dx = threshold + 1.0
        best_dy = threshold + 1.0
        snap_x = raw_x
        snap_y = raw_y
        v_guide = None
        h_guide = None

        m_left = raw_x - moving.w / 2.0
        m_right = raw_x + moving.w / 2.0
        m_top = raw_y - moving.h / 2.0
        m_bottom = raw_y + moving.h / 2.0

        for other in diagram.nodes.values():
            if other.id == moving_id:
                continue
            o_left = other.x - other.w / 2.0
            o_right = other.x + other.w / 2.0
            o_top = other.y - other.h / 2.0
            o_bottom = other.y + other.h / 2.0

            for m_val, o_val, offset in [
                (raw_x, other.x, 0.0),
                (m_left, o_left, moving.w / 2.0),
                (m_right, o_right, -moving.w / 2.0),
            ]:
                d = abs(m_val - o_val)
                if d < best_dx:
                    best_dx = d
                    snap_x = o_val + offset
                    y1 = min(raw_y - moving.h / 2.0, o_top) - 24.0
                    y2 = max(raw_y + moving.h / 2.0, o_bottom) + 24.0
                    v_guide = ("v", o_val, y1, y2)

            for m_val, o_val, offset in [
                (raw_y, other.y, 0.0),
                (m_top, o_top, moving.h / 2.0),
                (m_bottom, o_bottom, -moving.h / 2.0),
            ]:
                d = abs(m_val - o_val)
                if d < best_dy:
                    best_dy = d
                    snap_y = o_val + offset
                    x1 = min(raw_x - moving.w / 2.0, o_left) - 24.0
                    x2 = max(raw_x + moving.w / 2.0, o_right) + 24.0
                    h_guide = ("h", o_val, x1, x2)

        guides = []
        if v_guide and best_dx <= threshold:
            guides.append(v_guide)
        if h_guide and best_dy <= threshold:
            guides.append(h_guide)
        return (snap_x, snap_y, guides)


# =============================================================================
# 3. CAIRO + PANGOCAIRO VECTOR RENDERER (SKETCHY & CLEAN)
# =============================================================================

class DiagramRenderer:
    """Renders Diagram to any Cairo context (Screen, SVG, PDF, PNG)."""

    def render(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        dark_canvas: bool = False,
        selected_id: Optional[str] = None,
        selected_ids: Optional[set] = None,
        hover_id: Optional[str] = None,
        selected_link_id: Optional[str] = None,
        hover_link_id: Optional[str] = None,
        connect_src_id: Optional[str] = None,
        guides: Optional[List[Tuple[str, float, float, float]]] = None,
        bg_mode: str = "theme",
        bounds: Optional[Tuple[float, float, float, float]] = None,
        show_page_frame: bool = False,
        marquee_rect: Optional[Tuple[float, float, float, float]] = None,
    ) -> None:
        if bg_mode == "white":
            is_dark = False
        elif bg_mode == "dark":
            is_dark = True
        elif bg_mode == "transparent":
            is_dark = False
        else:
            is_dark = dark_canvas

        if bounds is not None and bg_mode != "transparent":
            bx, by, bw, bh = bounds
            if is_dark:
                cr.set_source_rgb(0.067, 0.078, 0.098)
            else:
                cr.set_source_rgb(1.0, 1.0, 1.0)
            cr.rectangle(bx, by, bw, bh)
            cr.fill()

        fg = (0.93, 0.94, 0.96) if is_dark else (0.08, 0.09, 0.11)
        note_fg = (0.82, 0.85, 0.90) if is_dark else (0.12, 0.13, 0.16)
        box_bg = (0.11, 0.13, 0.16) if is_dark else (1.0, 1.0, 1.0)
        accent = (0.36, 0.68, 1.0) if is_dark else (0.14, 0.45, 0.85)
        free_badge = (0.95, 0.65, 0.25)

        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

        if show_page_frame and diagram.settings.page_frame in PAGE_FRAMES_MM and diagram.settings.page_frame != "none":
            self._draw_page_frame_guide(cr, diagram, is_dark)

        self._draw_all_tree_branches(cr, diagram, fg)

        for lk in diagram.links:
            if not (diagram.is_node_visible(lk.src_id) and diagram.is_node_visible(lk.dst_id)):
                continue
            self._draw_custom_link(
                cr,
                diagram,
                lk,
                fg,
                accent,
                is_dark,
                is_selected=(lk.id == selected_link_id),
                is_hover=(lk.id == hover_link_id),
            )

        sel_set = set(selected_ids) if selected_ids else set()
        if selected_id:
            sel_set.add(selected_id)

        for node in diagram.nodes.values():
            if not diagram.is_node_visible(node.id):
                continue
            self._draw_node(
                cr,
                diagram,
                node,
                fg=fg,
                note_fg=note_fg,
                default_box_bg=box_bg,
                accent=accent,
                free_badge=free_badge,
                is_dark=is_dark,
                is_selected=(node.id in sel_set),
                is_hover=(node.id == hover_id),
                is_connect_src=(node.id == connect_src_id),
            )

        if marquee_rect is not None:
            mx0, my0, mx1, my1 = marquee_rect
            rx, ry = min(mx0, mx1), min(my0, my1)
            rw, rh = abs(mx1 - mx0), abs(my1 - my0)
            cr.save()
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.14)
            cr.rectangle(rx, ry, rw, rh)
            cr.fill_preserve()
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.85)
            cr.set_line_width(1.3)
            cr.set_dash([5.0, 3.0])
            cr.stroke()
            cr.restore()

        if guides:
            cr.save()
            cr.set_source_rgba(0.22, 0.78, 0.92, 0.85)
            cr.set_line_width(1.2)
            cr.set_dash([5.0, 4.0])
            for kind, pos, a, b in guides:
                if kind == "v":
                    cr.move_to(pos, a)
                    cr.line_to(pos, b)
                else:
                    cr.move_to(a, pos)
                    cr.line_to(b, pos)
                cr.stroke()
            cr.restore()

    def _draw_page_frame_guide(self, cr: cairo.Context, diagram: Diagram, is_dark: bool) -> None:
        key = diagram.settings.page_frame
        if key not in PAGE_FRAMES_MM or key == "none":
            return
        label_ar, w_mm, h_mm = PAGE_FRAMES_MM[key]
        pw = w_mm * MM_TO_PX
        ph = h_mm * MM_TO_PX
        # Center frame horizontally around visible diagram bounds
        vis = [n for n in diagram.nodes.values() if diagram.is_node_visible(n.id)]
        if not vis:
            cx, top_y = 0.0, -40.0
            diag_w = 0.0
        else:
            s = diagram.settings
            min_x = min(node_visual_extents(n, s.direction)[0] for n in vis)
            max_x = max(node_visual_extents(n, s.direction)[2] for n in vis)
            min_y = min(node_visual_extents(n, s.direction)[1] for n in vis)
            cx = (min_x + max_x) / 2.0
            top_y = min_y - 24.0
            diag_w = max_x - min_x

        fx0 = cx - pw / 2.0
        fy0 = top_y
        cr.save()
        if is_dark:
            cr.set_source_rgba(0.96, 0.72, 0.25, 0.45)
        else:
            cr.set_source_rgba(0.82, 0.42, 0.08, 0.55)
        cr.set_line_width(1.4)
        cr.set_dash([8.0, 5.0])
        cr.rectangle(fx0, fy0, pw, ph)
        cr.stroke()
        cr.set_dash([])
        scale_ratio = min(1.0, pw / diag_w) if diag_w > 1.0 else 1.0
        eff_pt = diagram.settings.font_size * scale_ratio
        warn = " ⚠ الخط سيصغر عند الطباعة" if eff_pt < 9.5 else " ✓ مناسب للطباعة"
        caption = f"إطار {label_ar} | حجم الخط الفعلي ≈ {eff_pt:.1f}pt{warn}"
        layout = make_pango_layout(cr, caption, diagram.settings.font_family, 11)
        ox, oy, tw, th = get_tight_extents(layout)
        cr.move_to(fx0 + pw - tw - ox - 4.0, fy0 - th - oy - 6.0)
        PangoCairo.show_layout(cr, layout)
        cr.restore()

    def _draw_all_tree_branches(self, cr: cairo.Context, diagram: Diagram, fg: Tuple[float, float, float]) -> None:
        s = diagram.settings
        dual_groups: Dict[Tuple[frozenset, bool], Tuple[Node, Node, List[Node]]] = {}
        dual_child_ids = set()

        for child in diagram.nodes.values():
            if (
                not child.is_free
                and child.parent_id in diagram.nodes
                and child.co_parent_id in diagram.nodes
                and child.co_parent_id != child.parent_id
                and diagram.is_node_visible(child.id)
            ):
                p1 = diagram.nodes[child.parent_id]
                p2 = diagram.nodes[child.co_parent_id]
                if (
                    diagram.is_node_visible(p1.id)
                    and diagram.is_node_visible(p2.id)
                    and not p1.collapsed
                    and not p2.collapsed
                ):
                    if s.direction == "vertical":
                        side_flag = child.y < (p1.y + p2.y) / 2.0  # upward
                    else:
                        side_flag = child.x > (p1.x + p2.x) / 2.0  # rightward
                    key = (frozenset({p1.id, p2.id}), side_flag)
                    if key not in dual_groups:
                        dual_groups[key] = (p1, p2, [])
                    dual_groups[key][2].append(child)
                    dual_child_ids.add(child.id)

        for parent in diagram.nodes.values():
            if parent.collapsed or not diagram.is_node_visible(parent.id):
                continue
            valid_children = [
                diagram.nodes[c]
                for c in parent.children
                if c in diagram.nodes and c not in dual_child_ids
            ]
            if not valid_children:
                continue
            # If leaf_cols grid is active on vertical layout, draw clean direct orthogonal/curved connectors
            if s.direction == "vertical" and parent.leaf_cols >= 2 and len(valid_children) > parent.leaf_cols:
                down_c = [c for c in valid_children if c.y >= parent.y]
                up_c = [c for c in valid_children if c.y < parent.y]
                if down_c:
                    self._draw_grid_branches_vertical(cr, diagram, parent, down_c, fg)
                if up_c:
                    self._draw_orthogonal_vertical(cr, diagram, parent, up_c, fg, upward=True)
                continue
            if s.connector == "orthogonal":
                if s.direction == "vertical":
                    above = [c for c in valid_children if c.y < parent.y]
                    below = [c for c in valid_children if c.y >= parent.y]
                    if below:
                        self._draw_orthogonal_vertical(cr, diagram, parent, below, fg, upward=False)
                    if above:
                        self._draw_orthogonal_vertical(cr, diagram, parent, above, fg, upward=True)
                else:
                    left = [c for c in valid_children if c.x <= parent.x]
                    right = [c for c in valid_children if c.x > parent.x]
                    if left:
                        self._draw_orthogonal_horizontal(cr, diagram, parent, left, fg, rightward=False)
                    if right:
                        self._draw_orthogonal_horizontal(cr, diagram, parent, right, fg, rightward=True)
            else:
                for child in valid_children:
                    self._draw_single_branch(cr, diagram, parent, child, fg)

        # Draw all dual-parent (co-parent) merged branches
        for (_pair_set, side_flag), (p1, p2, children) in dual_groups.items():
            if s.connector == "orthogonal":
                if s.direction == "vertical":
                    self._draw_dual_orthogonal_vertical(cr, diagram, p1, p2, children, fg, upward=side_flag)
                else:
                    self._draw_dual_orthogonal_horizontal(cr, diagram, p1, p2, children, fg, rightward=side_flag)
            else:
                self._draw_dual_non_orthogonal(cr, diagram, p1, p2, children, fg, side_flag=side_flag)

    def _draw_dual_orthogonal_vertical(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        p1: Node,
        p2: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
        upward: bool,
    ) -> None:
        s = diagram.settings
        is_root = (p1.parent_id is None) or (p2.parent_id is None)
        base_lw = s.line_width * (1.20 if is_root else 1.0)
        rng = random.Random((p1.seed ^ p2.seed) + (377 if upward else 277))

        # Order parents left-to-right for clean geometry
        pa, pb = (p1, p2) if p1.x <= p2.x else (p2, p1)

        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(base_lw)

        _, pa_ny0, _, pa_ny1 = node_visual_extents(pa, "vertical")
        _, pb_ny0, _, pb_ny1 = node_visual_extents(pb, "vertical")
        if upward:
            pa_y = pa_ny0 - (3.0 if (pa.note.strip() and pa.branch_side == "up") else 0.0)
            pb_y = pb_ny0 - (3.0 if (pb.note.strip() and pb.branch_side == "up") else 0.0)
            child_anchors = []
            for c in children:
                _, _, _, c_ny1 = node_visual_extents(c, "vertical")
                cy = c_ny1 + (3.0 if (c.note.strip() and c.branch_side != "up") else 0.0)
                child_anchors.append((c, c.x, cy))
            p_edge = min(pa_y, pb_y)
            c_edge = max(cy for _, _, cy in child_anchors)
            span = p_edge - c_edge
            mid_x = (pa.x + pb.x) / 2.0
            single_aligned = len(child_anchors) == 1 and abs(child_anchors[0][1] - mid_x) < 1.5
            if single_aligned:
                merge_y = p_edge - span * 0.48 if span > 14.0 else p_edge - 16.0
                bus_y = merge_y
            else:
                merge_y = p_edge - span * 0.34 if span > 18.0 else p_edge - 12.0
                bus_y = p_edge - span * 0.68 if span > 18.0 else merge_y - 12.0
        else:
            pa_y = pa_ny1 + (3.0 if (pa.note.strip() and pa.branch_side != "up") else 0.0)
            pb_y = pb_ny1 + (3.0 if (pb.note.strip() and pb.branch_side != "up") else 0.0)
            child_anchors = []
            for c in children:
                _, c_ny0, _, _ = node_visual_extents(c, "vertical")
                cy = c_ny0 - (3.0 if (c.note.strip() and c.branch_side == "up") else 0.0)
                child_anchors.append((c, c.x, cy))
            p_edge = max(pa_y, pb_y)
            c_edge = min(cy for _, _, cy in child_anchors)
            span = c_edge - p_edge
            mid_x = (pa.x + pb.x) / 2.0
            single_aligned = len(child_anchors) == 1 and abs(child_anchors[0][1] - mid_x) < 1.5
            if single_aligned:
                merge_y = p_edge + span * 0.48 if span > 14.0 else p_edge + 16.0
                bus_y = merge_y
            else:
                merge_y = p_edge + span * 0.34 if span > 18.0 else p_edge + 12.0
                bus_y = p_edge + span * 0.68 if span > 18.0 else merge_y + 12.0

        r = 7.5
        # Merge elbows from both parents into (mid_x, merge_y)
        for px, py in ((pa.x, pa_y), (pb.x, pb_y)):
            if abs(px - mid_x) < 1.5:
                self._stroke_segment(cr, px, py, mid_x, merge_y, s.style == "sketchy", rng, amp=0.7)
            else:
                hdir = 1.0 if mid_x > px else -1.0
                vdir = 1.0 if merge_y >= py else -1.0
                rad = min(r, abs(mid_x - px) * 0.45, max(2.0, abs(merge_y - py) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, px, py, mid_x, merge_y, horizontal_first=False, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(px, py)
                    cr.line_to(px, merge_y - vdir * rad)
                    cr.curve_to(px, merge_y, px, merge_y, px + hdir * rad, merge_y)
                    cr.line_to(mid_x, merge_y)
                    cr.stroke()

        # Central stem from merge bar to child distribution bus
        if abs(bus_y - merge_y) > 0.5:
            self._stroke_segment(cr, mid_x, merge_y, mid_x, bus_y, s.style == "sketchy", rng, amp=0.7)

        # Distribution elbows from (mid_x, bus_y) to each shared child
        for _child, cx, cy in child_anchors:
            if abs(cx - mid_x) < 1.5:
                self._stroke_segment(cr, mid_x, bus_y, cx, cy, s.style == "sketchy", rng, amp=0.7)
            else:
                direction = 1.0 if cx > mid_x else -1.0
                vdir = 1.0 if cy >= bus_y else -1.0
                rad = min(r, abs(cx - mid_x) * 0.45, max(2.0, abs(cy - bus_y) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, mid_x, bus_y, cx, cy, horizontal_first=True, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(mid_x, bus_y)
                    cr.line_to(cx - direction * rad, bus_y)
                    cr.curve_to(cx, bus_y, cx, bus_y, cx, bus_y + vdir * rad)
                    cr.line_to(cx, cy)
                    cr.stroke()

            if s.show_arrows or (s.root_arrows and is_root):
                self._draw_arrowhead(cr, cx, cy + (10.0 if upward else -10.0), cx, cy, size=8.5)

        cr.restore()

    def _draw_dual_orthogonal_horizontal(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        p1: Node,
        p2: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
        rightward: bool,
    ) -> None:
        s = diagram.settings
        is_root = (p1.parent_id is None) or (p2.parent_id is None)
        base_lw = s.line_width * (1.20 if is_root else 1.0)
        rng = random.Random((p1.seed ^ p2.seed) + (477 if rightward else 327))

        pa, pb = (p1, p2) if p1.y <= p2.y else (p2, p1)

        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(base_lw)

        pa_nx0, _, pa_nx1, _ = node_visual_extents(pa, "horizontal")
        pb_nx0, _, pb_nx1, _ = node_visual_extents(pb, "horizontal")
        if rightward:
            pa_x = pa_nx1 + (3.0 if (pa.note.strip() and pa.branch_side == "up") else 0.0)
            pb_x = pb_nx1 + (3.0 if (pb.note.strip() and pb.branch_side == "up") else 0.0)
            child_anchors = []
            for c in children:
                c_nx0, _, _, _ = node_visual_extents(c, "horizontal")
                cx = c_nx0 - (3.0 if (c.note.strip() and c.branch_side != "up") else 0.0)
                child_anchors.append((c, cx, c.y))
            p_edge = max(pa_x, pb_x)
            c_edge = min(cx for _, cx, _ in child_anchors)
            span = c_edge - p_edge
            mid_y = (pa.y + pb.y) / 2.0
            single_aligned = len(child_anchors) == 1 and abs(child_anchors[0][2] - mid_y) < 1.5
            if single_aligned:
                merge_x = p_edge + span * 0.48 if span > 14.0 else p_edge + 16.0
                bus_x = merge_x
            else:
                merge_x = p_edge + span * 0.34 if span > 18.0 else p_edge + 12.0
                bus_x = p_edge + span * 0.68 if span > 18.0 else merge_x + 12.0
        else:
            pa_x = pa_nx0 - (3.0 if (pa.note.strip() and pa.branch_side != "up") else 0.0)
            pb_x = pb_nx0 - (3.0 if (pb.note.strip() and pb.branch_side != "up") else 0.0)
            child_anchors = []
            for c in children:
                _, _, c_nx1, _ = node_visual_extents(c, "horizontal")
                cx = c_nx1 + (3.0 if (c.note.strip() and c.branch_side == "up") else 0.0)
                child_anchors.append((c, cx, c.y))
            p_edge = min(pa_x, pb_x)
            c_edge = max(cx for _, cx, _ in child_anchors)
            span = p_edge - c_edge
            mid_y = (pa.y + pb.y) / 2.0
            single_aligned = len(child_anchors) == 1 and abs(child_anchors[0][2] - mid_y) < 1.5
            if single_aligned:
                merge_x = p_edge - span * 0.48 if span > 14.0 else p_edge - 16.0
                bus_x = merge_x
            else:
                merge_x = p_edge - span * 0.34 if span > 18.0 else p_edge - 12.0
                bus_x = p_edge - span * 0.68 if span > 18.0 else merge_x - 12.0

        r = 7.5
        for px, py in ((pa_x, pa.y), (pb_x, pb.y)):
            if abs(py - mid_y) < 1.5:
                self._stroke_segment(cr, px, py, merge_x, mid_y, s.style == "sketchy", rng, amp=0.7)
            else:
                hdir = 1.0 if merge_x >= px else -1.0
                vdir = 1.0 if mid_y > py else -1.0
                rad = min(r, abs(mid_y - py) * 0.45, max(2.0, abs(merge_x - px) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, px, py, merge_x, mid_y, horizontal_first=True, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(px, py)
                    cr.line_to(merge_x - hdir * rad, py)
                    cr.curve_to(merge_x, py, merge_x, py, merge_x, py + vdir * rad)
                    cr.line_to(merge_x, mid_y)
                    cr.stroke()

        if abs(bus_x - merge_x) > 0.5:
            self._stroke_segment(cr, merge_x, mid_y, bus_x, mid_y, s.style == "sketchy", rng, amp=0.7)

        for _child, cx, cy in child_anchors:
            if abs(cy - mid_y) < 1.5:
                self._stroke_segment(cr, bus_x, mid_y, cx, cy, s.style == "sketchy", rng, amp=0.7)
            else:
                vdir = 1.0 if cy > mid_y else -1.0
                hdir = 1.0 if cx >= bus_x else -1.0
                rad = min(r, abs(cy - mid_y) * 0.45, max(2.0, abs(cx - bus_x) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, bus_x, mid_y, cx, cy, horizontal_first=False, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(bus_x, mid_y)
                    cr.line_to(bus_x, cy - vdir * rad)
                    cr.curve_to(bus_x, cy, bus_x, cy, bus_x + hdir * rad, cy)
                    cr.line_to(cx, cy)
                    cr.stroke()

            if s.show_arrows or (s.root_arrows and is_root):
                self._draw_arrowhead(cr, cx + (-10.0 if rightward else 10.0), cy, cx, cy, size=8.5)

        cr.restore()

    def _draw_dual_non_orthogonal(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        p1: Node,
        p2: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
        side_flag: bool,
    ) -> None:
        s = diagram.settings
        is_root = (p1.parent_id is None and not p1.is_free) or (p2.parent_id is None and not p2.is_free)
        show_arr = s.show_arrows or (s.root_arrows and is_root)
        rng = random.Random((p1.seed ^ p2.seed) + 91)
        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(s.line_width)

        if s.direction == "vertical":
            upward = side_flag
            p1_y = (p1.y - p1.h / 2.0) if upward else (p1.y + p1.h / 2.0)
            p2_y = (p2.y - p2.h / 2.0) if upward else (p2.y + p2.h / 2.0)
            c_pts = [(c.x, (c.y + c.h / 2.0) if upward else (c.y - c.h / 2.0)) for c in children]
            jx = (p1.x + p2.x) / 2.0
            p_edge = min(p1_y, p2_y) if upward else max(p1_y, p2_y)
            c_edge = max(y for _, y in c_pts) if upward else min(y for _, y in c_pts)
            jy = (p_edge + c_edge) / 2.0
            for px, py in ((p1.x, p1_y), (p2.x, p2_y)):
                if s.connector == "curved":
                    my = (py + jy) / 2.0
                    cr.move_to(px, py)
                    cr.curve_to(px, my, jx, my, jx, jy)
                    cr.stroke()
                else:
                    self._stroke_segment(cr, px, py, jx, jy, s.style == "sketchy", rng, amp=0.9)
            for cx, cy in c_pts:
                if s.connector == "curved":
                    my = (jy + cy) / 2.0
                    cr.move_to(jx, jy)
                    cr.curve_to(jx, my, cx, my, cx, cy)
                    cr.stroke()
                else:
                    self._stroke_segment(cr, jx, jy, cx, cy, s.style == "sketchy", rng, amp=0.9)
                if show_arr:
                    self._draw_arrowhead(
                        cr,
                        jx if s.connector == "straight" else cx,
                        jy if s.connector == "straight" else (cy + (12 if upward else -12)),
                        cx,
                        cy,
                        8.5,
                    )
        else:
            rightward = side_flag
            p1_x = (p1.x + p1.w / 2.0) if rightward else (p1.x - p1.w / 2.0)
            p2_x = (p2.x + p2.w / 2.0) if rightward else (p2.x - p2.w / 2.0)
            c_pts = [((c.x - c.w / 2.0) if rightward else (c.x + c.w / 2.0), c.y) for c in children]
            jy = (p1.y + p2.y) / 2.0
            p_edge = max(p1_x, p2_x) if rightward else min(p1_x, p2_x)
            c_edge = min(x for x, _ in c_pts) if rightward else max(x for x, _ in c_pts)
            jx = (p_edge + c_edge) / 2.0
            for px, py in ((p1_x, p1.y), (p2_x, p2.y)):
                if s.connector == "curved":
                    mx = (px + jx) / 2.0
                    cr.move_to(px, py)
                    cr.curve_to(mx, py, mx, jy, jx, jy)
                    cr.stroke()
                else:
                    self._stroke_segment(cr, px, py, jx, jy, s.style == "sketchy", rng, amp=0.9)
            for cx, cy in c_pts:
                if s.connector == "curved":
                    mx = (jx + cx) / 2.0
                    cr.move_to(jx, jy)
                    cr.curve_to(mx, jy, mx, cy, cx, cy)
                    cr.stroke()
                else:
                    self._stroke_segment(cr, jx, jy, cx, cy, s.style == "sketchy", rng, amp=0.9)
                if show_arr:
                    self._draw_arrowhead(
                        cr,
                        jx if s.connector == "straight" else (cx + (-12 if rightward else 12)),
                        jy if s.connector == "straight" else cy,
                        cx,
                        cy,
                        8.5,
                    )

        cr.restore()

    def _draw_grid_branches_vertical(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        parent: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
    ) -> None:
        s = diagram.settings
        _, _, _, p_bottom = node_visual_extents(parent, "vertical")
        start_y = p_bottom + 2.0
        first_row_y = min(c.y - c.h / 2.0 for c in children)
        bus_y = start_y + (first_row_y - start_y) * 0.5
        cols = parent.leaf_cols
        # Group children by column index
        col_groups: Dict[int, List[Node]] = {}
        for idx, c in enumerate(children):
            col_groups.setdefault(idx % cols, []).append(c)
        col_xs = [grp[0].x for grp in col_groups.values()]
        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(s.line_width)
        rng = random.Random(parent.seed + 71)
        self._stroke_segment(cr, parent.x, start_y, parent.x, bus_y, s.style, rng)
        min_cx, max_cx = min(min(col_xs), parent.x), max(max(col_xs), parent.x)
        if abs(max_cx - min_cx) > 1.0:
            self._stroke_segment(cr, min_cx, bus_y, max_cx, bus_y, s.style, rng)
        for grp in col_groups.values():
            cx = grp[0].x
            top_c = grp[0]
            self._stroke_segment(cr, cx, bus_y, cx, top_c.y - top_c.h / 2.0, s.style, rng)
            for i in range(len(grp) - 1):
                c_prev = grp[i]
                c_next = grp[i + 1]
                _, _, _, prev_bot = node_visual_extents(c_prev, "vertical")
                self._stroke_segment(cr, cx, prev_bot + 1.0, cx, c_next.y - c_next.h / 2.0, s.style, rng)
        cr.restore()

    def _draw_orthogonal_vertical(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        parent: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
        upward: bool,
    ) -> None:
        s = diagram.settings
        is_root = parent.parent_id is None
        base_lw = s.line_width * (1.30 if is_root else 1.0)
        rng = random.Random(parent.seed + (177 if upward else 77))

        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(base_lw)

        px = parent.x
        _, p_ny0, _, p_ny1 = node_visual_extents(parent, "vertical")
        if upward:
            py = p_ny0 - (3.0 if (parent.note.strip() and parent.branch_side == "up") else 0.0)
            child_anchors = []
            for c in children:
                _, _, _, c_ny1 = node_visual_extents(c, "vertical")
                cy = c_ny1 + (3.0 if (c.note.strip() and c.branch_side != "up") else 0.0)
                child_anchors.append((c, c.x, cy))
            max_child_bot = max(cy for _, _, cy in child_anchors)
            bus_y = py - (py - max_child_bot) * 0.48 if py > max_child_bot + 10.0 else py - 18.0
        else:
            py = p_ny1 + (3.0 if (parent.note.strip() and parent.branch_side != "up") else 0.0)
            child_anchors = []
            for c in children:
                _, c_ny0, _, _ = node_visual_extents(c, "vertical")
                cy = c_ny0 - (3.0 if (c.note.strip() and c.branch_side == "up") else 0.0)
                child_anchors.append((c, c.x, cy))
            min_child_top = min(cy for _, _, cy in child_anchors)
            bus_y = py + (min_child_top - py) * 0.48 if min_child_top > py + 10.0 else py + 18.0

        self._stroke_segment(cr, px, py, px, bus_y, s.style == "sketchy", rng, amp=0.8)

        r = 7.5
        for _child, cx, cy in child_anchors:
            if abs(cx - px) < 1.5:
                self._stroke_segment(cr, px, bus_y, cx, cy, s.style == "sketchy", rng, amp=0.7)
            else:
                direction = 1.0 if cx > px else -1.0
                vdir = 1.0 if cy >= bus_y else -1.0
                rad = min(r, abs(cx - px) * 0.45, max(2.0, abs(cy - bus_y) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, px, bus_y, cx, cy, horizontal_first=True, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(px, bus_y)
                    cr.line_to(cx - direction * rad, bus_y)
                    cr.curve_to(cx, bus_y, cx, bus_y, cx, bus_y + vdir * rad)
                    cr.line_to(cx, cy)
                    cr.stroke()

            if s.show_arrows or (s.root_arrows and is_root):
                self._draw_arrowhead(cr, cx, cy + (10.0 if upward else -10.0), cx, cy, size=8.5)

        cr.restore()

    def _draw_orthogonal_horizontal(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        parent: Node,
        children: List[Node],
        fg: Tuple[float, float, float],
        rightward: bool,
    ) -> None:
        s = diagram.settings
        is_root = parent.parent_id is None
        base_lw = s.line_width * (1.30 if is_root else 1.0)
        rng = random.Random(parent.seed + (277 if rightward else 127))

        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(base_lw)

        py = parent.y
        p_nx0, _, p_nx1, _ = node_visual_extents(parent, "horizontal")
        if rightward:
            px = p_nx1 + (3.0 if (parent.note.strip() and parent.branch_side == "up") else 0.0)
            child_anchors = []
            for c in children:
                c_nx0, _, _, _ = node_visual_extents(c, "horizontal")
                cx = c_nx0 - (3.0 if (c.note.strip() and c.branch_side != "up") else 0.0)
                child_anchors.append((c, cx, c.y))
            min_child_left = min(cx for _, cx, _ in child_anchors)
            bus_x = px + (min_child_left - px) * 0.48 if min_child_left > px + 10.0 else px + 18.0
        else:
            px = p_nx0 - (3.0 if (parent.note.strip() and parent.branch_side != "up") else 0.0)
            child_anchors = []
            for c in children:
                _, _, c_nx1, _ = node_visual_extents(c, "horizontal")
                cx = c_nx1 + (3.0 if (c.note.strip() and c.branch_side == "up") else 0.0)
                child_anchors.append((c, cx, c.y))
            max_child_right = max(cx for _, cx, _ in child_anchors)
            bus_x = px - (px - max_child_right) * 0.48 if px > max_child_right + 10.0 else px - 18.0

        self._stroke_segment(cr, px, py, bus_x, py, s.style == "sketchy", rng, amp=0.8)

        r = 7.5
        for _child, cx, cy in child_anchors:
            if abs(cy - py) < 1.5:
                self._stroke_segment(cr, bus_x, py, cx, cy, s.style == "sketchy", rng, amp=0.7)
            else:
                vdir = 1.0 if cy > py else -1.0
                hdir = 1.0 if cx >= bus_x else -1.0
                rad = min(r, abs(cy - py) * 0.45, max(2.0, abs(cx - bus_x) * 0.45))
                if s.style == "sketchy":
                    self._stroke_sketchy_elbow(
                        cr, bus_x, py, cx, cy, horizontal_first=False, radius=rad, rng=rng
                    )
                else:
                    cr.new_path()
                    cr.move_to(bus_x, py)
                    cr.line_to(bus_x, cy - vdir * rad)
                    cr.curve_to(bus_x, cy, bus_x, cy, bus_x + hdir * rad, cy)
                    cr.line_to(cx, cy)
                    cr.stroke()

            if s.show_arrows or (s.root_arrows and is_root):
                self._draw_arrowhead(cr, cx + (-10.0 if rightward else 10.0), cy, cx, cy, size=8.5)

        cr.restore()

    def _draw_single_branch(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        parent: Node,
        child: Node,
        fg: Tuple[float, float, float],
    ) -> None:
        s = diagram.settings
        is_root = (parent.parent_id is None) and (not parent.is_free)
        show_arr = s.show_arrows or (s.root_arrows and is_root)
        rng = random.Random(child.seed + 31)
        cr.save()
        cr.set_source_rgb(*fg)
        cr.set_line_width(s.line_width)

        if s.direction == "vertical":
            upward = child.y < parent.y
            x1 = parent.x
            y1 = (parent.y - parent.h / 2.0) if upward else (parent.y + parent.h / 2.0)
            x2 = child.x
            y2 = (child.y + child.h / 2.0) if upward else (child.y - child.h / 2.0)
            if s.connector == "curved":
                mid_y = (y1 + y2) / 2.0
                cr.move_to(x1, y1)
                cr.curve_to(x1, mid_y, x2, mid_y, x2, y2)
                cr.stroke()
            else:
                self._stroke_segment(cr, x1, y1, x2, y2, s.style == "sketchy", rng, amp=1.0)
            if show_arr:
                self._draw_arrowhead(
                    cr,
                    x1 if s.connector == "straight" else x2,
                    y1 if s.connector == "straight" else (y2 + (12 if upward else -12)),
                    x2,
                    y2,
                    8.5,
                )
        else:
            rightward = child.x > parent.x
            x1 = (parent.x + parent.w / 2.0) if rightward else (parent.x - parent.w / 2.0)
            y1 = parent.y
            x2 = (child.x - child.w / 2.0) if rightward else (child.x + child.w / 2.0)
            y2 = child.y
            if s.connector == "curved":
                mid_x = (x1 + x2) / 2.0
                cr.move_to(x1, y1)
                cr.curve_to(mid_x, y1, mid_x, y2, x2, y2)
                cr.stroke()
            else:
                self._stroke_segment(cr, x1, y1, x2, y2, s.style == "sketchy", rng, amp=1.0)
            if show_arr:
                self._draw_arrowhead(
                    cr,
                    x1 if s.connector == "straight" else (x2 + (-12 if rightward else 12)),
                    y1 if s.connector == "straight" else y2,
                    x2,
                    y2,
                    8.5,
                )

        cr.restore()

    @classmethod
    def custom_link_geometry(
        cls, diagram: Diagram, lk: CustomLink
    ) -> Optional[Tuple[float, float, float, float, float, float]]:
        src = diagram.nodes.get(lk.src_id)
        dst = diagram.nodes.get(lk.dst_id)
        if not src or not dst:
            return None
        x1, y1 = cls._box_edge_point(src, dst.x, dst.y)
        x2, y2 = cls._box_edge_point(dst, src.x, src.y)
        mx = (x1 + x2) / 2.0
        my = (y1 + y2) / 2.0
        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / dist, dx / dist
        bend = min(32.0, dist * 0.14)
        cx, cy = mx + nx * bend, my + ny * bend
        return (x1, y1, cx, cy, x2, y2)

    @staticmethod
    def custom_link_midpoint(
        geom: Tuple[float, float, float, float, float, float]
    ) -> Tuple[float, float]:
        x1, y1, cx, cy, x2, y2 = geom
        # Cubic Bezier at t=0.5 with P1=P2=(cx, cy)
        return ((x1 + 6.0 * cx + x2) / 8.0, (y1 + 6.0 * cy + y2) / 8.0)

    @staticmethod
    def _point_to_segment_dist(
        px: float, py: float, ax: float, ay: float, bx: float, by: float
    ) -> float:
        dx = bx - ax
        dy = by - ay
        len_sq = dx * dx + dy * dy
        if len_sq < 1e-9:
            return math.hypot(px - ax, py - ay)
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
        return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

    @classmethod
    def hit_test_link(
        cls, diagram: Diagram, wx: float, wy: float, threshold: float = 9.0
    ) -> Optional[str]:
        best_id: Optional[str] = None
        best_dist = threshold
        steps = 24
        for lk in reversed(diagram.links):
            geom = cls.custom_link_geometry(diagram, lk)
            if not geom:
                continue
            x1, y1, cx, cy, x2, y2 = geom
            if lk.label.strip():
                lmx, lmy = cls.custom_link_midpoint(geom)
                if abs(wx - lmx) <= max(28.0, threshold * 3.0) and abs(wy - lmy) <= max(14.0, threshold * 1.6):
                    return lk.id
            prev_x, prev_y = x1, y1
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1.0 - t
                # B(t) for cubic Bezier with P1 = P2 = (cx, cy)
                c_mid = 3.0 * mt * t
                bx = (mt ** 3) * x1 + c_mid * cx + (t ** 3) * x2
                by = (mt ** 3) * y1 + c_mid * cy + (t ** 3) * y2
                d = cls._point_to_segment_dist(wx, wy, prev_x, prev_y, bx, by)
                if d < best_dist:
                    best_dist = d
                    best_id = lk.id
                prev_x, prev_y = bx, by
        return best_id

    def _draw_custom_link(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        lk: CustomLink,
        fg: Tuple[float, float, float],
        accent: Tuple[float, float, float],
        is_dark: bool,
        is_selected: bool = False,
        is_hover: bool = False,
    ) -> None:
        geom = self.custom_link_geometry(diagram, lk)
        if not geom:
            return
        x1, y1, cx, cy, x2, y2 = geom
        base_lw = max(1.8, diagram.settings.line_width)

        cr.save()
        if is_selected or is_hover:
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.28 if is_selected else 0.14)
            cr.set_line_width(base_lw + (8.0 if is_selected else 6.0))
            cr.move_to(x1, y1)
            cr.curve_to(cx, cy, cx, cy, x2, y2)
            cr.stroke()

        cr.set_source_rgb(*accent)
        cr.set_line_width(base_lw + (0.8 if is_selected else 0.0))
        if lk.dashed:
            cr.set_dash([6.0, 5.0])

        cr.move_to(x1, y1)
        cr.curve_to(cx, cy, cx, cy, x2, y2)
        cr.stroke()

        cr.set_dash([])
        if lk.arrow:
            self._draw_arrowhead(cr, cx, cy, x2, y2, size=9.5 if is_selected else 9.0)

        if is_selected:
            cr.set_source_rgb(*accent)
            for px, py in ((x1, y1), (x2, y2)):
                cr.arc(px, py, 3.8, 0, math.tau)
                cr.fill()

        if lk.label.strip():
            layout = make_pango_layout(
                cr,
                lk.label.strip(),
                diagram.settings.font_family,
                max(12, diagram.settings.note_font_size - 1),
                line_spacing=diagram.settings.line_spacing,
            )
            ox, oy, tw, th = get_tight_extents(layout)
            mid_x, mid_y = self.custom_link_midpoint(geom)
            lx = mid_x - tw / 2.0
            ly = mid_y - th / 2.0
            cr.set_source_rgba(*(0.08, 0.10, 0.13, 0.92) if is_dark else (1.0, 1.0, 1.0, 0.94))
            cr.rectangle(lx - 4, ly - 2, tw + 8, th + 4)
            cr.fill()
            if is_selected:
                cr.set_source_rgba(accent[0], accent[1], accent[2], 0.75)
                cr.set_line_width(1.2)
                cr.rectangle(lx - 4, ly - 2, tw + 8, th + 4)
                cr.stroke()
            cr.set_source_rgb(*accent)
            cr.move_to(lx - ox, ly - oy)
            PangoCairo.show_layout(cr, layout)

        cr.restore()

    @staticmethod
    def _box_edge_point(node: Node, tx: float, ty: float) -> Tuple[float, float]:
        dx = tx - node.x
        dy = ty - node.y
        if abs(dx) < 1e-5 and abs(dy) < 1e-5:
            return (node.x, node.y)
        hw = node.w / 2.0 + 2.0
        hh = node.h / 2.0 + 2.0
        scale = min(hw / abs(dx) if abs(dx) > 1e-5 else 1e9, hh / abs(dy) if abs(dy) > 1e-5 else 1e9)
        return (node.x + dx * scale, node.y + dy * scale)

    def _draw_node(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        node: Node,
        fg: Tuple[float, float, float],
        note_fg: Tuple[float, float, float],
        default_box_bg: Tuple[float, float, float],
        accent: Tuple[float, float, float],
        free_badge: Tuple[float, float, float],
        is_dark: bool,
        is_selected: bool,
        is_hover: bool,
        is_connect_src: bool,
    ) -> None:
        s = diagram.settings
        x0 = node.x - node.w / 2.0
        y0 = node.y - node.h / 2.0
        rng = random.Random(node.seed)

        fill_rgb = default_box_bg
        if 0 < node.fill_idx < len(COLOR_SWATCHES):
            _name, h_light, h_dark = COLOR_SWATCHES[node.fill_idx]
            fill_rgb = hex_to_rgb(h_dark if is_dark else h_light)

        if is_selected or is_connect_src:
            cr.save()
            glow_col = free_badge if is_connect_src else accent
            cr.set_source_rgba(glow_col[0], glow_col[1], glow_col[2], 0.20)
            self._rounded_rect_path(cr, x0 - 6, y0 - 6, node.w + 12, node.h + 12, 10)
            cr.fill()
            cr.set_source_rgb(*glow_col)
            cr.set_line_width(2.2)
            self._rounded_rect_path(cr, x0 - 4, y0 - 4, node.w + 8, node.h + 8, 8)
            cr.stroke()
            cr.restore()
        elif is_hover:
            cr.save()
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.12)
            self._rounded_rect_path(cr, x0 - 4, y0 - 4, node.w + 8, node.h + 8, 8)
            cr.fill()
            cr.restore()

        is_emph_root = s.emphasize_root and (node.parent_id is None) and (not node.is_free)
        if node.shape != "none":
            cr.save()
            is_dashed = node.shape == "dashed"
            is_rounded = node.shape in ("rounded", "dashed")
            outer_lw = s.line_width * (1.28 if is_emph_root else 1.0)
            if s.style == "sketchy" and not is_dashed:
                cr.set_source_rgb(*fill_rgb)
                self._rounded_rect_path(cr, x0, y0, node.w, node.h, 12 if is_rounded else 5)
                cr.fill()
                cr.set_source_rgb(*fg)
                cr.set_line_width(outer_lw)
                self._stroke_sketchy_box(cr, x0, y0, node.w, node.h, rounded=is_rounded, rng=rng)
                if is_emph_root and node.w > 22.0 and node.h > 18.0:
                    inset = 4.2
                    cr.set_line_width(max(1.0, s.line_width * 0.65))
                    self._stroke_sketchy_box(
                        cr,
                        x0 + inset,
                        y0 + inset,
                        node.w - inset * 2.0,
                        node.h - inset * 2.0,
                        rounded=is_rounded,
                        rng=random.Random(node.seed + 513),
                    )
            else:
                rad = 12.0 if is_rounded else 4.0
                cr.set_source_rgb(*fill_rgb)
                self._rounded_rect_path(cr, x0, y0, node.w, node.h, rad)
                cr.fill_preserve()
                cr.set_source_rgb(*fg)
                cr.set_line_width(outer_lw * (0.88 if is_dashed else 1.0))
                if is_dashed:
                    cr.set_dash([9.0, 5.0])
                cr.stroke()
                if is_emph_root and node.w > 22.0 and node.h > 18.0:
                    inset = 4.2
                    cr.set_dash([])
                    cr.set_line_width(max(1.0, s.line_width * 0.65))
                    self._rounded_rect_path(
                        cr,
                        x0 + inset,
                        y0 + inset,
                        node.w - inset * 2.0,
                        node.h - inset * 2.0,
                        max(2.0, rad - 2.5),
                    )
                    cr.stroke()
            cr.restore()

        if is_selected and (node.free_pos is not None or node.is_free):
            cr.save()
            cr.set_source_rgb(*free_badge)
            cr.arc(x0 + 8, y0 + 8, 4.0, 0, math.tau)
            cr.fill()
            cr.restore()

        wrap_w = max(0.0, s.max_box_w - s.box_pad_x * 2.0) if s.max_box_w > 40.0 else 0.0
        title_fs = (s.font_size + 2) if is_emph_root else s.font_size
        cr.save()
        cr.set_source_rgb(*fg)
        layout = make_pango_layout(
            cr,
            node.title or " ",
            s.font_family,
            title_fs,
            bold=is_emph_root,
            line_spacing=s.line_spacing,
            max_width=wrap_w,
        )
        ox, oy, tw, th = get_tight_extents(layout)
        cr.move_to(node.x - tw / 2.0 - ox, node.y - th / 2.0 - oy)
        PangoCairo.show_layout(cr, layout)
        cr.restore()

        if node.note.strip():
            self._draw_node_note(cr, diagram, node, fg, note_fg)

        if node.collapsed and node.children:
            hidden_cnt = diagram.count_hidden_descendants(node.id)
            if hidden_cnt > 0:
                badge_txt = f"+{hidden_cnt}"
                cr.save()
                bl = make_pango_layout(cr, badge_txt, s.font_family, 10, bold=True)
                box_ox, box_oy, bw, bh = get_tight_extents(bl)
                pw_b = max(22.0, bw + 10.0)
                ph_b = max(16.0, bh + 6.0)
                if s.direction == "vertical":
                    bx = node.x - pw_b / 2.0
                    _, _, _, ny1 = node_visual_extents(node, "vertical")
                    by = ny1 + 3.0
                else:
                    nx0, _, _, _ = node_visual_extents(node, "horizontal")
                    bx = nx0 - pw_b - 4.0
                    by = node.y - ph_b / 2.0
                cr.set_source_rgb(*accent)
                self._rounded_rect_path(cr, bx, by, pw_b, ph_b, ph_b / 2.0)
                cr.fill()
                cr.set_source_rgb(1.0, 1.0, 1.0)
                cr.move_to(bx + pw_b / 2.0 - bw / 2.0 - box_ox, by + ph_b / 2.0 - bh / 2.0 - box_oy)
                PangoCairo.show_layout(cr, bl)
                cr.restore()

    def _draw_node_note(
        self,
        cr: cairo.Context,
        diagram: Diagram,
        node: Node,
        fg: Tuple[float, float, float],
        note_fg: Tuple[float, float, float],
    ) -> None:
        s = diagram.settings
        segments = parse_note_segments(node.note)
        if not segments:
            return

        rendered_parts = []
        tw = 0.0
        th = 0.0
        for kind, content in segments:
            if kind == "divider":
                tw = max(tw, NOTE_DIVIDER_MIN_W)
                th += NOTE_DIVIDER_HEIGHT
                rendered_parts.append(("divider", None, 0.0, 0.0, NOTE_DIVIDER_MIN_W, NOTE_DIVIDER_HEIGHT))
            else:
                note_wrap_w = max(0.0, s.max_box_w * 1.15) if s.max_box_w > 40.0 else 0.0
                layout = make_pango_layout(
                    cr,
                    content,
                    s.font_family,
                    s.note_font_size,
                    line_spacing=s.line_spacing,
                    max_width=note_wrap_w,
                )
                ox, oy, pw, ph = get_tight_extents(layout)
                tw = max(tw, pw)
                th += ph
                rendered_parts.append(("text", layout, ox, oy, pw, ph))

        is_up = node.branch_side == "up"

        if s.direction == "vertical":
            if is_up:
                brace_base = node.y - node.h / 2.0 - 3.0
                if node.show_brace:
                    bw = max(node.w * 0.92, min(node.note_w, node.w * 1.15))
                    self._draw_horizontal_brace(
                        cr, node.x, brace_base, bw, max(6.0, s.brace_height - 3.0), fg, s.line_width, upward=True
                    )
                    note_bottom = brace_base - s.brace_height - 2.0
                else:
                    note_bottom = brace_base - 3.0
                center_x = node.x
                top_y = note_bottom - th
            else:
                brace_y = node.y + node.h / 2.0 + 3.0
                if node.show_brace:
                    bw = max(node.w * 0.92, min(node.note_w, node.w * 1.15))
                    self._draw_horizontal_brace(
                        cr, node.x, brace_y, bw, max(6.0, s.brace_height - 3.0), fg, s.line_width, upward=False
                    )
                    note_y = brace_y + s.brace_height + 2.0
                else:
                    note_y = brace_y + 3.0
                center_x = node.x
                top_y = note_y
        else:
            if is_up:
                brace_x = node.x + node.w / 2.0 + 3.0
                if node.show_brace:
                    bh = max(node.h * 0.9, min(node.note_h, node.h * 1.15))
                    self._draw_vertical_brace(
                        cr, brace_x, node.y, bh, max(6.0, s.brace_height - 3.0), fg, s.line_width, rightward=True
                    )
                    note_x = brace_x + s.brace_height + 4.0
                else:
                    note_x = brace_x + 5.0
                center_x = note_x + tw / 2.0
                top_y = node.y - th / 2.0
            else:
                brace_x = node.x - node.w / 2.0 - 3.0
                if node.show_brace:
                    bh = max(node.h * 0.9, min(node.note_h, node.h * 1.15))
                    self._draw_vertical_brace(
                        cr, brace_x, node.y, bh, max(6.0, s.brace_height - 3.0), fg, s.line_width, rightward=False
                    )
                    note_x = brace_x - s.brace_height - 4.0 - tw
                else:
                    note_x = brace_x - 5.0 - tw
                center_x = note_x + tw / 2.0
                top_y = node.y - th / 2.0

        div_w = max(NOTE_DIVIDER_MIN_W, min(tw, max(node.w * 0.78, tw * 0.85)))
        cur_y = top_y
        cr.save()
        for kind, layout, ox, oy, pw, ph in rendered_parts:
            if kind == "divider":
                line_y = cur_y + ph / 2.0
                cr.set_source_rgba(note_fg[0], note_fg[1], note_fg[2], 0.35)
                cr.set_line_width(1.0)
                cr.set_dash([])
                cr.move_to(center_x - div_w / 2.0, line_y)
                cr.line_to(center_x + div_w / 2.0, line_y)
                cr.stroke()
            else:
                cr.set_source_rgb(*note_fg)
                cr.move_to(center_x - pw / 2.0 - ox, cur_y - oy)
                PangoCairo.show_layout(cr, layout)
            cur_y += ph
        cr.restore()

    @staticmethod
    def _draw_horizontal_brace(
        cr: cairo.Context,
        cx: float,
        base_y: float,
        width: float,
        height: float,
        color: Tuple[float, float, float],
        lw: float,
        upward: bool = False,
    ) -> None:
        half = width / 2.0
        left = cx - half
        right = cx + half
        sign = -1.0 if upward else 1.0
        mid_y = base_y + sign * height * 0.48
        tip_y = base_y + sign * height
        curl = min(13.0, half * 0.35)

        cr.save()
        cr.set_source_rgb(*color)
        cr.set_line_width(max(1.5, lw * 0.9))
        cr.move_to(left, base_y)
        cr.curve_to(left + curl * 0.25, mid_y, left + curl, mid_y, left + curl * 1.4, mid_y)
        cr.line_to(cx - curl * 0.8, mid_y)
        cr.curve_to(cx - curl * 0.2, mid_y, cx, mid_y + sign * height * 0.18, cx, tip_y)
        cr.curve_to(cx, mid_y + sign * height * 0.18, cx + curl * 0.2, mid_y, cx + curl * 0.8, mid_y)
        cr.line_to(right - curl * 1.4, mid_y)
        cr.curve_to(right - curl, mid_y, right - curl * 0.25, mid_y, right, base_y)
        cr.stroke()
        cr.restore()

    @staticmethod
    def _draw_vertical_brace(
        cr: cairo.Context,
        base_x: float,
        cy: float,
        height: float,
        width: float,
        color: Tuple[float, float, float],
        lw: float,
        rightward: bool = False,
    ) -> None:
        half = height / 2.0
        top = cy - half
        bot = cy + half
        sign = 1.0 if rightward else -1.0
        mid_x = base_x + sign * width * 0.48
        tip_x = base_x + sign * width
        curl = min(11.0, half * 0.38)

        cr.save()
        cr.set_source_rgb(*color)
        cr.set_line_width(max(1.5, lw * 0.9))
        cr.move_to(base_x, top)
        cr.curve_to(mid_x, top + curl * 0.25, mid_x, top + curl, mid_x, top + curl * 1.35)
        cr.line_to(mid_x, cy - curl * 0.75)
        cr.curve_to(mid_x, cy - curl * 0.2, mid_x + sign * width * 0.18, cy, tip_x, cy)
        cr.curve_to(mid_x + sign * width * 0.18, cy, mid_x, cy + curl * 0.2, mid_x, cy + curl * 0.75)
        cr.line_to(mid_x, bot - curl * 1.35)
        cr.curve_to(mid_x, bot - curl, mid_x, bot - curl * 0.25, base_x, bot)
        cr.stroke()
        cr.restore()

    @staticmethod
    def _rounded_rect_path(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
        r = min(r, w / 2.0, h / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    @staticmethod
    def _stroke_segment(
        cr: cairo.Context,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        sketchy: bool,
        rng: random.Random,
        amp: float = 1.0,
    ) -> None:
        if not sketchy:
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            return
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist < 4.0:
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            return
        steps = max(2, int(dist / 36.0))
        pts = [(x1, y1)]
        for i in range(1, steps):
            t = i / steps
            px = x1 + (x2 - x1) * t + rng.uniform(-amp, amp)
            py = y1 + (y2 - y1) * t + rng.uniform(-amp, amp)
            pts.append((px, py))
        pts.append((x2, y2))
        cr.move_to(*pts[0])
        for i in range(1, len(pts)):
            cr.line_to(*pts[i])
        cr.stroke()

    def _stroke_sketchy_box(
        self, cr: cairo.Context, x: float, y: float, w: float, h: float, rounded: bool, rng: random.Random
    ) -> None:
        r = min(12.0 if rounded else 3.0, h / 2.5, w / 2.5)
        j = 1.05
        tl = (x + rng.uniform(-j, j), y + rng.uniform(-j, j))
        tr = (x + w + rng.uniform(-j, j), y + rng.uniform(-j, j))
        br = (x + w + rng.uniform(-j, j), y + h + rng.uniform(-j, j))
        bl = (x + rng.uniform(-j, j), y + h + rng.uniform(-j, j))

        cr.new_path()
        cr.move_to(tl[0] + r, tl[1])
        cr.curve_to(
            x + w * 0.35, y + rng.uniform(-j, j),
            x + w * 0.65, y + rng.uniform(-j, j),
            tr[0] - r, tr[1],
        )
        cr.curve_to(tr[0], tr[1], tr[0], tr[1], tr[0], tr[1] + r)
        cr.curve_to(
            x + w + rng.uniform(-j, j), y + h * 0.5,
            x + w + rng.uniform(-j, j), y + h * 0.6,
            br[0], br[1] - r,
        )
        cr.curve_to(br[0], br[1], br[0], br[1], br[0] - r, br[1])
        cr.curve_to(
            x + w * 0.65, y + h + rng.uniform(-j, j),
            x + w * 0.35, y + h + rng.uniform(-j, j),
            bl[0] + r, bl[1],
        )
        cr.curve_to(bl[0], bl[1], bl[0], bl[1], bl[0], bl[1] - r)
        cr.curve_to(
            x + rng.uniform(-j, j), y + h * 0.6,
            x + rng.uniform(-j, j), y + h * 0.4,
            tl[0], tl[1] + r,
        )
        cr.curve_to(tl[0], tl[1], tl[0], tl[1], tl[0] + r, tl[1])
        cr.stroke()

    @staticmethod
    def _stroke_sketchy_elbow(
        cr: cairo.Context,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        horizontal_first: bool,
        radius: float,
        rng: random.Random,
    ) -> None:
        j = 0.85
        cr.new_path()
        cr.move_to(x1, y1)
        if horizontal_first:
            dx = 1.0 if x2 >= x1 else -1.0
            dy = 1.0 if y2 >= y1 else -1.0
            mx = (x1 + x2) / 2.0
            cr.curve_to(
                mx, y1 + rng.uniform(-j, j),
                mx, y1 + rng.uniform(-j, j),
                x2 - dx * radius, y1 + rng.uniform(-j * 0.5, j * 0.5),
            )
            cr.curve_to(x2, y1, x2, y1, x2, y1 + dy * radius)
            cr.line_to(x2 + rng.uniform(-j * 0.5, j * 0.5), y2)
        else:
            dx = 1.0 if x2 >= x1 else -1.0
            dy = 1.0 if y2 >= y1 else -1.0
            my = (y1 + y2) / 2.0
            cr.curve_to(
                x1 + rng.uniform(-j, j), my,
                x1 + rng.uniform(-j, j), my,
                x1 + rng.uniform(-j * 0.5, j * 0.5), y2 - dy * radius,
            )
            cr.curve_to(x1, y2, x1, y2, x1 + dx * radius, y2)
            cr.line_to(x2, y2 + rng.uniform(-j * 0.5, j * 0.5))
        cr.stroke()

    @staticmethod
    def _draw_arrowhead(cr: cairo.Context, x1: float, y1: float, x2: float, y2: float, size: float = 8.5) -> None:
        angle = math.atan2(y2 - y1, x2 - x1)
        a1 = angle + math.pi - 0.45
        a2 = angle + math.pi + 0.45
        cr.new_path()
        cr.move_to(x2, y2)
        cr.line_to(x2 + size * math.cos(a1), y2 + size * math.sin(a1))
        cr.line_to(x2 + size * math.cos(a2), y2 + size * math.sin(a2))
        cr.close_path()
        cr.fill()


# =============================================================================
# 4. EXPORTER (SVG / PDF / PNG)
# =============================================================================

def render_diagram_to_svg_bytes(
    diagram: Diagram,
    bg_mode: str = "transparent",
) -> bytes:
    engine = LayoutEngine()
    engine.layout(diagram)
    bx, by, bw, bh = engine.get_bounds(diagram, margin=34.0)
    renderer = DiagramRenderer()
    buf = io.BytesIO()
    surface = cairo.SVGSurface(buf, bw, bh)
    cr = cairo.Context(surface)
    cr.translate(-bx, -by)
    renderer.render(cr, diagram, bg_mode=bg_mode, bounds=(bx, by, bw, bh))
    surface.finish()
    return buf.getvalue()


def render_diagram_to_png_bytes(
    diagram: Diagram,
    bg_mode: str = "white",
    scale: float = 3.0,
) -> bytes:
    engine = LayoutEngine()
    engine.layout(diagram)
    bx, by, bw, bh = engine.get_bounds(diagram, margin=34.0)
    renderer = DiagramRenderer()
    w_px = max(1, int(math.ceil(bw * scale)))
    h_px = max(1, int(math.ceil(bh * scale)))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w_px, h_px)
    cr = cairo.Context(surface)
    cr.scale(scale, scale)
    cr.translate(-bx, -by)
    renderer.render(cr, diagram, bg_mode=bg_mode, bounds=(bx, by, bw, bh))
    buf = io.BytesIO()
    surface.write_to_png(buf)
    return buf.getvalue()


def export_diagram(
    diagram: Diagram,
    output_path: str,
    bg_mode: str = "white",
    scale: float = 2.5,
) -> None:
    engine = LayoutEngine()
    engine.layout(diagram)
    bx, by, bw, bh = engine.get_bounds(diagram, margin=34.0)
    renderer = DiagramRenderer()
    ext = Path(output_path).suffix.lower()

    if ext == ".png":
        w_px = max(1, int(math.ceil(bw * scale)))
        h_px = max(1, int(math.ceil(bh * scale)))
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w_px, h_px)
        cr = cairo.Context(surface)
        cr.scale(scale, scale)
        cr.translate(-bx, -by)
        renderer.render(cr, diagram, bg_mode=bg_mode, bounds=(bx, by, bw, bh))
        surface.write_to_png(output_path)
    elif ext == ".pdf":
        surface = cairo.PDFSurface(output_path, bw, bh)
        cr = cairo.Context(surface)
        cr.translate(-bx, -by)
        renderer.render(cr, diagram, bg_mode=bg_mode, bounds=(bx, by, bw, bh))
        surface.finish()
    else:
        surface = cairo.SVGSurface(output_path, bw, bh)
        cr = cairo.Context(surface)
        cr.translate(-bx, -by)
        renderer.render(cr, diagram, bg_mode=bg_mode, bounds=(bx, by, bw, bh))
        surface.finish()


# =============================================================================
# 5. GNOME DESKTOP LAUNCHER INSTALLER
# =============================================================================

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="26" fill="#182230"/>
  <g stroke="#E6EEF8" stroke-width="5" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <rect x="40" y="18" width="48" height="24" rx="5" fill="#25364A"/>
    <path d="M64 42 V58 M64 58 H30 V74 M64 58 H98 V74"/>
    <rect x="12" y="74" width="36" height="24" rx="5" fill="#1F3B36"/>
    <rect x="80" y="74" width="36" height="24" rx="5" fill="#3B2E1F"/>
    <path d="M16 104 C20 112 26 110 30 116 C34 110 40 112 44 104" stroke="#60A5FA" stroke-width="3.5"/>
    <path d="M84 104 C88 112 94 110 98 116 C102 110 108 112 112 104" stroke="#FBBF24" stroke-width="3.5"/>
  </g>
</svg>
"""


MIME_TYPE = "application/x-mushajjir"
MIME_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-mushajjir">
    <comment>Mushajjir Diagram</comment>
    <comment xml:lang="ar">مخطط مُشَجِّر</comment>
    <sub-class-of type="application/json"/>
    <glob pattern="*.msh" weight="60"/>
    <icon name="mushajjir"/>
  </mime-type>
</mime-info>
"""


def install_desktop_entry() -> None:
    script_src = Path(__file__).resolve()
    bin_dir = Path.home() / ".local" / "bin"
    apps_dir = Path.home() / ".local" / "share" / "applications"
    icons_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    mime_dir = Path.home() / ".local" / "share" / "mime"
    mime_pkg_dir = mime_dir / "packages"
    bin_dir.mkdir(parents=True, exist_ok=True)
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)
    mime_pkg_dir.mkdir(parents=True, exist_ok=True)

    target_bin = bin_dir / "mushajjir"
    if script_src != target_bin:
        shutil.copy2(script_src, target_bin)
    target_bin.chmod(0o755)

    icon_path = icons_dir / "mushajjir.svg"
    icon_path.write_text(ICON_SVG, encoding="utf-8")

    mime_path = mime_pkg_dir / "mushajjir.xml"
    mime_path.write_text(MIME_XML, encoding="utf-8")

    desktop_path = apps_dir / "mushajjir.desktop"
    desktop_content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Name[en]=Mushajjir\n"
        "Comment=صانع المخططات التعليمية والتشجير العربي\n"
        f"Exec={target_bin} %F\n"
        "Icon=mushajjir\n"
        "Terminal=false\n"
        "Categories=Education;Graphics;Office;\n"
        f"MimeType={MIME_TYPE};\n"
        "StartupWMClass=org.mushajjir.App\n"
    )
    desktop_path.write_text(desktop_content, encoding="utf-8")

    for cmd in (
        ["update-mime-database", str(mime_dir)],
        ["update-desktop-database", str(apps_dir)],
        ["xdg-mime", "default", "mushajjir.desktop", MIME_TYPE],
    ):
        try:
            subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            pass

    print(
        f"تم التثبيت بنجاح:\n"
        f"  - البرنامج: {target_bin}\n"
        f"  - الاختصار: {desktop_path}\n"
        f"  - الأيقونة: {icon_path}\n"
        f"  - نوع الملف (.msh): {mime_path}"
    )


# =============================================================================
# 6. NATIVE GTK4 ARABIC RTL DESKTOP APPLICATION
# =============================================================================

def build_app_css() -> str:
    swatch_rules = []
    for idx, (_name, h_light, _h_dark) in enumerate(COLOR_SWATCHES):
        bg = h_light if h_light else "#262C36"
        swatch_rules.append(f".swatch-{idx} {{ background: {bg}; }}")
    return (
        """
window {
    font-family: "Noto Sans Arabic", "Vazirmatn", "DejaVu Sans", sans-serif;
}
.sidebar-panel {
    background-color: #161A20;
    padding: 12px;
}
paned > separator {
    min-width: 6px;
    background-color: rgba(255, 255, 255, 0.10);
    transition: background-color 150ms ease;
}
paned > separator:hover {
    background-color: rgba(96, 165, 250, 0.55);
}
.multiline-frame {
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 6px;
    background-color: #202630;
}
.multiline-frame textview,
.multiline-frame textview text {
    background-color: #202630;
    color: #F1F5F9;
}
.section-title {
    font-weight: 700;
    font-size: 13px;
    color: #93C5FD;
    margin-top: 8px;
    margin-bottom: 4px;
}
.hint-label {
    font-size: 11px;
    color: #9CA3AF;
}
.status-bar {
    background-color: #13171D;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    padding: 4px 12px;
    font-size: 12px;
    color: #CBD5E1;
}
.swatch-btn {
    min-width: 24px;
    min-height: 24px;
    padding: 0;
    border-radius: 6px;
    border: 1px solid rgba(255, 255, 255, 0.25);
}
.swatch-btn.active-swatch {
    border: 2px solid #60A5FA;
}
.tab-bar-strip {
    background-color: #12161C;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    padding: 4px 8px;
}
.tab-item {
    background-color: #1A2029;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 7px;
    padding: 1px 4px;
}
.tab-item.active-tab {
    background-color: #232D3B;
    border: 1px solid rgba(96, 165, 250, 0.72);
}
.tab-title-btn {
    padding: 3px 8px;
    min-height: 24px;
    font-size: 12.5px;
    color: #CBD5E1;
}
.tab-item.active-tab .tab-title-btn {
    color: #F8FAFC;
    font-weight: 600;
}
.tab-close-btn {
    min-width: 20px;
    min-height: 20px;
    padding: 0 4px;
    border-radius: 5px;
    font-size: 12px;
    color: #94A3B8;
}
.tab-close-btn:hover {
    background-color: rgba(248, 113, 113, 0.22);
    color: #FCA5A5;
}
.tab-add-btn {
    min-width: 28px;
    min-height: 26px;
    padding: 0 8px;
    border-radius: 7px;
    font-weight: 700;
}
"""
        + "\n".join(swatch_rules)
    )


def get_textview_text(tv) -> str:
    buf = tv.get_buffer()
    return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)


def set_textview_text(tv, text: str) -> None:
    buf = tv.get_buffer()
    cur = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
    if cur != text:
        buf.set_text(text)


def make_multiline_box(Gtk, min_height: int = 64, on_changed=None):
    """Create a clean framed scrollable Gtk.TextView supporting Enter for new lines."""
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(min_height)
    scroll.set_max_content_height(min_height + 40)
    scroll.add_css_class("multiline-frame")

    tv = Gtk.TextView()
    tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    tv.set_accepts_tab(False)
    tv.set_top_margin(6)
    tv.set_bottom_margin(6)
    tv.set_left_margin(8)
    tv.set_right_margin(8)
    if on_changed is not None:
        tv.get_buffer().connect("changed", on_changed)
    scroll.set_child(tv)
    return scroll, tv



# Layout-independent keyboard shortcut resolution (works in Arabic, English, French, etc.)
ARABIC_KEYVAL_TO_LATIN = {
    "Arabic_seen": "s",
    "Arabic_hamzaonyeh": "z",
    "Arabic_ghain": "y",
    "Arabic_khah": "o",
    "Arabic_alefmaksura": "n",
    "Arabic_meem": "l",
    "Arabic_theh": "e",
    "Arabic_sheen": "a",
    "Arabic_hamzaonwaw": "c",
    "Arabic_sukun": "x",
    "Arabic_ra": "v",
    "Arabic_feh": "t",
    "Arabic_sad": "w",
    "Arabic_heh": "i",
}

LINUX_KEYCODE_TO_LATIN = {
    39: "s",
    52: "z",
    29: "y",
    32: "o",
    57: "n",
    46: "l",
    26: "e",
    38: "a",
    54: "c",
    55: "v",
    31: "i",
    19: "0",
    28: "t",
    25: "w",
}


def resolve_shortcut_letter(keyval_name: str, keycode: int) -> str:
    """Resolve a physical shortcut key to its lowercase Latin letter regardless of Arabic/Latin layout."""
    low = (keyval_name or "").lower()
    if len(low) == 1 and ("a" <= low <= "z" or "0" <= low <= "9"):
        return low
    if keyval_name in ARABIC_KEYVAL_TO_LATIN:
        return ARABIC_KEYVAL_TO_LATIN[keyval_name]
    if keycode in LINUX_KEYCODE_TO_LATIN:
        return LINUX_KEYCODE_TO_LATIN[keycode]
    return low


def run_gui(initial_files: Optional[List[str]] = None) -> int:
    try:
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gtk, Gdk, Gio, GLib  # noqa: E402
    except Exception as exc:
        print(
            "تعذّر تحميل GTK4. على Void Linux نفّذ:\n"
            "  doas xbps-install -S python3-gobject python3-cairo gtk4 pango\n"
            f"التفاصيل: {exc}",
            file=sys.stderr,
        )
        return 1

    Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)

    class MushajjirWindow(Gtk.ApplicationWindow):
        def __init__(self, app: Gtk.Application, open_paths: Optional[List[str]] = None) -> None:
            super().__init__(application=app, title=f"{APP_NAME} — المخططات التعليمية")
            self.set_default_size(1240, 780)

            self.user_config: dict = load_user_config()
            self.layout_engine = LayoutEngine()
            self.renderer = DiagramRenderer()
            self.tabs: List[DiagramTab] = []
            self.active_tab_idx: int = 0
            self._tab_counter: int = 0
            self._pending_close_tab_id: Optional[str] = None

            loaded_any = False
            for p in (open_paths or []):
                norm = os.path.abspath(p)
                if os.path.isfile(norm):
                    try:
                        diag = Diagram.load_json(norm)
                        sel = diag.root_ids[0] if diag.root_ids else None
                        self.tabs.append(
                            DiagramTab(
                                id=uuid.uuid4().hex[:8],
                                diagram=diag,
                                current_file=norm,
                                selected_id=sel,
                                is_starter=False,
                            )
                        )
                        loaded_any = True
                    except Exception:
                        pass

            if not loaded_any:
                starter = create_starter_diagram(
                    settings=get_default_diagram_settings(self.user_config)
                )
                self._tab_counter += 1
                self.tabs.append(
                    DiagramTab(
                        id=uuid.uuid4().hex[:8],
                        diagram=starter,
                        current_file=None,
                        selected_id=starter.root_ids[0] if starter.root_ids else None,
                        is_starter=True,
                        title_fallback=f"مخطط {self._tab_counter}",
                    )
                )

            self.diagram: Diagram = self.tabs[0].diagram
            self.current_file: Optional[str] = self.tabs[0].current_file
            self.undo_stack: List[dict] = self.tabs[0].undo_stack
            self.redo_stack: List[dict] = self.tabs[0].redo_stack
            self.selected_id: Optional[str] = self.tabs[0].selected_id
            self.selected_ids: set = {self.selected_id} if self.selected_id else set()
            self.selected_link_id: Optional[str] = self.tabs[0].selected_link_id
            self._marquee_start: Optional[Tuple[float, float]] = None
            self._marquee_end: Optional[Tuple[float, float]] = None
            self._drag_multi_starts: Dict[str, Tuple[float, float]] = {}
            self._search_matches: List[str] = []
            self._search_idx: int = -1
            self._syncing_outline: bool = False
            self._outline_debounce_id: int = 0

            self.hover_id: Optional[str] = None
            self.hover_link_id: Optional[str] = None
            self.connect_mode: bool = False
            self.connect_src_id: Optional[str] = None
            self.reparent_src_id: Optional[str] = None
            self.coparent_src_id: Optional[str] = None
            self._node_clipboard: Optional[dict] = None
            self.dark_canvas: bool = bool(self.user_config.get("dark_canvas", True))
            self._updating_ui: bool = False

            self.zoom: float = 1.0
            self.pan_x: float = 0.0
            self.pan_y: float = 0.0

            self._drag_mode: Optional[str] = None
            self._drag_node_id: Optional[str] = None
            self._drag_node_start: Tuple[float, float] = (0.0, 0.0)
            self._drag_pan_start: Tuple[float, float] = (0.0, 0.0)
            self._drag_moved: bool = False
            self._active_guides: List[Tuple[str, float, float, float]] = []
            self._context_world_pos: Tuple[float, float] = (0.0, 0.0)

            self.layout_engine.layout(self.diagram)
            self._build_ui(Gtk, Gdk, Gio, GLib)
            self._refresh_tab_bar()
            self._update_window_title()
            self._sync_inspector()
            self._sync_live_outline()
            GLib.idle_add(self._fit_initial_view)
            GLib.timeout_add_seconds(30, self._autosave_tick)
            self.connect("close-request", self._on_window_close_request)
            if not loaded_any:
                GLib.idle_add(self._check_autosave_recovery)

        def _build_ui(self, Gtk, Gdk, Gio, GLib) -> None:
            self._Gtk = Gtk
            self._Gdk = Gdk
            self._Gio = Gio
            self._GLib = GLib

            settings = Gtk.Settings.get_default()
            if settings:
                settings.set_property("gtk-application-prefer-dark-theme", True)
            provider = Gtk.CssProvider()
            provider.load_from_data(build_app_css().encode("utf-8"))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

            header = Gtk.HeaderBar()
            self.set_titlebar(header)

            self.btn_sidebar = Gtk.ToggleButton(
                icon_name="sidebar-show-symbolic",
                tooltip_text="إظهار/إخفاء لوحة الخيارات (F9)",
            )
            self.btn_sidebar.set_active(True)
            self.btn_sidebar.connect("toggled", self._on_sidebar_toggled)
            header.pack_start(self.btn_sidebar)

            btn_new = Gtk.Button(icon_name="document-new-symbolic", tooltip_text="مخطط جديد (Ctrl+N)")
            btn_new.connect("clicked", lambda *_: self._new_diagram())
            header.pack_start(btn_new)

            btn_open = Gtk.Button(icon_name="document-open-symbolic", tooltip_text="فتح ملف .msh (Ctrl+O)")
            btn_open.connect("clicked", lambda *_: self._open_file_dialog())
            header.pack_start(btn_open)

            btn_import = Gtk.Button(label="استيراد نص", tooltip_text="استيراد مخطط من نص بمسافات بادئة (Ctrl+I)")
            btn_import.connect("clicked", lambda *_: self._show_outline_import_dialog())
            header.pack_start(btn_import)

            self.btn_live_outline = Gtk.ToggleButton(
                label="محرر نصي حي",
                tooltip_text="إظهار/إخفاء لوحة النص المتزامنة مع الرسم (F8)",
            )
            self.btn_live_outline.set_active(False)
            self.btn_live_outline.connect("toggled", self._on_live_outline_toggled)
            header.pack_start(self.btn_live_outline)

            btn_search = Gtk.Button(icon_name="system-search-symbolic", tooltip_text="بحث سريع في المخطط (Ctrl+F)")
            btn_search.connect("clicked", lambda *_: self._toggle_search_bar(show=True))
            header.pack_start(btn_search)

            btn_save = Gtk.Button(icon_name="document-save-symbolic", tooltip_text="حفظ (Ctrl+S)")
            btn_save.connect("clicked", lambda *_: self._save_file(save_as=False))
            header.pack_start(btn_save)

            header.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

            btn_undo = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="تراجع (Ctrl+Z)")
            btn_undo.connect("clicked", lambda *_: self.undo())
            header.pack_start(btn_undo)

            btn_redo = Gtk.Button(icon_name="edit-redo-symbolic", tooltip_text="إعادة (Ctrl+Y)")
            btn_redo.connect("clicked", lambda *_: self.redo())
            header.pack_start(btn_redo)

            header.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

            btn_add_child = Gtk.Button(label="+ فرع ↓", tooltip_text="إضافة فرع للأسفل (Tab)")
            btn_add_child.connect("clicked", lambda *_: self.add_child_to_selected(side=None))
            header.pack_start(btn_add_child)

            btn_add_up = Gtk.Button(label="+ فرع ↑", tooltip_text="إضافة فرع للأعلى / لليمين (Shift+Tab)")
            btn_add_up.connect("clicked", lambda *_: self.add_child_to_selected(side="up"))
            header.pack_start(btn_add_up)

            btn_add_free = Gtk.Button(label="+ مربع حر", tooltip_text="إضافة مربع حر مستقل (Ctrl+Shift+A)")
            btn_add_free.connect("clicked", lambda *_: self.add_free_box())
            header.pack_start(btn_add_free)

            self.btn_connect = Gtk.ToggleButton(label="ربط بسهم", tooltip_text="اربط بين أي مربعين بسهم (C)")
            self.btn_connect.connect("toggled", self._on_connect_toggled)
            header.pack_start(self.btn_connect)

            btn_tidy = Gtk.Button(label="محاذاة تلقائية", tooltip_text="إعادة ترتيب الشجرة تلقائياً (Ctrl+L)")
            btn_tidy.connect("clicked", lambda *_: self.auto_layout_all())
            header.pack_start(btn_tidy)

            btn_export = Gtk.Button(label="تصدير SVG / PDF / PNG", tooltip_text="تصدير المخطط (Ctrl+E)")
            btn_export.add_css_class("suggested-action")
            btn_export.connect("clicked", lambda *_: self._show_export_dialog())
            header.pack_end(btn_export)

            clip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            clip_box.add_css_class("linked")
            btn_copy_png = Gtk.Button(
                label="نسخ كصورة",
                tooltip_text="نسخ المخطط إلى الحافظة (SVG متجهي افتراضياً — Ctrl+Shift+C)",
            )
            btn_copy_png.connect("clicked", lambda *_: self.copy_diagram_to_clipboard())
            clip_box.append(btn_copy_png)

            clip_menu_btn = Gtk.MenuButton(tooltip_text="اختيار صيغة وخلفية النسخ إلى الحافظة")
            clip_pop = Gtk.Popover()
            clip_pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            clip_pop_box.set_margin_top(6)
            clip_pop_box.set_margin_bottom(6)
            clip_pop_box.set_margin_start(6)
            clip_pop_box.set_margin_end(6)

            b_clip_svg_trans = Gtk.Button(label="SVG متجهي — خلفية شفافة (افتراضي)")
            b_clip_svg_trans.add_css_class("flat")
            b_clip_svg_trans.connect(
                "clicked",
                lambda *_: (clip_pop.popdown(), self.copy_diagram_to_clipboard(bg_mode="transparent", fmt="svg")),
            )
            b_clip_svg_white = Gtk.Button(label="SVG متجهي — خلفية بيضاء")
            b_clip_svg_white.add_css_class("flat")
            b_clip_svg_white.connect(
                "clicked",
                lambda *_: (clip_pop.popdown(), self.copy_diagram_to_clipboard(bg_mode="white", fmt="svg")),
            )
            b_clip_png_white = Gtk.Button(label="PNG عالية الدقة (3x) — خلفية بيضاء")
            b_clip_png_white.add_css_class("flat")
            b_clip_png_white.connect(
                "clicked",
                lambda *_: (clip_pop.popdown(), self.copy_diagram_to_clipboard(bg_mode="white", fmt="png")),
            )
            b_clip_png_trans = Gtk.Button(label="PNG عالية الدقة (3x) — خلفية شفافة")
            b_clip_png_trans.add_css_class("flat")
            b_clip_png_trans.connect(
                "clicked",
                lambda *_: (clip_pop.popdown(), self.copy_diagram_to_clipboard(bg_mode="transparent", fmt="png")),
            )
            clip_pop_box.append(b_clip_svg_trans)
            clip_pop_box.append(b_clip_svg_white)
            clip_pop_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            clip_pop_box.append(b_clip_png_white)
            clip_pop_box.append(b_clip_png_trans)
            clip_pop.set_child(clip_pop_box)
            clip_menu_btn.set_popover(clip_pop)
            clip_box.append(clip_menu_btn)
            header.pack_end(clip_box)

            self.btn_canvas_theme = Gtk.ToggleButton(
                label="معاينة ورق أبيض", tooltip_text="التبديل بين خلفية داكنة وخلفية ورقة طباعة بيضاء"
            )
            self.btn_canvas_theme.set_active(not self.dark_canvas)
            self.btn_canvas_theme.connect("toggled", self._on_canvas_theme_toggled)
            header.pack_end(self.btn_canvas_theme)

            btn_fit = Gtk.Button(icon_name="zoom-fit-best-symbolic", tooltip_text="ملاءمة الشاشة (Ctrl+0)")
            btn_fit.connect("clicked", lambda *_: self.fit_to_view())
            header.pack_end(btn_fit)

            root_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.set_child(root_vbox)

            tab_bar_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tab_bar_row.add_css_class("tab-bar-strip")
            tab_scroll = Gtk.ScrolledWindow()
            tab_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            tab_scroll.set_hexpand(True)
            tab_scroll.set_propagate_natural_height(True)
            self.tab_strip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tab_scroll.set_child(self.tab_strip_box)
            tab_bar_row.append(tab_scroll)

            btn_new_tab = Gtk.Button(label="+", tooltip_text="لسان جديد لمخطط آخر (Ctrl+T / Ctrl+N)")
            btn_new_tab.add_css_class("flat")
            btn_new_tab.add_css_class("tab-add-btn")
            btn_new_tab.connect("clicked", lambda *_: self._new_diagram())
            tab_bar_row.append(btn_new_tab)
            root_vbox.append(tab_bar_row)

            # Auto-save recovery banner (hidden unless autosave.json exists on startup)
            self.recovery_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            self.recovery_bar.add_css_class("tab-bar-strip")
            self.recovery_lbl = Gtk.Label(
                label="توجد جلسة غير محفوظة من تشغيل سابق — هل تريد استردادها؟",
                xalign=0.0,
                hexpand=True,
            )
            btn_rec_yes = Gtk.Button(label="استرداد الجلسة")
            btn_rec_yes.add_css_class("suggested-action")
            btn_rec_yes.connect("clicked", lambda *_: self._restore_autosave())
            btn_rec_no = Gtk.Button(label="تجاهل")
            btn_rec_no.connect("clicked", lambda *_: self._dismiss_autosave())
            self.recovery_bar.append(self.recovery_lbl)
            self.recovery_bar.append(btn_rec_yes)
            self.recovery_bar.append(btn_rec_no)
            self.recovery_bar.set_visible(False)
            root_vbox.append(self.recovery_bar)

            # Quick Search Bar (Ctrl+F, diacritic-insensitive Arabic search)
            self.search_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.search_bar.add_css_class("tab-bar-strip")
            self.search_entry = Gtk.Entry(placeholder_text="بحث في العناوين والأمثلة (يتجاهل التشكيل والهمزات)...")
            self.search_entry.set_hexpand(True)
            self.search_entry.connect("changed", self._on_search_changed)
            self.search_entry.connect("activate", lambda *_: self._search_step(1))
            s_key = Gtk.EventControllerKey()
            s_key.connect("key-pressed", self._on_search_entry_key)
            self.search_entry.add_controller(s_key)
            self.search_count_lbl = Gtk.Label(label="0 / 0")
            self.search_count_lbl.add_css_class("hint-label")
            btn_sprev = Gtk.Button(label="السابق", tooltip_text="النتيجة السابقة (Shift+Enter)")
            btn_sprev.connect("clicked", lambda *_: self._search_step(-1))
            btn_snext = Gtk.Button(label="التالي", tooltip_text="النتيجة التالية (Enter)")
            btn_snext.connect("clicked", lambda *_: self._search_step(1))
            btn_sclose = Gtk.Button(label="×", tooltip_text="إغلاق البحث (Esc)")
            btn_sclose.add_css_class("flat")
            btn_sclose.connect("clicked", lambda *_: self._toggle_search_bar(show=False))
            self.search_bar.append(self.search_entry)
            self.search_bar.append(self.search_count_lbl)
            self.search_bar.append(btn_sprev)
            self.search_bar.append(btn_snext)
            self.search_bar.append(btn_sclose)
            self.search_bar.set_visible(False)
            root_vbox.append(self.search_bar)

            self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
            self.paned.set_vexpand(True)
            self.paned.set_hexpand(True)
            self.paned.set_wide_handle(True)
            self.paned.set_resize_start_child(False)
            self.paned.set_shrink_start_child(True)
            self.paned.set_resize_end_child(True)
            self.paned.set_shrink_end_child(False)
            self.paned.set_position(280)
            root_vbox.append(self.paned)

            self.sidebar_scroll = Gtk.ScrolledWindow()
            self.sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.sidebar_scroll.set_size_request(180, -1)
            self.paned.set_start_child(self.sidebar_scroll)

            sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            sidebar.add_css_class("sidebar-panel")
            self.sidebar_scroll.set_child(sidebar)
            self._build_inspector(sidebar)

            self.canvas_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
            self.canvas_paned.set_hexpand(True)
            self.canvas_paned.set_vexpand(True)
            self.canvas_paned.set_wide_handle(True)
            self.canvas_paned.set_resize_start_child(True)
            self.canvas_paned.set_shrink_start_child(False)
            self.canvas_paned.set_resize_end_child(False)
            self.canvas_paned.set_shrink_end_child(True)
            self.paned.set_end_child(self.canvas_paned)

            self.canvas = Gtk.DrawingArea()
            self.canvas.set_hexpand(True)
            self.canvas.set_vexpand(True)
            self.canvas.set_focusable(True)
            self.canvas.set_draw_func(self._on_draw)
            self.canvas_paned.set_start_child(self.canvas)

            # Live Split-View Outline Editor panel (toggled via F8)
            self.live_outline_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.live_outline_box.add_css_class("sidebar-panel")
            self.live_outline_box.set_size_request(260, -1)
            lo_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lo_lbl = Gtk.Label(label="المحرر النصي المتزامن", xalign=0.0, hexpand=True)
            lo_lbl.add_css_class("section-title")
            btn_copy_txt = Gtk.Button(label="نسخ النص", tooltip_text="نسخ المخطط الحالي كنص للحافظة")
            btn_copy_txt.connect("clicked", lambda *_: self.copy_outline_text_to_clipboard())
            lo_hdr.append(lo_lbl)
            lo_hdr.append(btn_copy_txt)
            self.live_outline_box.append(lo_hdr)
            lo_hint = Gtk.Label(
                label="يدعم: ^ للعلوي، [c1..c9] للون، {rounded} للشكل، [grid=2] للشبكة، و A -> B : تسمية.",
                xalign=0.0,
            )
            lo_hint.set_wrap(True)
            lo_hint.add_css_class("hint-label")
            self.live_outline_box.append(lo_hint)
            lo_scroll, self.tv_live_outline = make_multiline_box(
                Gtk, min_height=200, on_changed=self._on_live_outline_changed
            )
            lo_scroll.set_vexpand(True)
            lo_scroll.set_max_content_height(1400)
            self.live_outline_box.append(lo_scroll)
            self.live_outline_box.set_visible(False)
            self.canvas_paned.set_end_child(self.live_outline_box)

            click_ctrl = Gtk.GestureClick()
            click_ctrl.set_button(0)
            click_ctrl.connect("pressed", self._on_canvas_pressed)
            self.canvas.add_controller(click_ctrl)

            drag_ctrl = Gtk.GestureDrag()
            drag_ctrl.set_button(0)
            drag_ctrl.connect("drag-begin", self._on_drag_begin)
            drag_ctrl.connect("drag-update", self._on_drag_update)
            drag_ctrl.connect("drag-end", self._on_drag_end)
            self.canvas.add_controller(drag_ctrl)

            motion_ctrl = Gtk.EventControllerMotion()
            motion_ctrl.connect("motion", self._on_motion)
            self.canvas.add_controller(motion_ctrl)

            scroll_ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
            scroll_ctrl.connect("scroll", self._on_scroll)
            self.canvas.add_controller(scroll_ctrl)

            key_ctrl = Gtk.EventControllerKey()
            key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            key_ctrl.connect("key-pressed", self._on_key_pressed)
            self.add_controller(key_ctrl)

            self._build_edit_popover()
            self._build_link_edit_popover()
            self._build_context_popover()

            status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            status_box.add_css_class("status-bar")
            self.status_label = Gtk.Label(xalign=0.0)
            self.status_label.set_hexpand(True)
            status_box.append(self.status_label)
            self.zoom_label = Gtk.Label(label="100%")
            status_box.append(self.zoom_label)
            root_vbox.append(status_box)

            self._update_status("جاهز — استخدم (+ فرع ↑) أو Shift+Tab للتشجير للأعلى، و Tab للأسفل")

        def _build_inspector(self, box) -> None:
            Gtk = self._Gtk

            # Contextual CustomLink editor (visible when a custom link is selected)
            self.link_inspector_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            lbl_link = Gtk.Label(label="السهم الحر المحدد", xalign=0.0)
            lbl_link.add_css_class("section-title")
            self.link_inspector_box.append(lbl_link)

            self.link_inspector_box.append(Gtk.Label(label="نص السهم (اختياري):", xalign=0.0))
            self.entry_link_label = Gtk.Entry(placeholder_text="توضيح فوق السهم...")
            self.entry_link_label.connect("changed", self._on_link_label_changed)
            self.link_inspector_box.append(self.entry_link_label)

            ldash_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ldash_row.append(Gtk.Label(label="خط متقطّع:", xalign=0.0, hexpand=True))
            self.sw_link_dashed = Gtk.Switch()
            self.sw_link_dashed.connect("notify::active", self._on_link_dashed_toggled)
            ldash_row.append(self.sw_link_dashed)
            self.link_inspector_box.append(ldash_row)

            larr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            larr_row.append(Gtk.Label(label="إظهار رأس السهم:", xalign=0.0, hexpand=True))
            self.sw_link_arrow = Gtk.Switch()
            self.sw_link_arrow.connect("notify::active", self._on_link_arrow_toggled)
            larr_row.append(self.sw_link_arrow)
            self.link_inspector_box.append(larr_row)

            btn_del_link = Gtk.Button(label="حذف هذا السهم (Delete)")
            btn_del_link.add_css_class("destructive-action")
            btn_del_link.connect("clicked", lambda *_: self.delete_selected_link())
            self.link_inspector_box.append(btn_del_link)
            self.link_inspector_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            self.link_inspector_box.set_visible(False)
            box.append(self.link_inspector_box)

            lbl_node = Gtk.Label(label="المربع المحدد", xalign=0.0)
            lbl_node.add_css_class("section-title")
            box.append(lbl_node)

            box.append(Gtk.Label(label="العنوان داخل الإطار (Enter لسطر جديد):", xalign=0.0))
            title_scroll, self.tv_title = make_multiline_box(Gtk, min_height=46, on_changed=self._on_title_changed)
            box.append(title_scroll)

            box.append(Gtk.Label(label="أمثلة / شرح تحت قوس (Enter لسطر جديد):", xalign=0.0))
            note_scroll, self.tv_note = make_multiline_box(Gtk, min_height=74, on_changed=self._on_note_changed)
            box.append(note_scroll)

            brace_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            brace_row.append(Gtk.Label(label="إظهار القوس الحاصر { :", xalign=0.0, hexpand=True))
            self.sw_brace = Gtk.Switch()
            self.sw_brace.connect("notify::active", self._on_brace_toggled)
            brace_row.append(self.sw_brace)
            box.append(brace_row)

            # Node quick actions
            act_row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            b_child = Gtk.Button(label="+ فرع ↓", hexpand=True, tooltip_text="إضافة فرع للأسفل (أو فرع مشترك عند تحديد أصلين بـ Ctrl+نقرة)")
            b_child.connect("clicked", lambda *_: self.add_child_to_selected(side="down"))
            b_up = Gtk.Button(label="+ فرع ↑", hexpand=True, tooltip_text="إضافة فرع للأعلى (Shift+Tab)")
            b_up.connect("clicked", lambda *_: self.add_child_to_selected(side="up"))
            b_sib = Gtk.Button(label="+ نظير", hexpand=True, tooltip_text="إضافة نظير في نفس الجهة")
            b_sib.connect("clicked", lambda *_: self.add_sibling_to_selected())
            act_row1.append(b_child)
            act_row1.append(b_up)
            act_row1.append(b_sib)
            box.append(act_row1)

            act_row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            b_right = Gtk.Button(label="يمين/أعلى", hexpand=True, tooltip_text="نقل الترتيب لليمين")
            b_right.connect("clicked", lambda *_: self._reorder_selected(-1))
            b_left = Gtk.Button(label="يسار/أسفل", hexpand=True, tooltip_text="نقل الترتيب لليسار")
            b_left.connect("clicked", lambda *_: self._reorder_selected(1))
            b_del = Gtk.Button(label="حذف", tooltip_text="حذف المربع المحدد (Delete)")
            b_del.add_css_class("destructive-action")
            b_del.connect("clicked", lambda *_: self.delete_selected())
            act_row2.append(b_right)
            act_row2.append(b_left)
            act_row2.append(b_del)
            box.append(act_row2)

            # Branch side (above/below parent)
            side_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            side_row.append(Gtk.Label(label="جهة الفرع:", xalign=0.0, hexpand=True))
            self.dd_side = Gtk.DropDown.new_from_strings(["تحت / يسار (عادي)", "فوق / يمين (علوي)"])
            self.dd_side.connect("notify::selected", self._on_branch_side_changed)
            side_row.append(self.dd_side)
            box.append(side_row)

            # Second parent (co-parent / فرع مشترك لأصلين)
            coparent_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.lbl_coparent = Gtk.Label(label="الأصل الثاني: لا يوجد", xalign=0.0, hexpand=True)
            self.lbl_coparent.set_ellipsize(Pango.EllipsizeMode.END)
            coparent_row.append(self.lbl_coparent)
            self.btn_set_coparent = Gtk.Button(
                label="ربط",
                tooltip_text="اختيار أصل ثانٍ لهذا الفرع ليكون مشتركاً بين أصلين",
            )
            self.btn_set_coparent.connect(
                "clicked", lambda *_: self._start_coparent_mode(self.selected_id) if self.selected_id else None
            )
            coparent_row.append(self.btn_set_coparent)
            self.btn_clear_coparent = Gtk.Button(
                label="فك",
                tooltip_text="إزالة الارتباط بالأصل الثاني",
            )
            self.btn_clear_coparent.connect("clicked", lambda *_: self._clear_selected_coparent())
            coparent_row.append(self.btn_clear_coparent)
            box.append(coparent_row)

            shape_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            shape_row.append(Gtk.Label(label="شكل الإطار:", xalign=0.0, hexpand=True))
            self.dd_shape = Gtk.DropDown.new_from_strings(["مستطيل", "دائري الحواف", "دائري متقطّع", "بدون إطار"])
            self.dd_shape.connect("notify::selected", self._on_shape_changed)
            shape_row.append(self.dd_shape)
            box.append(shape_row)

            box.append(Gtk.Label(label="لون الخلفية (ينطبق على كل المحدد):", xalign=0.0))
            swatch_row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            swatch_row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self._swatch_buttons = []
            for idx, (cname, _h_light, _h_dark) in enumerate(COLOR_SWATCHES):
                btn = Gtk.Button(tooltip_text=cname)
                btn.add_css_class("swatch-btn")
                btn.add_css_class(f"swatch-{idx}")
                btn.connect("clicked", lambda _b, i=idx: self._on_swatch_clicked(i))
                if idx < 5:
                    swatch_row1.append(btn)
                else:
                    swatch_row2.append(btn)
                self._swatch_buttons.append(btn)
            box.append(swatch_row1)
            box.append(swatch_row2)

            grid_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            grid_row.append(Gtk.Label(label="ترتيب الأبناء النهائيين:", xalign=0.0, hexpand=True))
            self.dd_leaf_cols = Gtk.DropDown.new_from_strings(["صف عادي", "عمودان (شبكة)", "3 أعمدة (شبكة)"])
            self.dd_leaf_cols.connect("notify::selected", self._on_leaf_cols_changed)
            grid_row.append(self.dd_leaf_cols)
            box.append(grid_row)

            self.btn_toggle_collapse = Gtk.Button(
                label="طيّ / فتح فروع هذا المربع (Space)",
                tooltip_text="إخفاء أو إظهار الفروع التابعة لهذا المربع مؤقتاً لتسهيل التركيز",
            )
            self.btn_toggle_collapse.connect("clicked", lambda *_: self.toggle_collapse_selected())
            box.append(self.btn_toggle_collapse)

            self.btn_release_free = Gtk.Button(
                label="إعادة هذا المربع للمحاذاة التلقائية",
                tooltip_text="يتفعّل بعد سحب مربع شجري يدوياً (بالفأرة أو الأسهم) لإعادته إلى موضعه التلقائي في الشجرة",
            )
            self.btn_release_free.connect("clicked", lambda *_: self._release_selected_free())
            box.append(self.btn_release_free)

            self.btn_clear_links = Gtk.Button(label="حذف الأسهم الحرة المرتبطة بهذا المربع")
            self.btn_clear_links.connect("clicked", lambda *_: self._clear_selected_links())
            box.append(self.btn_clear_links)

            box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            lbl_diag = Gtk.Label(label="إعدادات المخطط والمربعات", xalign=0.0)
            lbl_diag.add_css_class("section-title")
            box.append(lbl_diag)

            dir_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            dir_row.append(Gtk.Label(label="الاتجاه:", xalign=0.0, hexpand=True))
            self.dd_dir = Gtk.DropDown.new_from_strings(["عمودي (فوق وتحت)", "أفقي (يمين ويسار)"])
            self.dd_dir.connect("notify::selected", self._on_dir_changed)
            dir_row.append(self.dd_dir)
            box.append(dir_row)

            style_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            style_row.append(Gtk.Label(label="نمط الرسم:", xalign=0.0, hexpand=True))
            self.dd_style = Gtk.DropDown.new_from_strings(["يدوي (عضوي)", "هندسي نظيف"])
            self.dd_style.connect("notify::selected", self._on_style_changed)
            style_row.append(self.dd_style)
            box.append(style_row)

            conn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            conn_row.append(Gtk.Label(label="شكل الفروع:", xalign=0.0, hexpand=True))
            self.dd_conn = Gtk.DropDown.new_from_strings(["متعامد ناعم", "منحني", "مستقيم"])
            self.dd_conn.connect("notify::selected", self._on_conn_changed)
            conn_row.append(self.dd_conn)
            box.append(conn_row)

            arr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            arr_row.append(Gtk.Label(label="رؤوس أسهم على الفروع:", xalign=0.0, hexpand=True))
            self.sw_arrows = Gtk.Switch()
            self.sw_arrows.connect("notify::active", self._on_arrows_toggled)
            arr_row.append(self.sw_arrows)
            box.append(arr_row)

            emph_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            emph_row.append(Gtk.Label(label="تمييز الجذر تلقائياً (إطار مزدوج):", xalign=0.0, hexpand=True))
            self.sw_emph_root = Gtk.Switch()
            self.sw_emph_root.set_tooltip_text("يميز المربع الأصلي (الجذر) بإطار مزدوج وخط عريض أكبر قليلاً")
            self.sw_emph_root.connect("notify::active", self._on_emph_root_toggled)
            emph_row.append(self.sw_emph_root)
            box.append(emph_row)

            rarr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            rarr_row.append(Gtk.Label(label="أسهم خروج من الجذر:", xalign=0.0, hexpand=True))
            self.sw_root_arrows = Gtk.Switch()
            self.sw_root_arrows.set_tooltip_text("يُظهر أسهم الاتجاه الخارجة من المربع الأصلي لبيان أنه نقطة التفرّع")
            self.sw_root_arrows.connect("notify::active", self._on_root_arrows_toggled)
            rarr_row.append(self.sw_root_arrows)
            box.append(rarr_row)

            self._fonts_list = list_installed_fonts()
            font_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            font_row.append(Gtk.Label(label="الخط العربي:", xalign=0.0, hexpand=True))
            self.dd_font = Gtk.DropDown.new_from_strings(self._fonts_list)
            self.dd_font.connect("notify::selected", self._on_font_changed)
            font_row.append(self.dd_font)
            box.append(font_row)

            fs_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            fs_row.append(Gtk.Label(label="حجم الخط:", xalign=0.0, hexpand=True))
            self.spin_font = Gtk.SpinButton.new_with_range(10, 42, 1)
            self.spin_font.connect("value-changed", self._on_font_size_changed)
            fs_row.append(self.spin_font)
            box.append(fs_row)

            ls_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ls_row.append(Gtk.Label(label="تباعد الأسطر:", xalign=0.0, hexpand=True))
            self.spin_line_sp = Gtk.SpinButton.new_with_range(0, 24, 1)
            self.spin_line_sp.connect("value-changed", self._on_line_spacing_changed)
            ls_row.append(self.spin_line_sp)
            box.append(ls_row)

            py_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            py_row.append(Gtk.Label(label="الفراغ العمودي بالمربع:", xalign=0.0, hexpand=True))
            self.spin_pad_y = Gtk.SpinButton.new_with_range(0, 36, 1)
            self.spin_pad_y.connect("value-changed", self._on_pad_y_changed)
            py_row.append(self.spin_pad_y)
            box.append(py_row)

            px_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            px_row.append(Gtk.Label(label="الفراغ الأفقي بالمربع:", xalign=0.0, hexpand=True))
            self.spin_pad_x = Gtk.SpinButton.new_with_range(4, 50, 2)
            self.spin_pad_x.connect("value-changed", self._on_pad_x_changed)
            px_row.append(self.spin_pad_x)
            box.append(px_row)

            mh_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            mh_row.append(Gtk.Label(label="أدنى ارتفاع للمربع:", xalign=0.0, hexpand=True))
            self.spin_min_h = Gtk.SpinButton.new_with_range(16, 80, 2)
            self.spin_min_h.connect("value-changed", self._on_min_h_changed)
            mh_row.append(self.spin_min_h)
            box.append(mh_row)

            bh_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bh_row.append(Gtk.Label(label="ارتفاع القوس الحاصر:", xalign=0.0, hexpand=True))
            self.spin_brace_h = Gtk.SpinButton.new_with_range(8, 30, 1)
            self.spin_brace_h.connect("value-changed", self._on_brace_h_changed)
            bh_row.append(self.spin_brace_h)
            box.append(bh_row)

            hg_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hg_row.append(Gtk.Label(label="التباعد الأفقي:", xalign=0.0, hexpand=True))
            self.spin_hgap = Gtk.SpinButton.new_with_range(6, 140, 2)
            self.spin_hgap.connect("value-changed", self._on_hgap_changed)
            hg_row.append(self.spin_hgap)
            box.append(hg_row)

            vg_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            vg_row.append(Gtk.Label(label="التباعد العمودي:", xalign=0.0, hexpand=True))
            self.spin_vgap = Gtk.SpinButton.new_with_range(14, 180, 2)
            self.spin_vgap.connect("value-changed", self._on_vgap_changed)
            vg_row.append(self.spin_vgap)
            box.append(vg_row)

            mw_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            mw_row.append(
                Gtk.Label(
                    label="أقصى عرض للمربع (التفاف):",
                    xalign=0.0,
                    hexpand=True,
                )
            )
            self.spin_max_w = Gtk.SpinButton.new_with_range(0, 480, 20)
            self.spin_max_w.set_tooltip_text("0 = بدون التفاف تلقائي؛ مثلاً 180 أو 220 لالتفاف النص الطويل تلقائياً")
            self.spin_max_w.connect("value-changed", self._on_max_box_w_changed)
            mw_row.append(self.spin_max_w)
            box.append(mw_row)

            self._page_frame_keys = list(PAGE_FRAMES_MM.keys())
            pf_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            pf_row.append(Gtk.Label(label="إطار مقاس الصفحة:", xalign=0.0, hexpand=True))
            self.dd_page_frame = Gtk.DropDown.new_from_strings([PAGE_FRAMES_MM[k][0] for k in self._page_frame_keys])
            self.dd_page_frame.connect("notify::selected", self._on_page_frame_changed)
            pf_row.append(self.dd_page_frame)
            box.append(pf_row)

            self._depth_theme_keys = list(DEPTH_THEMES.keys())
            dt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.dd_depth_theme = Gtk.DropDown.new_from_strings([DEPTH_THEMES[k][0] for k in self._depth_theme_keys])
            self.dd_depth_theme.set_hexpand(True)
            btn_apply_theme = Gtk.Button(label="تلوين حسب المستوى")
            btn_apply_theme.connect("clicked", lambda *_: self._apply_selected_depth_theme())
            dt_row.append(self.dd_depth_theme)
            dt_row.append(btn_apply_theme)
            box.append(dt_row)

            btn_save_defaults = Gtk.Button(
                label="حفظ الخيارات الحالية كافتراضية",
                tooltip_text="حفظ جميع الخيارات الحالية كخيارات تلقائية للمخططات الجديدة",
            )
            btn_save_defaults.add_css_class("suggested-action")
            btn_save_defaults.connect("clicked", lambda *_: self._save_current_as_defaults())
            box.append(btn_save_defaults)

            btn_reset_defaults = Gtk.Button(
                label="استعادة الإعدادات الأصلية",
                tooltip_text="إلغاء الإعدادات الافتراضية المحفوظة والعودة لإعدادات البرنامج الأصلية",
            )
            btn_reset_defaults.connect("clicked", lambda *_: self._reset_saved_defaults())
            box.append(btn_reset_defaults)

            box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            hint = Gtk.Label(
                label="اختصارات سريعة:\n"
                "• Tab: إضافة فرع للأسفل (أو بنفس اتجاه الأب)\n"
                "• Shift+Tab: إضافة فرع للأعلى ↑\n"
                "• Shift+Enter: إضافة نظير\n"
                "• Enter داخل النص: سطر جديد (و --- لفاصل أفقي)\n"
                "• Ctrl+C / Ctrl+V: نسخ ولصق الفرع كاملاً\n"
                "• Ctrl+Shift+C: نسخ المخطط للحافظة (SVG / PNG)\n"
                "• Ctrl+I: استيراد نص  |  F8: محرر نصي حي\n"
                "• Ctrl+F: بحث (يتجاهل التشكيل)  |  Space: طيّ/فتح فرع\n"
                "• Ctrl+نقرة أو Shift+سحب: تحديد متعدد\n"
                "• النقر على سهم حر: تعديله أو حذفه بـ Delete\n"
                "• Ctrl+Enter في النوافذ المنبثقة: حفظ\n"
                "• Ctrl+E: فتح نافذة التصدير (Enter للحفظ)\n"
                "• Ctrl+T / Ctrl+N / Ctrl+W / Ctrl+Tab: الألسنة\n"
                "• F9: لوحة الخيارات  |  Ctrl+L: محاذاة تلقائية",
                xalign=0.0,
            )
            hint.add_css_class("hint-label")
            hint.set_wrap(True)
            box.append(hint)

        def _build_edit_popover(self) -> None:
            Gtk = self._Gtk
            Gdk = self._Gdk
            self.edit_popover = Gtk.Popover()
            self.edit_popover.set_parent(self.canvas)
            pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            pbox.set_margin_top(8)
            pbox.set_margin_bottom(8)
            pbox.set_margin_start(10)
            pbox.set_margin_end(10)
            pbox.set_size_request(280, -1)

            def attach_ctrl_enter(widget):
                kc = Gtk.EventControllerKey()
                def on_kp(_c, keyval, _code, state):
                    name = Gdk.keyval_name(keyval) or ""
                    if (state & Gdk.ModifierType.CONTROL_MASK) and name in ("Return", "KP_Enter"):
                        self._apply_popover_edit()
                        return True
                    return False
                kc.connect("key-pressed", on_kp)
                widget.add_controller(kc)

            pbox.append(Gtk.Label(label="العنوان (Enter لسطر جديد):", xalign=0.0))
            pop_title_scroll, self.pop_title = make_multiline_box(Gtk, min_height=44)
            attach_ctrl_enter(self.pop_title)
            pbox.append(pop_title_scroll)

            pbox.append(Gtk.Label(label="أمثلة تحت قوس (Enter لسطر جديد):", xalign=0.0))
            pop_note_scroll, self.pop_note = make_multiline_box(Gtk, min_height=74)
            attach_ctrl_enter(self.pop_note)
            pbox.append(pop_note_scroll)

            btn_ok = Gtk.Button(label="تم (Ctrl+Enter)")
            btn_ok.add_css_class("suggested-action")
            btn_ok.connect("clicked", lambda *_: self._apply_popover_edit())
            pbox.append(btn_ok)

            self.edit_popover.set_child(pbox)

        def _build_link_edit_popover(self) -> None:
            Gtk = self._Gtk
            self.link_popover = Gtk.Popover()
            self.link_popover.set_parent(self.canvas)
            pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            pbox.set_margin_top(8)
            pbox.set_margin_bottom(8)
            pbox.set_margin_start(10)
            pbox.set_margin_end(10)
            pbox.set_size_request(250, -1)

            pbox.append(Gtk.Label(label="نص السهم الحر:", xalign=0.0))
            self.pop_link_label = Gtk.Entry(placeholder_text="توضيح فوق السهم...")
            self.pop_link_label.connect("activate", lambda *_: self._apply_link_popover_edit())
            pbox.append(self.pop_link_label)

            self.pop_link_dashed = Gtk.CheckButton(label="خط متقطّع (Dashed)")
            pbox.append(self.pop_link_dashed)

            self.pop_link_arrow = Gtk.CheckButton(label="إظهار رأس السهم")
            pbox.append(self.pop_link_arrow)

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_del = Gtk.Button(label="حذف", hexpand=True)
            btn_del.add_css_class("destructive-action")
            btn_del.connect(
                "clicked", lambda *_: (self.link_popover.popdown(), self.delete_selected_link())
            )
            btn_ok = Gtk.Button(label="تم (Enter)", hexpand=True)
            btn_ok.add_css_class("suggested-action")
            btn_ok.connect("clicked", lambda *_: self._apply_link_popover_edit())
            btn_row.append(btn_del)
            btn_row.append(btn_ok)
            pbox.append(btn_row)

            self.link_popover.set_child(pbox)

        def _build_context_popover(self) -> None:
            Gtk = self._Gtk
            self.ctx_popover = Gtk.Popover()
            self.ctx_popover.set_parent(self.canvas)
            self.ctx_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.ctx_box.set_margin_top(6)
            self.ctx_box.set_margin_bottom(6)
            self.ctx_box.set_margin_start(6)
            self.ctx_box.set_margin_end(6)
            self.ctx_popover.set_child(self.ctx_box)

        def _open_context_menu(
            self, sx: float, sy: float, hit_id: Optional[str], hit_link_id: Optional[str] = None
        ) -> None:
            Gtk = self._Gtk
            child = self.ctx_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.ctx_box.remove(child)
                child = nxt

            def add_item(label: str, cb, destructive: bool = False) -> None:
                b = Gtk.Button(label=label)
                b.add_css_class("flat")
                if destructive:
                    b.add_css_class("destructive-action")
                b.connect("clicked", lambda *_: (self.ctx_popover.popdown(), cb()))
                self.ctx_box.append(b)

            if hit_id and hit_id in self.diagram.nodes:
                node = self.diagram.nodes[hit_id]
                if len(self.selected_ids) == 2 and hit_id in self.selected_ids:
                    add_item("+ إضافة فرع مشترك للأصلين ↓", lambda: self.add_shared_child_to_selected(side="down"))
                    add_item("+ إضافة فرع مشترك للأصلين ↑", lambda: self.add_shared_child_to_selected(side="up"))
                add_item("تعديل النص والأمثلة", lambda: self._open_edit_popover(hit_id))
                add_item("+ إضافة فرع للأسفل ↓", lambda: self.add_child_to_selected(side="down"))
                add_item("+ إضافة فرع للأعلى ↑", lambda: self.add_child_to_selected(side="up"))
                if not node.is_free:
                    add_item("+ إضافة نظير", self.add_sibling_to_selected)
                if node.parent_id is not None and not node.is_free:
                    flip_lbl = "نقل الفرع للأسفل ↓" if node.branch_side == "up" else "نقل الفرع للأعلى ↑"
                    new_side = "down" if node.branch_side == "up" else "up"
                    add_item(flip_lbl, lambda s=new_side: self._flip_selected_side(s))
                if node.children:
                    col_lbl = "فتح الفروع المطوية (Space)" if node.collapsed else "طيّ فروع هذا المربع (Space)"
                    add_item(col_lbl, self.toggle_collapse_selected)
                add_item("تحديد كل النظراء", lambda nid=hit_id: self.select_siblings_of(nid))
                add_item("تحديد كل عقد هذا المستوى", lambda nid=hit_id: self.select_same_depth_as(nid))
                add_item("نسخ الفرع (Ctrl+C)", self.copy_selected_subtree)
                if self._node_clipboard is not None:
                    add_item("لصق الفرع هنا (Ctrl+V)", self.paste_subtree_to_selected)
                add_item("نقل إلى أب آخر", lambda nid=hit_id: self._start_reparent_mode(nid))
                if node.parent_id is not None and not node.is_free:
                    if node.co_parent_id and node.co_parent_id in self.diagram.nodes:
                        add_item("تغيير الأصل الثاني", lambda nid=hit_id: self._start_coparent_mode(nid))
                        add_item("فك الارتباط بالأصل الثاني", self._clear_selected_coparent)
                    else:
                        add_item("ربط بأصل ثانٍ (فرع مشترك)", lambda nid=hit_id: self._start_coparent_mode(nid))
                if (not node.is_free) and (node.free_pos is not None):
                    add_item("إعادة للمحاذاة التلقائية", self._release_selected_free)
                add_item(
                    "ربط بسهم مع مربع آخر",
                    lambda: (
                        setattr(self, "reparent_src_id", None),
                        setattr(self, "coparent_src_id", None),
                        self.btn_connect.set_active(True),
                        setattr(self, "connect_src_id", hit_id),
                        self.canvas.queue_draw(),
                    ),
                )
                add_item("حذف المربع", self.delete_selected, destructive=True)
            elif hit_link_id and self.diagram.get_link(hit_link_id) is not None:
                lk = self.diagram.get_link(hit_link_id)
                add_item("تعديل نص السهم", lambda lid=hit_link_id: self._open_link_edit_popover(lid))
                add_item(
                    "تبديل إلى خط متصل" if lk.dashed else "تبديل إلى خط متقطّع",
                    self._toggle_selected_link_dashed,
                )
                add_item(
                    "إخفاء رأس السهم" if lk.arrow else "إظهار رأس السهم",
                    self._toggle_selected_link_arrow,
                )
                add_item("حذف السهم", self.delete_selected_link, destructive=True)
            else:
                wx, wy = self.screen_to_world(sx, sy)
                self._context_world_pos = (wx, wy)
                add_item("+ إضافة مربع حر هنا", lambda: self.add_free_box(pos=self._context_world_pos))
                if self._node_clipboard is not None:
                    add_item("لصق الفرع المنسوخ (Ctrl+V)", self.paste_subtree_to_selected)
                add_item("استيراد مخطط من نص (Ctrl+I)", self._show_outline_import_dialog)
                add_item("نسخ المخطط كنص للحافظة", self.copy_outline_text_to_clipboard)
                add_item("إعادة محاذاة الشجرة تلقائياً", self.auto_layout_all)
                add_item("ملاءمة المخطط للشاشة", self.fit_to_view)

            rect = self._Gdk.Rectangle()
            rect.x = int(sx)
            rect.y = int(sy)
            rect.width = 1
            rect.height = 1
            self.ctx_popover.set_pointing_to(rect)
            self.ctx_popover.popup()

        def screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
            return ((sx - self.pan_x) / self.zoom, (sy - self.pan_y) / self.zoom)

        def world_to_screen(self, wx: float, wy: float) -> Tuple[float, float]:
            return (wx * self.zoom + self.pan_x, wy * self.zoom + self.pan_y)

        def hit_test(self, wx: float, wy: float) -> Optional[str]:
            for node in reversed(list(self.diagram.nodes.values())):
                if not self.diagram.is_node_visible(node.id):
                    continue
                if (
                    node.x - node.w / 2.0 - 4 <= wx <= node.x + node.w / 2.0 + 4
                    and node.y - node.h / 2.0 - 4 <= wy <= node.y + node.h / 2.0 + 4
                ):
                    return node.id
            return None

        def fit_to_view(self) -> bool:
            w = self.canvas.get_width()
            h = self.canvas.get_height()
            if w < 50 or h < 50:
                return False
            self.layout_engine.layout(self.diagram)
            bx, by, bw, bh = self.layout_engine.get_bounds(self.diagram, margin=50.0)
            if bw <= 0 or bh <= 0:
                return False
            self.zoom = min(1.35, max(0.25, min(w / bw, h / bh)))
            cx = bx + bw / 2.0
            cy = by + bh / 2.0
            self.pan_x = w / 2.0 - cx * self.zoom
            self.pan_y = h / 2.0 - cy * self.zoom
            self.zoom_label.set_text(f"{int(self.zoom * 100)}%")
            self.canvas.queue_draw()
            return False

        def _push_undo(self) -> None:
            self.undo_stack.append(copy.deepcopy(self.diagram.to_dict()))
            if len(self.undo_stack) > 60:
                self.undo_stack.pop(0)
            self.redo_stack.clear()
            self._mark_dirty()

        def undo(self) -> None:
            if not self.undo_stack:
                return
            self.redo_stack.append(copy.deepcopy(self.diagram.to_dict()))
            self.diagram = Diagram.from_dict(self.undo_stack.pop())
            if self.selected_id not in self.diagram.nodes:
                self.selected_id = self.diagram.root_ids[0] if self.diagram.root_ids else None
            if self.diagram.get_link(self.selected_link_id) is None:
                self.selected_link_id = None
            self._relayout_and_redraw()
            self._sync_inspector()

        def redo(self) -> None:
            if not self.redo_stack:
                return
            self.undo_stack.append(copy.deepcopy(self.diagram.to_dict()))
            self.diagram = Diagram.from_dict(self.redo_stack.pop())
            if self.selected_id not in self.diagram.nodes:
                self.selected_id = self.diagram.root_ids[0] if self.diagram.root_ids else None
            if self.diagram.get_link(self.selected_link_id) is None:
                self.selected_link_id = None
            self._relayout_and_redraw()
            self._sync_inspector()

        def _relayout_and_redraw(self) -> None:
            self.layout_engine.layout(self.diagram)
            self.canvas.queue_draw()
            self._sync_live_outline()

        def _update_status(self, msg: str) -> None:
            self.status_label.set_text(f"{msg}   |   العناصر: {len(self.diagram.nodes)}")

        def _on_draw(self, _area, cr: cairo.Context, width: int, height: int) -> None:
            if self.dark_canvas:
                cr.set_source_rgb(0.067, 0.078, 0.098)
            else:
                cr.set_source_rgb(0.985, 0.985, 0.988)
            cr.rectangle(0, 0, width, height)
            cr.fill()

            self._draw_dot_grid(cr, width, height)

            cr.save()
            cr.translate(self.pan_x, self.pan_y)
            cr.scale(self.zoom, self.zoom)
            m_rect = (
                (self._marquee_start[0], self._marquee_start[1], self._marquee_end[0], self._marquee_end[1])
                if (self._marquee_start is not None and self._marquee_end is not None)
                else None
            )
            self.renderer.render(
                cr,
                self.diagram,
                dark_canvas=self.dark_canvas,
                selected_id=self.selected_id,
                selected_ids=self.selected_ids,
                hover_id=self.hover_id,
                selected_link_id=self.selected_link_id,
                hover_link_id=self.hover_link_id,
                connect_src_id=self.connect_src_id or self.reparent_src_id or self.coparent_src_id,
                guides=self._active_guides,
                show_page_frame=True,
                marquee_rect=m_rect,
            )
            cr.restore()

        def _draw_dot_grid(self, cr: cairo.Context, width: int, height: int) -> None:
            step = 28.0 * self.zoom
            if step < 12.0:
                return
            ox = self.pan_x % step
            oy = self.pan_y % step
            if self.dark_canvas:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.06)
            else:
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.07)
            x = ox
            while x < width:
                y = oy
                while y < height:
                    cr.rectangle(x, y, 1.5, 1.5)
                    y += step
                x += step
            cr.fill()

        def _hit_test_link_world(self, wx: float, wy: float) -> Optional[str]:
            thresh = max(9.0, 9.0 / max(self.zoom, 0.25))
            return self.renderer.hit_test_link(self.diagram, wx, wy, threshold=thresh)

        def _on_canvas_pressed(self, gesture, n_press: int, x: float, y: float) -> None:
            self.canvas.grab_focus()
            btn = gesture.get_current_button()
            wx, wy = self.screen_to_world(x, y)
            hit = self.hit_test(wx, wy)
            hit_link = None if hit else self._hit_test_link_world(wx, wy)

            if btn == 3:
                if hit:
                    self.selected_id = hit
                    if hit not in self.selected_ids or len(self.selected_ids) < 2:
                        self.selected_ids = {hit}
                    self.selected_link_id = None
                elif hit_link:
                    self.selected_id = None
                    self.selected_ids = set()
                    self.selected_link_id = hit_link
                else:
                    self.selected_id = None
                    self.selected_ids = set()
                    self.selected_link_id = None
                self._sync_inspector()
                self.canvas.queue_draw()
                self._open_context_menu(x, y, hit, hit_link)
                return

            if self.reparent_src_id is not None:
                if hit:
                    src_id = self.reparent_src_id
                    if hit == src_id or hit in self.diagram.collect_subtree_ids(src_id):
                        self._update_status("لا يمكن نقل المربع إلى نفسه أو إلى أحد فروعه (اضغط Esc للإلغاء)")
                        return
                    self._push_undo()
                    if self.diagram.reparent_node(src_id, hit):
                        self.selected_id = src_id
                        self.selected_link_id = None
                        self.reparent_src_id = None
                        self._relayout_and_redraw()
                        self._sync_inspector()
                        self._update_status("تم نقل المربع إلى الأب الجديد")
                    else:
                        self.reparent_src_id = None
                        self.canvas.queue_draw()
                else:
                    self._update_status("انقر على مربع آخر ليكون الأب الجديد (أو اضغط Esc للإلغاء)")
                return

            if self.coparent_src_id is not None:
                if hit:
                    src_id = self.coparent_src_id
                    src_node = self.diagram.nodes.get(src_id)
                    if (
                        src_node is None
                        or hit == src_id
                        or hit == src_node.parent_id
                        or hit in self.diagram.collect_subtree_ids(src_id)
                    ):
                        self._update_status("اختر مربعاً آخر غير الأصل الأول وغير فروعه ليكون الأصل الثاني (Esc للإلغاء)")
                        return
                    self._push_undo()
                    if self.diagram.set_co_parent(src_id, hit):
                        self.selected_id = src_id
                        self.selected_ids = {src_id}
                        self.selected_link_id = None
                        self.coparent_src_id = None
                        self._relayout_and_redraw()
                        self._sync_inspector()
                        self._update_status("تم ربط المربع بالأصل الثاني (فرع مشترك)")
                    else:
                        self.coparent_src_id = None
                        self.canvas.queue_draw()
                else:
                    self._update_status("انقر على المربع الذي سيكون الأصل الثاني (أو اضغط Esc للإلغاء)")
                return

            if self.connect_mode:
                if hit:
                    if self.connect_src_id is None:
                        self.connect_src_id = hit
                        self._update_status("اختر المربع الهدف لإتمام الربط بسهم (أو اضغط Esc للإلغاء)")
                    elif hit != self.connect_src_id:
                        self._push_undo()
                        lk = self.diagram.add_link(self.connect_src_id, hit)
                        self.connect_src_id = None
                        self.btn_connect.set_active(False)
                        if lk is not None:
                            self.selected_id = None
                            self.selected_link_id = lk.id
                        self._sync_inspector()
                        self._update_status("تم إنشاء سهم ربط — انقر عليه لتعديل نصه أو نمطه")
                    self.canvas.queue_draw()
                return

            state = gesture.get_current_event_state()
            ctrl_down = bool(state & self._Gdk.ModifierType.CONTROL_MASK)
            if hit:
                if ctrl_down:
                    if hit in self.selected_ids:
                        self.selected_ids.discard(hit)
                        self.selected_id = next(iter(self.selected_ids), None)
                    else:
                        self.selected_ids.add(hit)
                        self.selected_id = hit
                else:
                    self.selected_id = hit
                    self.selected_ids = {hit}
                self.selected_link_id = None
            elif hit_link:
                self.selected_id = None
                self.selected_ids = set()
                self.selected_link_id = hit_link
            else:
                if not ctrl_down:
                    self.selected_id = None
                    self.selected_ids = set()
                self.selected_link_id = None
            self._sync_inspector()
            self.canvas.queue_draw()

            if n_press == 2 and hit:
                self._open_edit_popover(hit)
            elif n_press == 2 and hit_link:
                self._open_link_edit_popover(hit_link)

        def _on_drag_begin(self, gesture, start_x: float, start_y: float) -> None:
            btn = gesture.get_current_button()
            if btn == 3:
                self._drag_mode = None
                return
            wx, wy = self.screen_to_world(start_x, start_y)
            hit = self.hit_test(wx, wy)
            self._drag_moved = False
            self._active_guides = []

            state = gesture.get_current_event_state()
            shift_down = bool(state & self._Gdk.ModifierType.SHIFT_MASK)
            if btn == 1 and hit is None and shift_down:
                self._drag_mode = "marquee"
                self._marquee_start = (wx, wy)
                self._marquee_end = (wx, wy)
            elif btn == 2 or (btn == 1 and hit is None):
                self._drag_mode = "pan"
                self._drag_pan_start = (self.pan_x, self.pan_y)
            elif btn == 1 and hit is not None and not self.connect_mode:
                self._drag_mode = "node"
                self._drag_node_id = hit
                node = self.diagram.nodes[hit]
                self._drag_node_start = (node.x, node.y)
                if hit not in self.selected_ids:
                    self.selected_ids = {hit}
                self.selected_id = hit
                self._drag_multi_starts = {
                    nid: (self.diagram.nodes[nid].x, self.diagram.nodes[nid].y)
                    for nid in self.selected_ids
                    if nid in self.diagram.nodes
                }
                self._sync_inspector()

        def _on_drag_update(self, _gesture, offset_x: float, offset_y: float) -> None:
            if self._drag_mode == "marquee" and self._marquee_start is not None:
                self._marquee_end = (
                    self._marquee_start[0] + offset_x / self.zoom,
                    self._marquee_start[1] + offset_y / self.zoom,
                )
                self.canvas.queue_draw()
            elif self._drag_mode == "pan":
                self.pan_x = self._drag_pan_start[0] + offset_x
                self.pan_y = self._drag_pan_start[1] + offset_y
                self.canvas.queue_draw()
            elif self._drag_mode == "node" and self._drag_node_id in self.diagram.nodes:
                if not self._drag_moved and (abs(offset_x) > 3 or abs(offset_y) > 3):
                    self._push_undo()
                    self._drag_moved = True
                if not self._drag_moved:
                    return
                raw_x = self._drag_node_start[0] + offset_x / self.zoom
                raw_y = self._drag_node_start[1] + offset_y / self.zoom
                sx, sy, guides = self.layout_engine.compute_snap(self.diagram, self._drag_node_id, raw_x, raw_y)
                dx = sx - self._drag_node_start[0]
                dy = sy - self._drag_node_start[1]
                for nid, (orig_x, orig_y) in self._drag_multi_starts.items():
                    if nid in self.diagram.nodes:
                        n = self.diagram.nodes[nid]
                        n.free_pos = [orig_x + dx, orig_y + dy]
                        n.x = orig_x + dx
                        n.y = orig_y + dy
                self._active_guides = guides
                self.canvas.queue_draw()

        def _on_drag_end(self, _gesture, _ox: float, _oy: float) -> None:
            if self._drag_mode == "marquee" and self._marquee_start and self._marquee_end:
                x0 = min(self._marquee_start[0], self._marquee_end[0])
                x1 = max(self._marquee_start[0], self._marquee_end[0])
                y0 = min(self._marquee_start[1], self._marquee_end[1])
                y1 = max(self._marquee_start[1], self._marquee_end[1])
                picked = {
                    nid
                    for nid, n in self.diagram.nodes.items()
                    if self.diagram.is_node_visible(nid) and (x0 <= n.x <= x1 and y0 <= n.y <= y1)
                }
                self.selected_ids = picked
                self.selected_id = next(iter(picked), None)
                self.selected_link_id = None
                self._marquee_start = None
                self._marquee_end = None
                self._sync_inspector()
                if picked:
                    self._update_status(f"تم تحديد {len(picked)} مربع")
            elif self._drag_mode == "node" and self._drag_moved:
                self._sync_inspector()
                self._update_status("تم نقل المربعات بحرية مع توجيه الفروع تلقائياً")
            self._drag_mode = None
            self._drag_node_id = None
            self._drag_multi_starts = {}
            self._active_guides = []
            self.canvas.queue_draw()

        def _on_motion(self, _ctrl, x: float, y: float) -> None:
            wx, wy = self.screen_to_world(x, y)
            hit = self.hit_test(wx, wy)
            hit_link = None if hit else self._hit_test_link_world(wx, wy)
            if hit != self.hover_id or hit_link != self.hover_link_id:
                self.hover_id = hit
                self.hover_link_id = hit_link
                self.canvas.queue_draw()

        def _on_scroll(self, ctrl, _dx: float, dy: float) -> bool:
            state = ctrl.get_current_event_state()
            if state & self._Gdk.ModifierType.CONTROL_MASK:
                factor = 1.12 if dy < 0 else (1.0 / 1.12)
                cx = self.canvas.get_width() / 2.0
                cy = self.canvas.get_height() / 2.0
                wx, wy = self.screen_to_world(cx, cy)
                self.zoom = max(0.2, min(3.5, self.zoom * factor))
                self.pan_x = cx - wx * self.zoom
                self.pan_y = cy - wy * self.zoom
                self.zoom_label.set_text(f"{int(self.zoom * 100)}%")
                self.canvas.queue_draw()
                return True
            else:
                self.pan_y -= dy * 38.0
                self.canvas.queue_draw()
                return True

        def _on_key_pressed(self, _ctrl, keyval: int, keycode: int, state) -> bool:
            Gdk = self._Gdk
            Gtk = self._Gtk
            name = Gdk.keyval_name(keyval) or ""
            letter = resolve_shortcut_letter(name, keycode)
            ctrl_down = bool(state & Gdk.ModifierType.CONTROL_MASK)
            shift_down = bool(state & Gdk.ModifierType.SHIFT_MASK)

            # Global shortcuts that work regardless of Arabic/English layout OR text focus
            if name == "F9":
                self.btn_sidebar.set_active(not self.btn_sidebar.get_active())
                return True
            if name == "F8":
                self.btn_live_outline.set_active(not self.btn_live_outline.get_active())
                return True
            if ctrl_down and letter == "f":
                self._toggle_search_bar(show=True)
                return True
            if ctrl_down and letter == "s":
                self._save_file(save_as=shift_down)
                return True
            if ctrl_down and letter == "o":
                self._open_file_dialog()
                return True
            if ctrl_down and letter in ("n", "t"):
                self._new_diagram()
                return True
            if ctrl_down and letter == "w":
                self._request_close_tab(self.active_tab_idx)
                return True
            if ctrl_down and (name == "Page_Down" or (name == "Tab" and not shift_down)):
                self._switch_tab_relative(1)
                return True
            if ctrl_down and (name in ("Page_Up", "ISO_Left_Tab") or (name == "Tab" and shift_down)):
                self._switch_tab_relative(-1)
                return True
            if ctrl_down and shift_down and letter == "c":
                self.copy_diagram_to_clipboard()
                return True
            if ctrl_down and letter == "i":
                self._show_outline_import_dialog()
                return True
            if ctrl_down and letter == "e":
                self._show_export_dialog()
                return True
            if ctrl_down and letter == "l":
                self.auto_layout_all()
                return True
            if ctrl_down and (letter == "0" or name in ("0", "KP_0")):
                self.fit_to_view()
                return True

            # Let TextView / Entry handle typing and text-editing shortcuts (Ctrl+C/V/A/Z)
            focus = self.get_focus()
            if isinstance(focus, (Gtk.Editable, Gtk.TextView)):
                return False

            if name == "Escape":
                self.connect_src_id = None
                self.reparent_src_id = None
                self.coparent_src_id = None
                self.btn_connect.set_active(False)
                self._update_status("تم الإلغاء")
                self.canvas.queue_draw()
                return True
            if ctrl_down and letter == "c" and not shift_down:
                self.copy_selected_subtree()
                return True
            if ctrl_down and letter == "v" and not shift_down:
                self.paste_subtree_to_selected()
                return True
            if ctrl_down and letter == "z":
                if shift_down:
                    self.redo()
                else:
                    self.undo()
                return True
            if ctrl_down and letter == "y":
                self.redo()
                return True
            if ctrl_down and shift_down and letter == "a":
                self.add_free_box()
                return True
            if name == "ISO_Left_Tab" or (name == "Tab" and shift_down):
                self.add_child_to_selected(side="up")
                return True
            if name == "Tab":
                self.add_child_to_selected(side=None)
                return True
            if (name == "Return" and shift_down) or name == "Insert":
                self.add_sibling_to_selected()
                return True
            if name in ("Return", "F2"):
                if self.selected_link_id and self.diagram.get_link(self.selected_link_id):
                    self._open_link_edit_popover(self.selected_link_id)
                    return True
                if self.selected_id:
                    self._open_edit_popover(self.selected_id)
                    return True
            if name in ("Delete", "BackSpace"):
                if self.selected_link_id and self.diagram.get_link(self.selected_link_id):
                    self.delete_selected_link()
                    return True
                if self.selected_id:
                    self.delete_selected()
                    return True
            if name == "space" and not ctrl_down and self.selected_id:
                self.toggle_collapse_selected()
                return True
            if letter == "c" and not ctrl_down:
                self.btn_connect.set_active(not self.btn_connect.get_active())
                return True
            if name in ("Left", "Right", "Up", "Down") and self.selected_id:
                step = 2.0 if shift_down else 10.0
                dx = -step if name == "Left" else (step if name == "Right" else 0.0)
                dy = -step if name == "Up" else (step if name == "Down" else 0.0)
                self._push_undo()
                node = self.diagram.nodes[self.selected_id]
                node.free_pos = [node.x + dx, node.y + dy]
                node.x += dx
                node.y += dy
                self._sync_inspector()
                self.canvas.queue_draw()
                return True
            return False

        def _open_edit_popover(self, nid: str) -> None:
            node = self.diagram.nodes.get(nid)
            if not node:
                return
            sx, sy = self.world_to_screen(node.x, node.y)
            rect = self._Gdk.Rectangle()
            rect.x = int(sx)
            rect.y = int(sy)
            rect.width = 1
            rect.height = 1
            self.edit_popover.set_pointing_to(rect)
            set_textview_text(self.pop_title, node.title)
            set_textview_text(self.pop_note, node.note)
            self.edit_popover.popup()
            self.pop_title.grab_focus()
            buf = self.pop_title.get_buffer()
            buf.select_range(buf.get_start_iter(), buf.get_end_iter())

        def _apply_popover_edit(self) -> None:
            if self.selected_id and self.selected_id in self.diagram.nodes:
                self._push_undo()
                node = self.diagram.nodes[self.selected_id]
                node.title = get_textview_text(self.pop_title)
                node.note = get_textview_text(self.pop_note)
                self._relayout_and_redraw()
                self._sync_inspector()
            self.edit_popover.popdown()
            self.canvas.grab_focus()

        def _open_link_edit_popover(self, link_id: str) -> None:
            lk = self.diagram.get_link(link_id)
            if not lk:
                return
            geom = self.renderer.custom_link_geometry(self.diagram, lk)
            if not geom:
                return
            mid_x, mid_y = self.renderer.custom_link_midpoint(geom)
            sx, sy = self.world_to_screen(mid_x, mid_y)
            rect = self._Gdk.Rectangle()
            rect.x = int(sx)
            rect.y = int(sy)
            rect.width = 1
            rect.height = 1
            self.selected_id = None
            self.selected_link_id = lk.id
            self._sync_inspector()
            self.link_popover.set_pointing_to(rect)
            self.pop_link_label.set_text(lk.label)
            self.pop_link_dashed.set_active(lk.dashed)
            self.pop_link_arrow.set_active(lk.arrow)
            self.link_popover.popup()
            self.pop_link_label.grab_focus()
            self.pop_link_label.select_region(0, -1)

        def _apply_link_popover_edit(self) -> None:
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is not None:
                self._push_undo()
                lk.label = self.pop_link_label.get_text()
                lk.dashed = self.pop_link_dashed.get_active()
                lk.arrow = self.pop_link_arrow.get_active()
                self._sync_inspector()
                self.canvas.queue_draw()
                self._update_status("تم تحديث خصائص السهم الحر")
            self.link_popover.popdown()
            self.canvas.grab_focus()

        def delete_selected_link(self) -> None:
            if not self.selected_link_id or self.diagram.get_link(self.selected_link_id) is None:
                return
            self._push_undo()
            self.diagram.delete_link(self.selected_link_id)
            self.selected_link_id = None
            self._sync_inspector()
            self.canvas.queue_draw()
            self._update_status("تم حذف السهم الحر")

        def _toggle_selected_link_dashed(self) -> None:
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is None:
                return
            self._push_undo()
            lk.dashed = not lk.dashed
            self._sync_inspector()
            self.canvas.queue_draw()

        def _toggle_selected_link_arrow(self) -> None:
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is None:
                return
            self._push_undo()
            lk.arrow = not lk.arrow
            self._sync_inspector()
            self.canvas.queue_draw()

        def _on_link_label_changed(self, entry) -> None:
            if self._updating_ui:
                return
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is None:
                return
            lk.label = entry.get_text()
            self._mark_dirty()
            self.canvas.queue_draw()

        def _on_link_dashed_toggled(self, sw, _pspec) -> None:
            if self._updating_ui:
                return
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is None:
                return
            self._push_undo()
            lk.dashed = sw.get_active()
            self.canvas.queue_draw()

        def _on_link_arrow_toggled(self, sw, _pspec) -> None:
            if self._updating_ui:
                return
            lk = self.diagram.get_link(self.selected_link_id)
            if lk is None:
                return
            self._push_undo()
            lk.arrow = sw.get_active()
            self.canvas.queue_draw()

        def copy_selected_subtree(self) -> None:
            if not self.selected_id or self.selected_id not in self.diagram.nodes:
                self._update_status("حدّد مربعاً أولاً لنسخه مع شجرته الفرعية")
                return
            payload = self.diagram.serialize_subtree(self.selected_id)
            if payload is None:
                return
            self._node_clipboard = payload
            title = self.diagram.nodes[self.selected_id].title.splitlines()[0] if self.diagram.nodes[self.selected_id].title else "مربع"
            count = len(payload["nodes"])
            self._update_status(f"تم نسخ «{title}» ({count} عنصر) — استخدم Ctrl+V للصق")

        def paste_subtree_to_selected(self) -> None:
            if not self._node_clipboard:
                self._update_status("لا يوجد فرع منسوخ في الحافظة الداخلية")
                return
            self._push_undo()
            target_parent = self.selected_id if (self.selected_id in self.diagram.nodes) else None
            pasted = self.diagram.paste_subtree(self._node_clipboard, target_parent_id=target_parent)
            if pasted is None:
                return
            self.selected_id = pasted.id
            self.selected_link_id = None
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status(f"تم لصق «{pasted.title.splitlines()[0] if pasted.title else 'مربع'}» مع فروعه")

        def _start_reparent_mode(self, nid: str) -> None:
            if nid not in self.diagram.nodes:
                return
            self.connect_src_id = None
            self.coparent_src_id = None
            if self.btn_connect.get_active():
                self.btn_connect.set_active(False)
            self.reparent_src_id = nid
            title = self.diagram.nodes[nid].title.splitlines()[0] if self.diagram.nodes[nid].title else "المربع"
            self._update_status(f"وضع النقل: انقر على المربع الأب الجديد لنقل «{title}» إليه (أو Esc للإلغاء)")
            self.canvas.queue_draw()

        def _start_coparent_mode(self, nid: str) -> None:
            if nid not in self.diagram.nodes:
                return
            node = self.diagram.nodes[nid]
            if node.is_free or node.parent_id is None:
                self._update_status("يجب أن يكون للمربع أصل أول قبل ربطه بأصل ثانٍ")
                return
            self.connect_src_id = None
            self.reparent_src_id = None
            if self.btn_connect.get_active():
                self.btn_connect.set_active(False)
            self.coparent_src_id = nid
            title = node.title.splitlines()[0] if node.title else "المربع"
            self._update_status(f"وضع الأصل الثاني: انقر على الأصل الثاني لـ «{title}» (أو Esc للإلغاء)")
            self.canvas.queue_draw()

        def _clear_selected_coparent(self) -> None:
            if not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            node = self.diagram.nodes[self.selected_id]
            if not node.co_parent_id:
                return
            self._push_undo()
            self.diagram.set_co_parent(node.id, None)
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status("تم فك الارتباط بالأصل الثاني")

        def add_shared_child_to_selected(self, side: Optional[str] = None) -> None:
            valid = [nid for nid in self.selected_ids if nid in self.diagram.nodes and not self.diagram.nodes[nid].is_free]
            if len(valid) != 2:
                self._update_status("حدّد أصلين اثنين (بـ Ctrl+نقرة) لإضافة فرع مشترك بينهما")
                return
            self._push_undo()
            node = self.diagram.add_shared_child(valid[0], valid[1], title="فرع مشترك", branch_side=side)
            if node is None:
                return
            self.selected_id = node.id
            self.selected_ids = {node.id}
            self._relayout_and_redraw()
            self._sync_inspector()
            self._open_edit_popover(node.id)
            self._update_status("تمت إضافة فرع مشترك للأصلين — اضغط Shift+Enter لإضافة نظير مشترك آخر")

        def copy_diagram_to_clipboard(
            self, bg_mode: Optional[str] = None, fmt: Optional[str] = None
        ) -> None:
            Gdk = self._Gdk
            GLib = self._GLib
            resolved_fmt = fmt if fmt is not None else str(self.user_config.get("clipboard_format", "svg"))
            if resolved_fmt not in ("svg", "png"):
                resolved_fmt = "svg"
            default_bg = "transparent" if resolved_fmt == "svg" else "white"
            bg = bg_mode if bg_mode is not None else str(self.user_config.get("clipboard_bg", default_bg))
            if bg not in ("white", "transparent"):
                bg = default_bg

            if bg_mode is not None or fmt is not None:
                self.user_config["clipboard_format"] = resolved_fmt
                self.user_config["clipboard_bg"] = bg
                save_user_config(self.user_config)

            try:
                display = Gdk.Display.get_default()
                if display is None:
                    self._update_status("تعذّر الوصول إلى حافظة النظام")
                    return
                clipboard = display.get_clipboard()
                bg_ar = "خلفية شفافة" if bg == "transparent" else "خلفية بيضاء"

                if resolved_fmt == "svg":
                    svg_bytes = render_diagram_to_svg_bytes(self.diagram, bg_mode=bg)
                    svg_gbytes = GLib.Bytes.new(svg_bytes)
                    svg_provider = Gdk.ContentProvider.new_for_bytes("image/svg+xml", svg_gbytes)
                    # Include PNG as automatic fallback for apps that only accept raster clipboard images
                    if hasattr(Gdk.ContentProvider, "new_union"):
                        png_bytes = render_diagram_to_png_bytes(self.diagram, bg_mode=bg, scale=3.0)
                        png_provider = Gdk.ContentProvider.new_for_bytes("image/png", GLib.Bytes.new(png_bytes))
                        provider = Gdk.ContentProvider.new_union([svg_provider, png_provider])
                    else:
                        provider = svg_provider
                    clipboard.set_content(provider)
                    self._update_status(f"تم نسخ المخطط كـ SVG متجهي إلى الحافظة ({bg_ar})")
                else:
                    png_bytes = render_diagram_to_png_bytes(self.diagram, bg_mode=bg, scale=3.0)
                    gbytes = GLib.Bytes.new(png_bytes)
                    if hasattr(Gdk.ContentProvider, "new_for_bytes"):
                        provider = Gdk.ContentProvider.new_for_bytes("image/png", gbytes)
                        clipboard.set_content(provider)
                    else:
                        tex = Gdk.Texture.new_from_bytes(gbytes)
                        clipboard.set_texture(tex)
                    self._update_status(f"تم نسخ المخطط كصورة PNG عالية الدقة إلى الحافظة ({bg_ar})")
            except Exception as exc:
                self._update_status(f"تعذّر نسخ الصورة إلى الحافظة: {exc}")

        def add_child_to_selected(self, side: Optional[str] = None) -> None:
            valid_sel = [nid for nid in self.selected_ids if nid in self.diagram.nodes and not self.diagram.nodes[nid].is_free]
            if len(valid_sel) == 2:
                self.add_shared_child_to_selected(side=side)
                return
            self._push_undo()
            parent_id = (
                self.selected_id
                if (self.selected_id in self.diagram.nodes)
                else (self.diagram.root_ids[0] if self.diagram.root_ids else None)
            )
            node = self.diagram.add_node("فرع جديد", parent_id=parent_id, branch_side=side)
            self.selected_id = node.id
            self.selected_ids = {node.id}
            self._relayout_and_redraw()
            self._sync_inspector()
            self._open_edit_popover(node.id)

        def add_sibling_to_selected(self) -> None:
            if not self.selected_id or self.selected_id not in self.diagram.nodes:
                self.add_child_to_selected()
                return
            sel = self.diagram.nodes[self.selected_id]
            if sel.is_free:
                self.add_free_box()
                return
            self._push_undo()
            node = self.diagram.add_node(
                "عنصر جديد",
                parent_id=sel.parent_id,
                co_parent_id=sel.co_parent_id,
                branch_side=sel.branch_side,
            )
            self.selected_id = node.id
            self.selected_ids = {node.id}
            self._relayout_and_redraw()
            self._sync_inspector()
            self._open_edit_popover(node.id)

        def _flip_selected_side(self, side: str) -> None:
            if not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            node = self.diagram.nodes[self.selected_id]
            if node.parent_id is None or node.is_free:
                return
            self._push_undo()
            self.diagram.set_subtree_side(node.id, side)
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status("تم تغيير جهة الفرع (فوق/تحت)")

        def add_free_box(self, pos: Optional[Tuple[float, float]] = None) -> None:
            self._push_undo()
            if pos is None:
                cx = self.canvas.get_width() / 2.0
                cy = self.canvas.get_height() / 2.0
                wx, wy = self.screen_to_world(cx, cy)
                pos = (wx + random.uniform(-20, 20), wy + random.uniform(-20, 20))
            node = self.diagram.add_node(
                "مربع حر",
                is_free=True,
                free_pos=[pos[0], pos[1]],
                fill_idx=1,
            )
            self.selected_id = node.id
            self._relayout_and_redraw()
            self._sync_inspector()
            self._open_edit_popover(node.id)
            self._update_status("تمت إضافة مربع حر — اسحبه لأي موضع")

        def delete_selected(self) -> None:
            targets = [nid for nid in (self.selected_ids or ({self.selected_id} if self.selected_id else set())) if nid in self.diagram.nodes]
            if not targets:
                return
            self._push_undo()
            fallback_parent = self.diagram.nodes[targets[0]].parent_id
            for nid in targets:
                if nid in self.diagram.nodes:
                    self.diagram.delete_node(nid)
            if fallback_parent and fallback_parent in self.diagram.nodes:
                self.selected_id = fallback_parent
            elif self.diagram.root_ids:
                self.selected_id = self.diagram.root_ids[0]
            else:
                self.selected_id = next(iter(self.diagram.nodes), None)
            self.selected_ids = {self.selected_id} if self.selected_id else set()
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status(f"تم حذف {len(targets)} مربع")

        def auto_layout_all(self) -> None:
            self._push_undo()
            self.diagram.reset_all_free_positions()
            self._relayout_and_redraw()
            self._sync_inspector()
            self.fit_to_view()
            self._update_status("تمت إعادة محاذاة الشجرة تلقائياً")

        def _reorder_selected(self, delta: int) -> None:
            if not self.selected_id:
                return
            self._push_undo()
            if self.diagram.move_sibling(self.selected_id, delta):
                self._relayout_and_redraw()

        def _release_selected_free(self) -> None:
            if not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            node = self.diagram.nodes[self.selected_id]
            if node.is_free:
                return
            self._push_undo()
            node.free_pos = None
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status("أُعيد المربع إلى المحاذاة التلقائية")

        def _clear_selected_links(self) -> None:
            if not self.selected_id:
                return
            self._push_undo()
            removed = self.diagram.clear_links_for_node(self.selected_id)
            self._sync_inspector()
            self.canvas.queue_draw()
            if removed:
                self._update_status(f"تم حذف {removed} سهم/أسهم ربط حرة")

        def _sync_inspector(self) -> None:
            self._updating_ui = True
            s = self.diagram.settings
            node = self.diagram.nodes.get(self.selected_id) if self.selected_id else None
            link = self.diagram.get_link(self.selected_link_id)

            self.link_inspector_box.set_visible(link is not None)
            if link is not None:
                if self.entry_link_label.get_text() != link.label:
                    self.entry_link_label.set_text(link.label)
                self.sw_link_dashed.set_active(link.dashed)
                self.sw_link_arrow.set_active(link.arrow)

            self.tv_title.set_sensitive(node is not None)
            self.tv_note.set_sensitive(node is not None)
            self.sw_brace.set_sensitive(node is not None)
            self.dd_shape.set_sensitive(node is not None)
            self.dd_side.set_sensitive(node is not None and node.parent_id is not None and not node.is_free)

            if node:
                set_textview_text(self.tv_title, node.title)
                set_textview_text(self.tv_note, node.note)
                self.sw_brace.set_active(node.show_brace)
                self.dd_side.set_selected(1 if node.branch_side == "up" else 0)
                shapes = ["rect", "rounded", "dashed", "none"]
                self.dd_shape.set_selected(shapes.index(node.shape) if node.shape in shapes else 0)
                lc_idx = 1 if node.leaf_cols == 2 else (2 if node.leaf_cols >= 3 else 0)
                self.dd_leaf_cols.set_selected(lc_idx)
                self.dd_leaf_cols.set_sensitive(True)
                self.btn_toggle_collapse.set_sensitive(bool(node.children))
                self.btn_toggle_collapse.set_label(
                    "فتح الفروع المطوية (Space)" if node.collapsed else "طيّ فروع هذا المربع (Space)"
                )
                has_parent = (node.parent_id is not None) and (not node.is_free)
                co_node = (
                    self.diagram.nodes.get(node.co_parent_id)
                    if (node.co_parent_id and node.co_parent_id in self.diagram.nodes)
                    else None
                )
                if co_node is not None:
                    co_name = co_node.title.splitlines()[0] if co_node.title else "مربع"
                    self.lbl_coparent.set_text(f"الأصل الثاني: {co_name}")
                else:
                    self.lbl_coparent.set_text("الأصل الثاني: لا يوجد")
                self.btn_set_coparent.set_sensitive(has_parent)
                self.btn_set_coparent.set_label("تغيير" if co_node is not None else "ربط")
                self.btn_clear_coparent.set_sensitive(co_node is not None)
                self.btn_release_free.set_sensitive((not node.is_free) and (node.free_pos is not None))
                self.btn_clear_links.set_sensitive(self.diagram.has_links_for_node(node.id))
                for idx, btn in enumerate(self._swatch_buttons):
                    if idx == node.fill_idx:
                        btn.add_css_class("active-swatch")
                    else:
                        btn.remove_css_class("active-swatch")
            else:
                set_textview_text(self.tv_title, "")
                set_textview_text(self.tv_note, "")
                self.dd_leaf_cols.set_sensitive(False)
                self.lbl_coparent.set_text("الأصل الثاني: لا يوجد")
                self.btn_set_coparent.set_sensitive(False)
                self.btn_clear_coparent.set_sensitive(False)
                self.btn_toggle_collapse.set_sensitive(False)
                self.btn_release_free.set_sensitive(False)
                self.btn_clear_links.set_sensitive(False)

            self.dd_dir.set_selected(0 if s.direction == "vertical" else 1)
            self.dd_style.set_selected(0 if s.style == "sketchy" else 1)
            conns = ["orthogonal", "curved", "straight"]
            self.dd_conn.set_selected(conns.index(s.connector) if s.connector in conns else 0)
            self.sw_arrows.set_active(s.show_arrows)
            self.sw_emph_root.set_active(s.emphasize_root)
            self.sw_root_arrows.set_active(s.root_arrows)
            if s.font_family in self._fonts_list:
                self.dd_font.set_selected(self._fonts_list.index(s.font_family))
            self.spin_font.set_value(s.font_size)
            self.spin_line_sp.set_value(s.line_spacing)
            self.spin_pad_y.set_value(s.box_pad_y)
            self.spin_pad_x.set_value(s.box_pad_x)
            self.spin_min_h.set_value(s.min_box_h)
            self.spin_brace_h.set_value(s.brace_height)
            self.spin_hgap.set_value(s.h_gap)
            self.spin_vgap.set_value(s.v_gap)
            self.spin_max_w.set_value(s.max_box_w)
            pf_idx = self._page_frame_keys.index(s.page_frame) if s.page_frame in self._page_frame_keys else 0
            self.dd_page_frame.set_selected(pf_idx)

            self._updating_ui = False

        def _on_sidebar_toggled(self, btn) -> None:
            self.sidebar_scroll.set_visible(btn.get_active())

        def _on_title_changed(self, _buf) -> None:
            if self._updating_ui or not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            self.diagram.nodes[self.selected_id].title = get_textview_text(self.tv_title)
            self._mark_dirty()
            self._relayout_and_redraw()

        def _on_note_changed(self, _buf) -> None:
            if self._updating_ui or not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            self.diagram.nodes[self.selected_id].note = get_textview_text(self.tv_note)
            self._mark_dirty()
            self._relayout_and_redraw()

        def _active_target_ids(self) -> List[str]:
            ids = [nid for nid in self.selected_ids if nid in self.diagram.nodes]
            if not ids and self.selected_id and self.selected_id in self.diagram.nodes:
                ids = [self.selected_id]
            return ids

        def _on_brace_toggled(self, sw, _pspec) -> None:
            targets = self._active_target_ids()
            if self._updating_ui or not targets:
                return
            self._push_undo()
            val = sw.get_active()
            for nid in targets:
                self.diagram.nodes[nid].show_brace = val
            self._relayout_and_redraw()

        def _on_branch_side_changed(self, dd, _pspec) -> None:
            if self._updating_ui or not self.selected_id or self.selected_id not in self.diagram.nodes:
                return
            side = "up" if dd.get_selected() == 1 else "down"
            self._flip_selected_side(side)

        def _on_shape_changed(self, dd, _pspec) -> None:
            targets = self._active_target_ids()
            if self._updating_ui or not targets:
                return
            shapes = ["rect", "rounded", "dashed", "none"]
            sh = shapes[dd.get_selected()]
            self._push_undo()
            for nid in targets:
                self.diagram.nodes[nid].shape = sh
            self._relayout_and_redraw()

        def _on_swatch_clicked(self, idx: int) -> None:
            targets = self._active_target_ids()
            if not targets:
                return
            self._push_undo()
            for nid in targets:
                self.diagram.nodes[nid].fill_idx = idx
            self._sync_inspector()
            self.canvas.queue_draw()
            self._sync_live_outline()

        def _on_leaf_cols_changed(self, dd, _pspec) -> None:
            targets = self._active_target_ids()
            if self._updating_ui or not targets:
                return
            cols_map = [0, 2, 3]
            val = cols_map[dd.get_selected()]
            self._push_undo()
            for nid in targets:
                self.diagram.nodes[nid].leaf_cols = val
            self._relayout_and_redraw()

        def toggle_collapse_selected(self) -> None:
            targets = [nid for nid in self._active_target_ids() if self.diagram.nodes[nid].children]
            if not targets:
                return
            self._push_undo()
            new_state = not self.diagram.nodes[targets[0]].collapsed
            for nid in targets:
                self.diagram.nodes[nid].collapsed = new_state
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status("تم طيّ الفروع" if new_state else "تم فتح الفروع")

        def select_siblings_of(self, nid: str) -> None:
            sibs = self.diagram.get_siblings(nid)
            if not sibs:
                return
            self.selected_ids = set(sibs)
            self.selected_id = nid
            self.selected_link_id = None
            self._sync_inspector()
            self.canvas.queue_draw()
            self._update_status(f"تم تحديد {len(sibs)} من النظراء")

        def select_same_depth_as(self, nid: str) -> None:
            depth = self.diagram.get_node_depth(nid)
            same = self.diagram.get_nodes_at_depth(depth)
            if not same:
                return
            self.selected_ids = set(same)
            self.selected_id = nid
            self.selected_link_id = None
            self._sync_inspector()
            self.canvas.queue_draw()
            self._update_status(f"تم تحديد {len(same)} مربع في المستوى {depth + 1}")

        def _on_max_box_w_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.max_box_w = float(spin.get_value())
            self._mark_dirty()
            self._relayout_and_redraw()

        def _on_page_frame_changed(self, dd, _pspec) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.page_frame = self._page_frame_keys[dd.get_selected()]
            self._mark_dirty()
            self.canvas.queue_draw()

        def _apply_selected_depth_theme(self) -> None:
            key = self._depth_theme_keys[self.dd_depth_theme.get_selected()]
            self._push_undo()
            self.diagram.apply_depth_theme(key)
            self._sync_inspector()
            self.canvas.queue_draw()
            self._sync_live_outline()
            self._update_status(f"تم تطبيق التلوين التلقائي: {DEPTH_THEMES[key][0]}")

        # --- Live Split-View Outline & Copy Outline Text ---
        def _on_live_outline_toggled(self, btn) -> None:
            visible = btn.get_active()
            self.live_outline_box.set_visible(visible)
            if visible:
                self._sync_live_outline(force=True)
                w = max(600, self.canvas_paned.get_allocated_width() or 900)
                self.canvas_paned.set_position(int(w * 0.66))

        def _sync_live_outline(self, force: bool = False) -> None:
            if not hasattr(self, "live_outline_box"):
                return
            if not force and not self.live_outline_box.get_visible():
                return
            if self._syncing_outline:
                return
            self._syncing_outline = True
            try:
                txt = diagram_to_outline_text(self.diagram)
                if get_textview_text(self.tv_live_outline) != txt:
                    set_textview_text(self.tv_live_outline, txt)
            finally:
                self._syncing_outline = False

        def _on_live_outline_changed(self, _buf) -> None:
            if self._syncing_outline:
                return
            if self._outline_debounce_id:
                self._GLib.source_remove(self._outline_debounce_id)
                self._outline_debounce_id = 0
            self._outline_debounce_id = self._GLib.timeout_add(350, self._apply_live_outline_text)

        def _apply_live_outline_text(self) -> bool:
            self._outline_debounce_id = 0
            if self._syncing_outline:
                return False
            raw = get_textview_text(self.tv_live_outline)
            new_diag = parse_outline_text(raw, settings=DiagramSettings.from_dict(self.diagram.settings.to_dict()))
            if not new_diag.nodes:
                return False
            self._syncing_outline = True
            try:
                self._push_undo()
                self.diagram = new_diag
                self._current_tab().diagram = new_diag
                self.selected_id = new_diag.root_ids[0] if new_diag.root_ids else None
                self.selected_ids = {self.selected_id} if self.selected_id else set()
                self.selected_link_id = None
                self.layout_engine.layout(self.diagram)
                self.canvas.queue_draw()
                self._sync_inspector()
                self._update_status(f"تم تحديث المخطط حياً ({len(new_diag.nodes)} عنصر)")
            finally:
                self._syncing_outline = False
            return False

        def copy_outline_text_to_clipboard(self) -> None:
            txt = diagram_to_outline_text(self.diagram)
            display = self._Gdk.Display.get_default()
            if display is not None:
                display.get_clipboard().set(txt)
                self._update_status("تم نسخ نص المخطط إلى الحافظة (جاهز للذكاء الاصطناعي أو التحرير)")

        # --- Diacritic-Insensitive Quick Search (Ctrl+F) ---
        def _toggle_search_bar(self, show: Optional[bool] = None) -> None:
            target = (not self.search_bar.get_visible()) if show is None else show
            self.search_bar.set_visible(target)
            if target:
                self.search_entry.grab_focus()
                self.search_entry.select_region(0, -1)
                self._on_search_changed(self.search_entry)
            else:
                self.canvas.grab_focus()

        def _on_search_entry_key(self, _ctrl, keyval, _code, state) -> bool:
            name = self._Gdk.keyval_name(keyval) or ""
            if name == "Escape":
                self._toggle_search_bar(show=False)
                return True
            if name in ("Return", "KP_Enter") and (state & self._Gdk.ModifierType.SHIFT_MASK):
                self._search_step(-1)
                return True
            return False

        def _on_search_changed(self, entry) -> None:
            q = normalize_arabic_search(entry.get_text())
            self._search_matches = []
            self._search_idx = -1
            if q:
                for nid, node in self.diagram.nodes.items():
                    hay = normalize_arabic_search(f"{node.title} {node.note}")
                    if q in hay:
                        self._search_matches.append(nid)
            if self._search_matches:
                self._search_idx = 0
                self._focus_search_match()
            else:
                self.search_count_lbl.set_text("0 / 0")

        def _search_step(self, delta: int) -> None:
            if not self._search_matches:
                return
            self._search_idx = (self._search_idx + delta) % len(self._search_matches)
            self._focus_search_match()

        def _focus_search_match(self) -> None:
            if not (0 <= self._search_idx < len(self._search_matches)):
                return
            nid = self._search_matches[self._search_idx]
            if nid not in self.diagram.nodes:
                return
            if self.diagram.expand_ancestors(nid):
                self.layout_engine.layout(self.diagram)
            self.selected_id = nid
            self.selected_ids = {nid}
            self.selected_link_id = None
            node = self.diagram.nodes[nid]
            cw = self.canvas.get_width() or 800
            ch = self.canvas.get_height() or 600
            self.pan_x = cw / 2.0 - node.x * self.zoom
            self.pan_y = ch / 2.0 - node.y * self.zoom
            self.search_count_lbl.set_text(f"{self._search_idx + 1} / {len(self._search_matches)}")
            self._sync_inspector()
            self.canvas.queue_draw()

        # --- Auto-Save & Crash Recovery ---
        def _autosave_tick(self) -> bool:
            try:
                self._save_active_tab_state()
                dirty_tabs = [t for t in self.tabs if t.dirty]
                ap = get_autosave_path()
                if not dirty_tabs:
                    if ap.is_file():
                        ap.unlink()
                    return True
                ap.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "version": APP_VERSION,
                    "tabs": [
                        {
                            "title": t.display_name(),
                            "current_file": t.current_file,
                            "diagram": t.diagram.to_dict(),
                        }
                        for t in dirty_tabs
                    ],
                }
                ap.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            return True

        def _check_autosave_recovery(self) -> bool:
            ap = get_autosave_path()
            if ap.is_file():
                try:
                    data = json.loads(ap.read_text(encoding="utf-8"))
                    tabs_data = data.get("tabs", [])
                    if tabs_data:
                        self.recovery_lbl.set_text(
                            f"توجد جلسة غير محفوظة ({len(tabs_data)} مخطط) من تشغيل سابق — هل تريد استردادها؟"
                        )
                        self.recovery_bar.set_visible(True)
                except Exception:
                    pass
            return False

        def _restore_autosave(self) -> None:
            ap = get_autosave_path()
            self.recovery_bar.set_visible(False)
            if not ap.is_file():
                return
            try:
                data = json.loads(ap.read_text(encoding="utf-8"))
                tabs_data = data.get("tabs", [])
                restored = 0
                for item in tabs_data:
                    diag = Diagram.from_dict(item["diagram"])
                    self._tab_counter += 1
                    new_tab = DiagramTab(
                        id=uuid.uuid4().hex[:8],
                        diagram=diag,
                        current_file=item.get("current_file"),
                        selected_id=diag.root_ids[0] if diag.root_ids else None,
                        dirty=True,
                        is_starter=False,
                        view_initialized=False,
                        title_fallback=item.get("title") or f"مسترد {self._tab_counter}",
                    )
                    self.tabs.append(new_tab)
                    restored += 1
                if restored:
                    self._switch_to_tab(len(self.tabs) - 1)
                    self._update_status(f"تم استرداد {restored} مخطط من الحفظ التلقائي")
                ap.unlink(missing_ok=True)
            except Exception as exc:
                self._update_status(f"تعذّر استرداد الحفظ التلقائي: {exc}")

        def _dismiss_autosave(self) -> None:
            self.recovery_bar.set_visible(False)
            try:
                get_autosave_path().unlink(missing_ok=True)
            except Exception:
                pass

        def _on_window_close_request(self, _win) -> bool:
            # Cleanly clear autosave if no dirty tabs remain
            if not any(t.dirty for t in self.tabs):
                try:
                    get_autosave_path().unlink(missing_ok=True)
                except Exception:
                    pass
            return False

        def _on_dir_changed(self, dd, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.direction = "vertical" if dd.get_selected() == 0 else "horizontal"
            self.diagram.reset_all_free_positions()
            self._relayout_and_redraw()
            self.fit_to_view()

        def _on_style_changed(self, dd, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.style = "sketchy" if dd.get_selected() == 0 else "clean"
            self.canvas.queue_draw()

        def _on_conn_changed(self, dd, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.connector = ["orthogonal", "curved", "straight"][dd.get_selected()]
            self.canvas.queue_draw()

        def _on_arrows_toggled(self, sw, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.show_arrows = sw.get_active()
            self.canvas.queue_draw()

        def _on_emph_root_toggled(self, sw, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.emphasize_root = sw.get_active()
            self._relayout_and_redraw()

        def _on_root_arrows_toggled(self, sw, _pspec) -> None:
            if self._updating_ui:
                return
            self._push_undo()
            self.diagram.settings.root_arrows = sw.get_active()
            self.canvas.queue_draw()

        def _on_font_changed(self, dd, _pspec) -> None:
            if self._updating_ui:
                return
            idx = dd.get_selected()
            if 0 <= idx < len(self._fonts_list):
                self.diagram.settings.font_family = self._fonts_list[idx]
                self._relayout_and_redraw()

        def _on_font_size_changed(self, spin) -> None:
            if self._updating_ui:
                return
            val = int(spin.get_value())
            self.diagram.settings.font_size = val
            self.diagram.settings.note_font_size = max(11, val - 3)
            self._relayout_and_redraw()

        def _on_line_spacing_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.line_spacing = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_pad_y_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.box_pad_y = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_pad_x_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.box_pad_x = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_min_h_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.min_box_h = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_brace_h_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.brace_height = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_hgap_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.h_gap = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_vgap_changed(self, spin) -> None:
            if self._updating_ui:
                return
            self.diagram.settings.v_gap = float(spin.get_value())
            self._relayout_and_redraw()

        def _on_connect_toggled(self, btn) -> None:
            self.connect_mode = btn.get_active()
            self.connect_src_id = None
            self.coparent_src_id = None
            if self.connect_mode:
                self._update_status("وضع الربط: اختر المربع الأول ثم المربع الثاني")
            else:
                self._update_status("تم إنهاء وضع الربط")
            self.canvas.queue_draw()

        def _on_canvas_theme_toggled(self, btn) -> None:
            self.dark_canvas = not btn.get_active()
            self.canvas.queue_draw()

        def _get_last_dir(self) -> Optional[str]:
            last_dir = self.user_config.get("last_dir")
            if isinstance(last_dir, str) and last_dir and os.path.isdir(last_dir):
                return last_dir
            if self.current_file:
                parent = str(Path(self.current_file).parent)
                if os.path.isdir(parent):
                    return parent
            return None

        def _remember_dir_for_path(self, file_path: str) -> None:
            try:
                folder = str(Path(file_path).resolve().parent)
                if os.path.isdir(folder):
                    self.user_config["last_dir"] = folder
                    save_user_config(self.user_config)
            except Exception:
                pass

        def _apply_initial_folder(self, dlg) -> None:
            folder = self._get_last_dir()
            if folder and hasattr(dlg, "set_initial_folder"):
                try:
                    dlg.set_initial_folder(self._Gio.File.new_for_path(folder))
                except Exception:
                    pass

        def _save_current_as_defaults(self) -> None:
            self.user_config["default_settings"] = self.diagram.settings.to_dict()
            self.user_config["dark_canvas"] = self.dark_canvas
            if save_user_config(self.user_config):
                self._update_status("تم حفظ جميع الخيارات الحالية كخيارات تلقائية للمخططات الجديدة")
            else:
                self._update_status("تعذّر حفظ الإعدادات الافتراضية")

        def _reset_saved_defaults(self) -> None:
            self.user_config.pop("default_settings", None)
            self.user_config.pop("dark_canvas", None)
            save_user_config(self.user_config)
            self._push_undo()
            self.diagram.settings = DiagramSettings()
            self.dark_canvas = True
            self.btn_canvas_theme.set_active(False)
            self._relayout_and_redraw()
            self._sync_inspector()
            self._update_status("تمت استعادة الإعدادات الأصلية للبرنامج")

        def _current_tab(self) -> DiagramTab:
            return self.tabs[self.active_tab_idx]

        def _fit_initial_view(self) -> bool:
            self.fit_to_view()
            if self.tabs:
                self._current_tab().view_initialized = True
                self._save_active_tab_state()
            return False

        def _save_active_tab_state(self) -> None:
            if not self.tabs or not (0 <= self.active_tab_idx < len(self.tabs)):
                return
            tab = self.tabs[self.active_tab_idx]
            tab.diagram = self.diagram
            tab.current_file = self.current_file
            tab.undo_stack = self.undo_stack
            tab.redo_stack = self.redo_stack
            tab.selected_id = self.selected_id
            tab.selected_link_id = self.selected_link_id
            tab.zoom = self.zoom
            tab.pan_x = self.pan_x
            tab.pan_y = self.pan_y

        def _load_active_tab_state(self) -> None:
            tab = self.tabs[self.active_tab_idx]
            self.diagram = tab.diagram
            self.current_file = tab.current_file
            self.undo_stack = tab.undo_stack
            self.redo_stack = tab.redo_stack
            self.selected_id = tab.selected_id
            self.selected_ids = {self.selected_id} if self.selected_id else set()
            self.selected_link_id = tab.selected_link_id
            self.zoom = tab.zoom
            self.pan_x = tab.pan_x
            self.pan_y = tab.pan_y

        def _mark_dirty(self) -> None:
            if not self.tabs:
                return
            tab = self._current_tab()
            changed = (not tab.dirty) or tab.is_starter
            tab.dirty = True
            tab.is_starter = False
            if changed:
                self._refresh_tab_bar()
                self._update_window_title()

        def _update_window_title(self) -> None:
            if not self.tabs:
                self.set_title(f"{APP_NAME} — المخططات التعليمية")
                return
            tab = self._current_tab()
            mark = "• " if tab.dirty else ""
            self.set_title(f"{mark}{tab.display_name()} — {APP_NAME}")

        def _refresh_tab_bar(self) -> None:
            Gtk = self._Gtk
            child = self.tab_strip_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.tab_strip_box.remove(child)
                child = nxt

            for idx, tab in enumerate(self.tabs):
                item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
                item.add_css_class("tab-item")
                if idx == self.active_tab_idx:
                    item.add_css_class("active-tab")

                mark = "• " if tab.dirty else ""
                btn_title = Gtk.Button(label=f"{mark}{tab.display_name()}")
                btn_title.add_css_class("flat")
                btn_title.add_css_class("tab-title-btn")
                if tab.current_file:
                    btn_title.set_tooltip_text(tab.current_file)
                btn_title.connect("clicked", lambda _b, i=idx: self._switch_to_tab(i))
                item.append(btn_title)

                btn_close = Gtk.Button(label="×", tooltip_text="إغلاق اللسان (Ctrl+W)")
                btn_close.add_css_class("flat")
                btn_close.add_css_class("tab-close-btn")
                btn_close.connect("clicked", lambda _b, i=idx: self._request_close_tab(i))
                item.append(btn_close)

                self.tab_strip_box.append(item)

        def _switch_to_tab(self, idx: int) -> None:
            if not (0 <= idx < len(self.tabs)):
                return
            if idx != self.active_tab_idx:
                self._save_active_tab_state()
                self.active_tab_idx = idx
            self._load_active_tab_state()
            self.connect_src_id = None
            self.reparent_src_id = None
            self.coparent_src_id = None
            if hasattr(self, "btn_connect") and self.btn_connect.get_active():
                self.btn_connect.set_active(False)
            self.layout_engine.layout(self.diagram)
            self._sync_inspector()
            self._refresh_tab_bar()
            self._update_window_title()
            tab = self._current_tab()
            if not tab.view_initialized:
                self.fit_to_view()
                tab.view_initialized = True
                self._save_active_tab_state()
            else:
                self.zoom_label.set_text(f"{int(self.zoom * 100)}%")
                self.canvas.queue_draw()

        def _switch_tab_relative(self, delta: int) -> None:
            if len(self.tabs) <= 1:
                return
            nxt = (self.active_tab_idx + delta) % len(self.tabs)
            self._switch_to_tab(nxt)

        def _make_blank_tab(self) -> DiagramTab:
            diag = Diagram(settings=get_default_diagram_settings(self.user_config))
            r = diag.add_node("العنوان الرئيسي")
            diag.add_node("القسم الأول", parent_id=r.id, note="مثال 1\nمثال 2")
            diag.add_node("القسم الثاني", parent_id=r.id, note="مثال 3")
            self._tab_counter += 1
            return DiagramTab(
                id=uuid.uuid4().hex[:8],
                diagram=diag,
                current_file=None,
                selected_id=r.id,
                dirty=False,
                is_starter=False,
                view_initialized=False,
                title_fallback=f"مخطط {self._tab_counter}",
            )

        def open_file_in_tab(self, path: str) -> None:
            norm = os.path.abspath(path)
            if not os.path.isfile(norm):
                self._update_status(f"الملف غير موجود: {path}")
                return

            self._save_active_tab_state()
            for idx, tab in enumerate(self.tabs):
                if tab.current_file and os.path.abspath(tab.current_file) == norm:
                    self._switch_to_tab(idx)
                    self._update_status(f"الملف مفتوح مسبقاً: {Path(norm).name}")
                    return

            try:
                diag = Diagram.load_json(norm)
            except Exception as exc:
                self._update_status(f"تعذّر فتح الملف: {exc}")
                return

            new_tab = DiagramTab(
                id=uuid.uuid4().hex[:8],
                diagram=diag,
                current_file=norm,
                selected_id=diag.root_ids[0] if diag.root_ids else None,
                dirty=False,
                is_starter=False,
                view_initialized=False,
            )

            if (
                len(self.tabs) == 1
                and self.tabs[0].is_starter
                and not self.tabs[0].dirty
                and self.tabs[0].current_file is None
            ):
                self.tabs[0] = new_tab
                self.active_tab_idx = 0
                self._switch_to_tab(0)
            else:
                self.tabs.append(new_tab)
                self._switch_to_tab(len(self.tabs) - 1)
            self._update_status(f"تم فتح: {Path(norm).name}")

        def _request_close_tab(self, idx: int) -> None:
            if not (0 <= idx < len(self.tabs)):
                return
            self._save_active_tab_state()
            tab = self.tabs[idx]
            if not tab.dirty:
                self._close_tab_now(idx)
                return

            Gtk = self._Gtk
            win = Gtk.Window(transient_for=self, modal=True, title="تغييرات غير محفوظة")
            win.set_default_size(360, 140)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            vbox.set_margin_top(16)
            vbox.set_margin_bottom(14)
            vbox.set_margin_start(16)
            vbox.set_margin_end(16)
            win.set_child(vbox)

            lbl = Gtk.Label(
                label=f"يوجد تعديلات غير محفوظة في «{tab.display_name()}». هل تريد حفظها قبل الإغلاق؟",
                xalign=0.0,
            )
            lbl.set_wrap(True)
            vbox.append(lbl)

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_cancel = Gtk.Button(label="إلغاء", hexpand=True)
            btn_cancel.connect("clicked", lambda *_: win.close())

            btn_discard = Gtk.Button(label="إغلاق بدون حفظ", hexpand=True)
            btn_discard.add_css_class("destructive-action")

            def on_discard(*_):
                win.close()
                for i, t in enumerate(self.tabs):
                    if t.id == tab.id:
                        self._close_tab_now(i)
                        break

            btn_discard.connect("clicked", on_discard)

            btn_save_close = Gtk.Button(label="حفظ وإغلاق", hexpand=True)
            btn_save_close.add_css_class("suggested-action")

            def on_save_close(*_):
                win.close()
                for i, t in enumerate(self.tabs):
                    if t.id == tab.id:
                        self._switch_to_tab(i)
                        self._pending_close_tab_id = tab.id
                        self._save_file(save_as=False)
                        break

            btn_save_close.connect("clicked", on_save_close)
            btn_row.append(btn_cancel)
            btn_row.append(btn_discard)
            btn_row.append(btn_save_close)
            vbox.append(btn_row)
            win.present()

        def _close_tab_now(self, idx: int) -> None:
            if not (0 <= idx < len(self.tabs)):
                return
            if len(self.tabs) == 1:
                self.tabs[0] = self._make_blank_tab()
                self.active_tab_idx = 0
                self._switch_to_tab(0)
                self._update_status("تم فتح مخطط جديد")
                return

            self._save_active_tab_state()
            self.tabs.pop(idx)
            if idx < self.active_tab_idx:
                self.active_tab_idx -= 1
            elif idx == self.active_tab_idx:
                self.active_tab_idx = min(idx, len(self.tabs) - 1)
            self._switch_to_tab(self.active_tab_idx)

        def _complete_pending_close(self, tab_id: str) -> None:
            if self._pending_close_tab_id != tab_id:
                return
            self._pending_close_tab_id = None
            for i, t in enumerate(self.tabs):
                if t.id == tab_id:
                    self._close_tab_now(i)
                    break

        def _new_diagram(self) -> None:
            self._save_active_tab_state()
            new_tab = self._make_blank_tab()
            self.tabs.append(new_tab)
            self._switch_to_tab(len(self.tabs) - 1)
            self._update_status(f"تم فتح لسان جديد: {new_tab.display_name()}")

        def _open_file_dialog(self) -> None:
            Gtk = self._Gtk
            Gio = self._Gio
            if hasattr(Gtk, "FileDialog"):
                dlg = Gtk.FileDialog(title="فتح مخطط مُشجِّر (.msh)")
                self._apply_initial_folder(dlg)
                flt = Gtk.FileFilter()
                flt.set_name("مخططات مُشجِّر (*.msh)")
                flt.add_pattern("*.msh")
                store = Gio.ListStore.new(Gtk.FileFilter)
                store.append(flt)
                dlg.set_filters(store)
                dlg.open(self, None, self._on_open_done)
            else:
                self._update_status("افتح الملف بتمريره كوسيط في الطرفية: mushajjir file.msh")

        def _on_open_done(self, dlg, res) -> None:
            try:
                gfile = dlg.open_finish(res)
                if gfile and gfile.get_path():
                    self.open_file_in_tab(gfile.get_path())
            except Exception:
                pass

        def _save_file(self, save_as: bool = False) -> None:
            tab = self._current_tab()
            if self.current_file and not save_as:
                self.diagram.save_json(self.current_file)
                tab.current_file = self.current_file
                tab.dirty = False
                tab.is_starter = False
                self._remember_dir_for_path(self.current_file)
                self._refresh_tab_bar()
                self._update_window_title()
                self._update_status(f"تم الحفظ: {Path(self.current_file).name}")
                self._complete_pending_close(tab.id)
                return
            Gtk = self._Gtk
            if hasattr(Gtk, "FileDialog"):
                dlg = Gtk.FileDialog(title="حفظ مخطط مُشجِّر")
                self._apply_initial_folder(dlg)
                init_name = Path(self.current_file).name if self.current_file else f"{tab.display_name()}.msh"
                dlg.set_initial_name(init_name)
                dlg.save(self, None, lambda d, r, tid=tab.id: self._on_save_done(d, r, tid))

        def _on_save_done(self, dlg, res, tab_id: str) -> None:
            try:
                gfile = dlg.save_finish(res)
                if gfile and gfile.get_path():
                    path = os.path.abspath(gfile.get_path())
                    if not path.endswith(".msh"):
                        path += ".msh"
                    target_tab = next((t for t in self.tabs if t.id == tab_id), None)
                    if target_tab is None:
                        return
                    if self._current_tab().id == tab_id:
                        self.diagram.save_json(path)
                        self.current_file = path
                    else:
                        target_tab.diagram.save_json(path)
                    target_tab.current_file = path
                    target_tab.dirty = False
                    target_tab.is_starter = False
                    self._remember_dir_for_path(path)
                    self._refresh_tab_bar()
                    self._update_window_title()
                    self._update_status(f"تم الحفظ: {Path(path).name}")
                    self._complete_pending_close(tab_id)
                else:
                    self._pending_close_tab_id = None
            except Exception:
                self._pending_close_tab_id = None

        def _show_outline_import_dialog(self) -> None:
            Gtk = self._Gtk
            Gdk = self._Gdk
            win = Gtk.Window(transient_for=self, modal=True, title="استيراد مخطط من نص")
            win.set_default_size(520, 460)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            vbox.set_margin_top(14)
            vbox.set_margin_bottom(14)
            vbox.set_margin_start(16)
            vbox.set_margin_end(16)
            win.set_child(vbox)

            hint = Gtk.Label(
                label="أدخل قائمة عربية بمسافات بادئة (مسافتان أو Tab لكل مستوى).\n"
                "أضف الأمثلة بعد الرمز | ، ويمكنك استخدام \\n لسطر جديد و --- لفاصل أفقي.",
                xalign=0.0,
            )
            hint.set_wrap(True)
            hint.add_css_class("hint-label")
            vbox.append(hint)

            sample_outline = (
                "أقسام الكلمة\n"
                "  اسم | زيد، شجرة\n---\nكتاب\n"
                "    معرب\n"
                "    مبني | هذا، الذي\n"
                "  فعل\n"
                "    ماضٍ | كَتَبَ\n"
                "    مضارع | يَكتُبُ\n"
                "    أمر | اُكتُبْ\n"
                "  حرف | في، على، لم"
            ).replace("\n---\n", "\\n---\\n")

            preview_lbl = Gtk.Label(xalign=0.0)
            preview_lbl.add_css_class("hint-label")

            def update_preview(*_):
                raw = get_textview_text(tv_outline)
                d_prev = parse_outline_text(raw)
                n_cnt = len(d_prev.nodes)
                r_cnt = len(d_prev.root_ids)
                if n_cnt == 0:
                    preview_lbl.set_text("أدخل سطراً واحداً على الأقل لبناء المخطط")
                else:
                    preview_lbl.set_text(f"سيتم إنشاء {n_cnt} عنصر ({r_cnt} جذر)")

            scroll, tv_outline = make_multiline_box(Gtk, min_height=250, on_changed=update_preview)
            scroll.set_vexpand(True)
            scroll.set_max_content_height(600)
            set_textview_text(tv_outline, sample_outline)
            vbox.append(scroll)

            dir_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            dir_row.append(Gtk.Label(label="اتجاه المخطط:", xalign=0.0, hexpand=True))
            dd_imp_dir = Gtk.DropDown.new_from_strings(["عمودي (فوق وتحت)", "أفقي (يمين ويسار)"])
            dd_imp_dir.set_selected(0 if self.diagram.settings.direction == "vertical" else 1)
            dir_row.append(dd_imp_dir)
            vbox.append(dir_row)

            vbox.append(preview_lbl)
            update_preview()

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_cancel = Gtk.Button(label="إلغاء (Esc)", hexpand=True)
            btn_cancel.connect("clicked", lambda *_: win.close())
            btn_create = Gtk.Button(label="إنشاء في لسان جديد (Ctrl+Enter)", hexpand=True)
            btn_create.add_css_class("suggested-action")

            def on_create(*_):
                raw = get_textview_text(tv_outline)
                settings = get_default_diagram_settings(self.user_config)
                settings.direction = "vertical" if dd_imp_dir.get_selected() == 0 else "horizontal"
                diag = parse_outline_text(raw, settings=settings)
                if not diag.nodes:
                    preview_lbl.set_text("النص فارغ — أدخل عنصراً واحداً على الأقل")
                    return
                win.close()
                self._save_active_tab_state()
                first_title = (
                    diag.nodes[diag.root_ids[0]].title.splitlines()[0].strip()
                    if diag.root_ids and diag.root_ids[0] in diag.nodes
                    else ""
                )
                self._tab_counter += 1
                tab_title = (first_title[:24] + "…") if len(first_title) > 24 else (first_title or f"مستورد {self._tab_counter}")
                new_tab = DiagramTab(
                    id=uuid.uuid4().hex[:8],
                    diagram=diag,
                    current_file=None,
                    selected_id=diag.root_ids[0] if diag.root_ids else None,
                    dirty=True,
                    is_starter=False,
                    view_initialized=False,
                    title_fallback=tab_title,
                )
                self.tabs.append(new_tab)
                self._switch_to_tab(len(self.tabs) - 1)
                self._update_status(f"تم استيراد المخطط في لسان جديد ({len(diag.nodes)} عنصر)")

            btn_create.connect("clicked", on_create)
            btn_row.append(btn_cancel)
            btn_row.append(btn_create)
            vbox.append(btn_row)

            key_ctrl = Gtk.EventControllerKey()
            key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

            def on_imp_key(_c, keyval, _code, state):
                kname = Gdk.keyval_name(keyval) or ""
                if kname == "Escape":
                    win.close()
                    return True
                if (state & Gdk.ModifierType.CONTROL_MASK) and kname in ("Return", "KP_Enter"):
                    on_create()
                    return True
                return False

            key_ctrl.connect("key-pressed", on_imp_key)
            win.add_controller(key_ctrl)
            win.present()
            tv_outline.grab_focus()
            buf = tv_outline.get_buffer()
            buf.select_range(buf.get_start_iter(), buf.get_end_iter())

        def _show_export_dialog(self) -> None:
            Gtk = self._Gtk
            Gdk = self._Gdk
            GLib = self._GLib
            win = Gtk.Window(transient_for=self, modal=True, title="تصدير المخطط")
            win.set_default_size(420, 260)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            vbox.set_margin_top(14)
            vbox.set_margin_bottom(14)
            vbox.set_margin_start(16)
            vbox.set_margin_end(16)
            win.set_child(vbox)

            preset_lbl = Gtk.Label(label="قوالب تصدير سريعة:", xalign=0.0)
            preset_lbl.add_css_class("hint-label")
            vbox.append(preset_lbl)

            preset_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_p_book = Gtk.Button(label="للكتاب (SVG أبيض)", hexpand=True)
            btn_p_print = Gtk.Button(label="للطباعة (PDF أبيض)", hexpand=True)
            btn_p_slide = Gtk.Button(label="للشرح (PNG شفاف)", hexpand=True)
            preset_row.append(btn_p_book)
            preset_row.append(btn_p_print)
            preset_row.append(btn_p_slide)
            vbox.append(preset_row)

            fmt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            fmt_row.append(Gtk.Label(label="الصيغة:", xalign=0.0, hexpand=True))
            dd_fmt = Gtk.DropDown.new_from_strings(["SVG (متجهي نقي)", "PDF (جاهز للطباعة)", "PNG (صورة عالية الدقة 3x)"])
            fmt_row.append(dd_fmt)
            vbox.append(fmt_row)

            bg_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bg_row.append(Gtk.Label(label="الخلفية:", xalign=0.0, hexpand=True))
            dd_bg = Gtk.DropDown.new_from_strings(["أبيض (للكتب والطباعة)", "شفاف", "داكن"])
            bg_row.append(dd_bg)
            vbox.append(bg_row)

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_cancel = Gtk.Button(label="إلغاء (Esc)", hexpand=True)
            btn_cancel.connect("clicked", lambda *_: win.close())
            btn_go = Gtk.Button(label="اختيار مكان الحفظ... (Enter)", hexpand=True)
            btn_go.add_css_class("suggested-action")

            triggered = False

            def on_go(*_):
                nonlocal triggered
                if triggered:
                    return
                triggered = True
                exts = [".svg", ".pdf", ".png"]
                bgs = ["white", "transparent", "dark"]
                ext = exts[dd_fmt.get_selected()]
                bg = bgs[dd_bg.get_selected()]
                win.close()
                if hasattr(Gtk, "FileDialog"):
                    dlg = Gtk.FileDialog(title=f"تصدير ({ext.upper()})")
                    self._apply_initial_folder(dlg)
                    stem = Path(self.current_file).stem if self.current_file else "mushajjir"
                    dlg.set_initial_name(f"{stem}{ext}")
                    dlg.save(self, None, lambda d, r: self._on_export_save(d, r, ext, bg))

            def is_dropdown_open(dd) -> bool:
                child = dd.get_first_child()
                while child is not None:
                    if isinstance(child, Gtk.ToggleButton) and child.get_active():
                        return True
                    if isinstance(child, Gtk.Popover) and child.get_visible():
                        return True
                    child = child.get_next_sibling()
                return False

            def focus_save_btn(*_):
                if win.get_visible():
                    btn_go.grab_focus()
                return False

            def apply_preset(fmt_i: int, bg_i: int) -> None:
                dd_fmt.set_selected(fmt_i)
                dd_bg.set_selected(bg_i)
                GLib.idle_add(focus_save_btn)

            btn_p_book.connect("clicked", lambda *_: apply_preset(0, 0))
            btn_p_print.connect("clicked", lambda *_: apply_preset(1, 0))
            btn_p_slide.connect("clicked", lambda *_: apply_preset(2, 1))

            dd_fmt.connect("notify::selected", lambda *_: GLib.idle_add(focus_save_btn))
            dd_bg.connect("notify::selected", lambda *_: GLib.idle_add(focus_save_btn))

            key_ctrl = Gtk.EventControllerKey()
            key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

            def on_dialog_key(_c, keyval, _code, _state):
                name = Gdk.keyval_name(keyval) or ""
                if is_dropdown_open(dd_fmt) or is_dropdown_open(dd_bg):
                    return False
                if name == "Escape":
                    win.close()
                    return True
                if name in ("Return", "KP_Enter"):
                    if win.get_focus() is btn_cancel:
                        return False
                    on_go()
                    return True
                return False

            key_ctrl.connect("key-pressed", on_dialog_key)
            win.add_controller(key_ctrl)

            btn_go.connect("clicked", on_go)
            btn_row.append(btn_cancel)
            btn_row.append(btn_go)
            vbox.append(btn_row)
            win.set_default_widget(btn_go)
            win.present()
            GLib.idle_add(focus_save_btn)

        def _on_export_save(self, dlg, res, ext: str, bg: str) -> None:
            try:
                gfile = dlg.save_finish(res)
                if gfile and gfile.get_path():
                    path = gfile.get_path()
                    if not path.lower().endswith(ext):
                        path += ext
                    export_diagram(self.diagram, path, bg_mode=bg, scale=3.0)
                    self._remember_dir_for_path(path)
                    self._update_status(f"تم التصدير بنجاح: {Path(path).name}")
            except Exception as exc:
                self._update_status(f"خطأ أثناء التصدير: {exc}")

    class MushajjirApp(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(
                application_id=APP_ID,
                flags=Gio.ApplicationFlags.HANDLES_OPEN,
            )

        def do_activate(self) -> None:
            win = self.props.active_window
            if not win:
                win = MushajjirWindow(self)
            win.present()

        def do_open(self, files, n_files: int, hint: str) -> None:
            paths = [gf.get_path() for gf in files if gf and gf.get_path()]
            win = self.props.active_window
            if not win:
                win = MushajjirWindow(self, open_paths=paths)
            else:
                for p in paths:
                    win.open_file_in_tab(p)
            win.present()

    app = MushajjirApp()
    argv = [sys.argv[0]] + [os.path.abspath(p) for p in (initial_files or [])]
    return app.run(argv)


# =============================================================================
# 7. CLI ENTRYPOINT
# =============================================================================

def main() -> int:
    parser = argparse.ArgumentParser(
        prog="mushajjir",
        description="مُشَجِّر — برنامج خفيف لصناعة المخططات التعليمية والتشجير العربي (GTK4 + Cairo + Pango)",
    )
    parser.add_argument("files", nargs="*", help="ملف أو ملفات مخطط .msh (أو .txt/.md مع --export)")
    parser.add_argument("--import", dest="import_text", metavar="TXT", help="استيراد مخطط من ملف نصي (أو '-' لقراءة stdin)")
    parser.add_argument("--export", metavar="OUT", help="تصدير مباشر بدون واجهة إلى .svg أو .pdf أو .png")
    parser.add_argument("--export-text", metavar="OUT_TXT", help="تصدير مخطط .msh إلى صيغة نصية متدرجة (أو '-' للطرفية)")
    parser.add_argument("--max-width", type=float, default=0.0, help="أقصى عرض للمربع بالبكسل للالتفاف التلقائي (0 = بدون)")
    parser.add_argument("--theme", choices=list(DEPTH_THEMES.keys()), help="تطبيق تلوين تلقائي حسب المستوى عند التصدير")
    parser.add_argument("--bg", choices=["white", "transparent", "dark"], default="white", help="خلفية التصدير")
    parser.add_argument("--style", choices=["sketchy", "clean"], help="تجاوز نمط الرسم عند التصدير")
    parser.add_argument("--dir", choices=["vertical", "horizontal"], help="تجاوز اتجاه المخطط عند التصدير")
    parser.add_argument("--scale", type=float, default=2.5, help="دقة التصدير لصيغة PNG (افتراضي 2.5)")
    parser.add_argument("--install-desktop", action="store_true", help="تثبيت البرنامج وأيقونته في قائمة GNOME")
    args = parser.parse_args()

    if args.install_desktop:
        install_desktop_entry()
        return 0

    def _load_cli_diagram() -> Diagram:
        if args.import_text:
            raw = sys.stdin.read() if args.import_text == "-" else Path(args.import_text).read_text(encoding="utf-8")
            return parse_outline_text(raw, settings=get_default_diagram_settings())
        first_file = args.files[0] if args.files else None
        if first_file:
            if first_file.lower().endswith((".txt", ".md", ".outline")):
                raw = Path(first_file).read_text(encoding="utf-8")
                return parse_outline_text(raw, settings=get_default_diagram_settings())
            return Diagram.load_json(first_file)
        return create_starter_diagram()

    if args.export_text:
        diag = _load_cli_diagram()
        out_txt = diagram_to_outline_text(diag)
        if args.export_text == "-":
            print(out_txt)
        else:
            Path(args.export_text).write_text(out_txt + "\n", encoding="utf-8")
            print(f"Exported text: {args.export_text}")
        return 0

    if args.export:
        diag = _load_cli_diagram()
        if args.style:
            diag.settings.style = args.style
        if args.dir:
            diag.settings.direction = args.dir
        if args.max_width and args.max_width > 0:
            diag.settings.max_box_w = args.max_width
        if args.theme:
            diag.apply_depth_theme(args.theme)
        export_diagram(diag, args.export, bg_mode=args.bg, scale=args.scale)
        print(f"Exported: {args.export}")
        return 0

    return run_gui(initial_files=args.files)


if __name__ == "__main__":
    sys.exit(main())