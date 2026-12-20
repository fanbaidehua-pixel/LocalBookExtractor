# SPDX-License-Identifier: AGPL-3.0-only
"""Local appearance preferences and visual-only native button feedback."""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from tkinter import ttk
from PIL import Image, ImageTk, ImageOps, ImageFilter
import tkinter as tk

DEFAULTS = {"moon_theme": True, "background": True, "reduce_motion": False}


def load_preferences(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {key: data.get(key) if isinstance(data.get(key), bool) else value
                for key, value in DEFAULTS.items()}
    except (OSError, ValueError, AttributeError):
        return DEFAULTS.copy()


def save_preferences(path: Path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class MotionButton(ttk.Button):
    """Keep ttk's click/keyboard behavior; animate colors, never position or selection."""
    def __init__(self, master, **kwargs):
        self._base_style = kwargs.get("style", "TButton")
        self._timer = None
        self._hover = False
        self._focused = False
        super().__init__(master, **kwargs)
        self._private_style = f"motion{id(self)}.{self._base_style}"
        self._style = ttk.Style(self)
        super().configure(style=self._private_style)
        self.refresh_palette()
        for sequence, callback in [("<Enter>", self._enter), ("<Leave>", self._leave),
                                    ("<FocusIn>", self._focus_in), ("<FocusOut>", self._focus_out),
                                    ("<ButtonRelease-1>", self._release_guard),
                                    ("<Destroy>", self._dispose)]:
            self.bind(sequence, callback, add=True)

    def refresh_palette(self):
        self._cancel_timer()
        base = self._base_style
        self._normal = self._style.lookup(base, "background")
        self._active = self._style.lookup(base, "background", ("active",))
        self._border = self._style.lookup(base, "bordercolor") or self._normal
        disabled = self._style.lookup(base, "background", ("disabled",))
        self._style.map(self._private_style, background=[("disabled", disabled), ("pressed", "#405489")])
        self._style.configure(self._private_style, background=self._normal)
        self._paint(animate=False)

    def configure(self, cnf=None, **kwargs):
        result = super().configure(cnf, **kwargs)
        if "state" in kwargs and hasattr(self, "_style"):
            self._paint(animate=False)
        return result

    config = configure

    def _cancel_timer(self):
        if self._timer:
            self.after_cancel(self._timer)
            self._timer = None

    def _dispose(self, event):
        if event.widget is self:
            self._cancel_timer()

    def _enter(self, _event):
        self._hover = True
        self._paint()

    def _leave(self, _event):
        self._hover = False
        self._paint()

    def _focus_in(self, _event):
        self._focused = True
        self._paint()

    def _focus_out(self, _event):
        self._focused = False
        self._paint()

    def _release_guard(self, event):
        # ttk may invoke a grabbed button on release outside its bounds. Cancel
        # that click before the class binding, without adding a second command path.
        if not (0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()):
            self.state(["!pressed"])

    def _paint(self, animate=True):
        self._cancel_timer()
        disabled = self.instate(["disabled"])
        target = self._active if self._hover and not disabled else self._normal
        border = "#b8c5ff" if self._focused and not disabled else self._border
        self._style.configure(self._private_style, bordercolor=border, lightcolor=border, darkcolor=border)
        root = self._root()
        reduce = getattr(root, "reduce_motion_var", None)
        if not animate or disabled or (reduce is not None and reduce.get()):
            self._style.configure(self._private_style, background=target)
            return
        origin = self._style.lookup(self._private_style, "background")
        start = self.winfo_rgb(origin)
        end = self.winfo_rgb(target)

        def step(frame=1):
            self._timer = None
            if self.instate(["disabled"]):
                return
            rgb = [round((a + (b-a)*frame/8)/257) for a, b in zip(start, end)]
            self._style.configure(self._private_style, background="#%02x%02x%02x" % tuple(rgb))
            if frame < 8:
                self._timer = self.after(15, step, frame+1)
        step()


class ReadingArt(tk.Canvas):
    """Contain, never stretch/crop the companion, with bounded resize debouncing."""
    def __init__(self, master, asset: Path, **kwargs):
        super().__init__(master, highlightthickness=0, height=160, **kwargs)
        self._timer = None
        self._source = None
        self._photo = None
        self._size = None
        try:
            with Image.open(asset) as picture:
                self._source = picture.convert("RGB")
        except (OSError, ValueError):
            pass
        self.bind("<Configure>", self._resize)
        self.bind("<Destroy>", self._dispose)

    def _dispose(self, _event):
        if self._timer:
            self.after_cancel(self._timer)
            self._timer = None

    def _resize(self, _event=None):
        if self._timer:
            self.after_cancel(self._timer)
        self._timer = self.after(80, self._render)

    def _render(self):
        self._timer = None
        size = (max(1, self.winfo_width()), max(1, self.winfo_height()))
        if not self._source or size == self._size:
            return
        self._size = size
        picture = self._source.copy()
        picture.thumbnail(size, Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(picture, master=self)
        self.delete("all")
        self.create_image(size[0]//2, size[1], anchor="s", image=self._photo)


class Wallpaper:
    """One window-sized wallpaper shared by all open layout surfaces.

    Tk child frames are opaque. Sampling the same global image into the outer
    canvases keeps the scenery continuous instead of leaving solid-color boxes.
    Actual controls and text panels remain native widgets above this layer.
    """
    def __init__(self, root, asset: Path):
        self.root = root
        self.enabled = True
        self.background = "#10182d"
        self._source = None
        self._frame = None
        self._size = None
        self._timer = None
        self.surfaces = []
        try:
            with Image.open(asset) as picture:
                self._source = picture.convert("RGB")
        except (OSError, ValueError):
            pass
        root.bind("<Configure>", self._root_resized, add=True)

    def _root_resized(self, event):
        if event.widget is self.root:
            self.invalidate()

    def invalidate(self):
        # Throttle, do not debounce: continuous dragging must keep repainting,
        # rather than indefinitely delaying the wallpaper until the mouse stops.
        if self._timer is None:
            self._timer = self.root.after(32, self.render)

    def dispose(self):
        if self._timer:
            self.root.after_cancel(self._timer)
            self._timer = None

    def render(self):
        self._timer = None
        size = (max(1, self.root.winfo_width()), max(1, self.root.winfo_height()))
        if self.enabled and self._source and self._size != size:
            # Normal display scaling, not creation of a substitute illustration.
            self._frame = self.fit_frame(self._source, size)
            self._size = size
        for surface in list(self.surfaces):
            if surface.winfo_exists():
                surface.render_wallpaper()

    @staticmethod
    def fit_frame(source, size):
        """Keep the entire scene; extend scenery edges for unusual aspect ratios.

        Unlike cover/fit, contain preserves both moon and companion. Any excess
        width/height is filled from the image's outer scenery, not a solid bar.
        The original scene stays undistorted and bottom-left anchored.
        """
        width, height = size
        scene = ImageOps.contain(source, size, Image.Resampling.LANCZOS)
        scene_width, scene_height = scene.size
        top = height - scene_height
        frame = Image.new("RGB", size)
        frame.paste(scene, (0, top))
        if scene_width < width:
            scenery = scene.crop((max(0, scene_width-80), 0, scene_width, scene_height))
            # Soften extended edge details; do not turn a narrow lantern into
            # a visibly stretched giant lantern on widescreen windows.
            scenery = scenery.filter(ImageFilter.GaussianBlur(24))
            frame.paste(scenery.resize((width-scene_width, scene_height), Image.Resampling.BICUBIC), (scene_width, top))
        if top:
            scenery = scene.crop((0, 0, scene_width, min(80, scene_height)))
            scenery = scenery.filter(ImageFilter.GaussianBlur(24))
            frame.paste(scenery.resize((scene_width, top), Image.Resampling.BICUBIC), (0, 0))
        return frame


class WallpaperSurface(tk.Canvas):
    def __init__(self, master, wallpaper: Wallpaper, **kwargs):
        super().__init__(master, highlightthickness=0, bd=0, bg=wallpaper.background, **kwargs)
        self.wallpaper = wallpaper
        self._photo = None
        self._sample = None
        self._image_item = self.create_image(0, 0, anchor="nw")
        wallpaper.surfaces.append(self)
        self.bind("<Configure>", lambda _event: wallpaper.invalidate(), add=True)
        self.bind("<Destroy>", self._dispose, add=True)

    def _dispose(self, event):
        if event.widget is self and self in self.wallpaper.surfaces:
            self.wallpaper.surfaces.remove(self)

    def render_wallpaper(self):
        manager = self.wallpaper
        self.configure(bg=manager.background)
        if not manager.enabled or manager._frame is None:
            self.itemconfigure(self._image_item, image="")
            self._photo = None
            self._sample = None
            return
        x = self.winfo_rootx() - manager.root.winfo_rootx()
        y = self.winfo_rooty() - manager.root.winfo_rooty()
        width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
        bounds = (x, y, x+width, y+height)
        sample = (manager._size, bounds)
        if self._photo is not None and sample == self._sample:
            return
        self._photo = ImageTk.PhotoImage(manager._frame.crop(bounds), master=self)
        self._sample = sample
        self.itemconfigure(self._image_item, image=self._photo)
        self.tag_lower(self._image_item)
