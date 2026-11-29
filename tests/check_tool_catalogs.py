"""Fails when the tool catalog the engine sees disagrees with the handlers.

McpTools.cs lists the tools; AppStateOps.Handlers (C# reads) and RunScript.pyt's
OPS (ArcPy writes) must handle exactly those, each tool in one place only.
Plain Python, no ArcPy: python tests/check_tool_catalogs.py
"""
import ast
import json
import pathlib
import re
import sys

src = pathlib.Path(__file__).resolve().parent.parent / "src" / "ArcGISClaude"

catalog_cs = (src / "Bridge" / "McpTools.cs").read_text(encoding="utf-8")
catalog = {t["name"] for t in json.loads(catalog_cs.split('"""')[1])}

handlers_cs = (src / "Bridge" / "AppStateOps.cs").read_text(encoding="utf-8")
handlers_block = re.search(r"Handlers\s*=.*?\{(.*?)\};", handlers_cs, re.S).group(1)
reads = set(re.findall(r'\["(\w+)"\]\s*=', handlers_block))

tree = ast.parse((src / "Python" / "RunScript.pyt").read_text(encoding="utf-8"))
ops_dict = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == "OPS" for t in n.targets))
writes = {k.value for k in ops_dict.keys}

problems = []
if reads & writes:
    problems.append("handled in both C# and Python: %s" % sorted(reads & writes))
if catalog - reads - writes:
    problems.append("in McpTools but no handler: %s" % sorted(catalog - reads - writes))
if (reads | writes) - catalog:
    problems.append("handler but not in McpTools: %s" % sorted((reads | writes) - catalog))

if problems:
    sys.exit("FAIL\n" + "\n".join(problems))
print("ok: %d tools, %d C# reads, %d ArcPy ops" % (len(catalog), len(reads), len(writes)))
