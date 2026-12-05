"""Font lookup for the frame's titles, without the renderer's heavy imports
(display.py uses it for the "Updated" stamp on every redraw)."""
import os
import shutil
import subprocess


def _font_file(style):
    """The face Chromium draws the titles in. Its default serif on Linux is
    "Times New Roman", which fontconfig maps to Liberation Serif (installed
    with the frame's browser packages, and by install.sh for local render).
    None means synthesise this style from the regular face."""
    names = {"regular": ["LiberationSerif-Regular.ttf", "Tinos-Regular.ttf", "DejaVuSerif.ttf"],
             "bold": ["LiberationSerif-Bold.ttf", "Tinos-Bold.ttf", "DejaVuSerif-Bold.ttf"],
             "italic": ["LiberationSerif-Italic.ttf", "Tinos-Italic.ttf", "DejaVuSerif-Italic.ttf"]}[style]
    if shutil.which("fc-match"):
        pattern = "Times New Roman" + {"regular": "", "bold": ":bold", "italic": ":italic"}[style]
        try:
            path = subprocess.run(["fc-match", "-f", "%{file}", pattern],
                                  capture_output=True, text=True, timeout=10).stdout
            if os.path.isfile(path) and os.path.basename(path) in names:
                return path
        except (OSError, subprocess.SubprocessError):
            pass
    for name in names:
        for root in ("/usr/share/fonts/truetype/liberation", "/usr/share/fonts/truetype/liberation2",
                     "/usr/share/fonts/liberation", "/usr/share/fonts/TTF",
                     "/usr/share/fonts/truetype/croscore", "/usr/share/fonts/truetype/dejavu"):
            path = os.path.join(root, name)
            if os.path.isfile(path):
                return path
    return None
