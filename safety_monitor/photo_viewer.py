"""Resizable photo window with viewport-sized rendering, zoom and drag."""
from io import BytesIO
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageTk

from .theme import SURFACE, button, font
from .windows import center_window


class PhotoViewer(ctk.CTkToplevel):
    def __init__(self, master, data, title='Кадр события'):
        super().__init__(master)
        self.title(title)
        self.geometry('1000x700')
        self.minsize(520, 360)
        with Image.open(BytesIO(data)) as source:
            self.source = source.convert('RGB')
        self.zoom = 1.0
        self.fit_mode = True
        self.offset = [0.0, 0.0]
        self._pending = None
        self._fullscreen = False
        self._drag = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        toolbar = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0)
        toolbar.grid(row=0, column=0, sticky='ew')
        for text, command, width in (
            ('−', lambda: self.set_zoom(self.zoom / 1.25), 36),
            ('+', lambda: self.set_zoom(self.zoom * 1.25), 36),
            ('100%', lambda: self.set_zoom(1), 60),
            ('Вписать', self.fit, 80),
            ('Полный экран', self.toggle_fullscreen, 125),
        ):
            button(toolbar, text=text, command=command, width=width).pack(side='left', padx=4, pady=8)
        self.scale_label = ctk.CTkLabel(toolbar, text='', font=font(12))
        self.scale_label.pack(side='right', padx=10)
        self.canvas = tk.Canvas(self, background='#181b20', highlightthickness=0, cursor='hand2')
        self.canvas.grid(row=1, column=0, sticky='nsew')
        self._item = self.canvas.create_image(0, 0, anchor='nw')
        self.canvas.bind('<Configure>', self._queue_render)
        self.canvas.bind('<MouseWheel>', self._wheel)
        self.canvas.bind('<Button-4>', lambda event: self._wheel(event, 1))
        self.canvas.bind('<Button-5>', lambda event: self._wheel(event, -1))
        self.canvas.bind('<ButtonPress-1>', self._start_drag)
        self.canvas.bind('<B1-Motion>', self._move_drag)
        self.canvas.bind('<Double-Button-1>', lambda event: self.toggle_fullscreen())
        self.bind('<F11>', lambda event: self.toggle_fullscreen())
        self.bind('<Escape>', self._escape)
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        center_window(self, master)
        self.lift()
        self.canvas.focus_set()
        self._queue_render()

    def _queue_render(self, _event=None):
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(16, self.render)

    def fit(self):
        self.fit_mode = True
        self._queue_render()

    def set_zoom(self, value, anchor=None):
        value = max(.05, min(8.0, value))
        x, y = anchor or (self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2)
        factor = value / self.zoom
        self.offset = [x - (x - self.offset[0]) * factor, y - (y - self.offset[1]) * factor]
        self.zoom, self.fit_mode = value, False
        self._queue_render()

    def _wheel(self, event, direction=None):
        direction = direction if direction is not None else (1 if event.delta > 0 else -1)
        self.set_zoom(self.zoom * (1.25 if direction > 0 else .8), (event.x, event.y))
        return 'break'

    def _start_drag(self, event):
        self._drag = event.x, event.y

    def _move_drag(self, event):
        if self._drag is not None:
            self.offset[0] += event.x - self._drag[0]
            self.offset[1] += event.y - self._drag[1]
            self._drag = event.x, event.y
            self._queue_render()

    def render(self):
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        if self.fit_mode:
            self.zoom = min(width / self.source.width, height / self.source.height)
        scaled = self.source.width * self.zoom, self.source.height * self.zoom
        for axis, extent in enumerate((width, height)):
            self.offset[axis] = ((extent - scaled[axis]) / 2 if scaled[axis] <= extent
                                 else min(0, max(extent - scaled[axis], self.offset[axis])))
        x, y = self.offset
        left, top = max(0, x), max(0, y)
        right, bottom = min(width, x + scaled[0]), min(height, y + scaled[1])
        crop = ((left - x) / self.zoom, (top - y) / self.zoom,
                (right - x) / self.zoom, (bottom - y) / self.zoom)
        # Resize just the visible area, so 800% zoom never allocates a giant image.
        visible = self.source.resize((max(1, round(right - left)), max(1, round(bottom - top))),
                                     Image.Resampling.BILINEAR, box=crop)
        self._photo = ImageTk.PhotoImage(visible, master=self.canvas)
        self.canvas.itemconfigure(self._item, image=self._photo)
        self.canvas.coords(self._item, left, top)
        self.scale_label.configure(text=f'{self.zoom:.0%}')

    def toggle_fullscreen(self):
        self._fullscreen = not self._fullscreen
        self.attributes('-fullscreen', self._fullscreen)

    def _escape(self, _event=None):
        if self._fullscreen:
            self.toggle_fullscreen()
        else:
            self.destroy()
        return 'break'

    def destroy(self):
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None
        super().destroy()
