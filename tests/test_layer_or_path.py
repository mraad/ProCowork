"""The path-vs-layer rule in RunScript.pyt decides whether a write hits every row of a
dataset (a path) or only the user's selection (a live layer). A wrong answer widens
a write silently, so pin it down. Plain Python, a stub arcpy: python tests/test_layer_or_path.py
"""
import importlib.machinery
import importlib.util
import pathlib
import sys
import types
from typing import Any

stub = types.ModuleType("arcpy")
stub.__file__ = "/stub/arcpy/__init__.py"
sys.modules["arcpy"] = stub

pyt = pathlib.Path(__file__).resolve().parent.parent / "src" / "ArcGISClaude" / "Python" / "RunScript.pyt"
loader = importlib.machinery.SourceFileLoader("runscript", str(pyt))
spec = importlib.util.spec_from_loader("runscript", loader)
assert spec is not None
rs: Any = importlib.util.module_from_spec(spec)
loader.exec_module(rs)


class Member:
    def __init__(self, name, selected=()):
        self.name, self._sel = name, set(selected)

    def getSelectionSet(self):
        return self._sel


class Map:
    name = "Map"

    def __init__(self, *members):
        self._by_name = {m.name: m for m in members}

    def listLayers(self, name):
        return [self._by_name[name]] if name in self._by_name else []

    def listTables(self, name):
        return []


def with_map(*members):
    rs._APRX, rs._M = object(), Map(*members)


def raises(exc, fn, *args):
    try:
        fn(*args)
    except exc:
        return
    raise AssertionError("%s not raised by %s%r" % (exc.__name__, fn.__name__, args))


# Rooted forms are paths without looking at the map, even with no project open.
rs._APRX = rs._M = None
for p in (r"C:\data\city.gdb\roads", "c:/data/roads.shp", r"\\srv\share\a.gdb\b",
          "https://host/arcgis/rest/services/x/FeatureServer/0", r"memory\buf",
          r"in_memory\buf", r"INSTANCE_ID=GPProMemoryWorkspace\buf"):
    assert rs._layer_or_path(p) == (None, p), p
# ...even when a map member happens to carry that exact name.
with_map(Member(r"memory\buf"))
assert rs._layer_or_path(r"memory\buf") == (None, r"memory\buf")

# A layer name with a slash is the layer when the map has it, else a relative path.
pop = Member("Pop/SqMi")
with_map(pop)
assert rs._layer_or_path("Pop/SqMi") == (pop, None)
assert rs._layer_or_path(r"sub\dir\roads") == (None, r"sub\dir\roads")

# A plain name that is not in the map is an error, never a guess.
raises(ValueError, rs._layer_or_path, "Parcels")
rs._APRX = rs._M = None
raises(RuntimeError, rs._layer_or_path, "Parcels")
assert rs._layer_or_path("a/b") == (None, "a/b")

# selected_only: refuse a path, and refuse a layer with nothing selected.
parcels, chosen = Member("Parcels"), Member("Chosen", selected={1, 2})
with_map(parcels, chosen)
raises(ValueError, rs._target, {"layer": r"C:\d.gdb\parcels", "selected_only": True})
raises(ValueError, rs._target, {"layer": "Parcels", "selected_only": True})
assert rs._target({"layer": "Chosen", "selected_only": True}) is chosen

print("ok: path-vs-layer rule")
