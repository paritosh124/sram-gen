"""A maze router on a grid with two layers: the wires of layer 0 run along x, those of layer 1 along y.

Every net takes the cheapest way. Nodes that several nets want get more expensive from round to round until each net has
found a way of its own.
"""
from collections import Counter
from heapq import heappop, heappush

VIA = 3  # cost of a change of layer, in steps


def route(terminals: dict, blocked: set, size: tuple, rounds: int = 80) -> dict:
    """`terminals` maps each net to its places, each a list of nodes (layer, x, y) that are joined already. No net may use a
    node in `blocked`. Returns the nodes that join the places of each net."""
    owner = {}
    for net, groups in terminals.items():
        for node in (n for group in groups for n in group):
            if owner.setdefault(node, net) != net:
                raise ValueError(f"{owner[node]} and {net} both have a terminal at {node}")
    use, history, paths = Counter(), Counter(), {}

    def extent(net):
        nodes = [n for group in terminals[net] for n in group]
        return sum(max(n[k] for n in nodes) - min(n[k] for n in nodes) for k in (1, 2))

    order = sorted(terminals, key=extent)
    for turn in range(rounds):
        for net in order:
            if turn and all(use[node] < 2 for node in paths[net]):
                continue
            use.subtract(paths.get(net, ()))

            def price(node):
                if node in blocked or owner.get(node, net) != net:
                    return None
                return 1 + history[node] + use[node] * (1 + turn)

            paths[net] = _tree(net, terminals[net], price, size)
            use.update(paths[net])
        crowded = [node for node, count in use.items() if count > 1]
        if not crowded:
            return paths
        for node in crowded:
            history[node] += 1
    nets = sorted(net for net, path in paths.items() if any(use[node] > 1 for node in path))
    raise ValueError(f"no room for all of {', '.join(nets)}")


def _tree(net: str, groups: list, price, size: tuple) -> set:
    """Join the groups one after the other, each time the one that is cheapest to reach."""
    tree, waiting = set(groups[0]), [set(group) for group in groups[1:]]
    while waiting:
        goals = set().union(*waiting)
        box = [(min(n[k] for n in goals), max(n[k] for n in goals)) for k in (1, 2)]

        def left(node):
            """At least this many steps remain."""
            return sum(max(low - at, 0, at - high) for (low, high), at in zip(box, node[1:]))

        cost, came, queue = dict.fromkeys(tree, 0), {}, [(left(node), node) for node in tree]
        queue.sort()
        found = None
        while queue:
            total, node = heappop(queue)
            if node in goals:
                found = node
                break
            if total > cost[node] + left(node) + 1e-9:
                continue  # reached on a cheaper way in the meantime
            layer, x, y = node
            for d in (1, -1):
                following = (0, x + d, y) if layer == 0 else (1, x, y + d)
                if 0 <= following[1] < size[0] and 0 <= following[2] < size[1]:
                    _visit(node, following, 0, price, cost, came, queue, left)
            _visit(node, (1 - layer, x, y), VIA, price, cost, came, queue, left)
        if found is None:
            raise ValueError(f"no way for {net}")
        joined = next(group for group in waiting if found in group)
        waiting.remove(joined)
        tree |= joined
        while found is not None:
            tree.add(found)
            found = came.get(found)
    return tree


def _visit(node, following, extra, price, cost, came, queue, left) -> None:
    step = price(following)
    if step is None:
        return
    total = cost[node] + step + extra
    if total < cost.get(following, float("inf")):
        cost[following], came[following] = total, node
        heappush(queue, (total + left(following), following))
