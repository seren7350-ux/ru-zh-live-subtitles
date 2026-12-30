"""Generate native executable/installer resources from the same mark as the UI."""
from pathlib import Path
import struct


def write_icon(destination: Path) -> Path:
    from live_subtitles.gui.artwork import app_icon

    sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
    images = [app_icon(size) for size in sizes]
    directory = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = len(directory) + 16 * len(images)
    for size, image in zip(sizes, images, strict=True):
        # ICO stores a 256-pixel edge as zero. Each payload is RGBA PNG.
        edge = size & 0xff
        directory.extend(struct.pack("<BBBBHHII", edge, edge, 0, 0, 1, 32, len(image), offset))
        offset += len(image)
    destination.write_bytes(directory + b"".join(images))
    return destination


def executable_version(version: str):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
        VarStruct, VSVersionInfo,
    )

    numbers = (*map(int, version.split(".")), 0)
    fields = {
        "FileDescription": "Russian–Chinese Live Subtitles (Python)",
        "FileVersion": version,
        "InternalName": "ru-zh-subtitles",
        "OriginalFilename": "ru-zh-subtitles.exe",
        "ProductName": "Russian–Chinese Live Subtitles",
        "ProductVersion": version,
    }
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in fields.items()])]),
            VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
        ],
    )
