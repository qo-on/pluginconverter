"""Dev-only: capture the real dark review window into site/assets/desktop-window.png (1080x640 RGB)."""

from pathlib import Path
import ctypes
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

import gui  # noqa: E402
import gui_model  # noqa: E402
import tkinter as tk  # noqa: E402

VST3_ROOT = r"C:\Program Files\Common Files\VST3"
PROJECT = ROOT / "site" / "assets" / "desktop-window.png"
OUTPUT = ROOT / "site" / "assets" / "desktop-window.png"


def option(mode, path, cid, fmt="VST3"):
    return {"mode": mode, "binary_path": path, "cid": cid, "format": fmt}


def job(name, source_format, location, action, status, *, wrapper, source_path, destination=None,
        target_format=None, operation=None, verification="none", requires_readback=False, checked=True,
        missing=False, installed=(), reason="", saved_version=None, installed_version=None,
        version_diff=None, option_value=None):
    return {
        "event_index": wrapper["event_index"],
        "source_plugin": name,
        "source_format": source_format,
        "source_path": source_path,
        "wrapper": wrapper,
        "action": action,
        "status": status,
        "reason": reason,
        "target_candidates": [option_value] if option_value else (
            [{"format": target_format or source_format, "binary_path": destination}] if destination else []),
        "target_format": target_format,
        "target_identity": None,
        "operation": operation,
        "verification": verification,
        "requires_readback": requires_readback,
        "missing": missing,
        "installed_formats": list(installed),
        "installed_candidates": [{"format": f, "binary_path": destination, "plugin_id": None} for f in installed],
        "saved_version_hint": saved_version,
        "installed_version": installed_version,
        "version_diff": version_diff,
        "version_source": {"saved": saved_version, "installed": installed_version},
        "requires_manual_identity_review": False,
        "readiness_gates": {},
        "conversion_ready": False,
    }


def plan():
    pro_q = VST3_ROOT + r"\FabFilter Pro-Q 4.vst3"
    auto_key = VST3_ROOT + r"\Auto-Key.vst3"
    smooth = VST3_ROOT + r"\Smooth Operator.vst3"
    wave_shell = r"C:\Program Files\Waves\Plug-Ins V15\WaveShell1-VST3 17.9_x64.vst3"
    jobs = [
        job("FabFilter Pro-Q 4", "CLAP", "Insert 1, slot 7", "convert", "state_test_required",
            wrapper={"event_index": 12, "role": "Effects", "mixer_hint": {"insert_index": 1, "insert_name": "Bass", "slot_number": 7}},
            source_path=r"C:\Program Files\Common Files\CLAP\FabFilter Pro-Q 4.clap",
            destination=pro_q, target_format="VST3", operation="clap_to_vst3",
            verification="installed_plugin_readback", requires_readback=True, installed=("CLAP", "VST3"),
            reason="Auto-selected the only verified installed format: VST3.",
            installed_version="4.0.1", option_value=option("installed_vst3", pro_q, "ED57BD72-5C60-467E-A64D-D2F400758B6F")),
        job("Auto-Key", "AU", "Insert 0, slot 1", "convert", "state_test_required",
            wrapper={"event_index": 18, "role": "Effects", "mixer_hint": {"insert_index": 0, "insert_name": "Master", "slot_number": 1}},
            source_path=r"C:\Program Files\Common Files\VST3\Auto-Key.component",
            destination=auto_key, target_format="VST3", operation="au_to_vst3",
            verification="installed_plugin_readback", requires_readback=True, installed=("AU", "VST3"),
            reason="Auto-selected the only verified installed format: VST3.",
            installed_version="2.1.0", option_value=option("installed_vst3", auto_key, "56535441-5438-3141-7574-6F2D54756E65")),
        job("Waves WaveShell1-VST3 17.1", "VST3", "Insert 3, slot 2", "relink", "relink_available",
            wrapper={"event_index": 24, "role": "Effects", "mixer_hint": {"insert_index": 3, "insert_name": "Vox", "slot_number": 2}},
            source_path=r"C:\Program Files\Waves\Plug-Ins V14\WaveShell1-VST3 17.1.vst3",
            destination=wave_shell, target_format="VST3", operation="relink_path", verification="path_only",
            installed=("VST3",), reason="The class ID matches WaveShell1-VST3 17.9_x64.vst3, not the saved WaveShell1-VST3 17.1.vst3. Only the WaveShell path changes. Host validation is pending.",
            saved_version="17.1", installed_version="17.9", version_diff="17.1 -> 17.9"),
        job("Smooth Operator", "CLAP", "Insert 2, slot 4", "convert", "conversion_available",
            wrapper={"event_index": 31, "role": "Effects", "mixer_hint": {"insert_index": 2, "insert_name": "Synth", "slot_number": 4}},
            source_path=r"C:\Program Files\Common Files\CLAP\Smooth Operator.clap",
            destination=smooth, target_format="VST3", operation="clap_to_vst3",
            verification="offline_preset_adapter", requires_readback=False, installed=("CLAP", "VST3"),
            reason="Auto-selected the only verified installed format: VST3.",
            option_value=option("saturn_2", smooth, "ED57BD72-5C60-467E-A64D-D2F400758B6F")),
        job("Auto-Tune Pro", "VST3", "Insert 1, slot 2", "already_linked", "already_linked",
            wrapper={"event_index": 37, "role": "Effects", "mixer_hint": {"insert_index": 1, "insert_name": "Bass", "slot_number": 2}},
            source_path=r"C:\Program Files\Common Files\VST3\Auto-Tune Pro.vst3",
            destination=r"C:\Program Files\Common Files\VST3\Auto-Tune Pro.vst3", target_format="VST3",
            verification="path_only", checked=False, installed=("VST3",), reason="Plugin identity and path already match."),
        job("Valhalla VintageVerb", "CLAP", "Insert 2, slot 6", "blocked", "no_name_match",
            wrapper={"event_index": 42, "role": "Effects", "mixer_hint": {"insert_index": 2, "insert_name": "Synth", "slot_number": 6}},
            source_path=r"C:\Program Files\Common Files\CLAP\ValhallaVintageVerb.clap",
            checked=False, missing=True, reason="No matching class ID or product-name candidate was found."),
        job("Waves Tune Real-Time", "VST3", "Insert 0, slot 4", "blocked", "blocked_unverified_identity",
            wrapper={"event_index": 47, "role": "Effects", "mixer_hint": {"insert_index": 0, "insert_name": "Master", "slot_number": 4}},
            source_path=r"C:\Program Files\Waves\Plug-Ins V15\WaveShell1-VST3 17.9_x64.vst3",
            checked=False, installed=("VST3",), reason="Only product display-name matches exist; unique IDs were not verified."),
        job("Kickstart 2", "VST2", "Insert 0, slot 9", "blocked", "blocked_unverified_identity",
            wrapper={"event_index": 51, "role": "Effects", "mixer_hint": {"insert_index": 0, "insert_name": "Master", "slot_number": 9}},
            source_path=r"C:\Program Files\Common Files\VST\Kickstart2.dll",
            checked=False, missing=True, reason="VST2 remains a same-format source only; conversion from this format is not offered."),
    ]
    return {
        "plan_version": 2,
        "tool_version": "1.0.0",
        "readback_available": True,
        "target_format": "auto",
        "job_count": len(jobs),
        "status_counts": {"state_test_required": 2, "relink_available": 1, "conversion_available": 1,
                          "already_linked": 1, "no_name_match": 1, "blocked_unverified_identity": 2},
        "missing": [{"name": "Valhalla VintageVerb", "source_format": "CLAP", "category": "missing",
                     "reason": "No matching class ID or product-name candidate was found.", "count": 1,
                     "formats": [], "event_indices": [42], "source_paths": []}],
        "missing_count": 1,
        "jobs": jobs,
    }


def client_box(root):
    try:
        user32 = ctypes.windll.user32
        frame = int(root.wm_frame(), 16)
        rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
        from ctypes import wintypes
        client = wintypes.RECT()
        origin = wintypes.POINT(0, 0)
        user32.GetClientRect(frame, ctypes.byref(client))
        user32.ClientToScreen(frame, ctypes.byref(origin))
        return (origin.x, origin.y, origin.x + client.right, origin.y + client.bottom)
    except Exception:
        x, y = root.winfo_rootx(), root.winfo_rooty()
        return (x, y, x + root.winfo_width(), y + root.winfo_height())


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    root = tk.Tk()
    root.title("pluginconverter 1.0.0")
    app = gui.App(root, readback_available=True)
    root.geometry("1080x640")
    details = {"flp_sha256": "0" * 64}
    app._inspected((PROJECT, {}, details, plan()))
    root.update_idletasks()
    root.geometry("1080x640+40+40")
    root.lift()
    root.attributes("-topmost", True)

    def capture():
        root.update_idletasks()
        root.update()
        box = client_box(root)
        image = ImageGrab.grab(bbox=box).convert("RGB")
        if image.size != (1080, 640):
            image = image.resize((1080, 640))
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        image.save(OUTPUT, format="PNG", optimize=True)
        print(f"saved {OUTPUT} {image.size}")
        root.destroy()

    root.after(900, capture)
    root.mainloop()


if __name__ == "__main__":
    main()