"""Dark ttk theme for the pluginconverter desktop window.

Nothing here imports tkinter at module level: the helpers that touch Tk import
it lazily, so the palette and the pure helpers can be used and tested without a
display.
"""

import sys


PALETTE = {
    'bg': '#151612',
    'surface': '#1d1f18',
    'elevated': '#262922',
    'ink': '#f3efe4',
    'muted': '#b8b3a4',
    'line': '#444639',
    'accent': '#ff8b68',
    'on_accent': '#1b120f',
    'accent_hover': '#ff9e80',
    'accent_pressed': '#e97a5c',
    'disabled': '#8a877c',
    'selected': '#2f3427',
}

ROW_TAGS = {
    'convert': '#7ddc9a',
    'relink': '#82b8ff',
    'linked': '#a7a294',
    'blocked': '#f2b45c',
    'missing': '#ff7b7b',
}

SPI_GETHIGHCONTRAST = 0x0042
HCF_HIGHCONTRASTON = 0x00000001
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
TREEVIEW_ROW_PADDING = 8
MIN_ROWHEIGHT = 20


def _channels(color):
    text = str(color).strip().lstrip('#')
    if len(text) == 3:
        text = ''.join(character * 2 for character in text)
    if len(text) != 6:
        raise ValueError(f'Expected a #rrggbb colour, got {color!r}')
    return tuple(int(text[index:index + 2], 16) / 255.0 for index in (0, 2, 4))


def _luminance(color):
    def linear(value):
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(value) for value in _channels(color))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first, second):
    """WCAG 2.x contrast ratio between two #rrggbb colours."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def should_use_dark(high_contrast):
    """The dark theme is used unless the operating system asks for high contrast."""
    return not high_contrast


def high_contrast_enabled():
    """True when Windows reports an active high-contrast scheme; False elsewhere."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class HIGHCONTRASTW(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.UINT), ('dwFlags', wintypes.DWORD),
                        ('lpszDefaultScheme', wintypes.LPWSTR)]

        info = HIGHCONTRASTW()
        info.cbSize = ctypes.sizeof(HIGHCONTRASTW)
        user32 = ctypes.windll.user32
        user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        user32.SystemParametersInfoW.restype = wintypes.BOOL
        if not user32.SystemParametersInfoW(SPI_GETHIGHCONTRAST, info.cbSize, ctypes.byref(info), 0):
            return False
        return bool(info.dwFlags & HCF_HIGHCONTRASTON) and bool(info.lpszDefaultScheme)
    except Exception:
        return False


def _derive_font(root, tkfont, base_name, name, fallback, *, weight=None):
    """Copy the Tk default font under our own name, keeping the system family."""
    try:
        if name in tkfont.names(root):
            return tkfont.Font(root=root, name=name, exists=True)
        actual = tkfont.nametofont(base_name, root=root).actual()
        options = {key: actual[key] for key in ('family', 'size', 'weight', 'slant', 'underline', 'overstrike')
                   if key in actual}
        if weight is not None:
            options['weight'] = weight
        return tkfont.Font(root=root, name=name, exists=False, **options)
    except Exception:
        return fallback


def apply_titlebar(root):
    """Ask Windows to draw a dark title bar. Best effort; never raises."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        from ctypes import wintypes

        try:
            root.update_idletasks()
        except Exception:
            pass
        try:
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        except Exception:
            hwnd = root.winfo_id()
        value = ctypes.c_int(1)
        attributes = (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1)
        for attribute in attributes:
            try:
                result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), wintypes.DWORD(attribute), ctypes.byref(value), ctypes.sizeof(value))
            except Exception:
                continue
            if not result:
                return True
        return False
    except Exception:
        return False


def apply(root, *, high_contrast=None):
    """Apply the dark theme to a Tk root or Toplevel. Returns False when skipped."""
    import tkinter as tk
    from tkinter import font as tkfont
    from tkinter import ttk

    if high_contrast is None:
        high_contrast = high_contrast_enabled()
    if not should_use_dark(high_contrast):
        return False
    try:
        style = ttk.Style(root)
    except tk.TclError:
        return False
    colors = PALETTE
    try:
        if style.theme_use() != 'clam':
            style.theme_use('clam')
    except tk.TclError:
        pass

    def configure(*names, **options):
        for name in names:
            try:
                style.configure(name, **options)
            except tk.TclError:
                pass

    def mapping(name, **options):
        try:
            style.map(name, **options)
        except tk.TclError:
            pass

    body = _derive_font(root, tkfont, 'TkDefaultFont', 'PCBody', 'TkDefaultFont')
    mono = _derive_font(root, tkfont, 'TkFixedFont', 'PCMono', 'TkFixedFont')
    heading = _derive_font(root, tkfont, 'TkDefaultFont', 'PCHeading', 'TkDefaultFont', weight='bold')

    try:
        linespace = tkfont.Font(root=root, font=style.lookup('Treeview', 'font') or body).metrics('linespace')
    except Exception:
        linespace = 20
    try:
        rowheight = max(int(linespace) + TREEVIEW_ROW_PADDING, MIN_ROWHEIGHT)
    except (TypeError, ValueError):
        rowheight = MIN_ROWHEIGHT

    configure('.', background=colors['surface'], foreground=colors['ink'],
              fieldbackground=colors['elevated'], bordercolor=colors['line'],
              troughcolor=colors['surface'], focuscolor=colors['accent'], font=body)
    configure('TFrame', background=colors['surface'])
    configure('TLabel', background=colors['surface'], foreground=colors['ink'])
    configure('TLabelframe', background=colors['surface'], foreground=colors['ink'],
              bordercolor=colors['line'], lightcolor=colors['surface'], darkcolor=colors['surface'])
    configure('TLabelframe.Label', background=colors['surface'], foreground=colors['ink'], font=heading)
    configure('TSeparator', background=colors['line'])

    configure('TButton', background=colors['elevated'], foreground=colors['ink'],
              bordercolor=colors['line'], focuscolor=colors['accent'],
              lightcolor=colors['elevated'], darkcolor=colors['elevated'],
              padding=(10, 5), relief='flat', font=body)
    mapping('TButton',
            background=[('disabled', colors['surface']), ('pressed', colors['line']),
                        ('active', colors['selected'])],
            foreground=[('disabled', colors['disabled']), ('active', colors['ink']),
                        ('pressed', colors['ink'])],
            bordercolor=[('focus', colors['accent']), ('active', colors['accent']),
                         ('pressed', colors['accent_pressed'])],
            lightcolor=[('active', colors['selected']), ('pressed', colors['line'])],
            darkcolor=[('active', colors['elevated']), ('pressed', colors['line'])])

    configure('Primary.TButton', background=colors['accent'], foreground=colors['on_accent'],
              bordercolor=colors['accent'], focuscolor=colors['ink'],
              lightcolor=colors['accent'], darkcolor=colors['accent_pressed'],
              padding=(12, 6), relief='flat', font=heading)
    mapping('Primary.TButton',
            background=[('disabled', colors['elevated']), ('pressed', colors['accent_pressed']),
                        ('active', colors['accent_hover'])],
            foreground=[('disabled', colors['disabled']), ('active', colors['on_accent']),
                        ('pressed', colors['on_accent'])],
            bordercolor=[('disabled', colors['line']), ('active', colors['accent_hover']),
                         ('pressed', colors['accent_pressed'])],
            lightcolor=[('disabled', colors['elevated']), ('pressed', colors['accent_pressed']),
                        ('active', colors['accent_hover'])],
            darkcolor=[('disabled', colors['elevated']), ('pressed', colors['accent_pressed']),
                       ('active', colors['accent_hover'])])

    configure('Secondary.TButton', background=colors['surface'], foreground=colors['ink'],
              bordercolor=colors['line'], focuscolor=colors['accent'],
              lightcolor=colors['surface'], darkcolor=colors['elevated'],
              padding=(10, 5), relief='flat', font=body)
    mapping('Secondary.TButton',
            background=[('disabled', colors['surface']), ('pressed', colors['line']),
                        ('active', colors['elevated'])],
            foreground=[('disabled', colors['disabled']), ('active', colors['ink'])],
            bordercolor=[('focus', colors['accent']), ('active', colors['accent'])],
            lightcolor=[('active', colors['elevated'])],
            darkcolor=[('active', colors['elevated'])])

    configure('TCheckbutton', background=colors['surface'], foreground=colors['ink'],
              indicatorcolor=colors['elevated'], focuscolor=colors['accent'], font=body, padding=(2, 3))
    mapping('TCheckbutton',
            background=[('active', colors['surface'])],
            foreground=[('disabled', colors['disabled']), ('active', colors['ink'])],
            indicatorcolor=[('disabled', colors['line']), ('selected', colors['accent']),
                            ('active', colors['accent_hover'])],
            focuscolor=[('focus', colors['accent'])])

    configure('TEntry', fieldbackground=colors['elevated'], foreground=colors['ink'],
              insertcolor=colors['ink'], bordercolor=colors['line'],
              lightcolor=colors['line'], darkcolor=colors['line'], padding=(6, 4))
    mapping('TEntry',
            fieldbackground=[('readonly', colors['surface']), ('disabled', colors['surface'])],
            foreground=[('disabled', colors['disabled'])],
            insertcolor=[('disabled', colors['disabled'])],
            bordercolor=[('focus', colors['accent'])],
            lightcolor=[('focus', colors['accent'])],
            darkcolor=[('focus', colors['accent'])])

    configure('Treeview', background=colors['surface'], fieldbackground=colors['surface'],
              foreground=colors['ink'], bordercolor=colors['line'], lightcolor=colors['surface'],
              darkcolor=colors['surface'], rowheight=rowheight, font=body, relief='flat')
    configure('Treeview.Heading', background=colors['elevated'], foreground=colors['ink'],
              bordercolor=colors['line'], lightcolor=colors['elevated'], darkcolor=colors['elevated'],
              padding=(6, 5), relief='flat', font=heading)
    mapping('Treeview',
            background=[('selected', colors['selected'])],
            foreground=[('selected', colors['ink']), ('disabled', colors['disabled'])],
            fieldbackground=[('selected', colors['selected'])])
    mapping('Treeview.Heading',
            background=[('active', colors['selected']), ('pressed', colors['line'])],
            foreground=[('active', colors['ink'])])

    for name in ('Vertical.TScrollbar', 'Horizontal.TScrollbar'):
        configure(name, troughcolor=colors['surface'], background=colors['elevated'],
                  bordercolor=colors['surface'], arrowcolor=colors['ink'],
                  lightcolor=colors['elevated'], darkcolor=colors['elevated'], relief='flat')
        mapping(name,
                background=[('disabled', colors['surface']), ('pressed', colors['line']),
                            ('active', colors['selected'])],
                arrowcolor=[('disabled', colors['disabled'])])

    configure('TCombobox', fieldbackground=colors['elevated'], background=colors['elevated'],
              foreground=colors['ink'], arrowcolor=colors['ink'], bordercolor=colors['line'],
              selectbackground=colors['selected'], selectforeground=colors['ink'], padding=(6, 4))
    mapping('TCombobox',
            fieldbackground=[('readonly', colors['elevated']), ('disabled', colors['surface'])],
            background=[('active', colors['selected']), ('pressed', colors['line'])],
            foreground=[('disabled', colors['disabled'])],
            selectbackground=[('readonly', colors['selected'])],
            selectforeground=[('readonly', colors['ink'])])

    try:
        if root.winfo_ismapped():
            apply_titlebar(root)
        else:
            root.after(0, lambda window=root: apply_titlebar(window))
    except tk.TclError:
        pass
    return True


def style_text(widget):
    """Style a tk.Text details pane (dark surface, ink text, mono font, wrap)."""
    import tkinter as tk
    from tkinter import font as tkfont

    colors = PALETTE
    try:
        mono = _derive_font(widget, tkfont, 'TkFixedFont', 'PCMono', 'TkFixedFont')
        widget.configure(background=colors['surface'], foreground=colors['ink'],
                         insertbackground=colors['ink'], selectbackground=colors['selected'],
                         selectforeground=colors['ink'], relief='flat', borderwidth=0,
                         highlightthickness=0, font=mono, wrap='word',
                         padx=8, pady=6)
        return True
    except tk.TclError:
        return False


def configure_row_tags(tree):
    """Apply the ROW_TAGS foreground colours to a ttk.Treeview."""
    try:
        for tag, color in ROW_TAGS.items():
            tree.tag_configure(tag, foreground=color)
        return True
    except Exception:
        return False


def attach_scrollbar(widget, scrollbar):
    """Wire a scrollbar to a scrollable widget (tk.Text or ttk.Treeview)."""
    try:
        widget.configure(yscrollcommand=scrollbar.set)
        scrollbar.configure(command=widget.yview)
        return True
    except Exception:
        return False
