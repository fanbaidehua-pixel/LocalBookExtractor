# SPDX-License-Identifier: AGPL-3.0-only
"""Run PowerPoint COM export in a short-lived Windows subprocess."""
from contextlib import suppress
import json
from pathlib import Path

import pythoncom
from win32com.client import DispatchEx

from presentation_package import preflight_for_render


def render(source: Path, output: Path, cancel: Path, pixel_width: int = 2400) -> None:
    preflight_for_render(source)
    if cancel.exists():
        raise InterruptedError("Conversion cancelled")
    try:
        pythoncom.GetActiveObject("PowerPoint.Application")
    except pythoncom.com_error as exc:
        if exc.hresult != -2147221021:  # MK_E_UNAVAILABLE: no active instance
            raise
    else:
        raise RuntimeError("Close the existing presentation application before conversion.")

    app = DispatchEx("PowerPoint.Application")
    deck = None
    owned = False
    previous_security = None
    try:
        if app.Presentations.Count:
            raise RuntimeError("An existing presentation is open. No files were modified.")
        owned = True
        previous_security = app.AutomationSecurity
        app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
        deck = app.Presentations.Open(str(source.resolve()), -1, 0, 0)
        total = deck.Slides.Count
        if total < 1:
            raise ValueError("The presentation is empty.")
        output.mkdir(exist_ok=True, parents=True)
        deck.SaveAs(str((output / "converted.pptx").resolve()), 24)
        width = float(deck.PageSetup.SlideWidth)
        height = float(deck.PageSetup.SlideHeight)
        hidden = []
        for number in range(1, total + 1):
            if cancel.exists():
                raise InterruptedError("Conversion cancelled")
            slide = deck.Slides.Item(number)
            target = output / f"slide_{number:04d}.png"
            if not target.is_file():
                slide.Export(str(target.resolve()), "PNG", pixel_width, round(pixel_width * height / width))
            if slide.SlideShowTransition.Hidden:
                hidden.append(number)
            del slide
            print(f"Slide {number}/{total}", flush=True)
        report = dict(engine=str(app.Name), version=str(app.Version), slide_count=total,
                      width=width, height=height, hidden_slides=hidden, macro_free_preflight=True)
        (output / "conversion.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    finally:
        if deck is not None:
            with suppress(pythoncom.com_error):
                deck.Close()
        if previous_security is not None:
            with suppress(pythoncom.com_error):
                app.AutomationSecurity = previous_security
        if owned:
            with suppress(pythoncom.com_error):
                if app.Presentations.Count == 0:
                    app.Quit()
