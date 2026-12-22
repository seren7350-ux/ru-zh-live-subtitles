"""Private synthetic PowerPoint fixture for verify_overlay_windows.py."""
from __future__ import annotations

import ctypes
import os
import subprocess
import zipfile
from contextlib import contextmanager
from pathlib import Path

import psutil
import win32con as C
import win32event
import win32gui as gui
import win32process as proc
import win32ui

from live_subtitles.windows_job import ChildProcessJob


OFFICE = Path(os.environ["ProgramFiles"]) / "Microsoft Office/root"
COLORS = ("205070", "D0B030", "506050")


def _slides(path):
    """Write three solid colors and reuse only the installed Office theme."""
    schema = "http://schemas.openxmlformats.org"
    ns = (f'xmlns:p="{schema}/presentationml/2006/main" xmlns:a="{schema}/drawingml/2006/main" '
          f'xmlns:r="{schema}/officeDocument/2006/relationships"')
    shapes = ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
              '<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree>')
    with zipfile.ZipFile(path, "x") as deck:
        types = []

        def part(key, kind, xml, *links):
            deck.writestr("ppt/" + key, xml)
            types.append(f'<Override PartName="/ppt/{key}" '
                         f'ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>')
            if links:
                p = Path("ppt") / key
                rels((p.parent / "_rels" / (p.name + ".rels")).as_posix(), *links)

        def rels(key, *links):
            items = "".join(
                f'<Relationship Id="rId{i}" Type="{schema}/officeDocument/2006/relationships/{kind}" Target="{target}"/>'
                for i, (kind, target) in enumerate(links, 1)
            )
            deck.writestr(key, f'<Relationships xmlns="{schema}/package/2006/relationships">{items}</Relationships>')

        rels("_rels/.rels", ("officeDocument", "ppt/presentation.xml"))
        ids = "".join(f'<p:sldId id="{255+i}" r:id="rId{i+1}"/>' for i in (1, 2, 3))
        part("presentation.xml", "presentationml.presentation.main",
             f'<p:presentation {ns}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
             f'</p:sldMasterIdLst><p:sldIdLst>{ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/>'
             '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>',
             ("slideMaster", "slideMasters/slideMaster1.xml"), *(("slide", f"slides/slide{i}.xml") for i in (1, 2, 3)))
        for i, color in enumerate(COLORS, 1):
            part(f"slides/slide{i}.xml", "presentationml.slide",
                 f'<p:sld {ns}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
                 f'<a:effectLst/></p:bgPr></p:bg>{shapes}</p:cSld></p:sld>',
                 ("slideLayout", "../slideLayouts/slideLayout1.xml"))
        part("slideLayouts/slideLayout1.xml", "presentationml.slideLayout",
             f'<p:sldLayout {ns} type="blank"><p:cSld>{shapes}</p:cSld></p:sldLayout>',
             ("slideMaster", "../slideMasters/slideMaster1.xml"))
        accents = " ".join(f'accent{i}="accent{i}"' for i in range(1, 7))
        part("slideMasters/slideMaster1.xml", "presentationml.slideMaster",
             f'<p:sldMaster {ns}><p:cSld>{shapes}</p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
             f'{accents} hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst>'
             '<p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>',
             ("slideLayout", "../slideLayouts/slideLayout1.xml"), ("theme", "../theme/theme1.xml"))
        with zipfile.ZipFile(OFFICE / "Document Themes 16/Office Theme.thmx") as theme:
            part("theme/theme1.xml", "theme", theme.read("theme/theme/theme1.xml"))
        deck.writestr("[Content_Types].xml", f'<Types xmlns="{schema}/package/2006/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>' + "".join(types) + '</Types>')


def slide_number(hwnd):
    """Sample just the synthetic window's top-left corner, without saving an image."""
    dc = gui.GetWindowDC(hwnd)
    source = win32ui.CreateDCFromHandle(dc)
    memory = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, 16, 16)
        memory.SelectObject(bitmap)
        draw = ctypes.windll.user32.PrintWindow
        draw.argtypes = ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint
        if not draw(hwnd, memory.GetSafeHdc(), 2):
            raise ctypes.WinError()
        pixel = gui.GetPixel(memory.GetSafeHdc(), 10, 10)
        return next((i for i, color in enumerate(COLORS, 1)
                     if pixel == int.from_bytes(bytes.fromhex(color), "little")), None)
    finally:
        memory.DeleteDC()
        gui.DeleteObject(bitmap.GetHandle())
        gui.ReleaseDC(hwnd, dc)


@contextmanager
def powerpoint(desktop, scratch):
    """No COM activation, user deck, global input, or attachment to an existing instance."""
    path = scratch / "synthetic.pptx"
    _slides(path)
    exe = str(OFFICE / "Office16/POWERPNT.EXE")
    if any((p.info["name"] or "").upper() == "POWERPNT.EXE" for p in psutil.process_iter(["name"])):
        raise RuntimeError("PowerPoint already running. Skipping the Office probe.")
    si = proc.STARTUPINFO()
    si.lpDesktop = desktop.name
    handle, thread, pid, _ = proc.CreateProcess(
        exe, subprocess.list2cmdline([exe, "/s", str(path)]), None, None, False,
        C.CREATE_SUSPENDED, None, str(scratch), si,
    )
    try:
        job = ChildProcessJob(int(handle))
    except Exception:
        import win32api
        win32api.TerminateProcess(handle, 1)  # Only the test's still-suspended process.
        raise
    try:
        proc.ResumeThread(thread)
        for _ in range(80):
            if win32event.WaitForSingleObject(handle, 125) == 0:
                break
            for hwnd in desktop.windows(pid):
                if gui.GetClassName(hwnd) == "screenClass" and slide_number(hwnd) == 1:
                    yield pid, hwnd
                    return
        raise RuntimeError("No matching synthetic PowerPoint show on the private desktop.")
    finally:
        for hwnd in desktop.windows(pid):
            if gui.GetClassName(hwnd) in ("screenClass", "PPTFrameClass", "NUIDialog"):
                gui.PostMessage(hwnd, C.WM_CLOSE, 0, 0)
        win32event.WaitForSingleObject(handle, 3500)
        job.close()
