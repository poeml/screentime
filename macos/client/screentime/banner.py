# SPDX-License-Identifier: GPL-3.0-or-later
"""Nonactivating, click-through panel owned by the user's status item."""
import time
from pathlib import Path


class Banner:
    panel = None
    expires = 0
    last = None

    def tick(self, frame, german):
        if self.panel and (not frame or time.monotonic() >= self.expires):
            self.panel.orderOut_(None)
            self.panel = None
        notice = (frame or {}).get("notice")
        if notice and notice[0] != self.last:
            self.last = notice[0]
            self.show(notice[1], notice[2 if german else 3])

    def show(self, kind, message):
        import AppKit as A
        from Foundation import NSMakeRect
        screen = A.NSScreen.mainScreen()
        if not screen:
            return
        f = screen.visibleFrame()
        w, h = min(390, f.size.width - 32), 108
        rect = NSMakeRect(f.origin.x + f.size.width - w - 16,
                          f.origin.y + f.size.height - h - 14, w, h)
        panel = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered, False)
        panel.setReleasedWhenClosed_(False)
        panel.setHidesOnDeactivate_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setLevel_(A.NSStatusWindowLevel)
        panel.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                     A.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                     A.NSWindowCollectionBehaviorIgnoresCycle)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(A.NSColor.clearColor())
        panel.setHasShadow_(True)
        view = panel.contentView()
        bg = A.NSBox.alloc().initWithFrame_(view.bounds())
        bg.setBoxType_(A.NSBoxCustom)
        bg.setTitlePosition_(A.NSNoTitle)
        bg.setBorderWidth_(0)
        bg.setCornerRadius_(16)
        bg.setFillColor_(A.NSColor.colorWithSRGBRed_green_blue_alpha_(.065, .105, .13, .98))
        view.addSubview_(bg)
        rgb = {"warning": (1, .72, .28), "urgent": (1, .45, .4),
               "offline": (.56, .8, 1)}.get(kind, (.52, .94, .67))
        accent = A.NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, 1.)
        icon = A.NSImageView.alloc().initWithFrame_(NSMakeRect(14, 43, 46, 46))
        path = Path(__file__).resolve().parents[1] / "Zeitfarm.app/Contents/Resources/Zeitfarm.icns"
        icon.setImage_(A.NSImage.alloc().initWithContentsOfFile_(str(path)))
        view.addSubview_(icon)
        for text, y, height, color, font in (
                ("Zeitfarm", 72, 22, accent, A.NSFont.boldSystemFontOfSize_(15)),
                (message, 9, 60, A.NSColor.whiteColor(), A.NSFont.systemFontOfSize_(14))):
            label = A.NSTextField.wrappingLabelWithString_(text)
            label.setFont_(font)
            label.setTextColor_(color)
            label.setFrame_(NSMakeRect(72, y, w - 86, height))
            view.addSubview_(label)
        if self.panel:
            self.panel.orderOut_(None)
        self.panel = panel
        self.expires = time.monotonic() + 8
        panel.orderFrontRegardless()
