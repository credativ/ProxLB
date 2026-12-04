"""
Unit tests for the most loaded node detection of relocate_guests in class Calculations.

Reproduces the real-world scenario where balancing in `assigned` mode proposed no
migration at all or migrations that oscillated between two nodes. The decision to
balance (get_balanciness) and the selection of the target node (get_most_free_node)
honour the configured mode, but the check whether a guest still resides on the most
loaded node always compared against the `used` metric.

Whenever the node with the highest assignment differs from the node with the highest
usage, which happens with ZFS ARC or Ceph memory on the host, with guests that use far
less than they are assigned or with guests excluded via plb_ignore_* tags, the guests
on the actually overbooked node were never considered for a migration.

Before the fix the comparison used `used_percent` regardless of the mode. After the fix
it uses the same metric as the rest of the balancing: `assigned_percent` in `assigned`
mode, `pressure_full_spikes_percent` in `psi` mode and `used_percent` in `used` mode.
"""

__author__ = "Peter Dreuw <peter.dreuw@credativ.de>"
__copyright__ = "Copyright (C) 2026 Peter Dreuw for credativ GmbH"
__license__ = "GPL-3.0"


from proxlb.models.calculations import Calculations
from proxlb.utils.config_parser import Config
from proxlb.utils.proxlb_data import ProxLbData

GB = 1024 ** 3
BalancingResource = Config.Balancing.Resource
BalancingMode = Config.Balancing.Mode


def _make_node_metric(
    total_gb: float,
    used_gb: float,
    assigned_gb: float,
    pressure_spikes: float = 0.0,
) -> ProxLbData.Node.Metric:
    total = int(total_gb * GB)
    used = used_gb * GB
    assigned = int(assigned_gb * GB)
    free = total - used
    return ProxLbData.Node.Metric(
        total=total,
        assigned=assigned,
        used=used,
        free=free,
        assigned_percent=(assigned / total) * 100,
        free_percent=(free / total) * 100,
        used_percent=(used / total) * 100,
        pressure_some_percent=0.0,
        pressure_full_percent=0.0,
        pressure_some_spikes_percent=0.0,
        pressure_full_spikes_percent=pressure_spikes,
        pressure_hot=False,
    )


def _make_node(
    name: str,
    total_gb: float,
    used_gb: float,
    assigned_gb: float,
    pressure_spikes: float = 0.0,
) -> ProxLbData.Node:
    return ProxLbData.Node(
        name=name,
        pve_version="9",
        maintenance=False,
        pressure_hot=False,
        cpu=_make_node_metric(4, 1, 1),
        memory=_make_node_metric(total_gb, used_gb, assigned_gb, pressure_spikes),
        disk=_make_node_metric(100, 10, 10),
    )


def _make_guest_metric(total_gb: float, used_gb: float) -> ProxLbData.Guest.Metric:
    return ProxLbData.Guest.Metric(
        total=int(total_gb * GB),
        used=used_gb * GB,
        pressure_some_percent=0.0,
        pressure_full_percent=0.0,
        pressure_some_spikes_percent=0.0,
        pressure_full_spikes_percent=0.0,
        pressure_hot=False,
    )


def _make_guest(
    name: str, node: str, total_gb: float, used_gb: float, guest_id: int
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
        node_relationships=[],
        node_relationships_strict=False,
        type=Config.GuestType.Vm,
        cpu=_make_guest_metric(1, 0.1),
        memory=_make_guest_metric(total_gb, used_gb),
        disk=_make_guest_metric(1, 0.5),
    )


def _make_affinity_group(
    guest_name: str, total_gb: float, used_gb: float
) -> ProxLbData.Groups.Affinity:
    return ProxLbData.Groups.Affinity(
        counter=1,
        guests=[guest_name],
        cpu=ProxLbData.Groups.Affinity.Metric(total=1, used=0.1),
        disk=ProxLbData.Groups.Affinity.Metric(total=int(GB), used=int(0.5 * GB)),
        memory=ProxLbData.Groups.Affinity.Metric(
            total=int(total_gb * GB), used=used_gb * GB
        ),
    )


def _build_diverging_metrics_scenario(mode: Config.Balancing.Mode) -> ProxLbData:
    """
    Scenario where the `used` and the `assigned` metric point to different nodes:

      node        total   used        assigned
      pve1        100 GB  50 GB (50%)  20 GB (20%)   <- highest by used
      pve2        100 GB  10 GB (10%)  60 GB (60%)   <- highest by assigned
      pve3        100 GB  10 GB (10%)  10 GB (10%)   <- most free in both metrics

    The only balanceable guest is assigned 20 GB on pve2 but uses just 2 GB of it.

    In `assigned` mode the balanciness is exceeded (60% - 10% = 50) and pve2 is the
    most loaded node, so the guest has to be relocated to pve3. Before the fix the
    source node was compared against pve1, the node with the highest usage, and the
    relocation was aborted without any migration.
    """
    nodes = {
        "pve1": _make_node("pve1", total_gb=100, used_gb=50, assigned_gb=20),
        "pve2": _make_node("pve2", total_gb=100, used_gb=10, assigned_gb=60),
        "pve3": _make_node("pve3", total_gb=100, used_gb=10, assigned_gb=10),
    }
    guests = {
        "guest-01": _make_guest(
            "guest-01", "pve2", total_gb=20, used_gb=2, guest_id=101
        ),
    }
    affinity = {"guest-01": _make_affinity_group("guest-01", total_gb=20, used_gb=2)}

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
                balanciness=5,
                enable=True,
                balance=True,
                balance_types=[Config.GuestType.Vm],
                balance_larger_guests_first=False,
            ),
        ),
    )


def test_get_most_loaded_node_in_assigned_mode() -> None:
    """
    In assigned mode the most loaded node is the one with the highest assignment,
    not the one with the highest usage.
    """
    proxlb_data = _build_diverging_metrics_scenario(BalancingMode.Assigned)

    assert Calculations.get_most_loaded_node(proxlb_data).name == "pve2"


def test_get_most_loaded_node_in_used_mode() -> None:
    """
    In used mode the most loaded node is still the one with the highest usage.
    """
    proxlb_data = _build_diverging_metrics_scenario(BalancingMode.Used)

    assert Calculations.get_most_loaded_node(proxlb_data).name == "pve1"


def test_get_most_loaded_node_in_psi_mode() -> None:
    """
    In psi mode the most loaded node is the one with the highest full pressure spikes,
    independent of its usage and its assignment.
    """
    proxlb_data = _build_diverging_metrics_scenario(BalancingMode.Psi)
    proxlb_data.nodes["pve3"].memory.pressure_full_spikes_percent = 42.0

    assert Calculations.get_most_loaded_node(proxlb_data).name == "pve3"


def test_assigned_mode_relocates_guest_from_most_assigned_node() -> None:
    """
    The guest on the node with the highest assignment has to be relocated to the
    node with the lowest assignment. Before the fix relocate_guests compared the
    source node against the node with the highest usage and stopped immediately.
    """
    proxlb_data = _build_diverging_metrics_scenario(BalancingMode.Assigned)

    Calculations.get_balanciness(proxlb_data)
    assert proxlb_data.meta.balancing.balance is True, (
        "Balancing should be required: assigned spread is 50 points at balanciness 5."
    )

    Calculations.get_most_free_node(proxlb_data)
    assert proxlb_data.meta.balancing.balance_next_node == "pve3"

    Calculations.relocate_guests(proxlb_data)

    assert proxlb_data.guests["guest-01"].node_target == "pve3", (
        "Expected guest-01 to be relocated from pve2 to pve3, got "
        f"{proxlb_data.guests['guest-01'].node_target}."
    )


def test_used_mode_is_unaffected_by_the_fix() -> None:
    """
    In used mode pve1 is the most loaded node. The only balanceable guest resides on
    pve2, so no relocation must happen. This guards the behaviour that was correct
    before the fix.
    """
    proxlb_data = _build_diverging_metrics_scenario(BalancingMode.Used)

    Calculations.get_balanciness(proxlb_data)
    Calculations.get_most_free_node(proxlb_data)
    Calculations.relocate_guests(proxlb_data)

    assert proxlb_data.guests["guest-01"].node_target == "pve2", (
        "Expected guest-01 to stay on pve2 in used mode, got "
        f"{proxlb_data.guests['guest-01'].node_target}."
    )
