"""Windows desktop window: inspect a project, tick the changes, save a new copy."""

from dataclasses import replace
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import gui_model
import pluginconverter as port
from windows_console import PROJECT_TYPES, available_path


CHECKED, UNCHECKED = '\u2611', '\u2610'


class App:
    def __init__(self, root: tk.Tk, project: Path | None = None):
        self.root = root
        self.root.title(f'pluginconverter {port.VERSION}')
        self.root.geometry('1080x640')
        self.root.minsize(820, 480)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.closed = False
        self.busy = False
        self.project: Path | None = None
        self.catalog = None
        self.details = None
        self.rows: dict[str, gui_model.Job] = {}
        self.checks: dict[str, bool] = {}
        self.last_output: Path | None = None
        self.controls: list[ttk.Widget] = []

        self.project_var = tk.StringVar(value=str(project) if project else '')
        self.status_var = tk.StringVar(value='Choose an FL Studio project to begin.')
        self.output_var = tk.StringVar(value='No new copy yet.')
        self.allow = tk.BooleanVar(value=True)

        self._build()
        if project:
            self.root.after(150, self.analyze)

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill='both', expand=True)

        top = ttk.Frame(outer)
        top.pack(fill='x')
        ttk.Label(top, text='Project', font=('Segoe UI', 10, 'bold')).pack(side='left')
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
        self.tree.tag_configure('convert', foreground='#166534')
        self.tree.tag_configure('relink', foreground='#1d4ed8')
        self.tree.tag_configure('linked', foreground='#57606a')
        self.tree.tag_configure('blocked', foreground='#8a4b08')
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
            actions, variable=self.allow,
            text='Run installed VST3 plugins to verify preset readback (trusted projects only)',
        )
        self.allow_button.pack(side='left', padx=(14, 0))
        self.controls.extend((self.all_button, self.none_button, self.allow_button))

        save_row = ttk.Frame(outer)
        save_row.pack(fill='x', pady=(4, 6))
        self.save_button = ttk.Button(save_row, text='Convert and save copy', command=self.save)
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
        self.project, self.catalog, self.details = project, catalog, details
        self.project_var.set(str(project))
        jobs = gui_model.build_jobs(plan)
        self.rows, self.checks = {}, {}
        self.tree.delete(*self.tree.get_children())
        for job in jobs:
            iid = self.tree.insert('', 'end', tags=(job.kind,), values=(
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
        self.output_var.set(f'Will save: {available_path(project, " - VST3", project.suffix).name}'
                            if any(job.kind in ('convert', 'relink') for job in jobs) else 'No new copy yet.')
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
        self._update_status()

    def set_all(self, value: bool) -> None:
        for iid, job in self.rows.items():
            if job.kind in ('convert', 'relink'):
                self.checks[iid] = value
                self.tree.set(iid, 'check', CHECKED if value else UNCHECKED)
        self._update_status()

    def _selection(self) -> gui_model.Selection:
        jobs = [replace(job, checked=self.checks.get(iid, job.checked))
                for iid, job in self.rows.items()]
        return gui_model.selection(jobs, self.allow.get())

    def _update_status(self) -> None:
        counts = gui_model.counts(self.rows.values())
        chosen = sum(1 for iid, job in self.rows.items()
                     if self.checks.get(iid) and job.kind in ('convert', 'relink'))
        selected = (f'{chosen} ticked. ' if self.rows else '')
        self.status_var.set(
            f"{selected}{counts['convert']} convertible, {counts['relink']} path repair(s), "
            f"{counts['linked']} already linked, {counts['blocked']} unavailable."
        )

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
        output = available_path(self.project, ' - VST3', self.project.suffix)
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
        repaired = len(receipt['changes']) - receipt['format_changes']
        lines = [f"Saved {output.name}",
                 f"{receipt['format_changes']} plugin(s) converted to VST3.",
                 f"{repaired} plugin path(s) repaired."]
        if receipt['skipped']:
            lines.append(f"{len(receipt['skipped'])} ticked instance(s) were skipped:")
            for skip in receipt['skipped'][:12]:
                lines.append(f"  Event {skip['event_index']} {skip['name']}: {skip['reason']}")
        lines.append('Check sound, automation and routing in FL Studio.')
        self.last_output = output
        self.open_button.state(['!disabled'])
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', '\n'.join(lines))
        self.details_text.configure(state='disabled')
        self.status_var.set(f'Saved {output}. Original project unchanged.')
        messagebox.showinfo('New copy saved', '\n'.join(lines), parent=self.root)

    def open_folder(self) -> None:
        if self.last_output and self.last_output.parent.is_dir():
            os.startfile(str(self.last_output.parent))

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


def run(project: Path | None = None):
    """Open the window. Return None when Tk cannot start, so the caller can fall back."""
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    App(root, project)
    root.mainloop()
    return 0
