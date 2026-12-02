"""Restrained system-style colours for the desktop application."""

import customtkinter as ctk
from .models import UI_SCALE_VALUES


BACKGROUND = ("#F1F3F5", "#23262B")
SURFACE = ("#FFFFFF", "#2C3036")
SURFACE_ALT = ("#F7F8FA", "#32373F")
SIDEBAR = ("#E9EDF1", "#272B31")
HEADER = ("#EDF0F4", "#30353D")
BORDER = ("#CBD2DA", "#484F59")
FIELD_BORDER = ("#8795A5", "#7C899B")
FIELD = ("#FFFFFF", "#252A31")
TEXT = ("#252D38", "#E8ECF2")
MUTED = ("#606C7B", "#ADB6C3")
BUTTON = ("#F5F7F9", "#363D47")
BLUE = ("#365F8C", "#416D9B")
BLUE_HOVER = ("#2B527D", "#4D7DAD")
SELECTION = ("#DFEAF6", "#354D68")
RED = ("#AA3434", "#E28585")
RED_SURFACE = ("#FAEEEE", "#443033")
GREEN = ("#3C7650", "#88BB94")


def font(size: int = 14, weight: str = "normal") -> ctk.CTkFont:
    """Use the standard Windows desktop font with Cyrillic support."""
    return ctk.CTkFont(family="Segoe UI", size={11: 12, 12: 13}.get(size, size), weight=weight)


def button(master, **kwargs):
    defaults = dict(height=34, corner_radius=5, fg_color=SURFACE, text_color=TEXT,
                    border_color=BORDER, border_width=1, hover_color=SELECTION, font=font(13))
    return ctk.CTkButton(master, **(defaults | kwargs))


def entry(master, **kwargs):
    defaults = dict(height=34, corner_radius=5, border_width=1, fg_color=SURFACE,
                    border_color=BORDER, text_color=TEXT, font=font())
    return ctk.CTkEntry(master, **(defaults | kwargs))


class SelectionField(ctk.CTkComboBox):
    """A bounded, keyboard-accessible selector with an obvious focus state."""

    def __init__(self, master, **kwargs):
        kwargs.setdefault('state', 'readonly')
        super().__init__(master, **kwargs)
        if kwargs.get('variable') is None and self.cget('values'):
            self.set(self.cget('values')[0])
        self.bind('<FocusIn>', lambda _event: self.configure(border_color=BLUE, border_width=2))
        self.bind('<FocusOut>', lambda _event: self.configure(border_color=FIELD_BORDER, border_width=1))
        self.bind('<Up>', lambda _event: self._step(-1))
        self.bind('<Down>', lambda _event: self._step(1))
        self.bind('<Alt-Down>', self._open_from_keyboard)
        self.bind('<space>', self._open_from_keyboard)
        self.bind('<Return>', self._open_from_keyboard)
        self.bind('<Button-1>', self._open_from_keyboard)

    def configure(self, **kwargs):
        if kwargs.get('state') == 'normal':
            kwargs['state'] = 'readonly'
        return super().configure(**kwargs)

    def _open_from_keyboard(self, _event=None):
        if self.cget('state') != 'disabled':
            self.focus_set()
            self._open_dropdown_menu()
        return 'break'

    def _step(self, direction):
        values = self.cget('values')
        if self.cget('state') != 'disabled' and values:
            current = values.index(self.get()) if self.get() in values else 0
            index = max(0, min(len(values) - 1, current + direction))
            self._dropdown_callback(values[index])
        return 'break'


def option_menu(master, **kwargs):
    defaults = dict(height=36, corner_radius=4, border_width=1, border_color=FIELD_BORDER,
                    fg_color=FIELD, button_color=SURFACE_ALT,
                    button_hover_color=SELECTION, text_color=TEXT, font=font(14),
                    dropdown_fg_color=SURFACE, dropdown_text_color=TEXT,
                    dropdown_hover_color=SELECTION, dropdown_font=font(14))
    return SelectionField(master, **(defaults | kwargs))


class _TabView(ctk.CTkTabview):
    def _grid_forget_all_tabs(self, exclude_name=None):
        # CTk delays cleanup after set(). Another selection can already be
        # visible by the time that callback runs.
        super()._grid_forget_all_tabs(self.get() if exclude_name is not None else None)


def tabview(master, **kwargs):
    defaults = dict(corner_radius=5, border_width=1, border_color=BORDER, fg_color=SURFACE,
                    segmented_button_fg_color=BACKGROUND, segmented_button_selected_color=SELECTION,
                    segmented_button_selected_hover_color=SELECTION, segmented_button_unselected_color=BACKGROUND,
                    segmented_button_unselected_hover_color=SURFACE_ALT, text_color=TEXT, anchor='w')
    tabs = _TabView(master, **(defaults | kwargs))
    tabs._segmented_button.configure(font=font(13), height=32)
    return tabs
