"""Small native vector pictograms for personal protective equipment."""

import tkinter as tk

import customtkinter as ctk

from .theme import BLUE, MUTED, SURFACE_ALT


class PpeIcon(ctk.CTkFrame):
    """Draw at the actual widget size so icons stay sharp at any UI scale."""

    def __init__(self, master, kind: str, supported: bool = True):
        self.kind = kind
        self.supported = supported
        self._icon_canvas = None
        super().__init__(master, width=44, height=44, corner_radius=6,
                         fg_color=SURFACE_ALT)
        self.grid_propagate(False)
        self._icon_canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self._icon_canvas.place(relx=.1, rely=.1, relwidth=.8, relheight=.8)
        self._icon_canvas.bind('<Configure>', self._render)

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        self._render()

    def _render(self, _event=None):
        canvas = self._icon_canvas
        if canvas is None:
            return
        canvas.configure(bg=self._apply_appearance_mode(SURFACE_ALT))
        canvas.delete('all')
        scale = min(canvas.winfo_width(), canvas.winfo_height()) / 48
        color = self._apply_appearance_mode(BLUE if self.supported else MUTED)
        stroke = max(1, 2 * scale)

        def coords(points):
            return [value * scale for value in points]

        def line(*points):
            canvas.create_line(*coords(points), fill=color, width=stroke,
                               capstyle='round', joinstyle='round')

        def outline(*points):
            canvas.create_polygon(*coords(points), fill='', outline=color,
                                  width=stroke, joinstyle='round')

        def arc(points, start, extent):
            canvas.create_arc(*coords(points), start=start, extent=extent,
                              style='arc', outline=color, width=stroke)

        if self.kind == 'helmet':
            arc((8, 10, 40, 42), 0, 180)
            outline(5, 28, 43, 28, 43, 34, 5, 34)
            line(20, 26, 20, 10, 28, 10, 28, 26)
            line(12, 22, 12, 27)
            line(36, 22, 36, 27)
        elif self.kind == 'vest':
            outline(15, 6, 20, 6, 24, 15, 28, 6, 33, 6,
                    34, 17, 40, 21, 40, 42, 8, 42, 8, 21, 14, 17)
            line(24, 15, 24, 42)
            line(15, 7, 17, 24, 17, 40)
            line(33, 7, 31, 24, 31, 40)
            line(9, 29, 39, 29)
            line(9, 34, 39, 34)
        elif self.kind == 'glasses':
            outline(5, 18, 20, 18, 20, 31, 7, 31)
            outline(28, 18, 43, 18, 41, 31, 28, 31)
            arc((20, 19, 28, 27), 0, 180)
            line(5, 21, 2, 15)
            line(43, 21, 46, 15)
        elif self.kind == 'gloves':
            outline(14, 40, 12, 31, 5, 21, 7, 18, 15, 24,
                    15, 10, 18, 8, 21, 10, 21, 21, 21, 6,
                    24, 4, 27, 6, 27, 21, 27, 9, 30, 7,
                    33, 9, 33, 23, 33, 15, 36, 13, 39, 15,
                    39, 29, 35, 40)
            outline(14, 40, 35, 40, 35, 45, 14, 45)
        elif self.kind == 'boots':
            outline(12, 5, 28, 5, 28, 27, 39, 31, 43, 35,
                    43, 41, 8, 41, 8, 31, 12, 27)
            line(9, 36, 42, 36)
            line(20, 26, 27, 26)
            line(20, 21, 27, 21)
        elif self.kind == 'respirator':
            outline(24, 12, 40, 20, 36, 34, 24, 41, 12, 34, 8, 20)
            line(8, 22, 3, 13, 9, 9)
            line(40, 22, 45, 13, 39, 9)
            canvas.create_oval(*coords((18, 24, 30, 34)), outline=color, width=stroke)
        elif self.kind == 'ear_protection':
            arc((7, 6, 41, 40), 0, 180)
            arc((12, 11, 36, 39), 0, 180)
            outline(7, 23, 15, 23, 15, 39, 7, 39)
            outline(33, 23, 41, 23, 41, 39, 33, 39)
