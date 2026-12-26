import pytest

from sramgen.route import route


def connected(path, groups) -> bool:
    """All groups hang together over neighbouring nodes of the path."""
    nodes = path | {node for group in groups for node in group}
    seen, queue = set(), [next(iter(groups[0]))]
    while queue:
        node = queue.pop()
        if node in seen:
            continue
        seen.add(node)
        layer, x, y = node
        near = [(1 - layer, x, y), *(((0, x + d, y) if layer == 0 else (1, x, y + d)) for d in (1, -1))]
        # Terminals of one group are joined outside the router
        near += [other for group in groups if node in group for other in group]
        queue += [n for n in near if n in nodes]
    return seen == nodes


def check(terminals, blocked, size):
    paths = route(terminals, blocked, size)
    used = {}
    for net, path in paths.items():
        assert connected(path, terminals[net]), net
        for node in path | {n for group in terminals[net] for n in group}:
            assert used.setdefault(node, net) == net, f"{node} is on {used[node]} and {net}"
            assert node not in blocked
            assert 0 <= node[1] < size[0] and 0 <= node[2] < size[1]
    return paths


def test_two_nets_cross():
    check({"a": [[(0, 0, 3)], [(0, 6, 3)]], "b": [[(0, 3, 0)], [(0, 3, 6)]]}, set(), (7, 7))


def test_a_net_joins_more_than_two_places():
    check({"a": [[(0, 0, 0), (0, 1, 0)], [(0, 9, 9)], [(1, 9, 0)], [(0, 0, 9)]]}, set(), (10, 10))


def test_nets_that_want_the_same_way_make_room():
    """Only two of the rows are open in the middle, and the first net has the shorter way through both."""
    wall = {(layer, 5, y) for layer in (0, 1) for y in range(10) if y not in (4, 5)}
    check({"a": [[(0, 0, 4)], [(0, 9, 5)]], "b": [[(0, 0, 5)], [(0, 9, 4)]]}, wall, (10, 10))


def test_a_net_goes_around_an_obstacle():
    wall = {(layer, 5, y) for layer in (0, 1) for y in range(9)}
    path = check({"a": [[(0, 0, 0)], [(0, 9, 0)]]}, wall, (10, 10))["a"]
    assert (0, 5, 9) in path


def test_a_net_without_a_way_is_named():
    wall = {(layer, 5, y) for layer in (0, 1) for y in range(10)}
    with pytest.raises(ValueError, match="no way for reset"):
        route({"reset": [[(0, 0, 0)], [(0, 9, 0)]]}, wall, (10, 10))


def test_too_many_nets_for_a_gap_are_named():
    wall = {(layer, 5, y) for layer in (0, 1) for y in range(10) if y != 4}
    with pytest.raises(ValueError, match="no room for all of a, b"):
        route({"a": [[(0, 0, 4)], [(0, 9, 4)]], "b": [[(0, 0, 5)], [(0, 9, 5)]]}, wall, (10, 10), rounds=10)


def test_two_nets_with_the_same_terminal_are_named():
    with pytest.raises(ValueError, match="a and b"):
        route({"a": [[(0, 0, 0)], [(0, 2, 0)]], "b": [[(0, 0, 0)], [(0, 2, 2)]]}, set(), (3, 3))
