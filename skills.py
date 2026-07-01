"""
skills.py — Local Runtime Skill Modules
Provides utility functions that the bot can invoke as part of its execution pipeline.
Each skill is a standalone function with a clear contract.
"""

import subprocess
import sys
import os
import platform


# ---------------------------------------------------------------------------
# SKILL: Clipboard Reader
# ---------------------------------------------------------------------------

def get_clipboard() -> dict:
    """
    Reads the current contents of the system clipboard.

    Returns a dict with keys:
        - success (bool): Whether the read succeeded.
        - content (str):  The clipboard text, or an error message.
        - length (int):   Character count of the content (0 on failure).
    """
    system = platform.system()

    try:
        # ── Windows ──────────────────────────────────────────────────────────
        if system == "Windows":
            import ctypes
            import ctypes.wintypes

            CF_UNICODETEXT = 13
            user32   = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            # Tell ctypes these return 64-bit pointers, not 32-bit ints
            user32.GetClipboardData.restype    = ctypes.c_void_p
            kernel32.GlobalLock.restype        = ctypes.c_void_p
            kernel32.GlobalLock.argtypes       = [ctypes.c_void_p]
            kernel32.GlobalUnlock.argtypes     = [ctypes.c_void_p]

            if not user32.OpenClipboard(0):
                return {"success": False, "content": "Could not open clipboard.", "length": 0}

            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return {"success": False, "content": "Clipboard is empty or not text.", "length": 0}

                locked_ptr = kernel32.GlobalLock(handle)
                if not locked_ptr:
                    return {"success": False, "content": "Could not lock clipboard memory.", "length": 0}

                try:
                    text = ctypes.wstring_at(locked_ptr)
                finally:
                    kernel32.GlobalUnlock(locked_ptr)

            finally:
                user32.CloseClipboard()

            return {"success": True, "content": text, "length": len(text)}

        # ── macOS ─────────────────────────────────────────────────────────────
        elif system == "Darwin":
            result = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            text = result.stdout
            if not text:
                return {"success": False, "content": "Clipboard is empty.", "length": 0}
            return {"success": True, "content": text, "length": len(text)}

        # ── Linux / WSL ───────────────────────────────────────────────────────
        elif system == "Linux":
            for cmd in [["xclip", "-selection", "clipboard", "-o"],
                        ["xsel", "--clipboard", "--output"],
                        ["wl-paste"]]:
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
                    if result.returncode == 0 and result.stdout:
                        text = result.stdout
                        return {"success": True, "content": text, "length": len(text)}
                except FileNotFoundError:
                    continue

            return {
                "success": False,
                "content": "No clipboard utility found. Install xclip, xsel, or wl-clipboard.",
                "length": 0
            }

        else:
            return {
                "success": False,
                "content": f"Clipboard reading is not supported on {system}.",
                "length": 0
            }

    except Exception as e:
        return {"success": False, "content": f"Clipboard read error: {e}", "length": 0}


def describe_clipboard_content(content: str) -> str:
    """
    Returns a short label for what kind of content is on the clipboard,
    used for injecting contextual framing into the prompt.
    """
    stripped = content.strip()
    if not stripped:
        return "empty"

    code_signals = ["{", "}", "def ", "class ", "function ", "=>", "import ", "#include", "SELECT ", "FROM "]
    if any(sig in stripped for sig in code_signals):
        return "code"

    if stripped.startswith("http://") or stripped.startswith("https://"):
        return "url"

    if "\n" in stripped and len(stripped) > 200:
        return "multi-line text"

    return "text"