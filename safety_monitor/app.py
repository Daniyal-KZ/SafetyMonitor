"""Authenticated desktop application with role-aware monitoring and journal."""

import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk
from customtkinter.windows.widgets.scaling import CTkScalingBaseClass

from .account_ui import LoginFrame, error_text
from .background import ViewJobs
from .database import Database
from .dashboard import MainDashboard
from .events import EventRecorder
from .journal_ui import JournalFrame
from .personnel_ui import WorkersFrame, InspectorsFrame
from .models import DEFAULT_SETTINGS
from .theme import BACKGROUND, BORDER, HEADER, MUTED, SELECTION, SURFACE, TEXT, UI_SCALE_VALUES


class App(ctk.CTk):
    def __init__(self, database: Database | None = None) -> None:
        ctk.set_appearance_mode('Light')
        ctk.set_default_color_theme('blue')
        ctk.set_widget_scaling(1)
        super().__init__()
        self.database = database if database is not None else Database()
        self.store = None
        self.token = None
        self.screen = None
        self.recorder = None
        self._sections = {}
        self._closed = False
        self._journal_after = None
        self._access_after = None
        self._access_jobs = None
        self._access_suspended = False
        self.title('Safety Monitor — вход')
        scale = self._get_window_scaling()
        width = max(1, min(1280, int(self.winfo_screenwidth() / scale) - 80))
        height = max(1, min(800, int(self.winfo_screenheight() / scale) - 100))
        self.geometry(f'{width}x{height}')
        self.minsize(min(900, width), min(520, height))
        self.configure(fg_color=BACKGROUND)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.style = ttk.Style(self)
        self.style.theme_use('clam')
        self.apply_theme()
        self.bind_all('<Map>', self._native_widget_mapped, add='+')
        self.bind_all('<Destroy>', self._native_widget_destroyed, add='+')
        self.show_login()
        self.bind('<Control-n>', lambda _event: self.screen.workspace_manager.create_workspace()
                  if self.screen is not None and self.store.can_manage else None)
        self.bind('<Control-o>', lambda _event: self.screen.workspace_manager.open_workspace() if self.screen else None)
        self.bind('<Escape>', lambda _event: self.screen.exit_camera_focus() if self.screen else None)
        for key in ('<Control-plus>', '<Control-equal>', '<Alt-Shift-plus>', '<Alt-Shift-equal>'):
            self.bind(key, lambda _event: self.change_ui_scale(1))
        for key in ('<Control-minus>', '<Alt-Shift-minus>', '<Alt-Shift-underscore>'):
            self.bind(key, lambda _event: self.change_ui_scale(-1))
        for key in ('<Control-0>', '<Alt-Shift-0>', '<Alt-Shift-parenright>'):
            self.bind(key, lambda _event: self.change_ui_scale(0))

    def show_login(self):
        self.configure(menu=tk.Menu(self))
        self.login_frame = LoginFrame(self, self.database, self.start_session)
        self.login_frame.grid(row=0, column=0, sticky='nsew')

    def start_session(self, session):
        self.token, self.store = session
        self._access_suspended = False
        self.login_frame.destroy()
        self.apply_theme()
        user = self.database.user(self.token)
        role = 'Администратор' if user.is_admin else 'Инспектор'
        self.title(f'Safety Monitor — {user.display_name} · {role}')
        self.recorder = EventRecorder(self.database, self.token)
        self.screen = MainDashboard(self, self.store)
        self.screen.grid(row=0, column=0, sticky='nsew')
        for name in ('Журнал', 'Рабочие', *(('Инспекторы',) if user.is_admin else ())):
            tab = self.screen.tabs.add(name)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
        self.screen.tabs.configure(command=self._section_changed)
        self._build_menu()
        self._poll_journal()
        self._access_jobs = ViewJobs(self.screen)
        if not self.store.can_manage:
            self._access_after = self.after(3000, self.refresh_access)

    def refresh_access(self):
        """Refresh permissions without exposing old jobs after logout or a save."""
        if self._access_after is not None:
            self.after_cancel(self._access_after)
            self._access_after = None
        if self.screen is None or self._closed or self._access_jobs is None:
            return
        if not self.store.can_manage:
            self._access_after = self.after(3000, self.refresh_access)
        if self._access_jobs.running('access') or getattr(self.screen, '_busy', False):
            if self.store.can_manage:
                self._access_after = self.after(500, self.refresh_access)
            return
        token, original, revision = self.token, self.store, self.store.revision
        settings = dict(original.settings)
        draft = original.fork()

        def work():
            draft.reload()
            return draft

        def refreshed(updated):
            if self.token != token or self.store is not original or self.screen is None:
                return
            if (getattr(self.screen, '_busy', False) or self.store.revision != revision
                    or self.store.settings != settings):
                if self.store.can_manage:
                    if self._access_after is not None:
                        self.after_cancel(self._access_after)
                    self._access_after = self.after(500, self.refresh_access)
                return
            changed = (self._access_suspended or updated.revision != original.revision or updated.workspaces != original.workspaces
                       or updated.settings != original.settings)
            self._access_suspended = False
            if changed:
                self.screen.adopt_refreshed_store(updated)
                for section in self._sections.values():
                    scope = getattr(section, '_workspace_id', None)
                    if isinstance(section, WorkersFrame) and scope and not any(
                            item.id == scope for item in self.store.workspaces):
                        section.invalidate_access(refresh=False)
                        selected = self.screen.workspace
                        section.set_workspace(selected.id if selected else None,
                                              selected.name if selected else None)
                    else:
                        section.invalidate_access()

        def failed(message):
            if self.token != token or self.screen is None:
                return
            if not self.store.can_manage:
                self._access_suspended = True
                self.screen.suspend_access()
                for section in self._sections.values():
                    section.invalidate_access(refresh=False)
            self.screen.status_label.configure(text=message)

        self._access_jobs.submit('access', work, refreshed, failed, replace=False)

    def _poll_journal(self):
        if self.screen is None or self._closed:
            return
        detail = self.recorder.last_error if self.recorder else ''
        self.screen.journal_label.configure(text=detail or 'Журнал: запись включена',
                                            text_color=('#AA3434', '#E28585') if detail else MUTED)
        self._journal_after = self.after(1000, self._poll_journal)

    def open_journal(self):
        self.show_section('Журнал')

    def show_section(self, name):
        if not self.token:
            return
        self.screen.tabs.set(name)
        self._section_changed()

    def _section_changed(self):
        name = self.screen.tabs.get()
        self.screen.section_menu.set(name)
        sections = {'Журнал': JournalFrame, 'Рабочие': WorkersFrame, 'Инспекторы': InspectorsFrame}
        if name in sections and name not in self._sections:
            options = {'on_changed': self.refresh_access} if name != 'Журнал' else {}
            frame = sections[name](self.screen.tabs.tab(name), self.database, self.token, **options)
            frame.grid(row=0, column=0, sticky='nsew')
            self._sections[name] = frame
        elif name in sections:
            self._sections[name].refresh(reset=False)
        if name == 'Рабочие':
            workspace = self.screen.workspace
            self._sections[name].set_workspace(workspace.id if workspace else None,
                                               workspace.name if workspace else None)
        if name in {'Наблюдение', 'Камеры'}:
            self.screen._update_paging()
            if name == 'Камеры':
                self.screen._refresh_table()
        else:
            self.screen.paging.grid_remove()

    def _end_session(self):
        if self._access_after is not None:
            self.after_cancel(self._access_after)
            self._access_after = None
        if self._access_jobs is not None:
            self._access_jobs.close()
            self._access_jobs = None
        if self._journal_after:
            self.after_cancel(self._journal_after)
            self._journal_after = None
        self._sections.clear()
        if self.screen is not None:
            self.screen.destroy()
            self.screen = None
        if self.recorder is not None:
            self.recorder.close(wait=False)
            self.recorder = None
        if self.token:
            self.database.logout(self.token)
            self.token = None

    def logout(self):
        self._end_session()
        self.store = None
        self.apply_theme()
        self.title('Safety Monitor — вход')
        self.show_login()

    def apply_theme(self):
        settings = self.store.settings if self.store is not None else DEFAULT_SETTINGS
        self._ui_scale = settings.get('ui_scale', 100)
        ctk.set_appearance_mode(settings['theme'])
        ctk.set_widget_scaling(self._ui_scale / 100)
        self._sync_native_widgets()
        if hasattr(self, '_scale_var'):
            self._scale_var.set(self._ui_scale)

    def _set_scaling(self, new_widget_scaling, new_window_scaling):
        if new_window_scaling == self._get_window_scaling():
            # CTk's window DPI handler pins the native min/max to the current
            # size for a second. Zooming controls needs no window geometry change.
            CTkScalingBaseClass._set_scaling(self, new_widget_scaling, new_window_scaling)
        else:
            super()._set_scaling(new_widget_scaling, new_window_scaling)
        if hasattr(self, 'style'):
            self._sync_native_widgets()

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, 'style'):
            self._sync_native_widgets()

    def _native_widget_mapped(self, event):
        if isinstance(event.widget, ttk.Treeview):
            self._scale_table(event.widget)

    def _native_widget_destroyed(self, event):
        # CTk 5.2 DropdownMenu.destroy omits scaling callback removal. Without
        # this, zoom/DPI changes can call a menu destroyed with a previous view.
        widget = event.widget
        if isinstance(widget, tk.Menu) and hasattr(widget, '_set_scaling'):
            ctk.ScalingTracker.remove_widget(widget._set_scaling, widget)

    def _scale_table(self, table):
        """Native Tk tables need the same physical scale as CTk controls."""
        scale = self._get_window_scaling() * getattr(self, '_ui_scale', 100) / 100
        previous = getattr(table, '_ui_column_scale', 1.0)
        if abs(scale - previous) < .001:
            return
        for column in ('#0', *table['columns']):
            options = table.column(column)
            table.column(column, width=max(1, round(options['width'] * scale / previous)),
                         minwidth=max(1, round(options['minwidth'] * scale / previous)))
        table._ui_column_scale = scale

    def _sync_native_widgets(self):
        index = 1 if ctk.get_appearance_mode() == 'Dark' else 0
        scale = self._get_window_scaling() * getattr(self, '_ui_scale', 100) / 100
        text_size = -round(14 * scale)  # pixels, like CTkFont; avoid double DPI scaling
        for name in ('Navigation.Treeview', 'Camera.Treeview'):
            self.style.configure(name, background=SURFACE[index], fieldbackground=SURFACE[index],
                                 foreground=TEXT[index], bordercolor=BORDER[index],
                                 lightcolor=BORDER[index], darkcolor=BORDER[index], rowheight=round(34 * scale),
                                 font=('Segoe UI', text_size), borderwidth=0, indent=round(18 * scale))
            self.style.map(name, background=[('selected', SELECTION[index])],
                           foreground=[('selected', TEXT[index])])
        self.style.configure('Camera.Treeview.Heading', background=HEADER[index], foreground=TEXT[index],
                             font=('Segoe UI', -round(13 * scale), 'bold'),
                             padding=(round(10 * scale), round(8 * scale)))
        self.style.map('Camera.Treeview.Heading', background=[('active', SELECTION[index])])

        def visit(widget):
            for child in widget.winfo_children():
                if isinstance(child, ttk.Treeview):
                    self._scale_table(child)
                elif isinstance(child, tk.Menu) and not hasattr(child, '_apply_font_scaling'):
                    child.configure(font=('Segoe UI', text_size))
                visit(child)
        visit(self)

    def change_ui_scale(self, direction):
        current = self.store.settings.get('ui_scale', 100) if self.store else 100
        index = UI_SCALE_VALUES.index(current)
        target = 100 if direction == 0 else UI_SCALE_VALUES[max(0, min(len(UI_SCALE_VALUES) - 1, index + direction))]
        self.set_ui_scale(target)
        return 'break'

    def set_ui_scale(self, value):
        if self.screen is None or self.grab_current() is not None or getattr(self.screen, '_busy', False):
            if hasattr(self, '_scale_var'):
                self._scale_var.set(getattr(self, '_ui_scale', 100))
            return
        if value == self.store.settings.get('ui_scale', 100):
            return

        def failed(error):
            self._scale_var.set(self.store.settings.get('ui_scale', 100))
            messagebox.showerror('Масштаб интерфейса', str(error), parent=self)

        self.screen.run_store_task(lambda store: store.update_settings(ui_scale=value),
                                   lambda _: self.screen.apply_settings(), failed)

    def _build_menu(self):
        admin_state = 'normal' if self.store.can_manage else 'disabled'
        menu = tk.Menu(self)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label='Создать объект / рабочую зону…', accelerator='Ctrl+N',
                              command=self.screen.workspace_manager.create_workspace, state=admin_state)
        file_menu.add_command(label='Открыть рабочую зону…', accelerator='Ctrl+O', command=self.screen.workspace_manager.open_workspace)
        file_menu.add_command(label='Участники и настройки рабочей зоны…', command=self.screen.workspace_manager.rename_workspace, state=admin_state)
        file_menu.add_command(label='Удалить рабочую зону…', command=self.screen.remove_workspace, state=admin_state)
        file_menu.add_separator()
        file_menu.add_command(label='Выйти из аккаунта', command=self.logout)
        file_menu.add_command(label='Выход из программы', command=self.close)
        menu.add_cascade(label='Файл', menu=file_menu)
        cameras = tk.Menu(menu, tearoff=False)
        for title, command in [('Добавить камеру…', self.screen.add_camera), ('Свойства камеры…', self.screen.edit_camera),
                               ('Модули СИЗ…', self.screen.camera_settings), ('Удалить камеру…', self.screen.remove_camera)]:
            state = 'normal' if title == 'Свойства камеры…' and self.screen.can_edit_cameras else admin_state
            cameras.add_command(label=title, command=command, state=state)
        cameras.add_separator()
        cameras.add_command(label='Подключить', command=self.screen.connect_cameras)
        cameras.add_command(label='Отключить', command=self.screen.disconnect_cameras)
        menu.add_cascade(label='Камеры', menu=cameras)
        view = tk.Menu(menu, tearoff=False)
        view.add_command(label='Наблюдение', command=lambda: self.show_section('Наблюдение'))
        view.add_command(label='Список камер', command=lambda: self.show_section('Камеры'))
        view.add_command(label='Журнал и библиотека кадров', command=self.open_journal)
        view.add_command(label='Рабочие', command=lambda: self.show_section('Рабочие'))
        if self.store.can_manage:
            view.add_command(label='Инспекторы', command=lambda: self.show_section('Инспекторы'))
        view.add_separator()
        zoom = tk.Menu(view, tearoff=False)
        self._scale_var = tk.IntVar(self, value=self.store.settings.get('ui_scale', 100))
        for value in UI_SCALE_VALUES:
            zoom.add_radiobutton(label=f'{value}%', variable=self._scale_var, value=value,
                                 command=lambda value=value: self.set_ui_scale(value))
        zoom.add_separator()
        zoom.add_command(label='Увеличить', accelerator='Ctrl++', command=lambda: self.change_ui_scale(1))
        zoom.add_command(label='Уменьшить', accelerator='Ctrl+−', command=lambda: self.change_ui_scale(-1))
        zoom.add_command(label='Сбросить до 100%', accelerator='Ctrl+0', command=lambda: self.change_ui_scale(0))
        view.add_cascade(label='Масштаб интерфейса', menu=zoom)
        menu.add_cascade(label='Вид', menu=view)
        settings = tk.Menu(menu, tearoff=False)
        settings.add_command(label='Настройки приложения…', command=self.screen.application_settings)
        menu.add_cascade(label='Настройки', menu=settings)
        self.configure(menu=menu)
        self._sync_native_widgets()

    def report_callback_exception(self, exc_type, exc, traceback):
        messagebox.showerror('Safety Monitor', error_text(exc), parent=self)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._end_session()
        super().destroy()

    def destroy(self):
        self.close()
