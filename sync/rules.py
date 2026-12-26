"""Чистые правила. Отсутствие поля отличается от null, строки и массивы неделимы."""

ABSENT = object()


def same(a, b):
    """В JSON true, 1 и 1.0 имеют разные представления, в том числе в массивах."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def value(v):
    return {"present": False} if v is ABSENT else {"present": True, "value": v}


def merge(base, left, right, picks=None):
    if same(left, right):
        return left, {}
    choices = picks or {}
    if base is None or left is None or right is None:
        sides = {"left": left, "right": right}
        if choices.get("*") in sides:
            return sides[choices["*"]], {}
        return None, {"*": {k: value(v) for k, v in dict(sides, base=base).items()}}
    result, conflicts = {}, {}
    for key in sorted(base.keys() | left.keys() | right.keys()):
        old, a, b = [item.get(key, ABSENT) for item in (base, left, right)]
        if same(a, b) or same(b, old):
            chosen = a
        elif same(a, old):
            chosen = b
        elif choices.get(key) in ("left", "right"):
            chosen = a if choices[key] == "left" else b
        else:
            conflicts[key] = dict(base=value(old), left=value(a), right=value(b))
            continue
        if chosen is not ABSENT:
            result[key] = chosen
    return result, conflicts


def order(graph, roots):
    """Топологическая сортировка выбранного подграфа. Ошибки локальны для ветки."""
    ordered, errors, status = [], {}, {}

    def visit(k):
        if k not in graph:
            errors[k] = "Нет родителя или системной базы"
        elif status.get(k) == "active":
            errors[k] = "Цикл наследования"
        elif k not in status:
            status[k] = "active"
            for parent in graph[k]:
                visit(parent)
                if parent in errors:
                    errors.setdefault(k, "Зависимость недоступна")
            status[k] = "done"
            if k not in errors:
                ordered.append(k)

    for k in roots:
        visit(k)
    return ordered, errors


def frontier(graph):
    return sorted(graph.keys() - {p for parents in graph.values() for p in parents})


def ancestors(graph, start):
    todo, seen = [start], set()
    while todo:
        ref = todo.pop()
        if ref not in seen and ref in graph:
            seen.add(ref)
            todo.extend(graph[ref])
    return seen


def common_base(graph, a, b):
    common = ancestors(graph, a) & ancestors(graph, b)
    bases = frontier({k: graph[k] for k in common})
    return bases[0] if len(bases) == 1 else None
