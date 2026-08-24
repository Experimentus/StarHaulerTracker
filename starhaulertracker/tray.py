"""Windows system tray icon: lets the player open the dashboard or exit the
app without a visible console window. Optional -- app.py falls back to
blocking on the server thread if pystray/Pillow aren't installed."""

import webbrowser

import pystray
from PIL import Image, ImageDraw


def _build_icon_image():
    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((4, 4, size - 4, size - 4), fill=(19, 24, 36, 255), outline=(79, 195, 247, 255), width=4)
    draw.text((size / 2 - 6, size / 2 - 10), "S", fill=(79, 195, 247, 255))
    return image


def run_tray(url, on_exit):
    """Blocks the calling thread until the player chooses Exit."""

    def open_dashboard(icon, item):
        webbrowser.open(url)

    def exit_app(icon, item):
        icon.stop()
        on_exit()

    menu = pystray.Menu(
        pystray.MenuItem("Open Dashboard", open_dashboard, default=True),
        pystray.MenuItem("Exit", exit_app),
    )
    icon = pystray.Icon("StarHaulerTracker", _build_icon_image(), "StarHaulerTracker", menu)
    icon.run()
