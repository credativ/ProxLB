"""Check the order in which relocation considers affinity groups."""

from unittest.mock import patch

import pytest

from proxlb.models.calculations import Calculations
from proxlb.models.groups import Groups
from proxlb.utils.config_parser import Config
from tests.utils import MINIMAL_DATA, create_guest, create_node

Resource = Config.Balancing.Resource
Mode = Config.Balancing.Mode


@pytest.mark.parametrize("larger_first", [False, True])
@pytest.mark.parametrize(
    "method, mode, ascending",
    [
        (Resource.Memory, Mode.Used, "abc"),
        (Resource.Memory, Mode.Assigned, "cba"),
        (Resource.Cpu, Mode.Used, "bca"),
        (Resource.Cpu, Mode.Assigned, "acb"),
        (Resource.Disk, Mode.Used, "cab"),
        (Resource.Disk, Mode.Assigned, "bac"),
        (Resource.Cpu, Mode.Psi, "bca"),
    ],
)
def test_affinity_group_order(method: Resource, mode: Mode, ascending: str, larger_first: bool) -> None:
    data = MINIMAL_DATA.model_copy(deep=True)
    data.nodes["source"] = create_node("source")
    balancing = data.meta.balancing
    balancing.balance = True
    balancing.method = method
    balancing.mode = mode
    balancing.balance_larger_guests_first = larger_first

    # Each resource and field gives a different order. The two-guest group
    # must come last regardless of the size or direction.
    for name, memory, cpu, disk in [
        ("a", (9, 1), (7, 3), (8, 2)),
        ("b", (8, 2), (9, 1), (7, 3)),
        ("c", (7, 3), (8, 2), (9, 1)),
        ("x", (1, 0), (1, 0), (1, 0)),
        ("y", (1, 0), (1, 0), (1, 0)),
    ]:
        guest = create_guest(name, "source", "source")
        guest.affinity_groups = ["pair" if name in ("x", "y") else name]
        guest.memory.total, guest.memory.used = memory
        guest.cpu.total, guest.cpu.used = cpu
        guest.disk.total, guest.disk.used = disk
        data.guests[name] = guest
    data.groups = Groups.get_groups(data.guests, data.nodes)

    # Observe each placement attempt without actually moving guests.
    with (
        patch.object(Calculations, "get_balanciness"),
        patch.object(Calculations, "get_most_free_node"),
        patch.object(Calculations, "validate_node_resources", return_value=False) as validate,
    ):
        Calculations.relocate_guests(data)

    expected = ascending[::-1] if larger_first else ascending
    assert [call.args[1] for call in validate.call_args_list] == list(expected + "xy")
