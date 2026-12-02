"""Case-insensitive, read-only view of the XDB resources used by the comparer."""

import calendar
import os
import posixpath
from pathlib import Path
from zipfile import ZipFile


_EXTENSIONS = (".xdb", ".txt", ".dds", ".tga")


def resource_key(path):
    return posixpath.normpath(path.replace("\\", "/").split("#", 1)[0]).lstrip("/").casefold()


class GameResources:
    def __init__(self, game_folder, mod_folder=""):
        self.files = {}
        self.archives = []
        try:
            if not game_folder:
                raise ValueError("Select the game's Data directory.")
            self._mount(Path(game_folder))
            if mod_folder:
                self._mount(Path(mod_folder))
        except Exception:
            self.close()
            raise

    def _mount(self, root):
        if not root.is_dir():
            raise ValueError(f"Directory does not exist: {root}")
        layer = {}
        packed_times = {}
        for pak in sorted(root.iterdir()):
            if pak.suffix.casefold() != ".pak" or not pak.is_file():
                continue
            archive = ZipFile(pak)
            self.archives.append(archive)
            for entry in archive.infolist():
                key = resource_key(entry.filename)
                if not entry.file_size or not key.endswith(_EXTENSIONS):
                    continue
                if key not in layer or entry.date_time > packed_times[key]:
                    layer[key] = (archive, entry)
                    packed_times[key] = entry.date_time

        for directory, _, filenames in os.walk(root):
            relative_dir = os.path.relpath(directory, root)
            for name in filenames:
                if not name.casefold().endswith(_EXTENSIONS):
                    continue
                key = resource_key(os.path.join(relative_dir, name))
                path = Path(directory, name)
                if key in packed_times:
                    # WinVFS compares UTC timestamps with ZIP's two-second precision. Ties stay packed.
                    if int(path.stat().st_mtime) // 2 <= calendar.timegm(packed_times[key]) // 2:
                        continue
                layer[key] = path
        # CombinerVFS searches the mod before the base, regardless of timestamp across layers.
        self.files.update(layer)

    def resolve(self, owner, href):
        if not href:
            return ""
        reference = href.strip().replace("\\", "/").split("#", 1)[0]
        if not reference:
            return ""
        key = resource_key(posixpath.join(posixpath.dirname(owner), reference))
        if key in self.files:
            return key
        key = resource_key(reference)
        return key if key in self.files else ""

    def read(self, path):
        source = self.files[resource_key(path)]
        if isinstance(source, Path):
            return source.read_bytes()
        archive, entry = source
        return archive.read(entry)

    def close(self):
        for archive in self.archives:
            archive.close()
        self.archives.clear()
