"""One ephemeral, read-only window for Live. Never put it in the desktop ring."""

from __future__ import annotations

import time
from io import BytesIO

from PIL import Image, ImageDraw

from ..types import Frame


class ReferenceWindow:
    def __init__(self):
        self.seq = 0
        self.image: Image.Image | None = None
        self.expires = 0.0

    def receive(self, seq: int, jpeg: bytes) -> None:
        if seq <= self.seq:
            raise ValueError("stale reference window")
        self.seq = seq
        self.image = None
        if not jpeg:
            return  # the user stopped sharing
        if len(jpeg) > 256 * 1024:
            raise ValueError("reference window too large")
        try:
            with Image.open(BytesIO(jpeg), formats=["JPEG"]) as im:
                if max(im.size) > 480:
                    raise ValueError("reference window too large")
                self.image = im.convert("RGB")
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("invalid reference window") from exc
        self.expires = time.monotonic() + 3

    @property
    def revision(self) -> int:
        if self.image is not None and time.monotonic() >= self.expires:
            self.image = None
        return self.seq if self.image is not None else 0

    def alongside(self, frame: Frame, desktop: Image.Image) -> Frame:
        """Keep the entire original desktop at (0, 0), with a separate labelled margin."""
        assert self.image is not None
        width = min(384, max(160, desktop.width // 3))
        panel = self.image.copy()
        panel.thumbnail((width - 8, max(1, desktop.height - 32)))
        canvas = Image.new("RGB", (desktop.width + width, desktop.height), "#111827")
        canvas.paste(desktop)
        draw = ImageDraw.Draw(canvas)
        draw.text((desktop.width + 5, 6), "REFERENCE - VIEW ONLY", fill="white", font_size=12)
        canvas.paste(panel, (desktop.width + (width - panel.width) // 2, 26))
        buf = BytesIO()
        canvas.save(buf, "JPEG", quality=80)
        return Frame(buf.getvalue(), *canvas.size, frame.t, seq=frame.seq)
