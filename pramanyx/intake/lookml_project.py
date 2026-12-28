"""Resolve an uploaded LookML revision independently for each model."""
import hashlib
import json
import posixpath
import re

from pramanyx.intake.bi_models import lookml_blocks, lookml_value, map_parsed_lookml, merge_model_sections
from pramanyx.semantic.metric_catalogue import normalize_name


def _order(files, model):
    visited, order = set(), []

    def visit(path):
        if path in visited:
            return
        visited.add(path)
        for key, _, value in files[path]:
            if key != "include":
                continue
            if value.endswith((".dashboard", ".dashboard.lkml")):
                continue
            # A leading slash resolves within the including file's project.
            importing = path.startswith("imported_projects/")
            root = "/".join(path.split("/")[:2]) + "/" if importing else ""
            if value.startswith("//"):
                project, _, local = value[2:].partition("/")
                if not re.fullmatch(r"[\w-]+", project):
                    raise ValueError("unresolved project")
                root, pattern = f"imported_projects/{project}/", local
            else:
                pattern = posixpath.join(posixpath.dirname(path[len(root):]), value).lstrip("/")
            pattern = posixpath.normpath(pattern)
            if pattern.startswith("../"):
                raise ValueError("include outside the project")
            if pattern.endswith((".view", ".explore", ".model")):
                pattern += ".lkml"
            regex = re.escape(root + pattern).replace(r"\*\*/", "(?:[^/]+/)*").replace(r"\*", "[^/]*")
            hits = sorted(f for f in files if not f.endswith(".dashboard.lkml")
                          and (root or not f.startswith("imported_projects/")) and re.fullmatch(regex, f))
            if not hits:
                raise ValueError(f"unresolved include {value}")
            for hit in hits:
                visit(hit)
        order.append(path)

    visit(model)
    return order


def _overlay(base, patch):
    result = {(k, n): v for k, n, v in base}
    for k, n, v in patch:
        if k in ("include", "extends"):
            continue
        old = result.get((k, n))
        if old and k in ("dimension", "measure", "dimension_group"):
            v = _overlay(old, v)
        elif old and k == "filters":
            v = old + v
        result[k, n] = v
    return [(k, n, v) for (k, n), v in result.items()]


def _views(parsed, constants):
    bases, changes, resolved = {}, {}, {}
    for _, name, body in lookml_blocks(parsed, "view"):
        if name.startswith("+"):
            changes.setdefault(name[1:], []).append(body)
        elif name in bases:
            raise ValueError(f"duplicate view {name}")
        else:
            bases[name] = body
    if set(changes) - set(bases):
        raise ValueError("refinement without a base")

    def build(name, trail=()):
        if name in resolved:
            return resolved[name]
        if name in trail or name not in bases:
            raise ValueError(f"missing or cyclic parent {name}")
        blocks = [bases[name], *changes.get(name, [])]
        body = []
        for block in blocks:
            for parent in lookml_value(block, "extends", []) or []:
                body = _overlay(body, build(parent, (*trail, name)))
        for block in blocks:
            if lookml_value(body, "final") == "yes":
                raise ValueError(f"{name} is final")
            body = _overlay(body, block)
        table = lookml_value(body, "sql_table_name")
        if table:
            table = re.sub(r"@\{(\w+)\}", lambda m: constants.get(m[1], m[0]), table).strip(" \x60")
            if not re.fullmatch(r"(?:[\w-]+\.)?\w+(?:\.\w+)?", table):
                raise ValueError(f"{name} has an unresolved table or constant")
            body = _overlay(body, [("sql_table_name", None, table)])
        resolved[name] = body
        return body

    for name in bases:
        build(name)
    return resolved


def _column(body, field):
    dims = {n: b for _, n, b in lookml_blocks(body, "dimension")}
    if field not in dims or lookml_value(dims[field], "required_access_grants") is not None:
        return None
    sql = lookml_value(dims[field], "sql", "$" + "{TABLE}." + field)
    col = re.fullmatch(r"\$\{TABLE\}\.(\w+)", sql.strip())
    return col[1] if col else None


def _reviewed(graph, views, explore, base, alias, join):
    on = lookml_value(join, "sql_on", "")
    pair = re.fullmatch(r"\$\{(\w+)\.(\w+)\}\s*=\s*\$\{(\w+)\.(\w+)\}", on.strip())
    if graph is None or not pair or {pair[1], pair[3]} != {explore, alias}:
        return None
    keys = []
    for name, field in [(pair[1], pair[2]), (pair[3], pair[4])]:
        target = base if name == explore else lookml_value(join, "from", alias)
        body = views.get(target, [])
        col = _column(body, field)
        if not col:
            return None
        keys.append((lookml_value(body, "sql_table_name", "").lower(), col.lower()))
    matches = [r.id for r in graph.relationships.values() if r.measured_cardinality
               and r.join_confidence in ("declared", "verified") and
               set(keys) == {(r.from_table.lower(), r.from_col.lower()), (r.to_table.lower(), r.to_col.lower())}]
    return matches[0] if len(matches) == 1 else None


def _predicate(view, name, body, scope):
    unsupported = {k for k, _, _ in scope} - {"from", "view_name", "label", "description", "join", "sql_always_where"}
    if unsupported or any(k in ("required_access_grants", "access_filter") for k, _, _ in body):
        raise ValueError("unresolved Explore scope or access conditions")
    raw = lookml_value(scope, "sql_always_where")
    if raw is None:
        return ""
    m = re.fullmatch(r"\$\{(\w+)\.(\w+)\}\s*=\s*'([a-zA-Z0-9 _.:-]+)'", raw.strip())
    col = _column(body, m[2]) if m and m[1] in (view, name) else None
    if not col or lookml_blocks(scope, "join") or sum(k == "sql_always_where" for k, _, _ in scope) != 1:
        raise ValueError("unsupported Explore predicate")
    return f"{view}.{col} = '{m[3]}'"


def resolve_project(files, graph=None):
    models = sorted(f for f in files if not f.startswith("imported_projects/") and f.endswith(".model.lkml"))
    revision = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    constants = {n: lookml_value(b, "value", "") for _, n, b in lookml_blocks(files.get("manifest.lkml", []), "constant")}
    sections, notes, proposed = {}, [], set()
    for path in models:
        model = posixpath.basename(path).removesuffix(".model.lkml")
        try:
            order = _order(files, path)
            parsed = [v for filename in order for v in files[filename]]
            views = _views(parsed, constants)
        except (ValueError, RecursionError) as exc:
            notes.append(f"{model} held for review. {exc}")
            continue
        declarations = lookml_blocks(parsed, "explore")
        base = {name: b for _, name, b in declarations if not name.startswith("+")}
        if (len(base) != sum(not n.startswith("+") for _, n, _ in declarations)
                or any(n[1:] not in base or any(k not in ("label", "description") for k, _, _ in b)
                       for _, n, b in declarations if n.startswith("+"))):
            notes.append(f"{model} held for unresolved Explore refinements")
            continue
        explores = [("explore", n, b) for n, b in base.items()]
        for view, body in views.items():
            contexts = [(n, b) for _, n, b in explores if (lookml_value(b, "from") or lookml_value(b, "view_name") or n) == view]
            for name, scope in contexts or [("", [])]:
                try:
                    condition = _predicate(view, name, body, scope)
                    mapped = []
                    for _, alias, join in lookml_blocks(scope, "join"):
                        edge = _reviewed(graph, views, name, view, alias, join)
                        if edge:
                            mapped.append(edge)
                        else:
                            notes.append(f"{model}.{name} join {alias} needs a reviewed relationship")
                    if lookml_value(body, "extension") == "required":
                        continue
                    got, said = map_parsed_lookml([("view", view, body)], {})
                    notes.extend(f"{model}.{view} {s}" for s in said)
                    for m in got.get("metrics", []):
                        prefix = (model + "_" if len(models) > 1 else "") + (name + "_" if len(contexts) > 1 else "")
                        original = m["name"]
                        m["name"] = normalize_name(prefix + original)
                        if m["name"] in proposed:
                            raise ValueError("colliding scoped metric names")
                        proposed.add(m["name"])
                        m["sql"] = m["sql"].replace(f" AS {original} FROM ", f" AS {m['name']} FROM ", 1)
                        table = lookml_value(body, "sql_table_name", "")
                        if "-" in table:
                            quoted = chr(96) + table + chr(96)
                            m["sql"] = m["sql"].replace(f" FROM {table} AS ", f" FROM {quoted} AS ", 1)
                        if condition:
                            m["sql"] += (" AND " if " WHERE " in m["sql"] else " WHERE ") + condition
                        kind = f"Explore {name}" if condition else f"view {view} only"
                        if len(models) > 1:
                            m["label"] = f"{model} · {m['label']}"
                        m["caveats"] = f"LookML model {model}, {kind}. Review before approval. Project revision {revision}."
                        m["lookml_scope"] = {"model": model, "view": view, "explore": name if condition else None,
                                             "revision": revision, "files": order, "relationships": mapped}
                    merge_model_sections(sections, got)
                except ValueError as exc:
                    notes.append(f"{model}.{name or view} held for review. {exc}")
        joins, _ = map_parsed_lookml(explores, {})
        merge_model_sections(sections, joins)
    return sections, notes
