"""Draws the modules of the package and what each imports, as one HTML page.

    python tools/module_graph.py                      # writes the page and opens it
    python tools/module_graph.py --output graph.html --no-open

The page shows every module of `src/alumenans`, the packages as boxes, and an
arrow from a module to each module it imports. What imports is drawn above
what is imported, so the entry point is at the top and the modules everything
rests on are at the bottom. Pointing at a module lights up its arrows; a click
keeps them lit and shows its docstring at the side. Modules and packages can
be dragged about and hidden, and the browser remembers both for the next page.

Everything is read from the source each time (the imports with `ast`, the
descriptions from the docstrings), so the page is as current as the code.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tempfile
import webbrowser
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "alumenans"
NAME = "alumenans"


# -- reading the source --------------------------------------------------------


def modules(package: Path) -> dict[str, Path]:
    """The modules by the name the page calls them: the path from the
    package without the suffix, `document/transcript`."""

    return {
        path.relative_to(package).with_suffix("").as_posix(): path
        for path in sorted(package.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


def _module_of(dotted: str, known: dict[str, Path]) -> str | None:
    """The module a dotted name inside the package stands for, if it is one."""

    if dotted != NAME and not dotted.startswith(NAME + "."):
        return None
    inside = dotted[len(NAME) + 1 :].replace(".", "/")
    for candidate in (inside, f"{inside}/__init__" if inside else "__init__"):
        if candidate in known:
            return candidate
    return None


def imports(name: str, path: Path, known: dict[str, Path]) -> dict[str, bool]:
    """What a module imports from the package: each module with whether every
    import of it is late (inside a function or only for the type checker, so
    not run when the module loads)."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    # The package a relative import starts from.
    here = [NAME, *name.split("/")[:-1]]
    found: dict[str, bool] = {}

    def note(dotted: str, late: bool) -> bool:
        target = _module_of(dotted, known)
        if target is None:
            return False
        if target != name:
            found[target] = found.get(target, True) and late
        return True

    def visit(node: ast.AST, late: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                for alias in child.names:
                    note(alias.name, late)
            elif isinstance(child, ast.ImportFrom):
                base = child.module or ""
                if child.level:
                    start = here[: len(here) - child.level + 1]
                    base = ".".join([*start, *([base] if base else [])])
                for alias in child.names:
                    # A name imported from a package may be a module of it.
                    if not note(f"{base}.{alias.name}", late):
                        note(base, late)
            else:
                inside_function = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                for_types = isinstance(child, ast.If) and "TYPE_CHECKING" in ast.unparse(child.test)
                visit(child, late or inside_function or for_types)

    visit(tree, False)
    return found


def described(path: Path) -> tuple[str, int]:
    """A module's docstring and its number of lines."""

    source = path.read_text(encoding="utf-8")
    doc = ast.get_docstring(ast.parse(source)) or ""
    # A paragraph is given as one line, for the page to wrap; a list or an
    # indented example keeps its lines.
    paragraphs = [
        part if any(line[:1] in " \t*-" for line in part.splitlines()) else " ".join(part.split())
        for part in doc.split("\n\n")
    ]
    return "\n\n".join(paragraphs), source.count("\n")


# -- laying it out -------------------------------------------------------------


def knots(nodes: list[str], edges: set[tuple[str, str]]) -> dict[str, int]:
    """The nodes that import one another, directly or in a circle, share a
    number (Tarjan's strongly connected components)."""

    after = {node: [] for node in nodes}
    for source, target in sorted(edges):
        after[source].append(target)
    number: dict[str, int] = {}
    low: dict[str, int] = {}
    knot: dict[str, int] = {}
    stack: list[str] = []

    def reach(node: str) -> None:
        number[node] = low[node] = len(number)
        stack.append(node)
        for target in after[node]:
            if target not in number:
                reach(target)
                low[node] = min(low[node], low[target])
            elif target not in knot:
                low[node] = min(low[node], number[target])
        if low[node] == number[node]:
            while True:
                member = stack.pop()
                knot[member] = number[node]
                if member == node:
                    break

    for node in nodes:
        if node not in number:
            reach(node)
    return knot


def rows(nodes: list[str], edges: set[tuple[str, str]]) -> list[list[str]]:
    """The nodes in rows, what imports above what is imported: a node stands
    one row above the highest thing it imports. Nodes that import one another
    share a row. Within a row a node is put near what it is tied to."""

    edges = {(source, target) for source, target in edges if source != target}
    knot = knots(nodes, edges)
    below: dict[int, set[int]] = {}
    for source, target in edges:
        if knot[source] != knot[target]:
            below.setdefault(knot[source], set()).add(knot[target])
    height: dict[int, int] = {}

    def rise(k: int) -> int:
        if k not in height:
            height[k] = 1 + max((rise(lower) for lower in below.get(k, ())), default=-1)
        return height[k]

    top = max((rise(knot[node]) for node in nodes), default=0)
    laid = [[node for node in nodes if height[knot[node]] == level] for level in range(top, -1, -1)]

    tied: dict[str, set[str]] = {node: set() for node in nodes}
    for source, target in edges:
        tied[source].add(target)
        tied[target].add(source)
    for _ in range(6):
        place = {node: (index + 0.5) / len(row) for row in laid for index, node in enumerate(row)}
        for row in laid:
            others = {node: [place[other] for other in tied[node] if other not in row] for node in row}
            row.sort(key=lambda node: (sum(others[node]) / len(others[node]) if others[node] else place[node], node))
    return [row for row in laid if row]


def graph(package: Path = PACKAGE) -> dict:
    """Everything the page draws."""

    known = modules(package)
    edges: dict[tuple[str, str], bool] = {}
    for name, path in known.items():
        for target, late in imports(name, path, known).items():
            edges[(name, target)] = late

    # A unit is what stands in the package folder itself: a module or a package.
    def unit(name: str) -> str:
        return name.split("/")[0]

    # An empty __init__ that nothing names would only be a box in the way.
    tied = {name for pair in edges for name in pair}
    shown = [name for name in known if name in tied or not name.endswith("__init__")]
    units = sorted({unit(name) for name in shown})
    # The rows follow the imports, but for a late import between modules
    # that import one another: that one closes a circle, and may point up.
    at_all = knots(shown, set(edges))
    loaded = {pair for pair, late in edges.items() if not late or at_all[pair[0]] != at_all[pair[1]]}
    at_load = knots(shown, loaded)
    imported = {target for _, target in edges}

    described_modules = {}
    for name in shown:
        doc, lines = described(known[name])
        described_modules[name] = {
            "label": name.split("/", 1)[1] if "/" in name else name,
            "unit": unit(name),
            "doc": doc,
            "lines": lines,
            "unused": name not in imported and not name.endswith("__"),
        }
    boxes = {}
    for name in units:
        inside = [module for module in shown if unit(module) == name]
        start = known.get(f"{name}/__init__")
        boxes[name] = {
            "package": (package / name).is_dir(),
            "doc": described(start)[0] if start else "",
            "rows": rows(inside, {pair for pair in loaded if pair[0] in inside and pair[1] in inside}),
        }
    return {
        "name": NAME,
        "modules": described_modules,
        "units": boxes,
        "rows": rows(units, {(unit(source), unit(target)) for source, target in loaded}),
        "edges": [
            {
                "from": source,
                "to": target,
                "late": late,
                # In a circle when the modules load, or a late import that closes one.
                "circle": at_load[source] == at_load[target] or (late and at_all[source] == at_all[target]),
            }
            for (source, target), late in sorted(edges.items())
        ],
    }


# -- the page ------------------------------------------------------------------

PAGE = r"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Modules of __NAME__</title>
<style>
:root{
  --ground:#fbfaf7; --box:#f1eee7; --line:#d9d4c7; --pill:#ffffff; --ink:#22201c; --quiet:#7a756a;
  --edge:#b9b3a5; --out:#2f6fde; --in:#d9822b; --circle:#c8324b;
}
@media (prefers-color-scheme: dark){
  :root{
    --ground:#1b1a18; --box:#262421; --line:#3b3833; --pill:#302e2a; --ink:#ece8df; --quiet:#9a9488;
    --edge:#5d584e; --out:#6fa2ff; --in:#f0a24e; --circle:#ff6b81;
  }
}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font:14px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif}
header{padding:18px 388px 6px 28px;display:flex;flex-wrap:wrap;gap:8px 28px;align-items:baseline}
h1{font-size:18px;margin:0;font-weight:600}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;color:var(--quiet);font-size:12.5px}
.legend i{display:inline-block;width:22px;border-top:2px solid var(--edge);vertical-align:middle;margin-right:6px}
.legend i.out{border-color:var(--out)} .legend i.in{border-color:var(--in)}
.legend i.circle{border-color:var(--circle)} .legend i.late{border-top-style:dashed}
.legend b{display:inline-block;width:14px;height:10px;border:1.5px dashed var(--quiet);border-radius:5px;vertical-align:middle;margin-right:6px}
label{color:var(--quiet);font-size:12.5px;cursor:pointer;margin-right:14px}
#graph{position:relative;padding:18px 388px 80px 28px}
#edges{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible}
.row{display:flex;flex-wrap:wrap;justify-content:center;align-items:flex-start;gap:20px 26px;margin-bottom:54px}
.unit{position:relative}
.unit.package{background:var(--box);border:1px solid var(--line);border-radius:12px;padding:8px 12px 12px}
.unit .title{font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:var(--quiet);margin:0 2px 8px}
.unit .inner{display:flex;justify-content:center;gap:10px;margin-top:22px}
.unit .inner:first-of-type{margin-top:0}
.module,.title{cursor:grab;user-select:none;-webkit-user-select:none;touch-action:none}
.module{position:relative;background:var(--pill);border:1.5px solid var(--line);border-radius:9px;padding:5px 11px;
  font:13px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:nowrap;transition:opacity .12s}
.module small{color:var(--quiet);font-size:10.5px;margin-left:7px}
.module.unused{border-style:dashed;border-color:var(--quiet)}
.hidden{visibility:hidden}
path{fill:none;stroke:var(--edge);stroke-width:1.1;opacity:.5;transition:opacity .12s}
path.late{stroke-dasharray:4 4}
path.circle{stroke:var(--circle);opacity:.85;stroke-width:1.4}
path.hidden,#graph.early path.late{display:none}
.chosen path{opacity:.05}
.chosen path.out{stroke:var(--out);opacity:1;stroke-width:1.8}
.chosen path.in{stroke:var(--in);opacity:1;stroke-width:1.8}
.chosen path.within{stroke:var(--quiet);opacity:.7}
.chosen .module{opacity:.3}
.chosen .module.self,.chosen .module.imports,.chosen .module.importer{opacity:1}
.module.self{border-color:var(--ink);box-shadow:0 0 0 2px var(--ink)}
.module.imports{border-color:var(--out)} .module.importer{border-color:var(--in)}
.module.imports.importer{border-color:var(--circle)}
#side{position:fixed;top:0;right:0;bottom:0;width:360px;overflow:auto;background:var(--box);border-left:1px solid var(--line);
  padding:18px 20px 30px;font-size:13px}
#side h2{font:600 14px ui-monospace,SFMono-Regular,Menlo,monospace;margin:0 0 2px;overflow-wrap:anywhere}
#side h3{font-size:11.5px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--quiet);margin:16px 0 4px}
#side .facts,#side .hint{color:var(--quiet);margin:2px 0 10px}
#side .doc{white-space:pre-wrap;margin-bottom:12px}
#side .none{color:var(--quiet);font-style:italic}
#side a{display:block;font:12.5px ui-monospace,SFMono-Regular,Menlo,monospace;cursor:pointer;padding:1.5px 0}
#side a:hover{text-decoration:underline}
#side a.late{color:var(--quiet)}
#side hr{border:0;border-top:1px solid var(--line);margin:18px 0 0}
button{font:inherit;font-size:12.5px;color:inherit;background:var(--pill);border:1px solid var(--line);border-radius:7px;
  padding:3px 10px;margin:0 6px 6px 0;cursor:pointer}
</style>
<header>
  <h1>Modules of <code>__NAME__</code></h1>
  <div class="legend">
    <span><i></i>imports (the arrow points at what is imported)</span>
    <span><i class="late"></i>late: inside a function, or only for the type checker</span>
    <span><i class="circle"></i>closes a circle</span>
    <span><i class="out"></i>what the chosen one imports</span>
    <span><i class="in"></i>what imports it</span>
    <span><b></b>nothing in the package imports it</span>
  </div>
  <div><label><input type="checkbox" id="late" checked> late imports</label></div>
</header>
<div id="graph"><svg id="edges"></svg></div>
<aside id="side"></aside>
<script>
const DATA = __DATA__;
const graph = document.getElementById("graph");
const svg = document.getElementById("edges");
const side = document.getElementById("side");
const NS = "http://www.w3.org/2000/svg";
const UNIT = "unit:";
const pills = {};
// What can be moved and hidden, by key: a module by its name, a package by "unit:" and its name.
const things = {};
let pinned = null;

// Where things were dragged to and what is hidden outlive a reload, and a new page made from changed code.
const KEPT = "modules-of-" + DATA.name;
let kept = {};
try { kept = JSON.parse(localStorage.getItem(KEPT) || "{}"); } catch (error) {}
const moved = kept.moved || {};
const hidden = new Set(kept.hidden || []);
function keep(){
  try { localStorage.setItem(KEPT, JSON.stringify({moved: moved, hidden: [...hidden]})); } catch (error) {}
}

function element(tag, cls, text){
  const made = document.createElement(tag);
  if (cls) made.className = cls;
  if (text != null) made.textContent = text;
  return made;
}
function modulesOf(key){
  return key.startsWith(UNIT) ? DATA.units[key.slice(UNIT.length)].rows.flat() : [key];
}
function shownName(id){
  return id.replaceAll("/", ".").replace(/\.__init__$/, "");
}
function gone(id){
  return hidden.has(id) || hidden.has(UNIT + DATA.modules[id].unit);
}

/* A press that moves is a drag; one that does not is a choice. */
function grip(handle, key){
  handle.addEventListener("pointerdown", event => {
    if (event.button) return;
    const from = [event.clientX, event.clientY], start = moved[key] || [0, 0];
    let dragged = false;
    handle.setPointerCapture(event.pointerId);
    const move = now => {
      const dx = now.clientX - from[0], dy = now.clientY - from[1];
      if (!dragged && Math.hypot(dx, dy) < 4) return;
      dragged = true;
      moved[key] = [start[0] + dx, start[1] + dy];
      arrange();
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      if (dragged) keep(); else pin(key);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  });
  handle.addEventListener("click", event => event.stopPropagation());
  handle.addEventListener("mouseenter", () => pinned || choose(key));
  handle.addEventListener("mouseleave", () => pinned || choose(null));
}

for (const row of DATA.rows){
  const line = element("div", "row");
  for (const name of row){
    const unit = DATA.units[name];
    const box = element("div", "unit" + (unit.package ? " package" : ""));
    if (unit.package){
      const title = element("div", "title", name + "/");
      things[UNIT + name] = box;
      grip(title, UNIT + name);
      box.append(title);
    }
    for (const inner of unit.rows){
      const holder = element("div", "inner");
      for (const id of inner){
        const module = DATA.modules[id];
        const pill = element("div", "module" + (module.unused ? " unused" : ""), module.label);
        pill.append(element("small", "", module.lines));
        pills[id] = things[id] = pill;
        grip(pill, id);
        holder.append(pill);
      }
      box.append(holder);
    }
    line.append(box);
  }
  graph.append(line);
}

const paths = DATA.edges.map(edge => {
  const path = document.createElementNS(NS, "path");
  path.setAttribute("class", [edge.late ? "late" : "", edge.circle ? "circle" : ""].join(" ").trim());
  path.setAttribute("marker-end", "url(#head)");
  svg.append(path);
  return path;
});
svg.insertAdjacentHTML("afterbegin",
  '<defs><marker id="head" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">' +
  '<path d="M0 0L8 4L0 8z" style="fill:context-stroke;stroke:none;opacity:1"/></marker></defs>');

function arrange(){
  for (const [key, thing] of Object.entries(things)){
    const at = moved[key];
    thing.style.transform = at ? "translate(" + at[0] + "px," + at[1] + "px)" : "";
    thing.classList.toggle("hidden", hidden.has(key));
  }
  draw();
}

function draw(){
  const origin = graph.getBoundingClientRect();
  const box = id => {
    const r = pills[id].getBoundingClientRect();
    return {left: r.left - origin.left, right: r.right - origin.left, top: r.top - origin.top, bottom: r.bottom - origin.top,
            x: (r.left + r.right) / 2 - origin.left, y: (r.top + r.bottom) / 2 - origin.top};
  };
  DATA.edges.forEach((edge, index) => {
    paths[index].classList.toggle("hidden", gone(edge.from) || gone(edge.to));
    const a = box(edge.from), b = box(edge.to);
    let d;
    if (b.top >= a.bottom - 1){
      const bend = Math.max(18, (b.top - a.bottom) / 2);
      d = "M" + a.x + " " + a.bottom + "C" + a.x + " " + (a.bottom + bend) + " " + b.x + " " + (b.top - bend) + " " + b.x + " " + b.top;
    } else if (b.bottom <= a.top + 1){
      const bend = Math.max(18, (a.top - b.bottom) / 2);
      d = "M" + a.x + " " + a.top + "C" + a.x + " " + (a.top - bend) + " " + b.x + " " + (b.bottom + bend) + " " + b.x + " " + b.bottom;
    } else {
      // Side by side: an arc under the two.
      const from = b.x > a.x ? a.right : a.left, to = b.x > a.x ? b.left : b.right;
      const sag = Math.min(40, Math.abs(to - from) / 3 + 10);
      d = "M" + from + " " + a.y + "C" + from + " " + (a.y + sag) + " " + to + " " + (b.y + sag) + " " + to + " " + b.y;
    }
    paths[index].setAttribute("d", d);
  });
}

/* Lights up a module or a package and its arrows. Returns what it imports and
   what imports it, each with whether every such import is late. */
function choose(key){
  graph.classList.toggle("chosen", !!key);
  for (const pill of Object.values(pills)) pill.classList.remove("self", "imports", "importer");
  paths.forEach(path => path.classList.remove("out", "in", "within"));
  const imports = new Map(), importers = new Map();
  if (!key) return {imports, importers};
  const chosen = new Set(modulesOf(key));
  DATA.edges.forEach((edge, index) => {
    const from = chosen.has(edge.from), to = chosen.has(edge.to);
    if (from && to) paths[index].classList.add("within");
    else if (from){ paths[index].classList.add("out"); imports.set(edge.to, edge.late && imports.get(edge.to) !== false); }
    else if (to){ paths[index].classList.add("in"); importers.set(edge.from, edge.late && importers.get(edge.from) !== false); }
  });
  for (const id of chosen) pills[id].classList.add("self");
  for (const id of imports.keys()) pills[id].classList.add("imports");
  for (const id of importers.keys()) pills[id].classList.add("importer");
  return {imports, importers};
}

function pin(key){
  pinned = key;
  tell(key, choose(key));
}

function button(text, act){
  const made = element("button", "", text);
  made.addEventListener("click", act);
  return made;
}
function links(title, ids, act){
  if (!ids.size) return;
  side.append(element("h3", "", title + " (" + ids.size + ")"));
  for (const id of [...ids.keys()].sort()){
    const link = element("a", ids.get(id) ? "late" : "", (id.startsWith(UNIT) ? id.slice(UNIT.length) + "/" : shownName(id)) + (ids.get(id) ? "  (late)" : ""));
    link.addEventListener("click", () => act(id));
    side.append(link);
  }
}

/* The side panel: the chosen module or package, then what is hidden. */
function tell(key, ties){
  side.replaceChildren();
  if (key){
    const ids = modulesOf(key);
    const unit = key.startsWith(UNIT) ? DATA.units[key.slice(UNIT.length)] : null;
    const own = unit || DATA.modules[key];
    const lines = ids.reduce((sum, id) => sum + DATA.modules[id].lines, 0);
    side.append(element("h2", "", unit ? key.slice(UNIT.length) + "/" : shownName(key)));
    side.append(element("div", "facts", (unit ? ids.length + " modules, " : "") + lines + " lines" +
      (!unit && own.unused ? ". Nothing in the package imports it." : "")));
    side.append(element("div", own.doc ? "doc" : "doc none", own.doc || "No docstring."));
    side.append(button("Hide", () => { hidden.add(key); keep(); arrange(); pin(null); }));
    if (moved[key]) side.append(button("Put back", () => { delete moved[key]; keep(); arrange(); pin(key); }));
    links("Imports", ties.imports, pin);
    links("Imported by", ties.importers, pin);
  } else {
    side.append(element("div", "hint", "Click a module or the title of a package to read about it and keep its arrows lit. " +
      "Drag either to move it. What is moved and hidden is remembered when the page is made again."));
  }
  side.append(element("hr"));
  if (hidden.size){
    links("Hidden", new Map([...hidden].map(key => [key, false])), key => { hidden.delete(key); keep(); arrange(); pin(key); });
    side.append(element("h3", "", ""));
    side.append(button("Show all", () => { hidden.clear(); keep(); arrange(); pin(pinned); }));
  } else side.append(element("h3", "", ""));
  if (Object.keys(moved).length)
    side.append(button("Put everything back", () => { for (const key of Object.keys(moved)) delete moved[key]; keep(); arrange(); pin(pinned); }));
}

side.addEventListener("click", event => event.stopPropagation());
document.addEventListener("click", () => pin(null));
document.addEventListener("keydown", event => { if (event.key === "Escape") pin(null); });
document.getElementById("late").addEventListener("change", event => graph.classList.toggle("early", !event.target.checked));
addEventListener("resize", draw);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw);
arrange();
// An address that ends in #session opens with that module chosen.
const asked = decodeURIComponent(location.hash.slice(1)).replaceAll(".", "/");
pin(pills[asked] ? asked : null);
</script>
</html>
"""


def page(data: dict) -> str:
    # "</" would end the script the data is written into.
    written = json.dumps(data, ensure_ascii=True).replace("</", "<\\/")
    return PAGE.replace("__DATA__", written).replace("__NAME__", data["name"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=Path(tempfile.gettempdir()) / f"{NAME}-modules.html")
    parser.add_argument("--no-open", action="store_true", help="only write the page")
    arguments = parser.parse_args(argv)
    data = graph()
    arguments.output.write_text(page(data), encoding="utf-8")
    print(f"{len(data['modules'])} modules, {len(data['edges'])} imports: {arguments.output}")
    if not arguments.no_open:
        webbrowser.open(arguments.output.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
