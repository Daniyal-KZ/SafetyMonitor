"""Compact native-style forms for workspaces, connections and settings."""

from __future__ import annotations

from collections import Counter
from tkinter import TclError, filedialog, ttk
from typing import Callable

import customtkinter as ctk

from .models import MODULE_LABELS, Camera, WorkspaceStore
from .classes import RULE_CLASSES
from .inference import LEGACY_MODEL_PATH, MODEL_CHOICES, resolve_model_path
from .background import ViewJobs
from .camera_devices import list_camera_devices
from .icons import PpeIcon
from .windows import center_window
from .theme import (
    BACKGROUND, BLUE, BLUE_HOVER, BORDER, BUTTON, MUTED,
    RED, SURFACE, SURFACE_ALT, TEXT, UI_SCALE_VALUES, button, font, option_menu,
)


class CreationDialog(ctk.CTkToplevel):
    """Shared modal window with a conventional form and button bar."""

    def __init__(self, master: ctk.CTkBaseClass, title: str,
                 size: str = "520x300", submit_text: str = "Сохранить") -> None:
        super().__init__(master)
        self.attributes('-alpha', 0)
        self._destroyed = False
        self._activate_id: str | None = None
        self.title(title)
        width, height = map(int, size.split('x'))
        window_scale = self._get_window_scaling()
        zoom = ctk.ScalingTracker.get_widget_scaling(self) / window_scale
        available_width = int(self.winfo_screenwidth() / window_scale) - 60
        available_height = int(self.winfo_screenheight() / window_scale) - 100
        width = min(round(width * zoom), available_width)
        height = min(round(height * zoom), available_height)
        self.geometry(f'{width}x{height}')
        self.minsize(min(width, 480), min(height, 320))
        self.resizable(True, True)
        self.configure(fg_color=BACKGROUND)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.transient(master.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        ctk.CTkLabel(self, text=title, text_color=TEXT, font=font(19, "bold"),
                     anchor="w").grid(row=0, column=0, padx=20, pady=(16, 12), sticky="ew")
        ctk.CTkFrame(self, height=1, corner_radius=0, fg_color=BORDER).grid(
            row=1, column=0, sticky="ew")
        self.body = ctk.CTkScrollableFrame(self, width=1, height=1,
                                          fg_color="transparent", corner_radius=0,
                                          scrollbar_button_color=BORDER,
                                          scrollbar_button_hover_color=MUTED)
        self.body.grid(row=2, column=0, padx=20, pady=(12, 0), sticky="nsew")
        self.body.grid_columnconfigure(1, weight=1)

        self.error_label = ctk.CTkLabel(self, text="", text_color=RED, font=font(12),
                                       wraplength=int(size.split("x", 1)[0]) - 40,
                                       height=30, anchor="w", justify="left")
        self.error_label.grid(row=3, column=0, padx=20, pady=(6, 0), sticky="ew")
        footer = ctk.CTkFrame(self, fg_color=SURFACE_ALT, corner_radius=0,
                              border_width=1, border_color=BORDER)
        footer.grid(row=4, column=0, sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(footer, text="Отмена", fg_color=BUTTON, hover_color=BORDER,
                      text_color=TEXT, border_color=BORDER, border_width=1,
                      height=34, width=100, corner_radius=5, font=font(),
                      command=self.destroy).grid(row=0, column=1, pady=12, padx=(8, 0))
        self.save_button = ctk.CTkButton(
            footer, text=submit_text, fg_color=BLUE, hover_color=BLUE_HOVER,
            text_color='#FFFFFF', height=34, width=110, corner_radius=5,
            font=font(), command=self.submit)
        self.save_button.grid(row=0, column=2, pady=12, padx=(8, 20))
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self.submit())
        self.bind('<FocusIn>', self._reveal_focus, add='+')
        self._activate_id = self.after(50, self._activate)

    def _reveal_focus(self, event):
        """Keep keyboard navigation usable when a form needs scrolling."""
        widget = event.widget
        current = widget
        while current is not None and current is not self.body:
            current = getattr(current, 'master', None)
        if current is not self.body:
            return
        canvas = self.body._parent_canvas
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        bottom = top + widget.winfo_height()
        visible_top = canvas.canvasy(0)
        visible_height = canvas.winfo_height()
        total = max(1, self.body.winfo_height())
        if top < visible_top:
            canvas.yview_moveto(max(0, top - 8) / total)
        elif bottom > visible_top + visible_height:
            canvas.yview_moveto((bottom - visible_height + 8) / total)

    def _activate(self) -> None:
        self._activate_id = None
        if self.winfo_exists():
            if self._windows_set_titlebar_color_called:
                self._activate_id = self.after(10, self._activate)
                return
            center_window(self, self.master)
            self.attributes('-alpha', 1)
            self.lift()
            self.grab_set()
            self.focus_set()
            first = getattr(self, "name_entry", None)
            if first is not None:
                first.focus_set()

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        if self._activate_id is not None:
            try:
                self.after_cancel(self._activate_id)
            except TclError:
                pass
            self._activate_id = None
        # CTk schedules titlebar work after creation/resizing. Cancel callbacks
        # owned by this window before Tk deletes their commands.
        commands = set(self._tclCommands or ())
        for timer in self.tk.call('after', 'info'):
            try:
                script = self.tk.call('after', 'info', timer)[0]
                if self.tk.splitlist(script)[0] in commands:
                    self.after_cancel(timer)
            except TclError:
                pass
        super().destroy()

    def _revert_withdraw_after_windows_set_titlebar_color(self):
        # A nested Tk update may have already entered this callback at close.
        if getattr(self, '_destroyed', False):
            return
        try:
            if self.winfo_exists():
                super()._revert_withdraw_after_windows_set_titlebar_color()
        except TclError:
            if not getattr(self, '_destroyed', False):
                raise

    def focus_set(self):
        # A newly opened CTk window can retain this modal as the previous
        # focus owner and restore it after the modal has already closed.
        if not getattr(self, '_destroyed', False) and self.winfo_exists():
            return super().focus_set()

    focus = focus_set

    def add_field(self, row: int, label: str, placeholder: str = "") -> ctk.CTkEntry:
        ctk.CTkLabel(self.body, text=label, font=font(), text_color=TEXT, anchor="w").grid(
            row=row, column=0, sticky="w", padx=(0, 16), pady=6)
        entry = ctk.CTkEntry(self.body, placeholder_text=placeholder, height=34,
                             corner_radius=5, border_width=1, fg_color=SURFACE,
                             border_color=BORDER, text_color=TEXT, font=font())
        entry.grid(row=row, column=1, sticky="ew", pady=6)
        return entry

    def show_error(self, error: Exception) -> None:
        self.error_label.grid()
        self.error_label.configure(text=str(error))

    def save_changes(self, operation, on_saved):
        if getattr(self, '_saving', False):
            return
        self._saving = True
        caption = self.save_button.cget('text')
        self.save_button.configure(state='disabled', text='Сохранение…')
        self.error_label.configure(text='')

        def saved(result):
            on_saved(result)
            if not self._destroyed:
                self.destroy()

        def failed(error):
            if not self._destroyed:
                self._saving = False
                self.save_button.configure(state='normal', text=caption)
                self.show_error(error)

        self.master.winfo_toplevel().screen.run_store_task(operation, saved, failed)

    def submit(self) -> None:
        raise NotImplementedError


class _MemberTable(ctk.CTkFrame):
    """Persistent checkboxes in a scrollable table of workspace members."""

    def __init__(self, master, columns, variables, height):
        super().__init__(master, fg_color=SURFACE, corner_radius=0, height=1, width=1)
        self.variables = variables
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.table = ttk.Treeview(
            self, columns=('selected', *(key for key, _, _ in columns)),
            show='headings', selectmode='browse', height=height, style='Camera.Treeview')
        self.table.grid(row=0, column=0, sticky='nsew')
        self.table.heading('selected', text='Выбор', anchor='center')
        self.table.column('selected', width=66, minwidth=66, stretch=False, anchor='center')
        for key, title, width in columns:
            self.table.heading(key, text=title, anchor='w')
            self.table.column(key, width=width, minwidth=60, anchor='w', stretch=key != 'id')
        scrollbar = ctk.CTkScrollbar(self, command=self.table.yview, width=12, height=1)
        scrollbar.grid(row=0, column=1, sticky='ns')
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.bind('<Button-1>', self._click)
        self.table.bind('<space>', self._toggle_focused)
        self.status = ctk.CTkLabel(self, text='Загрузка…', text_color=MUTED, font=font(12))
        self.status.grid(row=1, column=0, columnspan=2, pady=4)

    def add(self, person_id, values, selected):
        variable = ctk.BooleanVar(master=self, value=selected)
        self.variables[person_id] = variable
        row_id = str(person_id)
        self.table.insert('', 'end', iid=row_id, values=('☑' if selected else '☐', *values))
        variable.trace_add('write', lambda *_: self.table.set(
            row_id, 'selected', '☑' if variable.get() else '☐'))

    def loaded(self):
        if self.variables:
            self.status.grid_remove()
        else:
            self.status.configure(text='Пока нет записей')

    def _click(self, event):
        row_id = self.table.identify_row(event.y)
        if self.table.identify_region(event.x, event.y) == 'cell' and row_id:
            self.table.focus_set()
            self.table.focus(row_id)
            self.table.selection_set(row_id)
            return self._toggle_focused()

    def _toggle_focused(self, _event=None):
        row_id = self.table.focus()
        if row_id:
            variable = self.variables[int(row_id)]
            variable.set(not variable.get())
        return 'break'


class WorkspaceDialog(CreationDialog):
    def __init__(self, master: ctk.CTkBaseClass, on_submit: Callable,
                 initial_name: str = "", title: str = "Новая рабочая зона", workspace=None) -> None:
        super().__init__(master, title, "680x580",
                         "Сохранить" if initial_name else "Создать")
        self.on_submit = on_submit
        self.workspace = workspace
        self.inspector_vars = {}
        self.worker_vars = {}
        self._members_loaded = False
        self._jobs = ViewJobs(self)
        self.body.grid_rowconfigure(4, weight=1)
        self.name_entry = self.add_field(0, "Название:")
        if initial_name:
            self.name_entry.insert(0, initial_name)
        ctk.CTkLabel(self.body, text="Инспекторы с доступом", font=font(13, "bold"),
                     text_color=TEXT, anchor="w").grid(row=1, column=0, columnspan=2, sticky="ew", pady=(14, 5))
        self.inspectors_list = _MemberTable(self.body,
            (('id', 'ID', 65), ('name', 'Имя и фамилия', 260), ('login', 'Логин', 190)),
            self.inspector_vars, height=3)
        self.inspectors_list.grid(row=2, column=0, columnspan=2, sticky="ew")
        ctk.CTkLabel(self.body, text="Рабочие в зоне", font=font(13, "bold"),
                     text_color=TEXT, anchor="w").grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 5))
        self.workers_list = _MemberTable(self.body,
            (('id', 'ID', 65), ('last', 'Фамилия', 225), ('first', 'Имя', 225)),
            self.worker_vars, height=4)
        self.workers_list.grid(row=4, column=0, columnspan=2, sticky="nsew")
        self.save_button.configure(state="disabled")
        app = self.master.winfo_toplevel()
        database, token = app.database, app.token

        def load():
            return database.list_inspectors(token), database.list_workers(token)

        self._jobs.submit('members', load, self._loaded, self._load_failed)

    def _loaded(self, result):
        inspectors, workers = result
        selected_inspectors = set(self.workspace.inspector_ids) if self.workspace else set()
        selected_workers = set(self.workspace.worker_ids) if self.workspace else set()
        for person in inspectors:
            self.inspectors_list.add(person.id, (person.id, person.display_name, person.username),
                                     person.id in selected_inspectors)
        for person in workers:
            self.workers_list.add(person['id'],
                (f"{person['id']:04d}", person['last_name'], person['first_name']),
                person['id'] in selected_workers)
        self.inspectors_list.loaded()
        self.workers_list.loaded()
        self._members_loaded = True
        self.save_button.configure(state='normal')

    def _load_failed(self, message):
        self.show_error(ValueError(message + " Закройте окно и попробуйте снова."))

    def submit(self) -> None:
        if getattr(self, '_saving', False) or not self._members_loaded:
            return
        try:
            name = self.name_entry.get().strip()
            if not name:
                raise ValueError("Укажите название рабочей зоны.")
            inspectors = [key for key, variable in self.inspector_vars.items() if variable.get()]
            workers = [key for key, variable in self.worker_vars.items() if variable.get()]
            self.save_changes(*self.on_submit(name, inspectors, workers))
        except (ValueError, OSError) as exc:
            self.show_error(exc)
            return


class CameraDialog(CreationDialog):
    SOURCE_KINDS = ("IP-камера (RTSP)",)

    def __init__(self, master: ctk.CTkBaseClass,
                 on_submit: Callable[[str, str, int | str, str, bool], tuple],
                 camera: Camera | None = None) -> None:
        super().__init__(master, "Свойства камеры" if camera else "Добавить камеру",
                         "640x475", "Сохранить" if camera else "Добавить")
        self.on_submit = on_submit
        self.camera = camera
        self._jobs = ViewJobs(self)
        self._device_choices = {}
        self._selected_device = None
        self._legacy_device_index = camera.source if camera and isinstance(camera.source, int) else None
        self._local_selected = self._legacy_device_index is not None
        self._devices_state = 'idle'
        self._devices_message = ''
        self.id_entry = self.add_field(0, "ID:")
        self.id_entry.insert(0, f'{camera.display_id:04d}' if camera and camera.display_id else '—')
        self.id_entry.configure(state='readonly')
        self.name_entry = self.add_field(1, "Название:")
        self.description_entry = self.add_field(2, "Описание:")

        ctk.CTkLabel(self.body, text="Тип подключения:", font=font(), text_color=TEXT,
                     anchor="w").grid(row=3, column=0, sticky="w", padx=(0, 16), pady=6)
        self.source_menu = ctk.CTkOptionMenu(
            self.body, values=list(self.SOURCE_KINDS), command=self._change_source,
            height=30, corner_radius=3, font=font(), dropdown_font=font(),
            fg_color=BUTTON, button_color=BORDER, button_hover_color=BLUE,
            text_color=TEXT, dropdown_fg_color=SURFACE, dropdown_text_color=TEXT)
        self.source_menu.grid(row=3, column=1, sticky="ew", pady=6)

        self.source_label = ctk.CTkLabel(self.body, text="Адрес RTSP:", text_color=TEXT,
                                        font=font(), anchor="w")
        self.source_label.grid(row=4, column=0, sticky="w", padx=(0, 16), pady=6)
        source_row = ctk.CTkFrame(self.body, fg_color="transparent", corner_radius=0)
        self._source_row = source_row
        source_row.grid(row=4, column=1, sticky="ew", pady=6)
        source_row.grid_columnconfigure(0, weight=1)
        self.source_entry = ctk.CTkEntry(
            source_row, height=30, corner_radius=3, font=font(), border_width=1,
            border_color=BORDER, fg_color=SURFACE, text_color=TEXT)
        self.source_entry.grid(row=0, column=0, sticky="ew")

        self.hint_label = ctk.CTkLabel(self.body, text="", font=font(12), text_color=MUTED,
                                      wraplength=430, justify="left", anchor="w")
        self.hint_label.grid(row=5, column=1, sticky="ew", pady=(0, 8))
        self.transport_label = ctk.CTkLabel(self.body, text="Транспорт RTSP:", font=font(),
                                            text_color=TEXT, anchor="w")
        self.transport_label.grid(row=6, column=0, sticky="w", padx=(0, 16), pady=6)
        self.transport_menu = ctk.CTkOptionMenu(
            self.body, values=["TCP", "UDP"], height=30, corner_radius=3,
            fg_color=BUTTON, button_color=BORDER, button_hover_color=BLUE,
            text_color=TEXT, dropdown_fg_color=SURFACE, dropdown_text_color=TEXT,
            font=font(), dropdown_font=font())
        self.transport_menu.grid(row=6, column=1, sticky="w", pady=6)
        self.enabled_var = ctk.BooleanVar(value=camera.enabled if camera else True)
        self.enabled_checkbox = ctk.CTkCheckBox(
            self.body, text="Камера включена", variable=self.enabled_var,
            checkbox_width=18, checkbox_height=18, corner_radius=2, border_width=1,
            border_color=BORDER, fg_color=BLUE, hover_color=BLUE_HOVER,
            text_color=TEXT, font=font())
        self.enabled_checkbox.grid(row=7, column=1, sticky="w", pady=(12, 0))

        if camera:
            self.name_entry.insert(0, camera.name)
            self.description_entry.insert(0, camera.description)
            kind = ('Поиск камеры…' if isinstance(camera.source, int) else
                    self.SOURCE_KINDS[0] if str(camera.source).lower().startswith(("rtsp://", "rtsps://"))
                    else 'Выберите камеру')
            self.source_menu.set(kind)
            self.transport_menu.set(camera.transport.upper())
            self._change_source(kind)
            self.source_entry.insert(0, str(camera.source))
        else:
            self._change_source(self.SOURCE_KINDS[0])
        self._refresh_devices()

    def _change_source(self, kind: str) -> None:
        self.source_entry.delete(0, "end")
        self._local_selected = kind not in self.SOURCE_KINDS
        self._selected_device = self._device_choices.get(kind) if self._local_selected else None
        if not self._local_selected:
            self._legacy_device_index = None
        if self._selected_device is not None:
            self._devices_message = ''
            if not self.name_entry.get().strip():
                self.name_entry.insert(0, self._selected_device.name)
        self._show_source_controls()

    def _show_source_controls(self):
        kind = self.source_menu.get()
        rtsp = kind == self.SOURCE_KINDS[0]
        local = self._local_selected
        self.source_entry.configure(placeholder_text="rtsp://…")
        if local:
            self.source_label.grid_remove()
            self._source_row.grid_remove()
        else:
            self.source_label.grid()
            self._source_row.grid()
        self.transport_menu.configure(state="normal" if rtsp else "disabled")
        if local:
            self._update_device_controls()
        else:
            self.hint_label.grid()
            self.hint_label.configure(text='rtsp://пользователь:пароль@адрес:554/путь')
            if not getattr(self, '_saving', False):
                self.save_button.configure(state='normal')

    def _refresh_devices(self):
        if self._jobs.running('devices') or self._destroyed:
            return
        self._devices_state = 'loading'
        self._devices_message = 'Поиск камер…'
        self._update_device_controls()
        self._jobs.submit('devices', list_camera_devices, self._devices_loaded, self._devices_failed)

    def _devices_loaded(self, devices):
        previous = self._selected_device
        names = Counter(device.name for device in devices)
        choices = {}
        for device in devices:
            label = device.name if names[device.name] == 1 else f'{device.name} · {device.index + 1}'
            while label in choices or label in self.SOURCE_KINDS:
                label += f' · {device.index + 1}'
            choices[label] = device
        self._device_choices = choices
        selected = None
        if self._local_selected and previous is not None:
            selected = next((device for device in devices
                             if (device.path == previous.path if previous.path else
                                 (device.index, device.name) == (previous.index, previous.name))), None)
        elif self._local_selected and self._legacy_device_index is not None:
            selected = next((device for device in devices if device.index == self._legacy_device_index), None)
        missing = selected is None and (previous is not None or self._legacy_device_index is not None)
        self._legacy_device_index = None
        self._selected_device = selected
        self._devices_state = 'ready'
        self._devices_message = ('Камеры не найдены' if not devices else
                                 'Выбранная камера недоступна' if missing else '')
        self.source_menu.configure(values=[self.SOURCE_KINDS[0], *choices])
        if self._local_selected:
            self.source_menu.set(next((label for label, device in choices.items() if device is selected),
                                      'Камера недоступна'))
        self._update_device_controls()

    def _devices_failed(self, message):
        self._devices_state = 'error'
        self._devices_message = str(message)
        self._device_choices = {}
        self._selected_device = None
        self.source_menu.configure(values=list(self.SOURCE_KINDS))
        if self._local_selected:
            self.source_menu.set('Камера недоступна')
        else:
            self.error_label.configure(text=self._devices_message)
        self._update_device_controls()

    def _update_device_controls(self):
        if not self._local_selected:
            return
        self.hint_label.configure(text=self._devices_message)
        if self._devices_message:
            self.hint_label.grid()
        else:
            self.hint_label.grid_remove()
        if not getattr(self, '_saving', False):
            self.save_button.configure(state='normal' if self._devices_state == 'ready'
                                       and self._selected_device is not None else 'disabled')

    def submit(self) -> None:
        if getattr(self, '_saving', False):
            return
        try:
            name = self.name_entry.get().strip()
            if not name:
                raise ValueError("Укажите название камеры.")
            raw = self.source_entry.get().strip()
            kind = self.source_menu.get()
            if kind not in self.SOURCE_KINDS:
                if self._devices_state != 'ready' or self._selected_device is None:
                    raise ValueError("Выберите камеру из списка.")
                source: int | str = self._selected_device.index
            else:
                if kind == self.SOURCE_KINDS[0] and not raw.lower().startswith(("rtsp://", "rtsps://")):
                    raise ValueError("Адрес IP-камеры должен начинаться с rtsp:// или rtsps://.")
                source = raw
            # Filesystem checks and persistence run in the store worker.
            self.save_changes(*self.on_submit(name, self.description_entry.get().strip(), source,
                              self.transport_menu.get().lower(), bool(self.enabled_var.get())))
        except (ValueError, OSError) as exc:
            self.show_error(exc)
            return


class CameraSettingsDialog(CreationDialog):
    """Per-camera module selection, persisted only after a successful save."""

    def __init__(self, master: ctk.CTkBaseClass, camera: Camera,
                 on_save: Callable[[dict[str, bool]], tuple], model_path: str = "best.pt") -> None:
        super().__init__(master, "Модули СИЗ", "620x700")
        self.camera = camera
        self.on_save = on_save
        self.module_vars: dict[str, ctk.BooleanVar] = {}
        self.body.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.body, text=f"{camera.display_id:04d} · {camera.name}" if camera.display_id else camera.name,
                     font=font(16, "bold"),
                     text_color=TEXT, anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(2, 8))
        group = ctk.CTkFrame(self.body, fg_color=SURFACE, corner_radius=6,
                             border_color=BORDER, border_width=1)
        group.grid(row=1, column=0, columnspan=2, sticky="ew")
        group.grid_columnconfigure(1, weight=1)
        legacy = resolve_model_path(model_path) == LEGACY_MODEL_PATH.resolve()
        supported = {"helmet"} if legacy else set(RULE_CLASSES)
        for index, (key, label) in enumerate(MODULE_LABELS.items()):
            self.module_vars[key] = ctk.BooleanVar(value=getattr(camera.rules, key))
            available = key in supported
            PpeIcon(group, key, supported=available).grid(
                row=index * 2, column=0, padx=(14, 12), pady=10)
            caption = ctk.CTkFrame(group, fg_color='transparent')
            caption.grid(row=index * 2, column=1, sticky='ew', pady=10)
            ctk.CTkLabel(caption, text=label, text_color=TEXT if available else MUTED,
                         font=font(16), anchor='w').pack(fill='x')
            if not available:
                ctk.CTkLabel(caption, text='Нет в выбранной модели', text_color=MUTED,
                             font=font(14), height=20, anchor='w').pack(fill='x')
            control = self._switch(group, self.module_vars[key], available)
            control.grid(row=index * 2, column=2, padx=(12, 16), pady=10)
            if index < len(MODULE_LABELS) - 1:
                ctk.CTkFrame(group, height=1, corner_radius=0, fg_color=BORDER).grid(
                    row=index * 2 + 1, column=0, columnspan=3, padx=14, sticky="ew")

    @staticmethod
    def _switch(master, variable, supported=True):
        control = ctk.CTkSwitch(
            master, text='', width=40, height=28, switch_width=36, switch_height=20,
            variable=variable, state='normal' if supported else 'disabled',
            fg_color=BORDER, progress_color=BLUE, button_color=('#FFFFFF', '#E8ECF2'),
            button_hover_color=('#F1F3F5', '#FFFFFF'), border_color=BORDER, border_width=2)
        # CTkSwitch is pointer-only by default; include it in keyboard navigation.
        control._canvas.configure(takefocus=supported)
        control._canvas.bind('<space>', lambda _event: control.toggle())
        control._canvas.bind('<FocusIn>', lambda _event: control.configure(border_color=BLUE))
        control._canvas.bind('<FocusOut>', lambda _event: control.configure(border_color=BORDER))
        return control

    @staticmethod
    def _settings_row(group: ctk.CTkFrame, row: int, text: str,
                      variable: ctk.BooleanVar, supported: bool = True) -> None:
        ctk.CTkLabel(group, text=text, text_color=TEXT, font=font(), height=20, anchor="w").grid(
            row=row, column=0, sticky="ew", padx=14, pady=8)
        CameraSettingsDialog._switch(group, variable, supported).grid(
            row=row, column=1, padx=(10, 16), pady=10)

    def submit(self) -> None:
        values = {key: bool(variable.get()) for key, variable in self.module_vars.items()}
        self.save_changes(*self.on_save(values))


class ApplicationSettingsDialog(CreationDialog):
    """Readable preferences with labels directly above their controls."""

    THEME_VALUES = {"Светлая": "Light", "Тёмная": "Dark", "Системная": "System"}

    def __init__(self, master: ctk.CTkBaseClass, store: WorkspaceStore,
                 on_save: Callable[[], None]) -> None:
        super().__init__(master, "Настройки приложения", "680x700" if store.can_manage else "680x510")
        self.store = store
        self.can_manage = store.can_manage
        self.on_save = on_save
        self.error_label.grid_remove()
        group = self._section(0, 'Внешний вид')
        self.theme_menu = self._option_field(group, 0, 0, "Тема", list(self.THEME_VALUES))
        reverse_themes = {value: label for label, value in self.THEME_VALUES.items()}
        self.theme_menu.set(reverse_themes.get(str(store.settings["theme"]), "Светлая"))
        self.zoom_menu = self._option_field(group, 0, 1, 'Масштаб интерфейса',
                                          [f'{value}%' for value in UI_SCALE_VALUES])
        self.zoom_menu.set(f"{store.settings.get('ui_scale', 100)}%")
        group = self._section(2, 'Наблюдение')
        self.auto_connect_var = ctk.BooleanVar(value=bool(store.settings["auto_connect"]))
        retry_values = sorted({1, 3, 5, 10, 15, 30, 60, 120, 300, int(store.settings['reconnect_seconds'])})
        self.reconnect_menu = self._option_field(group, 0, 0, "Повтор подключения, сек.", [str(v) for v in retry_values])
        self.reconnect_menu.set(str(store.settings['reconnect_seconds']))
        self.auto_connect_checkbox = ctk.CTkCheckBox(
            group, text='Подключать камеры при открытии зоны', variable=self.auto_connect_var,
            font=font(15), text_color=TEXT, checkbox_width=22, checkbox_height=22,
            corner_radius=3, border_width=2, border_color=MUTED, fg_color=BLUE,
            hover_color=BLUE_HOVER, height=32)
        self.auto_connect_checkbox.grid(row=2, column=0, columnspan=2, sticky='w', padx=16, pady=(0, 12))
        checkbox_canvas = self.auto_connect_checkbox._canvas
        checkbox_canvas.configure(takefocus=True)
        checkbox_canvas.bind('<space>', lambda _event: self.auto_connect_checkbox.toggle())
        checkbox_canvas.bind('<FocusIn>', lambda _event: self.auto_connect_checkbox.configure(border_color=BLUE))
        checkbox_canvas.bind('<FocusOut>', lambda _event: self.auto_connect_checkbox.configure(border_color=MUTED))
        if not self.can_manage:
            return
        group = self._section(4, 'Распознавание')
        self.model_paths = {label: path for path, label in MODEL_CHOICES.items()}
        current_path = str(store.settings["model_path"])
        if current_path not in self.model_paths.values():
            self.model_paths[f"RF-DETR: {resolve_model_path(current_path).name}"] = current_path
        ctk.CTkLabel(group, text='Модель распознавания', font=font(15), text_color=TEXT, anchor='w').grid(
            row=0, column=0, columnspan=2, padx=16, pady=(12, 6), sticky='ew')
        self.model_menu = option_menu(group, values=list(self.model_paths), width=255, height=40,
                                      font=font(16), dropdown_font=font(16))
        self.model_menu.grid(row=1, column=0, columnspan=2, padx=16, pady=(0, 8), sticky='ew')
        self.model_menu.set(next(label for label, path in self.model_paths.items() if path == current_path))
        self.model_menu.configure(command=lambda _: self._show_model_path())
        button(group, text="Выбрать файл RF-DETR…", command=self._choose_model,
               width=225, height=38, font=font(15)).grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 14))
        self.model_path_label = ctk.CTkLabel(
            group, text="", font=font(14), text_color=MUTED,
            anchor="w", justify="left", wraplength=590)
        self.model_path_label.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 10))
        group.bind('<Configure>', lambda event: self.model_path_label.configure(
            wraplength=max(100, int(event.width / group._get_widget_scaling()) - 28)), add='+')
        self._show_model_path()

    def _section(self, row, title):
        ctk.CTkLabel(self.body, text=title, font=font(17, 'bold'), text_color=TEXT,
                     anchor='w').grid(row=row, column=0, columnspan=2, sticky='ew',
                                      pady=(18 if row else 0, 8))
        group = ctk.CTkFrame(self.body, fg_color=SURFACE, corner_radius=4,
                             border_width=1, border_color=BORDER)
        group.grid(row=row + 1, column=0, columnspan=2, sticky='ew')
        group.grid_columnconfigure((0, 1), weight=1, uniform='settings_fields')
        return group

    def _show_model_path(self) -> None:
        path = resolve_model_path(self.model_paths[self.model_menu.get()])
        self.model_path_label.configure(text=str(path) + ("" if path.is_file() else "\nФайл пока отсутствует."))

    def _choose_model(self) -> None:
        if not self.can_manage:
            return
        path = filedialog.askopenfilename(parent=self, title="Модель RF-DETR",
                                          filetypes=[("Веса RF-DETR", "*.pt")])
        if path:
            resolved = resolve_model_path(path)
            label = next((label for label, saved in self.model_paths.items()
                          if resolve_model_path(saved) == resolved), None)
            if label is None:
                base = f"RF-DETR: {resolved.name}"
                label, number = base, 2
                while label in self.model_paths:
                    label = f"{base} ({number})"
                    number += 1
                self.model_paths[label] = path
            self.model_menu.configure(values=list(self.model_paths))
            self.model_menu.set(label)
            self._show_model_path()

    @staticmethod
    def _option_field(group: ctk.CTkFrame, row: int, column: int, label: str,
                      values: list[str]):
        field = ctk.CTkFrame(group, fg_color='transparent', corner_radius=0)
        field.grid(row=row, column=column, sticky='ew', padx=(16, 8) if column == 0 else (8, 16), pady=12)
        field.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(field, text=label, font=font(15), text_color=TEXT, anchor='w').grid(
            row=0, column=0, sticky='ew', pady=(0, 6))
        menu = option_menu(field, values=values, width=200, height=40,
                           font=font(16), dropdown_font=font(16))
        menu.grid(row=1, column=0, sticky='ew')
        return menu

    def submit(self) -> None:
        model_path = self.model_paths[self.model_menu.get()] if self.can_manage else self.store.settings['model_path']
        if self.can_manage and model_path != self.store.settings["model_path"]:
            path = resolve_model_path(model_path)
            if not path.is_file():
                self.show_error(ValueError(f"Файл модели не найден: {path}"))
                return
            if path != LEGACY_MODEL_PATH.resolve() and not path.with_suffix('.labels.json').is_file():
                self.show_error(ValueError("Рядом с весами RF-DETR нужна карта .labels.json."))
                return
        settings = dict(theme=self.THEME_VALUES[self.theme_menu.get()],
                        ui_scale=int(self.zoom_menu.get().removesuffix('%')),
                        auto_connect=bool(self.auto_connect_var.get()),
                        reconnect_seconds=int(self.reconnect_menu.get()))
        if self.can_manage and model_path != self.store.settings['model_path']:
            settings['model_path'] = model_path
        self.save_changes(lambda store: store.update_settings(**settings), lambda _: self.on_save())
