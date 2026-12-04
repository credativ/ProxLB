"""
Unit tests for validate_balance_improvement in class Calculations.

Reproduces the real-world scenario where balancing kept migrating the same
guests back and forth between runs. relocate_guests moved a guest onto the most
free node without checking whether that node ends up fuller than the source node
was before the move. The only guard, "the source node is no longer the most
loaded node", is evaluated after the move has been applied to the simulated
state, so it cannot prevent the move that caused the imbalance.

With guests that are large relative to the node capacity this produces a stable
oscillation: every run hands the peak load to another node and the next run
hands it back. Each run reports success, real migrations are executed, and the
cluster ends up worse than before the first run.

After the fix a purely balanciness driven move is only applied when the highest
load of the two involved nodes after the move is lower than the load of the
source node before it. The source node is the most loaded node of the cluster at
that point, so the peak load strictly decreases with every accepted move and the
sequence cannot cycle. Moves that repair a constraint (pinning, anti-affinity,
maintenance) are exempt from the check.
"""

__author__ = "Peter Dreuw <peter.dreuw@credativ.de>"
__copyright__ = "Copyright (C) 2026 Peter Dreuw for credativ GmbH"
__license__ = "GPL-3.0"


from typing import Optional

from proxlb.models.calculations import Calculations
from proxlb.utils.config_parser import Config
from proxlb.utils.proxlb_data import ProxLbData

GB = 1024 ** 3
BalancingResource = Config.Balancing.Resource
BalancingMode = Config.Balancing.Mode


def _node_metric(total_gb: float, used_gb: float) -> ProxLbData.Node.Metric:
    total = int(total_gb * GB)
    used = used_gb * GB
    free = total - used
    return ProxLbData.Node.Metric(
        total=total,
        assigned=int(used),
        used=used,
        free=free,
        assigned_percent=(used / total) * 100,
        free_percent=(free / total) * 100,
        used_percent=(used / total) * 100,
        pressure_some_percent=0.0,
        pressure_full_percent=0.0,
        pressure_some_spikes_percent=0.0,
        pressure_full_spikes_percent=0.0,
        pressure_hot=False,
    )


def _node(name: str, total_gb: float, used_gb: float) -> ProxLbData.Node:
    return ProxLbData.Node(
        name=name,
        pve_version="9",
        maintenance=False,
        pressure_hot=False,
        cpu=_node_metric(4, 1),
        memory=_node_metric(total_gb, used_gb),
        disk=_node_metric(100, 10),
    )


def _guest_metric(total_gb: float, used_gb: Optional[float] = None) -> ProxLbData.Guest.Metric:
    used = (total_gb if used_gb is None else used_gb) * GB
    return ProxLbData.Guest.Metric(
        total=int(total_gb * GB),
        used=used,
        pressure_some_percent=0.0,
        pressure_full_percent=0.0,
        pressure_some_spikes_percent=0.0,
        pressure_full_spikes_percent=0.0,
        pressure_hot=False,
    )


def _guest(
    name: str,
    node: str,
    memory_gb: float,
    guest_id: int,
    node_relationships: Optional[list[str]] = None,
) -> ProxLbData.Guest:
    return ProxLbData.Guest(
        name=name,
        id=guest_id,
        node_current=node,
        node_target=node,
        processed=False,
        pressure_hot=False,
        tags=[],
        pools=[],
        ha_rules=[],
        affinity_groups=[name],
        anti_affinity_groups=[],
        ignore=False,
        node_relationships=node_relationships or [],
        node_relationships_strict=bool(node_relationships),
        type=Config.GuestType.Vm,
        cpu=_guest_metric(1, 0.1),
        memory=_guest_metric(memory_gb),
        disk=_guest_metric(1, 0.5),
    )


def _affinity_group(guest_name: str, memory_gb: float) -> ProxLbData.Groups.Affinity:
    used = memory_gb * GB
    return ProxLbData.Groups.Affinity(
        counter=1,
        guests=[guest_name],
        cpu=ProxLbData.Groups.Affinity.Metric(total=1, used=0.1),
        disk=ProxLbData.Groups.Affinity.Metric(total=int(GB), used=int(0.5 * GB)),
        memory=ProxLbData.Groups.Affinity.Metric(total=int(used), used=used),
    )


def _data(
    nodes: dict[str, ProxLbData.Node],
    guests: dict[str, ProxLbData.Guest],
    balanciness: int = 5,
    mode: Config.Balancing.Mode = BalancingMode.Used,
) -> ProxLbData:
    affinity = {
        name: _affinity_group(name, guest.memory.used / GB)
        for name, guest in guests.items()
    }
    return ProxLbData(
        guests=guests,
        ha_rules={},
        nodes=nodes,
        pools={},
        groups=ProxLbData.Groups(affinity=affinity),
        meta=ProxLbData.Meta(
            proxmox_api=Config.ProxmoxAPI(hosts=[], user=""),
            cluster_non_pve9=False,
            balancing=ProxLbData.Meta.Balancing(
                method=BalancingResource.Memory,
                mode=mode,
                balanciness=balanciness,
                enable=True,
                balance=True,
                balance_types=[Config.GuestType.Vm],
                balance_larger_guests_first=False,
            ),
        ),
    )


# --- the unit itself ------------------------------------------------------


def test_improving_move_is_accepted() -> None:
    """
    Moving a 2 GiB guest from a node at 90% onto a node at 5% leaves both nodes
    below the 90% the source node had, so the move is an improvement.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=9.0),
        "pve2": _node("pve2", total_gb=10, used_gb=0.5),
    }
    guests = {"guest-01": _guest("guest-01", "pve1", memory_gb=2.0, guest_id=101)}
    data = _data(nodes, guests)
    data.meta.balancing.balance_next_node = "pve2"

    assert Calculations.validate_balance_improvement(data, "guest-01") is True


def test_worsening_move_is_rejected() -> None:
    """
    Moving a 6 GiB guest from a node at 70% onto a node at 20% pushes the target
    to 80%, above the 70% the source node had. The peak load of the cluster would
    grow, so the move must be rejected.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=7.0),
        "pve2": _node("pve2", total_gb=10, used_gb=2.0),
    }
    guests = {"guest-01": _guest("guest-01", "pve1", memory_gb=6.0, guest_id=101)}
    data = _data(nodes, guests)
    data.meta.balancing.balance_next_node = "pve2"

    assert Calculations.validate_balance_improvement(data, "guest-01") is False


def test_psi_mode_is_not_evaluated() -> None:
    """
    Pressure is not an additive resource, so a move cannot be simulated in psi
    mode and the check has to pass.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=7.0),
        "pve2": _node("pve2", total_gb=10, used_gb=2.0),
    }
    guests = {"guest-01": _guest("guest-01", "pve1", memory_gb=6.0, guest_id=101)}
    data = _data(nodes, guests, mode=BalancingMode.Psi)
    data.meta.balancing.balance_next_node = "pve2"

    assert Calculations.validate_balance_improvement(data, "guest-01") is True


# --- integration with relocate_guests -------------------------------------


def test_beneficial_relocation_still_happens() -> None:
    """
    The check must not stop ProxLB from balancing. A guest that improves the
    distribution is still relocated.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=9.0),
        "pve2": _node("pve2", total_gb=10, used_gb=0.5),
    }
    guests = {"guest-01": _guest("guest-01", "pve1", memory_gb=2.0, guest_id=101)}
    data = _data(nodes, guests)

    Calculations.get_most_free_node(data)
    Calculations.relocate_guests(data)

    assert data.guests["guest-01"].node_target == "pve2"


def test_worsening_relocation_is_not_planned() -> None:
    """
    The single guest on the most loaded node would turn the target into the new
    peak. No migration must be planned.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=7.0),
        "pve2": _node("pve2", total_gb=10, used_gb=2.0),
    }
    guests = {"guest-01": _guest("guest-01", "pve1", memory_gb=6.0, guest_id=101)}
    data = _data(nodes, guests, balanciness=1)

    Calculations.get_most_free_node(data)
    Calculations.relocate_guests(data)

    assert data.guests["guest-01"].node_target == "pve1", (
        "Expected no migration, got "
        f"{data.guests['guest-01'].node_current} -> {data.guests['guest-01'].node_target}."
    )


def test_pinned_guest_is_relocated_despite_worse_balance() -> None:
    """
    A pin is a constraint, not a balancing decision. The guest has to follow it
    even when the resulting distribution is worse.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=10, used_gb=7.0),
        "pve2": _node("pve2", total_gb=10, used_gb=2.0),
    }
    guests = {
        "guest-01": _guest(
            "guest-01", "pve1", memory_gb=6.0, guest_id=101, node_relationships=["pve2"]
        )
    }
    data = _data(nodes, guests, balanciness=1)

    Calculations.get_most_free_node(data)
    Calculations.relocate_guests(data)

    assert data.guests["guest-01"].node_target == "pve2", (
        "A pinned guest must be relocated regardless of the balance improvement check."
    )


# --- the actual regression: no oscillation over several runs --------------


def _oscillation_cluster() -> tuple[dict[str, float], dict[str, float], dict[str, str]]:
    """
    Three nodes of 15.37 GiB with three guests that are large relative to the
    node capacity. Replaying this through relocate_guests on the unfixed code
    alternates between two states forever.
    """
    total = 15.37
    base = {"pve1": 2.12, "pve2": 1.81, "pve3": 1.92}
    sizes = {"guest-a": 3.96, "guest-b": 1.61, "guest-c": 2.04}
    placement = {"guest-a": "pve1", "guest-b": "pve3", "guest-c": "pve2"}
    return {"total": total, **base}, sizes, placement


def _run_once(
    node_totals: dict[str, float],
    sizes: dict[str, float],
    placement: dict[str, str],
) -> tuple[dict[str, str], float]:
    """Plans one ProxLB run and returns the resulting placement and the spread before it."""
    total = node_totals["total"]
    used = {name: value for name, value in node_totals.items() if name != "total"}
    for guest, node in placement.items():
        used[node] += sizes[guest]

    nodes = {name: _node(name, total_gb=total, used_gb=value) for name, value in used.items()}
    guests = {
        guest: _guest(guest, node, memory_gb=sizes[guest], guest_id=100 + index)
        for index, (guest, node) in enumerate(placement.items())
    }
    data = _data(nodes, guests, balanciness=5)

    spread_before = (max(used.values()) - min(used.values())) / total * 100

    Calculations.get_most_free_node(data)
    Calculations.get_balanciness(data)
    Calculations.relocate_guests(data)

    return {name: guest.node_target for name, guest in data.guests.items()}, spread_before


def test_relocation_converges_instead_of_oscillating() -> None:
    """
    Replays the cluster through relocate_guests, feeding each run's plan back in
    as the next run's starting state. Before the fix this alternates between a
    spread of 34.9 and 37.5 points forever, two migrations per run. After the fix
    the sequence has to reach a state in which no further migration is planned,
    and the spread must never grow from one run to the next.
    """
    node_totals, sizes, placement = _oscillation_cluster()
    spreads: list[float] = []

    for run in range(1, 11):
        new_placement, spread_before = _run_once(node_totals, sizes, placement)
        spreads.append(spread_before)
        moved = {
            guest: (placement[guest], new_placement[guest])
            for guest in placement
            if placement[guest] != new_placement[guest]
        }
        placement = new_placement

        if not moved:
            break
    else:
        raise AssertionError(
            f"Still planning migrations after 10 runs, spreads seen: "
            f"{[round(value, 1) for value in spreads]}"
        )

    assert spreads == sorted(spreads, reverse=True), (
        f"The spread grew between runs instead of shrinking: "
        f"{[round(value, 1) for value in spreads]}"
    )
    assert run <= 5, f"Expected convergence within a few runs, needed {run}."


def test_multiple_improving_moves_are_still_planned() -> None:
    """
    Guards against the check being too strict. A node at 60% with four equally
    sized guests and two nodes at 10% has to be drained step by step: three
    moves lower the peak (60% -> 50% -> 40% -> 30%), the fourth would only swap
    the peak between two nodes at 30% and is therefore not planned.
    """
    nodes = {
        "pve1": _node("pve1", total_gb=100, used_gb=60),
        "pve2": _node("pve2", total_gb=100, used_gb=10),
        "pve3": _node("pve3", total_gb=100, used_gb=10),
    }
    guests = {
        f"guest-{index}": _guest(f"guest-{index}", "pve1", memory_gb=10, guest_id=100 + index)
        for index in range(1, 5)
    }
    data = _data(nodes, guests, balanciness=5)

    Calculations.get_most_free_node(data)
    Calculations.relocate_guests(data)

    moved = [name for name, guest in data.guests.items() if guest.node_target != guest.node_current]
    assert len(moved) == 3, f"Expected three migrations, got {len(moved)}: {moved}"

    percents = [node.memory.used_percent for node in data.nodes.values()]
    assert max(percents) - min(percents) == 10, (
        f"Expected a spread of 10 points after balancing, got {max(percents) - min(percents)}."
    )
