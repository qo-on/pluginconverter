"""Desktop window: inspect a project, tick the changes, save a new copy."""

from dataclasses import replace
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import gui_model
import pluginconverter as port
from windows_console import PROJECT_TYPES, available_path


CHECKED, UNCHECKED = '\u2611', '\u2610'
ALLOW_LABEL = 'Run installed plugins to verify saved settings (trusted projects only)'
DEFAULT_ROW_TAGS = {
    'convert': '#166534',
    'relink': '#1d4ed8',
    'linked': '#57606a',
    'blocked': '#8a4b08',
    'missing': '#ff7b7b',
}


def folder_command(folder):
    """Return a command that opens a folder, or None when os.startfile is used."""
    if sys.platform == 'win32':
        return None
    return ['open' if sys.platform == 'darwin' else 'xdg-open', str(folder)]


def _port_readback_available() -> bool:
    getter = getattr(port, 'readback_available', None)
    if getter is None:
        return True
    try:
        return bool(getter())
    except Exception:
        return True


def _suffix(target_formats, *, relink=False) -> str:
    formats = {str(value).upper() for value in (target_formats or ()) if value}
    func = getattr(port, 'output_suffix', None)
    if func is not None:
        return func(set(formats), relink=relink)
    if formats == {'VST3'}:
        return ' - VST3'
    if formats == {'CLAP'}:
        return ' - CLAP'
    if formats == {'AU'}:
        return ' - AU'
    if formats:
        return ' - converted'
    if relink:
        return ' - relinked'
    return ''


class App:
    def __init__(self, root, project: Path | None = None, *, readback_available=None):
        self.root = root
        self.root.title(f'pluginconverter {port.VERSION}')
        self._set_geometry()
        self.root.minsize(820, 480)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.closed = False
        self.busy = False
        self.project: Path | None = None
        self.catalog = None
        self.details = None
        self.plan = None
        self.readback_available = readback_available
        self.rows: dict[str, gui_model.Job] = {}
        self.checks: dict[str, bool] = {}
        self.last_output: Path | None = None
        self.controls: list[ttk.Widget] = []
        self.theme = None

        self.project_var = tk.StringVar(value=str(project) if project else '')
        self.status_var = tk.StringVar(value='Choose an FL Studio project to begin.')
        self.output_var = tk.StringVar(value='No new copy yet.')
        self.readback_note = tk.StringVar(value='')
        self.allow = tk.BooleanVar(value=True)

        self._build()
        if project:
            self.root.after(150, self.analyze)

    def _set_geometry(self) -> None:
        geometry = '1080x640'
        try:
            width = min(1080, int(self.root.winfo_screenwidth()) - 80)
            height = min(640, int(self.root.winfo_screenheight()) - 120)
            if width < 1080 or height < 640:
                geometry = f'{max(820, width)}x{max(480, height)}'
        except (tk.TclError, ValueError):
            pass
        self.root.geometry(geometry)

    def _build(self) -> None:
        try:
            import gui_theme
            self.theme = gui_theme
            gui_theme.apply(self.root)
        except Exception:
            self.theme = None
        tags = dict(DEFAULT_ROW_TAGS)
        theme_tags = getattr(self.theme, 'ROW_TAGS', None) if self.theme is not None else None
        if isinstance(theme_tags, dict):
            tags.update({key: value for key, value in theme_tags.items() if key in tags})

        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill='both', expand=True)

        top = ttk.Frame(outer)
        top.pack(fill='x')
        label_font = None
        try:
            from tkinter import font as tkfont
            label_font = tkfont.nametofont('TkDefaultFont').copy()
            label_font.configure(weight='bold')
        except (tk.TclError, ImportError):
            label_font = None
        self._label_font = label_font
        label_options = {'font': label_font} if label_font is not None else {}
        ttk.Label(top, text='Project', **label_options).pack(side='left')
        entry = ttk.Entry(top, textvariable=self.project_var)
        entry.pack(side='left', fill='x', expand=True, padx=(8, 6))
        entry.bind('<Return>', lambda _event: self.analyze())
        browse = ttk.Button(top, text='Browse...', command=self.browse)
        browse.pack(side='left')
        self.analyze_button = ttk.Button(top, text='Analyze', command=self.analyze)
        self.analyze_button.pack(side='left', padx=(6, 0))
        self.controls.extend((entry, browse, self.analyze_button))

        note = ttk.Label(
            outer,
            text=(
                'Tick the changes to apply (click a checkmark or select a row and press Space). '
                'The original project is never modified; the converter writes a new copy beside it.'
            ),
        )
        note.pack(fill='x', pady=(8, 6))

        table = ttk.Frame(outer)
        table.pack(fill='both', expand=True)
        columns = ('check', 'name', 'format', 'location', 'action')
        self.tree = ttk.Treeview(table, columns=columns, show='headings', selectmode='browse')
        headings = {'check': '\u2713', 'name': 'Plugin', 'format': 'Format',
                    'location': 'Location', 'action': 'Action'}
        widths = {'check': 44, 'name': 250, 'format': 110, 'location': 280, 'action': 290}
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(column, width=widths[column],
                             anchor='center' if column == 'check' else 'w',
                             stretch=column in ('name', 'location', 'action'))
        for tag in ('convert', 'relink', 'linked', 'blocked', 'missing'):
            self.tree.tag_configure(tag, foreground=tags[tag])
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.bind('<Button-1>', self.on_click)
        self.tree.bind('<space>', self.on_space)
        self.tree.bind('<<TreeviewSelect>>', self.show_details)

        actions = ttk.Frame(outer)
        actions.pack(fill='x', pady=(8, 4))
        self.all_button = ttk.Button(actions, text='Check all', command=lambda: self.set_all(True))
        self.all_button.pack(side='left')
        self.none_button = ttk.Button(actions, text='Check none', command=lambda: self.set_all(False))
        self.none_button.pack(side='left', padx=(6, 0))
        self.allow_button = ttk.Checkbutton(
            actions, variable=self.allow, command=self._on_allow_changed, text=ALLOW_LABEL,
        )
        self.allow_button.pack(side='left', padx=(14, 0))
        self.controls.extend((self.all_button, self.none_button, self.allow_button))
        ttk.Label(outer, textvariable=self.readback_note, anchor='w').pack(fill='x')

        save_row = ttk.Frame(outer)
        save_row.pack(fill='x', pady=(4, 6))
        self.save_button = ttk.Button(save_row, text=gui_model.save_label(), command=self.save)
        self.save_button.pack(side='left')
        self.save_button.state(['disabled'])
        self.open_button = ttk.Button(save_row, text='Open folder', command=self.open_folder,
                                      state='disabled')
        self.open_button.pack(side='left', padx=(6, 0))
        ttk.Label(save_row, textvariable=self.output_var).pack(side='left', padx=(12, 0))
        self.controls.extend((self.save_button, self.open_button))

        details = ttk.LabelFrame(outer, text='Selected row', padding=8)
        details.pack(fill='x')
        self.details_text = tk.Text(details, height=5, wrap='word', relief='flat')
        self.details_text.pack(fill='x')
        self.details_text.configure(state='disabled')
        style_text = getattr(self.theme, 'style_text', None) if self.theme is not None else None
        if callable(style_text):
            try:
                style_text(self.details_text)
            except tk.TclError:
                pass
        self.details_text.configure(state='disabled')

        ttk.Label(outer, textvariable=self.status_var, anchor='w').pack(fill='x', pady=(8, 0))

    # -- project analysis -------------------------------------------------

    def browse(self) -> None:
        name = filedialog.askopenfilename(
            parent=self.root,
            title='Choose an FL Studio project',
            filetypes=[('FL Studio projects', '*.flp *.fst *.zip'), ('All files', '*.*')],
        )
        if name:
            self.project_var.set(name)
            self.analyze()

    def analyze(self) -> None:
        text = self.project_var.get().strip().strip('"')
        if not text:
            messagebox.showinfo('Choose a project', 'Choose an FLP, FST or ZIP file first.', parent=self.root)
            return
        project = Path(text).expanduser().absolute()
        if not project.is_file() or project.suffix.lower() not in PROJECT_TYPES:
            messagebox.showerror('Cannot open project',
                                 'Choose an existing FLP, FST or ZIP file.', parent=self.root)
            return
        self._background(lambda: self._inspect(project), self._inspected,
                         'Scanning this PC for installed plugins...')

    @staticmethod
    def _inspect(project: Path):
        catalog = port.scan_local()
        report = port.report_for(project, catalog=catalog)
        if report.get('projects_found') != 1:
            raise ValueError('Choose one FLP, one FST or a ZIP containing exactly one FLP.')
        details = report['projects'][0]
        if not details['event_stream'].get('byte_identical_round_trip'):
            raise ValueError('This project layout could not be verified. Use the text menu review or inspect.')
        plan = port.conversion_plan(report, 'auto')
        return project, catalog, details, plan

    def _inspected(self, result) -> None:
        project, catalog, details, plan = result
        self.project, self.catalog, self.details, self.plan = project, catalog, details, plan
        self.project_var.set(str(project))
        available = self.readback_available
        if available is None and isinstance(plan, dict) and isinstance(plan.get('readback_available'), bool):
            available = plan['readback_available']
        if available is None:
            available = _port_readback_available()
        self.readback_available = available
        if available is False:
            self.allow.set(False)
            self.allow_button.state(['disabled'])
            self.readback_note.set(gui_model.READBACK_UNAVAILABLE_NOTE)
        else:
            self.allow_button.state(['!disabled'])
            self.readback_note.set('')
        jobs = gui_model.build_jobs(plan, readback_available=available)
        self.rows, self.checks = {}, {}
        self.tree.delete(*self.tree.get_children())
        for job in jobs:
            tags = (job.kind, 'missing') if job.missing else (job.kind,)
            iid = self.tree.insert('', 'end', tags=tags, values=(
                CHECKED if job.checked else UNCHECKED,
                job.name,
                job.source_format,
                job.location,
                job.action,
            ))
            self.rows[iid] = job
            self.checks[iid] = job.checked
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', 'Tick rows above to choose what the new copy should change.')
        self.details_text.configure(state='disabled')
        if jobs:
            self.tree.selection_set(next(iter(self.rows)))
            self.tree.focus(next(iter(self.rows)))
        self.save_button.configure(text=gui_model.save_label(jobs))
        self._update_output()
        self._update_status()
        self.save_button.state(['!disabled'])

    # -- row selection ----------------------------------------------------

    def _row_job(self, iid: str) -> gui_model.Job | None:
        return self.rows.get(iid)

    def on_click(self, event):
        iid = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if iid and column == '#1':
            self.toggle(iid)
            return 'break'
        return None

    def on_space(self, _event):
        for iid in self.tree.selection():
            self.toggle(iid)
        return 'break'

    def toggle(self, iid: str) -> None:
        job = self._row_job(iid)
        if job is None or job.kind not in ('convert', 'relink'):
            return
        self.checks[iid] = not self.checks[iid]
        self.tree.set(iid, 'check', CHECKED if self.checks[iid] else UNCHECKED)
        self._update_output()
        self._update_status()

    def set_all(self, value: bool) -> None:
        for iid, job in self.rows.items():
            if job.kind in ('convert', 'relink'):
                self.checks[iid] = value
                self.tree.set(iid, 'check', CHECKED if value else UNCHECKED)
        self._update_output()
        self._update_status()

    def _on_allow_changed(self) -> None:
        self._update_output()
        self._update_status()

    def _selection(self) -> gui_model.Selection:
        jobs = [replace(job, checked=self.checks.get(iid, job.checked))
                for iid, job in self.rows.items()]
        return gui_model.selection(jobs, self.allow.get())

    def _planned_targets(self):
        targets = set()
        relink = False
        allow = self.allow.get()
        for iid, job in self.rows.items():
            if not self.checks.get(iid, job.checked):
                continue
            if job.kind == 'convert':
                if job.requires_readback and not (allow and not job.readback_unavailable):
                    continue
                fmt = job.target_format or str((job.option or {}).get('format') or '')
                if fmt:
                    targets.add(fmt.upper())
            elif job.kind == 'relink':
                relink = True
        return targets, relink

    def _update_output(self) -> None:
        if self.project is None:
            self.output_var.set('No new copy yet.')
            return
        targets, relink = self._planned_targets()
        if not targets and not relink:
            self.output_var.set('No new copy yet.')
            return
        suffix = _suffix(targets, relink=relink)
        try:
            name = available_path(self.project, suffix, self.project.suffix).name
        except OSError:
            name = self.project.stem + suffix + self.project.suffix
        self.output_var.set(f'Will save: {name}')

    def _update_status(self) -> None:
        counts = gui_model.counts(self.rows.values())
        allow = self.allow.get()
        chosen = 0
        probe_jobs = False
        for iid, job in self.rows.items():
            if job.kind == 'convert' and job.requires_readback:
                probe_jobs = True
            if not self.checks.get(iid) or job.kind not in ('convert', 'relink'):
                continue
            if job.kind == 'convert' and job.requires_readback and not (allow and not job.readback_unavailable):
                continue
            chosen += 1
        selected = (f'{chosen} ticked. ' if self.rows else '')
        text = (
            f"{selected}{counts['convert']} convertible, {counts['relink']} path repair(s), "
            f"{counts['linked']} already linked, {counts['blocked']} unavailable."
        )
        if probe_jobs and not allow:
            text += ' ' + gui_model.PROBE_CONVERSIONS_OFF_NOTE
        self.status_var.set(text)

    def show_details(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        job = self._row_job(selection[0])
        if job is None:
            return
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', job.details)
        self.details_text.configure(state='disabled')

    # -- writing ----------------------------------------------------------

    def save(self) -> None:
        if self.project is None or self.catalog is None or self.details is None:
            messagebox.showinfo('Choose a project', 'Analyze a project first.', parent=self.root)
            return
        selection = self._selection()
        if selection.problems:
            messagebox.showwarning('Check the ticked rows', '\n'.join(selection.problems[:12]),
                                   parent=self.root)
            return
        if not selection.actionable:
            messagebox.showinfo('Nothing ticked',
                                'Tick at least one conversion or path repair.', parent=self.root)
            return
        target_formats = set()
        for job in self.rows.values():
            if job.kind != 'convert' or job.event_index not in selection.reviewed:
                continue
            fmt = job.target_format or str((job.option or {}).get('format') or '')
            if fmt:
                target_formats.add(fmt.upper())
        relink = bool(selection.relink_events)
        suffix = _suffix(target_formats, relink=relink)
        output = available_path(self.project, suffix, self.project.suffix)
        self.output_var.set(f'Will save: {output.name}')

        def work():
            return port.relink_project(
                self.project, self.catalog, output,
                expected_flp=self.details['flp_sha256'],
                convert=bool(selection.reviewed),
                reviewed=dict(selection.reviewed) or None,
                try_installed=self.allow.get(),
                embed_auto_tune=False,
                repair_paths=True,
                relink_events=selection.relink_events,
                target_format='auto',
            )

        self._background(work, lambda receipt: self._saved(receipt, output),
                         f'Writing {output.name}... installed plugins may need a few seconds.')

    def _saved(self, receipt, output: Path) -> None:
        if not receipt.get('copy'):
            self.status_var.set('No changes written. The original project is unchanged.')
            messagebox.showwarning(
                'No changes written',
                'No selected change could be applied. The original project is unchanged.',
                parent=self.root,
            )
            return
        changes = receipt.get('changes') or []
        format_changes = int(receipt.get('format_changes') or 0)
        lines = [f'Saved {output.name}']
        if format_changes:
            formats = []
            for change in changes:
                if not isinstance(change, dict):
                    continue
                if str(change.get('operation') or '') in ('relink_path', 'plugin_path_relink'):
                    continue
                fmt = str(change.get('target_format') or '').upper()
                if fmt and fmt not in formats:
                    formats.append(fmt)
            if formats:
                lines.append(f"{format_changes} plugin(s) converted to {', '.join(formats)}.")
            else:
                lines.append(f"{format_changes} plugin(s) converted.")
        repaired = len(changes) - format_changes
        if repaired:
            lines.append(f'{repaired} plugin path(s) repaired.')
        skipped = receipt.get('skipped') or []
        if skipped:
            lines.append(f"{len(skipped)} ticked instance(s) were skipped:")
            for skip in skipped[:12]:
                if not isinstance(skip, dict):
                    continue
                lines.append(
                    f"  Event {skip.get('event_index')} {skip.get('name', '')}: {skip.get('reason', '')}"
                )
        groups = gui_model.still_missing(self.plan or {}, receipt)
        warning = gui_model.warning_lines(groups)
        if warning:
            body = lines + [''] + warning
        else:
            body = lines + ['Check sound, automation and routing in FL Studio.']
        self.last_output = output
        self.open_button.state(['!disabled'])
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', '\n'.join(body))
        self.details_text.configure(state='disabled')
        self.status_var.set(f'Saved {output}. Original project unchanged.')
        if gui_model.has_missing(groups):
            messagebox.showwarning('Some plugins are still missing', '\n'.join(body), parent=self.root)
        else:
            messagebox.showinfo('New copy saved', '\n'.join(body), parent=self.root)

    def open_folder(self) -> None:
        if not (self.last_output and self.last_output.parent.is_dir()):
            return
        folder = self.last_output.parent
        try:
            command = folder_command(folder)
            if command is None:
                os.startfile(str(folder))
            else:
                subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    # -- background work --------------------------------------------------

    def _background(self, work, done, label: str) -> None:
        if self.busy:
            return
        self.busy = True
        self.status_var.set(label)
        for control in self.controls:
            control.state(['disabled'])
        results: queue.Queue = queue.Queue()

        def run():
            try:
                results.put((True, work()))
            except Exception as error:  # surfaced on the UI thread
                results.put((False, error))

        threading.Thread(target=run, daemon=True).start()

        def poll():
            if self.closed:
                return
            try:
                ok, payload = results.get_nowait()
            except queue.Empty:
                self.root.after(120, poll)
                return
            self.busy = False
            for control in self.controls:
                control.state(['!disabled'])
            if self.readback_available is False:
                self.allow_button.state(['disabled'])
            if self.project is None:
                self.save_button.state(['disabled'])
            if ok:
                done(payload)
            else:
                if self.project is not None:
                    self.project_var.set(str(self.project))
                self.status_var.set('Could not finish.')
                messagebox.showerror('pluginconverter', str(payload), parent=self.root)

        self.root.after(120, poll)

    def close(self) -> None:
        self.closed = True
        self.root.destroy()


def run(project: Path | None = None, *, readback_available=None):
    """Open the window. Return None when Tk cannot start, so the caller can fall back."""
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    App(root, project, readback_available=readback_available)
    root.mainloop()
    return 0