"""Classic desktop workspace, camera wall, and camera management table."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from .dialogs import ApplicationSettingsDialog, CameraDialog, CameraSettingsDialog
from .account_ui import AsyncMixin
from .models import Camera, MODULE_LABELS, Workspace, WorkspaceStore, source_label
from .camera_layout import page_capacity, tile_rectangles
from .theme import BACKGROUND, BLUE, BORDER, MUTED, SURFACE, TEXT, font, button, option_menu, tabview
from .video import VideoPlayerFrame
from .workspaces import WorkspaceManager


class MainDashboard(ctk.CTkFrame, AsyncMixin):
    PAGE_SIZE = 9

    def __init__(self, master: ctk.CTk, store: WorkspaceStore) -> None:
        super().__init__(master, fg_color=BACKGROUND, corner_radius=0)
        self.store = store
        self.can_manage = store.can_manage
        self.can_edit_cameras = getattr(store, 'can_edit_cameras', store.can_manage)
        self.workspace: Workspace | None = None
        self.selected_camera_id: str | None = None
        self.tiles: dict[str, VideoPlayerFrame] = {}
        self._retired_tiles: list[VideoPlayerFrame] = []
        self._states: dict[str, tuple[str, str]] = {}
        self._dialogs: list[ctk.CTkToplevel] = []
        self._page = 0
        self._closed = False
        self._table_refreshing = False
        self._current_page_size = 9
        self._focused_camera_id = None
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_toolbar()
        self.workspace_manager = WorkspaceManager(self, store, self.select_workspace, self.remove_workspace)
        self.workspace_manager.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        self.workspace_manager.grid_propagate(False)

        self.content = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.content.grid(row=1, column=1, sticky="nsew", padx=8, pady=(0, 8))
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)
        heading = ctk.CTkFrame(self.content, fg_color="transparent", corner_radius=0)
        heading.grid(row=0, column=0, sticky="ew", pady=(4, 8))
        heading.grid_columnconfigure(0, weight=1)
        self.workspace_label = ctk.CTkLabel(heading, text="Рабочая зона не выбрана", text_color=TEXT,
                                           font=font(20, "bold"), anchor="w")
        self.workspace_label.grid(row=0, column=0, sticky="ew", padx=4)
        self.count_label = ctk.CTkLabel(heading, text="", text_color=MUTED, font=font(12))
        self.count_label.grid(row=0, column=1, padx=4)
        self.section_menu = option_menu(heading, values=['Наблюдение', 'Камеры'],
                                         command=self.winfo_toplevel().show_section)
        self.section_menu.set('Наблюдение')
        self.section_menu.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.section_menu.grid_remove()

        self.tabs = tabview(self.content)
        self.tabs.grid(row=1, column=0, sticky="nsew")
        for name in ("Наблюдение", "Камеры"):
            tab = self.tabs.add(name)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
        observation = self.tabs.tab('Наблюдение')
        observation.grid_rowconfigure(0, weight=1)
        self.wall = ctk.CTkFrame(observation, fg_color=('#E3E7EC', '#191D23'),
                                 corner_radius=0, border_width=0, width=1, height=1)
        self.wall.grid(row=0, column=0, sticky="nsew")
        self.wall.grid_propagate(False)
        self.wall.bind('<Configure>', self._place_tiles)
        self.wall.bind('<Map>', self._place_tiles)
        self.empty_frame = ctk.CTkFrame(self.wall, fg_color="transparent", corner_radius=0)
        self.empty_frame.grid_columnconfigure(0, weight=1)
        self.empty_label = ctk.CTkLabel(self.empty_frame, text="Создайте или откройте рабочую зону.",
                                       text_color=MUTED, font=font(14))
        self.empty_label.grid(row=0, column=0, padx=16, pady=(80, 14))
        self.empty_button = self._button(self.empty_frame, "Создать рабочую зону…",
                                         self.workspace_manager.create_workspace, width=230)
        self.empty_button.grid(row=1, column=0, pady=(0, 80))
        self._build_camera_table()

        paging = ctk.CTkFrame(self.content, fg_color="transparent", corner_radius=0)
        self.paging = paging
        paging.grid(row=2, column=0, sticky="ew", pady=(5, 0))
        paging.grid_columnconfigure(0, weight=1)
        self.page_label = ctk.CTkLabel(paging, text="", text_color=MUTED, font=font(12), anchor="w")
        self.page_label.grid(row=0, column=0, sticky="ew")
        self.previous_button = self._button(paging, "Назад", lambda: self.change_page(-1), width=75)
        self.previous_button.grid(row=0, column=1, padx=(6, 0))
        self.next_button = self._button(paging, "Далее", lambda: self.change_page(1), width=75)
        self.next_button.grid(row=0, column=2, padx=(6, 0))

        status = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, border_width=1, border_color=BORDER)
        status.grid(row=2, column=0, columnspan=2, sticky="ew")
        status.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(status, text="Готово", height=28, text_color=MUTED,
                                        font=font(11), anchor="w")
        self.status_label.grid(row=0, column=0, sticky="ew", padx=10)
        self.journal_label = ctk.CTkLabel(status, text="Журнал: запись включена", text_color=MUTED,
                                         font=font(11), height=28)
        self.journal_label.grid(row=0, column=1, padx=10)
        self.content.bind("<Configure>", self._on_resize)
        self.apply_settings()
        if self.store.workspaces:
            self.workspace_manager.select_workspace(self.store.workspaces[0].id)
        else:
            self._show_empty()
        self._update_paging()
        self._update_actions()

    @staticmethod
    def _button(master, text: str, command, width: int = 130) -> ctk.CTkButton:
        return button(master, text=text, command=command, width=width)

    def _build_toolbar(self) -> None:
        toolbar = ctk.CTkFrame(self, fg_color=BACKGROUND, corner_radius=0)
        self.toolbar = toolbar
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=12)
        self._toolbar_layout = None
        primary, playback, view = (ctk.CTkFrame(toolbar, fg_color="transparent", corner_radius=0)
                                   for _ in range(3))
        self._toolbar_groups = (primary, playback, view)
        self.add_button = self._button(primary, "Добавить камеру…", self.add_camera, width=154)
        self.add_button.grid(row=0, column=0, padx=(0, 6))
        self.properties_button = self._button(primary, "Свойства…", self.edit_camera, width=100)
        self.properties_button.grid(row=0, column=1, padx=(0, 6))
        self.modules_button = self._button(primary, "Модули СИЗ…", self.camera_settings, width=125)
        self.modules_button.grid(row=0, column=2)
        self.connect_button = self._button(playback, "Подключить", self.connect_cameras, width=110)
        self.connect_button.grid(row=0, column=0, padx=(0, 6))
        self.disconnect_button = self._button(playback, "Отключить", self.disconnect_cameras, width=110)
        self.disconnect_button.grid(row=0, column=1)
        self._button(view, 'Журнал / кадры', self.winfo_toplevel().open_journal, width=138).grid(row=0, column=0)
        toolbar.bind("<Configure>", self._layout_toolbar)
        self._layout_toolbar()

    def _layout_toolbar(self, _event=None) -> None:
        scale = self._get_widget_scaling()
        width = self.toolbar.winfo_width() / scale
        short = self.winfo_height() / scale < 470
        layout = 1 if width >= 800 else 2 if width >= 665 else 3
        if short and layout != 1:
            # The camera management commands remain available in the Cameras menu.
            layout = 0
        if layout == self._toolbar_layout:
            return
        self._toolbar_layout = layout
        for column in range(3):
            self.toolbar.grid_columnconfigure(column, weight=0)
        self.toolbar.grid_columnconfigure(2 if layout == 1 else 1, weight=1)
        groups = self._toolbar_groups
        if layout == 0:
            groups[0].grid_forget()
            groups = groups[1:]
        positions = {
            0: ((0, 0), (0, 1)),
            1: ((0, 0), (0, 1), (0, 2)),
            2: ((0, 0), (0, 1), (1, 0)),
            3: ((0, 0), (1, 0), (2, 0)),
        }[layout]
        for group, (row, column) in zip(groups, positions):
            group.grid(row=row, column=column, sticky="w", padx=(0, 16) if column < 2 else 0,
                       pady=(8 if row else 0, 0))

    def _build_camera_table(self) -> None:
        tab = self.tabs.tab("Камеры")
        tab.grid_columnconfigure(0, weight=1)
        columns = ("id", "name", "state", "source", "modules")
        self.camera_table = ttk.Treeview(tab, columns=columns, show="headings", selectmode="browse",
                                         style="Camera.Treeview")
        self.camera_table.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=(4, 0))
        for key, title, width in (("id", "ID", 70), ("name", "Камера", 155), ("state", "Состояние", 150),
                                   ("source", "Источник", 300), ("modules", "Модули СИЗ", 260)):
            self.camera_table.heading(key, text=title, anchor="w")
            self.camera_table.column(key, width=width, minwidth=60 if key == 'id' else 90,
                                     stretch=key != 'id', anchor="w")
        y_scroll = ctk.CTkScrollbar(tab, command=self.camera_table.yview, width=12)
        y_scroll.grid(row=0, column=1, sticky="ns", pady=4)
        x_scroll = ctk.CTkScrollbar(tab, command=self.camera_table.xview, orientation="horizontal", height=12)
        x_scroll.grid(row=1, column=0, sticky="ew", padx=4)
        self.camera_table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.camera_table.bind("<<TreeviewSelect>>", self._on_table_selection)
        self.camera_table.bind("<Double-1>", self._open_camera_row)
        self.camera_table.bind("<Return>", self._open_camera_row)
        self.camera_table.bind("<Button-3>", self._camera_context_menu)

    @property
    def selected_camera(self) -> Camera | None:
        if self.workspace is None:
            return None
        return next((camera for camera in self.workspace.cameras if camera.id == self.selected_camera_id), None)

    @property
    def _page_size(self):
        count = len(self.workspace.cameras) if self.workspace else 0
        return min(self.PAGE_SIZE, page_capacity(count, 'auto'))

    def select_workspace(self, workspace: Workspace, camera: Camera | None = None) -> None:
        changed = self.workspace is None or self.workspace.id != workspace.id
        self.workspace = workspace
        self.selected_camera_id = camera.id if camera else None
        self.workspace_label.configure(text=workspace.name)
        if changed:
            self._page = workspace.cameras.index(camera) // self._page_size if camera else 0
            self._focused_camera_id = None
            self._render_wall()
        elif camera is not None:
            index = workspace.cameras.index(camera)
            if index // self._page_size != self._page:
                self._page = index // self._page_size
                self._render_wall()
        for tile in self.tiles.values():
            tile.workspace_name = workspace.name
        self._refresh_table()
        self._highlight_selection()
        self._update_actions()

    def _show_empty(self) -> None:
        self.empty_frame.place(relx=.5, rely=.5, anchor='center')
        if self.workspace is None:
            self.empty_label.configure(text="Рабочая зона не выбрана." if self.can_manage else
                                       "Нет назначенных рабочих зон.")
            self.empty_button.configure(text="Создать рабочую зону…", command=self.workspace_manager.create_workspace)
        else:
            self.empty_label.configure(text="В этой рабочей зоне пока нет камер.")
            self.empty_button.configure(text="Добавить камеру…", command=self.add_camera)
        self.empty_button.configure(state='normal' if self.can_manage else 'disabled')

    def _retire_tiles(self, keep_ids: set[str] | None = None) -> None:
        keep_ids = keep_ids or set()
        for camera_id, tile in list(self.tiles.items()):
            if camera_id in keep_ids:
                continue
            tile.close(wait=False)
            tile.destroy()
            self._retired_tiles.append(tile)
            self._states[camera_id] = "disconnected", "Не подключена"
            del self.tiles[camera_id]
        self._retired_tiles = [tile for tile in self._retired_tiles if not tile.wait_closed(timeout=0)]

    def _render_wall(self) -> None:
        self.empty_frame.place_forget()
        cameras = self.workspace.cameras if self.workspace else []
        size = self._page_size
        if size != self._current_page_size:
            anchor = next((index for index, camera in enumerate(cameras) if camera.id == self.selected_camera_id),
                          self._page * self._current_page_size)
            self._page = anchor // size
            self._current_page_size = size
        self._page = max(0, min(self._page, max(0, (len(cameras) - 1) // size)))
        visible = cameras[self._page * size:(self._page + 1) * size]
        self._retire_tiles({camera.id for camera in visible})
        if self._focused_camera_id not in self.tiles:
            self._focused_camera_id = None
        for camera in visible:
            if camera.id in self.tiles:
                self.tiles[camera.id].worker_ids = tuple(self.workspace.worker_ids)
                self.tiles[camera.id].workspace_id = self.workspace.id
                continue
            tile = VideoPlayerFrame(self.wall, reconnect_seconds=float(self.store.settings["reconnect_seconds"]),
                                    model_path=self.store.settings["model_path"],
                                    on_analysis=self.winfo_toplevel().recorder.submit,
                                    on_status=lambda state, detail, camera_id=camera.id:
                                    self._on_camera_status(camera_id, state, detail))
            tile.configure(height=240, width=320)
            tile.grid_propagate(False)
            self._bind_tile_selection(tile, camera.id)
            self.tiles[camera.id] = tile
            tile.worker_ids = tuple(self.workspace.worker_ids)
            tile.workspace_id = self.workspace.id
            tile.set_camera(camera, self.workspace.name, auto_connect=bool(self.store.settings["auto_connect"]))
        self._place_tiles()
        if not visible:
            self._show_empty()
        self._update_paging()
        self._refresh_table()
        self._update_actions()

    def _place_tiles(self, _event=None) -> None:
        if not self.tiles:
            return
        scale = self._get_widget_scaling()
        width, height = self.wall.winfo_width() / scale, self.wall.winfo_height() / scale
        if width < 20 or height < 20:
            return
        focused = self._focused_camera_id
        capacity = 1 if focused else self._page_size
        rows = {1: 1, 2: 1, 4: 2, 9: 3}[capacity]
        row_height = (height - (rows + 1) * 8) / rows
        compact = capacity == 9 or row_height < 110
        hide_header = row_height < 78
        chrome = VideoPlayerFrame.COMPACT_CHROME_HEIGHT if compact else VideoPlayerFrame.CHROME_HEIGHT
        if hide_header:
            chrome = VideoPlayerFrame.MINIMAL_CHROME_HEIGHT
        rectangles = tile_rectangles(width, height, capacity, chrome)
        visible = [self.tiles[focused]] if focused in self.tiles else list(self.tiles.values())
        for tile in self.tiles.values():
            if tile not in visible and tile.winfo_manager() == 'place':
                tile.place_forget()
        for tile, (x, y, tile_width, tile_height) in zip(visible, rectangles):
            tile.set_compact(compact, hide_header=hide_header)
            tile.configure(width=tile_width, height=tile_height)
            tile.place(x=x, y=y)
        self._highlight_selection()

    def toggle_camera_focus(self, camera_id=None):
        camera_id = camera_id or self.selected_camera_id
        if camera_id not in self.tiles:
            return
        self._select_camera(camera_id)
        self._focused_camera_id = None if self._focused_camera_id == camera_id else camera_id
        self._place_tiles()
        self._update_actions()
        return 'break'

    def exit_camera_focus(self, _event=None):
        if self._focused_camera_id is not None:
            self._focused_camera_id = None
            self._place_tiles()
            self._update_actions()
        return 'break'

    def _bind_tile_selection(self, widget, camera_id: str) -> None:
        widget.bind("<Button-1>", lambda _event: self._select_camera(camera_id), add="+")
        widget.bind('<Double-Button-1>', lambda _event: self.toggle_camera_focus(camera_id), add='+')
        for child in widget.winfo_children():
            self._bind_tile_selection(child, camera_id)

    def _on_resize(self, _event=None) -> None:
        self._layout_toolbar()
        scale = self._get_widget_scaling()
        width = self.content.winfo_width() / scale
        short = self.winfo_height() / scale < 470
        # Keep every section reachable when zoom leaves little horizontal room.
        names = list(self.tabs._tab_dict)
        self.section_menu.configure(values=names)
        self.section_menu.set(self.tabs.get())
        if width < 650:
            self.tabs._segmented_button.grid_remove()
            if short:
                self.workspace_label.grid_remove()
                self.count_label.grid_remove()
                self.section_menu.grid(row=0, pady=0)
            else:
                self.workspace_label.grid()
                self.count_label.grid()
                self.section_menu.grid(row=1, pady=(8, 0))
        else:
            self.workspace_label.grid()
            self.count_label.grid()
            self.section_menu.grid_remove()
            self.tabs._segmented_button.grid()
        self._place_tiles()

    def _on_camera_status(self, camera_id: str, state: str, detail: str) -> None:
        if self._closed:
            return
        previous = self._states.get(camera_id)
        self._states[camera_id] = state, detail
        if self.tabs.get() == 'Камеры' and self.camera_table.exists(camera_id):
            self.camera_table.set(camera_id, "state", detail)
        self._update_status()
        if previous is None or previous[0] != state:
            self._update_playback()

    def _refresh_table(self) -> None:
        self._table_refreshing = True
        try:
            self.camera_table.delete(*self.camera_table.get_children())
            if self.workspace is not None:
                for camera in self.workspace.cameras:
                    detail = self._states.get(camera.id, ("disconnected", "Не подключена"))[1]
                    if not camera.enabled:
                        detail = "Отключена в настройках"
                    modules = ", ".join(label for key, label in MODULE_LABELS.items() if getattr(camera.rules, key))
                    self.camera_table.insert("", "end", iid=camera.id,
                                             values=(f'{camera.display_id:04d}' if camera.display_id else '—',
                                                     camera.name, detail, source_label(camera.source), modules or "Не выбраны"))
                if self.selected_camera_id and self.camera_table.exists(self.selected_camera_id):
                    self.camera_table.selection_set(self.selected_camera_id)
        finally:
            self._table_refreshing = False
        self._update_status()
        self._update_playback()

    def _on_table_selection(self, _event=None) -> None:
        if not self._table_refreshing and self.camera_table.selection():
            camera_id = self.camera_table.selection()[0]
            if camera_id != self.selected_camera_id:
                self._select_camera(camera_id)

    def _open_camera_row(self, event):
        if event.keysym == 'Return':
            camera_id = self.camera_table.focus()
        else:
            camera_id = self.camera_table.identify_row(event.y)
        if camera_id and self.can_edit_cameras:
            self._select_camera(camera_id)
            self.edit_camera()
        return 'break'

    def _select_camera(self, camera_id: str) -> None:
        if self._focused_camera_id and self._focused_camera_id != camera_id:
            self._focused_camera_id = None
            self._place_tiles()
        self.selected_camera_id = camera_id
        if self.workspace:
            index = next(index for index, camera in enumerate(self.workspace.cameras) if camera.id == camera_id)
            if index // self._page_size != self._page:
                self._page = index // self._page_size
                self._render_wall()
            if self.camera_table.exists(camera_id):
                self.camera_table.selection_set(camera_id)
        self._highlight_selection()
        self._update_actions()
        if self.workspace:
            self.workspace_manager.highlight(self.workspace.id, camera_id)

    def _highlight_selection(self) -> None:
        for camera_id, tile in self.tiles.items():
            tile.configure(border_color=BLUE if camera_id == self.selected_camera_id else BORDER,
                            border_width=2 if camera_id == self.selected_camera_id else 1)

    def _update_actions(self) -> None:
        self.add_button.configure(state="normal" if self.workspace and self.can_manage else "disabled")
        self.properties_button.configure(state='normal' if self.selected_camera and self.can_edit_cameras else 'disabled')
        self.modules_button.configure(state='normal' if self.selected_camera and self.can_manage else 'disabled')
        self._update_playback()

    def _update_playback(self):
        cameras = []
        if self.workspace:
            size = self._page_size
            cameras = self.workspace.cameras[self._page * size:(self._page + 1) * size]
        states = [self.tiles[camera.id].state if camera.id in self.tiles else 'disconnected'
                  for camera in cameras if camera.enabled and self.selected_camera_id in (None, camera.id)]
        for control, enabled in ((self.connect_button, any(s in {'disconnected', 'error'} for s in states)),
                                 (self.disconnect_button, any(s != 'disconnected' for s in states))):
            state = 'normal' if enabled else 'disabled'
            if control.cget('state') != state:
                control.configure(state=state)

    def _update_status(self) -> None:
        count = len(self.workspace.cameras) if self.workspace else 0
        live = sum(tile.state == "streaming" for tile in self.tiles.values())
        count_text = f"Камер: {count}" if self.workspace else ""
        if self.count_label.cget('text') != count_text:
            self.count_label.configure(text=count_text)
        if hasattr(self, "status_label"):
            status_text = (f"{self.workspace.name if self.workspace else 'Рабочая зона не выбрана'}"
                           f"  |  Подключено: {live} из {len(self.tiles)} на странице")
            if getattr(self, '_busy', False):
                status_text += '  |  Сохранение…'
            if self.status_label.cget('text') != status_text:
                self.status_label.configure(text=status_text)

    def _update_paging(self) -> None:
        count = len(self.workspace.cameras) if self.workspace else 0
        pages = max(1, (count + self._page_size - 1) // self._page_size)
        if pages > 1 and self.tabs.get() in {'Наблюдение', 'Камеры'}:
            self.paging.grid(row=2, column=0, sticky="ew", pady=(5, 0))
        else:
            self.paging.grid_forget()
        self.page_label.configure(text=f"Страница {self._page + 1} из {pages}" if count else "")
        self.previous_button.configure(state="normal" if self._page > 0 else "disabled")
        self.next_button.configure(state="normal" if self._page + 1 < pages else "disabled")

    def change_page(self, offset: int) -> None:
        self.selected_camera_id = None
        self._focused_camera_id = None
        if self.workspace is not None:
            self.workspace_manager.highlight(self.workspace.id)
        self._page += offset
        self._render_wall()

    def connect_cameras(self) -> None:
        if self.workspace is None:
            self.status_label.configure(text='Выберите рабочую зону.')
            return
        if self.tabs.get() == 'Камеры':
            selection = self.camera_table.selection()
            if selection and selection[0] != self.selected_camera_id:
                self._select_camera(selection[0])
        # A table row can outlive its camera player (paging or a refreshed
        # workspace). An explicit connection must create the player as well.
        self._retire_tiles({key for key, tile in self.tiles.items() if not tile.closed})
        size = self._page_size
        visible = self.workspace.cameras[self._page * size:(self._page + 1) * size]
        if any(camera.id not in self.tiles for camera in visible):
            self._render_wall()
        for tile in self.tiles.values():
            if ((self.selected_camera_id is None or tile.camera.id == self.selected_camera_id)
                    and tile.camera.enabled and tile.state in {'disconnected', 'error'}):
                tile.connect()

    def disconnect_cameras(self) -> None:
        for tile in self.tiles.values():
            if tile.state != 'disconnected' and self.selected_camera_id in (None, tile.camera.id):
                tile.disconnect()

    def _remember_dialog(self, dialog: ctk.CTkToplevel) -> None:
        self._dialogs = [value for value in self._dialogs if value.winfo_exists()]
        self._dialogs.append(dialog)

    def run_store_task(self, operation, on_success, on_error=None):
        if self._closed:
            return False
        if getattr(self, '_busy', False):
            error = ValueError('Дождитесь завершения текущего сохранения.')
            if on_error:
                on_error(error)
            else:
                self.status_label.configure(text=str(error))
            return False
        draft = self.store.fork()

        def work():
            result = operation(draft)
            return draft, result

        def saved(value):
            committed, result = value
            self.store.adopt(committed)
            on_success(result)
            self._update_status()

        def failed(message):
            if on_error:
                on_error(ValueError(message))
            else:
                messagebox.showerror('Сохранение', message, parent=self)
            self._update_status()

        self.status_label.configure(text='Сохранение…')
        self.start_task(work, saved, failed)
        return True

    def add_camera(self) -> None:
        if not self.can_manage:
            return
        if self.workspace is None:
            return
        workspace_id = self.workspace.id

        def add(name: str, description: str, source: int | str, transport: str, enabled: bool) -> tuple:
            def saved(camera):
                self.workspace_manager.select_workspace(workspace_id)
                self._select_camera(camera.id)
                self._render_wall()
            return lambda store: store.add_camera(workspace_id, name, description, source, transport, enabled), saved

        self._remember_dialog(CameraDialog(self, add))

    def edit_camera(self) -> None:
        if not self.can_edit_cameras:
            return
        camera = self.selected_camera
        if camera is None:
            return
        workspace_id = self.workspace.id

        def update(name: str, description: str, source: int | str, transport: str, enabled: bool) -> tuple:
            def saved(_):
                if camera.id in self.tiles:
                    self.tiles[camera.id].set_camera(camera, self.workspace.name,
                                                    auto_connect=bool(self.store.settings['auto_connect']))
                self.workspace_manager.refresh(self.workspace.id, self.selected_camera_id)
                self._render_wall()
            return (lambda store: store.update_camera(workspace_id, camera.id, name=name, description=description,
                                                      source=source, transport=transport, enabled=enabled), saved)

        self._remember_dialog(CameraDialog(self, update, camera=camera))

    def camera_settings(self) -> None:
        if not self.can_manage:
            return
        camera = self.selected_camera
        if camera is None:
            return

        workspace_id = self.workspace.id

        def save(values):
            def operation(store):
                copied_camera = store._get_camera(store.get_workspace(workspace_id), camera.id)
                for key, value in values.items():
                    setattr(copied_camera.rules, key, value)
                store.save()
            return operation, lambda _: self._refresh_table()

        self._remember_dialog(CameraSettingsDialog(self, camera, save,
                                                   model_path=self.store.settings["model_path"]))

    def application_settings(self) -> None:
        self._remember_dialog(ApplicationSettingsDialog(self, self.store, self.apply_settings))

    def adopt_refreshed_store(self, draft):
        """Remove revoked cameras immediately and keep unaffected live streams."""
        workspace_id = self.workspace.id if self.workspace else None
        previous = {key: (tile.camera.source, tile.camera.transport, tile.camera.enabled)
                    for key, tile in self.tiles.items()}
        self.store.adopt(draft)
        workspace = next((item for item in self.store.workspaces if item.id == workspace_id), None)
        if workspace is None:
            workspace = self.store.workspaces[0] if self.store.workspaces else None
            self.selected_camera_id = None
            self._page = 0
        self.workspace = workspace
        if workspace is not None and not any(c.id == self.selected_camera_id for c in workspace.cameras):
            self.selected_camera_id = None
        self.workspace_manager.selected_workspace_id = workspace.id if workspace else None
        self.workspace_manager.selected_camera_id = self.selected_camera_id
        self.workspace_manager.refresh()
        self.workspace_label.configure(text=workspace.name if workspace else 'Рабочая зона не выбрана')
        self._render_wall()
        for key, tile in self.tiles.items():
            tile.workspace_name = workspace.name
            tile.name_label.configure(text=tile.camera.name)
            camera = tile.camera
            if key in previous and previous[key] != (camera.source, camera.transport, camera.enabled):
                tile.set_camera(camera, workspace.name, auto_connect=tile.state != 'disconnected')
        self.apply_settings()

    def suspend_access(self):
        self.store.workspaces = []
        self._workspace_removed(None)
        self.empty_label.configure(text='Нет подтверждения доступа. Проверяется подключение к базе…')

    def apply_settings(self) -> None:
        self.winfo_toplevel().apply_theme()
        for tile in self.tiles.values():
            tile.model_path = self.store.settings["model_path"]
            tile._worker._retry_seconds = float(self.store.settings["reconnect_seconds"])
        if hasattr(self, "content"):
            self._on_resize()
        if hasattr(self, 'page_label'):
            self._render_wall()

    def remove_camera(self) -> None:
        if not self.can_manage:
            return
        camera = self.selected_camera
        if camera is None or not messagebox.askyesno("Удаление камеры", f"Удалить камеру «{camera.name}»?", parent=self):
            return
        workspace_id = self.workspace.id

        def saved(_):
            self.selected_camera_id = None
            self.workspace_manager.refresh(self.workspace.id)
            self._render_wall()
        self.run_store_task(lambda store: store.remove_camera(workspace_id, camera.id), saved)

    def remove_workspace(self) -> None:
        if not self.can_manage:
            return
        if self.workspace is None:
            return
        if not messagebox.askyesno("Удаление рабочей зоны",
                                  f"Удалить зону «{self.workspace.name}» и её камеры?", parent=self):
            return
        workspace_id = self.workspace.id
        self.run_store_task(lambda store: store.remove_workspace(workspace_id), self._workspace_removed)

    def _workspace_removed(self, _):
        self.workspace = None
        self.selected_camera_id = None
        self.workspace_manager.selected_workspace_id = None
        self.workspace_manager.selected_camera_id = None
        self.workspace_manager.refresh()
        if self.store.workspaces:
            self.workspace_manager.select_workspace(self.store.workspaces[0].id)
        else:
            self.workspace_label.configure(text="Рабочая зона не выбрана")
            self._render_wall()

    def _camera_context_menu(self, event) -> None:
        item = self.camera_table.identify_row(event.y)
        if not item:
            return
        self.camera_table.selection_set(item)
        self._select_camera(item)
        menu = tk.Menu(self, tearoff=False)
        for control in (self.connect_button, self.disconnect_button, self.properties_button, self.modules_button):
            menu.add_command(label=control.cget('text'), command=control.invoke, state=control.cget('state'))
        menu.add_separator()
        menu.add_command(label="Удалить камеру", command=self.remove_camera,
                         state='normal' if self.can_manage else 'disabled')
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.workspace_manager.close()
        for dialog in self._dialogs:
            if dialog.winfo_exists():
                dialog.destroy()
        tiles = list(self.tiles.values()) + self._retired_tiles
        for tile in tiles:
            tile.close(wait=False)

    def destroy(self) -> None:
        self.close()
        super().destroy()
