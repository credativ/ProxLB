"""
The Calculations class is responsible for handling the balancing of virtual machines (VMs)
and containers (CTs) across all available nodes in a Proxmox cluster. It provides methods
to calculate the optimal distribution of VMs and CTs based on the provided data.
"""


__author__ = "Florian Paul Azim Hoberg <gyptazy>"
__copyright__ = "Copyright (C) 2025 Florian Paul Azim Hoberg (@gyptazy)"
__license__ = "GPL-3.0"


import sys
from typing import Optional, assert_never
from proxlb.utils.logger import SystemdLogger
from proxlb.utils.proxlb_data import ProxLbData
from proxlb.utils.config_parser import Config

BalancingResource = Config.Balancing.Resource
BalancingMode = Config.Balancing.Mode

logger = SystemdLogger()


class Calculations:
    """
    The calculation class is responsible for handling the balancing of virtual machines (VMs)
    and containers (CTs) across all available nodes in a Proxmox cluster. It provides methods
    to calculate the optimal distribution of VMs and CTs based on the provided data.

    Methods:
    __init__(proxlb_data: Dict[str, Any]):
        Initializes the Calculation class with the provided ProxLB data.

    set_node_assignments(proxlb_data: Dict[str, Any]) -> Dict[str, Any]:
        Sets the assigned resources of the nodes based on the current assigned
        guest resources by their created groups as an initial base.

    get_balanciness(proxlb_data: Dict[str, Any]) -> Dict[str, Any]:
        Gets the balanciness for further actions where the highest and lowest
        usage or assignments of Proxmox nodes are compared.

    get_most_free_node(proxlb_data: Dict[str, Any], return_node: bool = False) -> Dict[str, Any]:
        Gets the name of the Proxmox node in the cluster with the most free resources based on
        the user-defined method (e.g., memory) and mode (e.g., used).

    relocate_guests_on_maintenance_nodes(proxlb_data: Dict[str, Any]):
        Relocates guests that are currently on nodes marked for maintenance to
        nodes with the most available resources.

    relocate_guests(proxlb_data: Dict[str, Any]):
        Relocates guests within the provided data structure to ensure affinity groups are
        placed on nodes with the most free resources.

    val_anti_affinity(proxlb_data: Dict[str, Any], guest_name: str):
        Validates and assigns nodes to guests based on anti-affinity rules.

    update_node_resources(proxlb_data):
        Updates the resource allocation and usage statistics for nodes when a guest
        is moved from one node to another.
    """

    def __init__(self, proxlb_data: ProxLbData):
        """
        Initializes the Calculation class with the provided ProxLB data.

        Args:
            proxlb_data (Dict[str, Any]): The data required for balancing VMs and CTs.
        """

    @staticmethod
    def set_node_assignments(proxlb_data: ProxLbData) -> None:
        """
        Set the assigned resources of the nodes based on the current assigned
        guest resources by their created groups as an initial base.

        Args:
            proxlb_data (Dict[str, Any]): The data holding all current statistics.

        Returns:
            Dict[str, Any]: Updated ProxLB data of nodes section with updated node assigned values.
        """
        logger.debug("Starting: set_node_assignments.")
        for group_name, group_meta in proxlb_data.groups.affinity.items():

            for guest_name in group_meta.guests:
                guest_node_current = proxlb_data.guests[guest_name].node_current
                # Update resource assignments
                # Update assigned values for the current node
                logger.debug(f"set_node_assignment of guest {guest_name} on node {guest_node_current} with cpu_total: {proxlb_data.guests[guest_name].cpu.total}, memory_total: {proxlb_data.guests[guest_name].memory.total}, disk_total: {proxlb_data.guests[guest_name].disk.total}.")
                proxlb_data.nodes[guest_node_current].cpu.assigned += proxlb_data.guests[guest_name].cpu.total
                proxlb_data.nodes[guest_node_current].memory.assigned += proxlb_data.guests[guest_name].memory.total
                proxlb_data.nodes[guest_node_current].disk.assigned += proxlb_data.guests[guest_name].disk.total
                # Update assigned percentage values for the current node
                proxlb_data.nodes[guest_node_current].cpu.assigned_percent = proxlb_data.nodes[guest_node_current].cpu.assigned / proxlb_data.nodes[guest_node_current].cpu.total * 100
                proxlb_data.nodes[guest_node_current].memory.assigned_percent = proxlb_data.nodes[guest_node_current].memory.assigned / proxlb_data.nodes[guest_node_current].memory.total * 100
                proxlb_data.nodes[guest_node_current].disk.assigned_percent = proxlb_data.nodes[guest_node_current].disk.assigned / proxlb_data.nodes[guest_node_current].disk.total * 100

        logger.debug("Finished: set_node_assignments.")

    @staticmethod
    def set_node_hot(proxlb_data: ProxLbData) -> ProxLbData:
        """
        Evaluates node 'full' pressure metrics for memory, cpu, and io
        against defined thresholds and sets <metric>_pressure_hot = True
        when a node is considered HOT.

        Returns the modified proxlb_data dict.
        """
        logger.debug("Starting: set_node_hot.")
        thresholds = proxlb_data.meta.balancing.psi.nodes if proxlb_data.meta.balancing.psi else {}
        nodes = proxlb_data.nodes

        for node_name, node in nodes.items():

            if node.maintenance:
                continue

            # PSI metrics are only availavble on Proxmox VE 9.0 and higher.
            if proxlb_data.meta.balancing.mode == BalancingMode.Psi:

                if tuple(map(int, proxlb_data.nodes[node.name].pve_version.split('.'))) < tuple(map(int, "9.0".split('.'))):
                    logger.critical(f"Proxmox node {node.name} runs Proxmox VE version {proxlb_data.nodes[node.name].pve_version}."
                                    " PSI metrics require Proxmox VE 9.0 or higher. Balancing deactivated!")

            for metric, threshold in thresholds.items():
                pressure_full = node.metric(metric).pressure_full_percent
                pressure_some = node.metric(metric).pressure_some_percent
                pressure_spikes = node.metric(metric).pressure_full_spikes_percent
                is_hot = (pressure_full >= threshold.pressure_full and pressure_some >= threshold.pressure_some) or (pressure_spikes >= threshold.pressure_spikes)

                if is_hot:
                    logger.debug(f"Set node {node.name} as hot based on {metric} pressure metrics.")
                    proxlb_data.nodes[node.name].metric(metric).pressure_hot = True
                    proxlb_data.nodes[node.name].pressure_hot = True
                else:
                    logger.debug(f"Node {node.name} is not hot based on {metric} pressure metrics.")

        logger.debug("Finished: set_node_hot.")
        return proxlb_data

    @staticmethod
    def set_guest_hot(proxlb_data: ProxLbData) -> ProxLbData:
        """
        Evaluates guest 'full' pressure metrics for memory, cpu, and io
        against defined thresholds and sets <metric>_pressure_hot = True
        when a guest is considered HOT.

        Returns the modified proxlb_data dict.
        """
        logger.debug("Starting: set_guest_hot.")
        thresholds = proxlb_data.meta.balancing.psi.guests if proxlb_data.meta.balancing.psi else {}
        guests = proxlb_data.guests

        for guest_name, guest in guests.items():
            if guest.ignore:
                continue

            for metric, threshold in thresholds.items():
                pressure_full: float = guest.metric(metric).pressure_full_percent
                pressure_some: float = guest.metric(metric).pressure_some_percent
                pressure_spikes: float = guest.metric(metric).pressure_full_spikes_percent
                is_hot = (pressure_full >= threshold.pressure_full and pressure_some >= threshold.pressure_some) or (pressure_spikes >= threshold.pressure_spikes)

                if is_hot:
                    logger.debug(f"Set guest {guest.name} as hot based on {metric} pressure metrics.")
                    proxlb_data.guests[guest.name].metric(metric).pressure_hot = True
                    proxlb_data.guests[guest.name].pressure_hot = True
                else:
                    logger.debug(f"guest {guest.name} is not hot based on {metric} pressure metrics.")

        logger.debug("Finished: set_guest_hot.")
        return proxlb_data

    @staticmethod
    def get_balanciness(proxlb_data: ProxLbData) -> Optional[ProxLbData]:
        """
        Get the blanaciness for further actions where the highest and lowest
        usage or assignments of Proxmox nodes are compared. Based on the users
        provided balanciness delta the balancing will be performed.

        Args:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
        Returns:
            Dict[str, Any]: Updated meta data section of the balanciness action defined
                  as a bool.
        """
        logger.debug("Starting: get_balanciness.")
        proxlb_data.meta.balancing.balance = False

        if proxlb_data.groups:
            method = proxlb_data.meta.balancing.method
            mode = proxlb_data.meta.balancing.mode
            balanciness = proxlb_data.meta.balancing.balanciness

            if mode == BalancingMode.Assigned:
                method_value = [node_meta.metric(method).assigned_percent for node_meta in proxlb_data.nodes.values()]

                if threshold := proxlb_data.meta.balancing.threshold(method):
                    highest_usage_node = max(proxlb_data.nodes.values(), key=lambda x: x.metric(method).assigned_percent)
                    highest_node_value = highest_usage_node.metric(method).assigned_percent

                    if highest_node_value >= threshold:
                        logger.debug(f"Guest balancing is required. Highest {method} usage node {highest_usage_node.name} is above the defined threshold of {threshold}% with a value of {highest_node_value}%.")
                        proxlb_data.meta.balancing.balance = True
                    else:
                        logger.debug(f"Guest balancing is ok. Highest {method} usage node {highest_usage_node.name} is below the defined threshold of {threshold}% with a value of {highest_node_value}%.")
                        proxlb_data.meta.balancing.balance = False

                else:
                    logger.debug(f"No {method} threshold defined for balancing. Skipping threshold check.")

            elif mode == BalancingMode.Used:
                method_value = [node_meta.metric(method).used_percent for node_meta in proxlb_data.nodes.values()]

                if threshold := proxlb_data.meta.balancing.threshold(method):
                    highest_usage_node = max(proxlb_data.nodes.values(), key=lambda x: x.metric(method).used_percent)
                    highest_node_value = highest_usage_node.metric(method).used_percent

                    if highest_node_value >= threshold:
                        logger.debug(f"Guest balancing is required. Highest {method} usage node {highest_usage_node.name} is above the defined threshold of {threshold}% with a value of {highest_node_value}%.")
                        proxlb_data.meta.balancing.balance = True
                    else:
                        logger.debug(f"Guest balancing is ok. Highest {method} usage node {highest_usage_node.name} is below the defined threshold of {threshold}% with a value of {highest_node_value}%.")
                        proxlb_data.meta.balancing.balance = False

                else:
                    logger.debug(f"No {method} threshold defined for balancing. Skipping threshold check.")

            elif mode == BalancingMode.Psi:
                method_value = [node_meta.metric(method).pressure_full_spikes_percent for node_meta in proxlb_data.nodes.values()]
                any_node_hot = any(node.metric(method).pressure_hot for node in proxlb_data.nodes.values())
                any_guest_hot = any(node.metric(method).pressure_hot for node in proxlb_data.guests.values())

                if any_node_hot:
                    logger.debug(f"Guest balancing is required. A node is marked as HOT based on {method} pressure metrics.")
                    proxlb_data.meta.balancing.balance = True
                else:
                    logger.debug(f"Guest balancing is ok. No node is marked as HOT based on {method} pressure metrics.")

                if any_guest_hot:
                    logger.debug(f"Guest balancing is required. A guest is marked as HOT based on {method} pressure metrics.")
                    proxlb_data.meta.balancing.balance = True
                else:
                    logger.debug(f"Guest balancing is ok. No guest is marked as HOT based on {method} pressure metrics.")

                return proxlb_data

            else:
                logger.critical(f"Unknown balancing mode: {mode} provided. Cannot get balanciness.")
                sys.exit(1)

            method_value_highest = max(method_value)
            method_value_lowest = min(method_value)

            if method_value_highest - method_value_lowest > balanciness:
                proxlb_data.meta.balancing.balance = True
                logger.debug(f"Guest balancing is required. Highest value: {method_value_highest}, lowest value: {method_value_lowest} balanced by {method} and {mode}.")
            else:
                logger.debug(f"Guest balancing is ok. Highest value: {method_value_highest}, lowest value: {method_value_lowest} balanced by {method} and {mode}.")

        else:
            logger.warning("No guests for balancing found.")

        logger.debug("Finished: get_balanciness.")
        return None

    @staticmethod
    def get_most_free_node(proxlb_data: ProxLbData, return_node: bool = False, guest_node_relation_list: Optional[list[str]] = None) -> Optional[ProxLbData.Node]:
        """
        Get the name of the Proxmox node in the cluster with the most free resources based on
        the user defined method (e.g.: memory) and mode (e.g.: used).

        Args:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
            return_node (bool): The indicator to simply return the best node for further
                                assignments.
            guest_node_relation_list (list): A list of nodes that have a tag on the given
                                             guest relationship for pinning.

        Returns:
            Dict[str, Any]: Updated meta data section of the node with the most free resources that should
                  be used for the next balancing action.
        """
        logger.debug("Starting: get_most_free_node.")
        proxlb_data.meta.balancing.balance_next_node = None

        # Filter and include nodes that given by a relationship between guest and node. This is only
        # used if the guest has a relationship to a node defined by "pin" tags.
        if guest_node_relation_list:
            filtered_nodes = [
                node
                for node in proxlb_data.nodes.values()
                if node.name in guest_node_relation_list and not node.maintenance
            ]
        else:
            # Filter and exclude nodes only that are in maintenance mode
            filtered_nodes = [
                node for node in proxlb_data.nodes.values() if not node.maintenance
            ]

        if not filtered_nodes:
            # log an error if filtered_nodes is empty
            logger.critical("No possible target nodes found for balancing after applying maintenance and relationship filters.")
            proxlb_data.meta.balancing.balance_reason = "resources"
            proxlb_data.meta.balancing.balance_next_node = None
            return None

        # Filter by the defined methods and modes for balancing
        method = proxlb_data.meta.balancing.method
        mode = proxlb_data.meta.balancing.mode

        if mode == BalancingMode.Assigned:
            logger.debug(f"Get best node for balancing by assigned {method} resources.")
            lowest_usage_node = min(
                filtered_nodes, key=lambda x: x.metric(method).assigned_percent
            )

        elif mode == BalancingMode.Used:
            logger.debug(f"Get best node for balancing by used {method} resources.")
            lowest_usage_node = min(
                filtered_nodes, key=lambda x: x.metric(method).used_percent
            )

        elif mode == BalancingMode.Psi:
            logger.debug(f"Get best node for balancing by pressure of {method} resources.")
            lowest_usage_node = min(
                filtered_nodes, key=lambda x: x.metric(method).pressure_full_spikes_percent
            )

        else:
            assert_never(mode)

        if not lowest_usage_node:
            logger.critical("No suitable node found for balancing.")
            proxlb_data.meta.balancing.balance_reason = "resources"
            proxlb_data.meta.balancing.balance_next_node = None
        else:
            proxlb_data.meta.balancing.balance_reason = "resources"
            proxlb_data.meta.balancing.balance_next_node = lowest_usage_node.name
            logger.debug(f"Best node for balancing is: {lowest_usage_node.name}.")

        # If executed to simply get the best node for further usage, we return
        # the best node on stdout and gracefully exit here
        if return_node:
            print(lowest_usage_node.name)
            sys.exit(0)

        logger.debug("Finished: get_most_free_node.")
        return lowest_usage_node

    @staticmethod
    def relocate_guests_on_maintenance_nodes(proxlb_data: ProxLbData) -> None:
        """
        Relocates guests that are currently on nodes marked for maintenance to
        nodes with the most available resources.

        This function iterates over all guests on maintenance nodes and attempts
        to relocate them to nodes with the most free resources that are not in
        maintenance mode. It updates the node resources accordingly and logs
        warnings if the balancing may not be perfect due to the maintenance
        status of the original node.

        Args:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
        Returns:
        None
        """
        logger.debug("Starting: relocate_guests_on_maintenance_nodes.")
        proxlb_data.meta.balancing.balance_next_guest = ""

        for guest_name in proxlb_data.groups.maintenance:
            # Update the node with the most free nodes which is
            # not in a maintenance
            proxlb_data.meta.balancing.balance_next_guest = guest_name
            if Calculations.get_most_free_node(proxlb_data):
                Calculations.update_node_resources(proxlb_data)
            else:
                logger.warning(f"Warning: Could not find a suitable node to relocate guest {guest_name} from a maintenance node.")
            logger.warning(f"Warning: Balancing may not be perfect because guest {guest_name} was located on a node which is in maintenance mode.")

        logger.debug("Finished: relocate_guests_on_maintenance_nodes.")

    @staticmethod
    def get_most_loaded_node(proxlb_data: ProxLbData) -> ProxLbData.Node:
        """
        Returns the node with the highest load for the configured balancing
        method and mode.

        The metric must match the one that get_balanciness and get_most_free_node
        use for the configured mode. Otherwise the decision to balance, the
        selection of the target node and the check whether a guest still resides
        on the most loaded node would be based on different values.

        Args:
            proxlb_data (ProxLbData): The data holding all content of all objects.
        Returns:
            ProxLbData.Node: The node with the highest load for method and mode.
        """
        method = proxlb_data.meta.balancing.method
        mode = proxlb_data.meta.balancing.mode

        return max(proxlb_data.nodes.values(), key=lambda x: Calculations.get_node_load_percent(x, method, mode))

    @staticmethod
    def get_node_load_percent(node: ProxLbData.Node, method: BalancingResource, mode: BalancingMode) -> float:
        """
        Returns the load of a node for the given balancing method and mode.

        This is the single definition of "how loaded is this node" and is used
        wherever nodes are compared against each other, so that the decision to
        balance, the selection of the target node, the most loaded node check
        and the improvement check all speak about the same value.

        Args:
            node (ProxLbData.Node): The node to get the load for.
            method (BalancingResource): The balancing method (cpu, memory, disk).
            mode (BalancingMode): The balancing mode (assigned, used, psi).
        Returns:
            float: The load of the node in percent.
        """
        if mode == BalancingMode.Assigned:
            return node.metric(method).assigned_percent

        elif mode == BalancingMode.Used:
            return node.metric(method).used_percent

        elif mode == BalancingMode.Psi:
            return node.metric(method).pressure_full_spikes_percent

        else:
            assert_never(mode)

    @staticmethod
    def validate_balance_improvement(proxlb_data: ProxLbData, guest_name: str) -> bool:
        """
        Validates that relocating a guest to the planned target node actually
        improves the balance of the cluster.

        A move is accepted only when the highest load of the two involved nodes
        after the move is lower than the load of the source node before it. The
        source node is the most loaded node of the cluster whenever this check
        runs, so the peak load of the cluster strictly decreases with every
        accepted move. That rules out moves which simply hand the peak to
        another node and let the next run hand it back.

        Pressure based balancing cannot be simulated this way, because pressure
        is not an additive resource, so the check passes in psi mode.

        Args:
            proxlb_data (ProxLbData): The data holding all content of all objects.
            guest_name (str): The name of the guest that should be relocated.
        Returns:
            bool: True if the move improves the balance or cannot be evaluated.
        """
        method = proxlb_data.meta.balancing.method
        mode = proxlb_data.meta.balancing.mode

        if mode == BalancingMode.Psi:
            return True

        node_source = proxlb_data.guests[guest_name].node_current
        node_target = proxlb_data.meta.balancing.balance_next_node

        if node_target is None or node_target == node_source:
            return True

        if node_source not in proxlb_data.nodes or node_target not in proxlb_data.nodes:
            return True

        source = proxlb_data.nodes[node_source].metric(method)
        target = proxlb_data.nodes[node_target].metric(method)

        if not source.total or not target.total:
            logger.debug(f"Skipping balance improvement check for guest {guest_name}: node without total {method} resources.")
            return True

        guest = proxlb_data.guests[guest_name].metric(method)

        if mode == BalancingMode.Assigned:
            delta = float(guest.total)
            source_value = float(source.assigned)
            target_value = float(target.assigned)
        else:
            delta = float(guest.used)
            source_value = float(source.used)
            target_value = float(target.used)

        source_before_percent = source_value / source.total * 100
        source_after_percent = (source_value - delta) / source.total * 100
        target_after_percent = (target_value + delta) / target.total * 100
        highest_after_percent = max(source_after_percent, target_after_percent)

        if highest_after_percent < source_before_percent:
            return True

        logger.debug(
            f"Skipping relocation of guest {guest_name} from node {node_source} to node {node_target}: "
            f"the move does not improve the balance ({source_before_percent:.2f}% on {node_source} before, "
            f"{highest_after_percent:.2f}% highest of both nodes after)."
        )
        return False

    @staticmethod
    def relocate_guests(proxlb_data: ProxLbData) -> None:
        """
        Relocates guests within the provided data structure to ensure affinity groups are
        placed on nodes with the most free resources.

        This function iterates over each affinity group in the provided data, identifies
        the node with the most free resources, and migrates all guests within the group
        to that node. It updates the node resources accordingly.

        Args:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
        Returns:
        None
        """
        logger.debug("Starting: relocate_guests.")

        method: BalancingResource  # keep this for pyright

        # Balance only if it is required by:
        #  - balanciness
        #  - Affinity/Anti-Affinity rules
        # - Pinning rules
        if proxlb_data.meta.balancing.balance or proxlb_data.meta.balancing.enforce_affinity or proxlb_data.meta.balancing.enforce_pinning:

            if proxlb_data.meta.balancing.balance:
                logger.debug("Balancing of guests will be performed. Reason: balanciness")

            if proxlb_data.meta.balancing.enforce_affinity:
                logger.debug("Balancing of guests will be performed. Reason: enforce affinity balancing")

            if proxlb_data.meta.balancing.enforce_pinning:
                logger.debug("Balancing of guests will be performed. Reason: enforce pinning balancing")

            # Sort guests by used memory
            # Allows processing larger guests first or smaller guests first
            larger_first = proxlb_data.meta.balancing.balance_larger_guests_first

            if larger_first:
                logger.debug("Larger guests will be processed first. (Sorting descending by memory used)")
            else:
                logger.debug("Smaller guests will be processed first. (Sorting ascending by memory used)")

            # Sort affinity groups by number of guests to avoid creating more migrations than needed
            # because of affinity-groups and use afterwards memory for defining smaller/larger guests
            sorted_guest_usage_groups = sorted(
                proxlb_data.groups.affinity,
                key=lambda g: (
                    proxlb_data.groups.affinity[g].counter,
                    -proxlb_data.groups.affinity[g].memory.used
                    if larger_first
                    else proxlb_data.groups.affinity[g].memory.used,
                )
            )

            # Iterate over all affinity groups
            for group_name in sorted_guest_usage_groups:

                # Validate balanciness again before processing each group
                Calculations.get_balanciness(proxlb_data)
                logger.debug(str(proxlb_data.meta.balancing))

                if (not proxlb_data.meta.balancing.balance) and (not proxlb_data.meta.balancing.enforce_affinity) and (not proxlb_data.meta.balancing.enforce_pinning):
                    logger.debug("Skipping further guest relocations as balanciness is now ok.")
                    break

                # Recalculate the most free node before each group so that
                # migrations from a previous group are reflected in the target
                # selection (prevents stacking all guests on the same node).
                Calculations.get_most_free_node(proxlb_data)

                for guest_name in proxlb_data.groups.affinity[group_name].guests:

                    # Stop moving guests if the source node is no longer the most loaded
                    source_node = proxlb_data.guests[guest_name].node_current
                    method = proxlb_data.meta.balancing.method
                    mode = proxlb_data.meta.balancing.mode
                    highest_node = Calculations.get_most_loaded_node(proxlb_data)

                    if highest_node.name != source_node:
                        violates_anti_affinity = not Calculations.validate_current_anti_affinity(proxlb_data, guest_name)
                        if not (proxlb_data.meta.balancing.enforce_affinity and violates_anti_affinity):
                            logger.debug(f"Stopping relocation for guest {guest_name}: source node {source_node} is no longer the most loaded node.")
                            break

                    if not Calculations.validate_node_resources(proxlb_data, guest_name):
                        if proxlb_data.meta.balancing.balance_next_node is None:
                            logger.warning(f"Skipping relocation of guest {guest_name} due to no target node defined. This might affect affinity group {group_name}.")
                        else:
                            logger.warning(f"Skipping relocation of guest {guest_name} due to insufficient resources on target node {proxlb_data.meta.balancing.balance_next_node}. This might affect affinity group {group_name}.")
                        continue

                    if mode == BalancingMode.Psi:
                        logger.debug(f"Evaluating guest relocation based on {mode} mode.")
                        method = proxlb_data.meta.balancing.method
                        processed_guests_psi = proxlb_data.meta.balancing.processed_guests_psi
                        unprocessed_guests_psi = [guest for guest in proxlb_data.guests.values() if guest.name not in processed_guests_psi]

                        # Filter by the defined methods and modes for balancing
                        highest_usage_guest = max(unprocessed_guests_psi, key=lambda x: x.metric(method).pressure_full_spikes_percent)

                        # Append guest to the psi based processed list of guests
                        if highest_usage_guest.name == guest_name and guest_name not in proxlb_data.meta.balancing.processed_guests_psi:
                            proxlb_data.meta.balancing.processed_guests_psi.append(guest_name)
                            proxlb_data.meta.balancing.balance_next_guest = guest_name

                    else:
                        logger.debug(f"Evaluating guest relocation based on {mode} mode.")
                        proxlb_data.meta.balancing.balance_next_guest = guest_name

                    Calculations.val_anti_affinity(proxlb_data, guest_name)
                    Calculations.val_node_relationships(proxlb_data, guest_name)

                    # Only reject a move when it is driven by balanciness alone. Moves that
                    # repair a constraint (the guest sits on a node it must leave, is pinned
                    # elsewhere or violates an anti-affinity group) have to happen regardless
                    # of their effect on the balance.
                    constraint_driven = (
                        highest_node.name != source_node
                        or bool(proxlb_data.guests[guest_name].node_relationships)
                        or not Calculations.validate_current_anti_affinity(proxlb_data, guest_name)
                    )

                    if not constraint_driven and not Calculations.validate_balance_improvement(proxlb_data, guest_name):
                        continue

                    Calculations.update_node_resources(proxlb_data)

        logger.debug("Finished: relocate_guests.")

    @staticmethod
    def get_anti_affinity_blocked_nodes(proxlb_data: ProxLbData, guest_name: str) -> set[str]:
        """
        Collects all nodes that a guest must not be placed on because they are
        already taken by another member of one of its anti-affinity groups.

        A node is blocked if another member of the same anti-affinity group is
        placed on it. The target node of a guest is pre-filled with its current
        node, so this covers guests that were already planned for a migration in
        this run as well as guests that are not moved at all. Nodes that were
        handed out to a group earlier in this run are blocked in addition, which
        also covers guests that are excluded from any target node assignment.

        Parameters:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
            guest_name (str): The name of the guest to collect the blocked nodes for.

        Returns:
            set[str]: The names of all nodes that are blocked for the given guest.
        """
        blocked_nodes: set[str] = set()

        for group_meta in proxlb_data.groups.anti_affinity.values():

            if guest_name not in group_meta.guests:
                continue

            blocked_nodes.update(group_meta.used_nodes)

            for member_name in group_meta.guests:

                if member_name == guest_name or member_name not in proxlb_data.guests:
                    continue

                blocked_nodes.add(proxlb_data.guests[member_name].node_target)

        return blocked_nodes

    @staticmethod
    def val_anti_affinity(proxlb_data: ProxLbData, guest_name: str) -> None:
        """
        Validates and assigns nodes to guests based on anti-affinity rules.

        This function validates the target node that was chosen by the resource
        based balancing against the anti-affinity groups of the given guest. The
        target node is kept as long as no other member of the same anti-affinity
        group is placed on it. Otherwise, the most free node that is free of other
        group members, not in a maintenance mode and able to host the guest is
        used instead. If no such node is left, the guest is not relocated at all.

        Parameters:
            proxlb_data (Dict[str, Any]): The data holding all content of all objects.
            guest_name (str): The name of the guest to be validated and assigned a node.

        Returns:
            None
        """
        logger.debug("Starting: val_anti_affinity.")

        if proxlb_data.guests[guest_name].processed:
            logger.debug(f"Anti-Affinity: Guest: {guest_name} was already processed. Skipping.")
            logger.debug("Finished: val_anti_affinity.")
            return

        # Ignored guests are never relocated and therefore only act as a constraint
        # for the other members of their groups. Reserving a node for them would
        # keep a valid target node away from the guests that are really moved.
        if proxlb_data.guests[guest_name].ignore:
            logger.debug(f"Anti-Affinity: Guest: {guest_name} is marked as ignored. Skipping node calculation for the guest.")
            logger.debug("Finished: val_anti_affinity.")
            return

        # Groups with a single member cannot be violated and need no node assignment
        group_names = [
            group_name
            for group_name, group_meta in proxlb_data.groups.anti_affinity.items()
            if guest_name in group_meta.guests and group_meta.counter > 1
        ]

        if not group_names:
            logger.debug(f"Guest: {guest_name} is not included in any anti-affinity group with more than 1 member. Skipping.")
            logger.debug("Finished: val_anti_affinity.")
            return

        blocked_nodes = Calculations.get_anti_affinity_blocked_nodes(proxlb_data, guest_name)
        logger.debug(f"Anti-Affinity: Guest: {guest_name} is included in anti-affinity group(s): {','.join(group_names)}. Blocked node(s): {','.join(sorted(blocked_nodes)) or 'none'}.")

        node_target = proxlb_data.meta.balancing.balance_next_node

        if node_target is not None and node_target not in blocked_nodes:
            # The node that was chosen by the resource based balancing does not
            # violate any anti-affinity group and is therefore kept.
            logger.debug(f"Anti-Affinity: Keeping target node: {node_target} for guest: {guest_name}.")

        else:
            node_current = proxlb_data.guests[guest_name].node_current

            # The current node of the guest is always able to host it, therefore
            # it only needs to be validated for the remaining target nodes.
            candidate_nodes = [
                node_name
                for node_name, node_meta in proxlb_data.nodes.items()
                if node_name not in blocked_nodes
                and not node_meta.maintenance
                and (node_name == node_current or Calculations.validate_node_resources(proxlb_data, guest_name, node_name))
            ]

            if not candidate_nodes:
                logger.warning(f"Skipping relocation of guest {guest_name} because no node is left that satisfies its anti-affinity group(s): {','.join(group_names)}.")
                proxlb_data.meta.balancing.balance_next_node = None
                logger.debug("Finished: val_anti_affinity.")
                return

            Calculations.get_most_free_node(proxlb_data, False, candidate_nodes)
            node_target = proxlb_data.meta.balancing.balance_next_node
            logger.debug(f"Anti-Affinity: Replaced target node by node: {node_target} for guest: {guest_name}.")

        # Mark the node as used for all anti-affinity groups of the guest to keep
        # the next member of the same group away from it
        for group_name in group_names:

            if node_target is not None and node_target not in proxlb_data.groups.anti_affinity[group_name].used_nodes:
                proxlb_data.groups.anti_affinity[group_name].used_nodes.append(node_target)
                logger.debug(f"Node: {node_target} marked as used for anti-affinity group: {group_name} with guest {guest_name}")

        logger.debug("Finished: val_anti_affinity.")

    @staticmethod
    def val_node_relationships(proxlb_data: ProxLbData, guest_name: str) -> None:
        """
        Validates and assigns guests to nodes based on defined relationships based on tags.

        Parameters:
        proxlb_data (Dict[str, Any]): The data holding all content of all objects.
        guest_name (str): The name of the guest to be validated and assigned a node.

        Returns:
        None
        """
        logger.debug("Starting: val_node_relationships.")
        proxlb_data.guests[guest_name].processed = True

        if len(proxlb_data.guests[guest_name].node_relationships) > 0:
            logger.debug(f"Guest '{guest_name}' has relationships defined to node(s): {','.join(proxlb_data.guests[guest_name].node_relationships)}. Pinning to node.")

            # Get the list of nodes that are defined as relationship for the guest
            guest_node_relation_list = proxlb_data.guests[guest_name].node_relationships

            # Validate if strict relationships are defined. If not, we prefer
            # the most free node in addition to the relationship list.
            if proxlb_data.guests[guest_name].node_relationships_strict:
                logger.debug(f"Guest '{guest_name}' has strict node relationships defined. Only nodes in the relationship list will be considered for pinning.")
            else:
                logger.debug(f"Guest '{guest_name}' has non-strict node relationships defined. Prefering nodes in the relationship list for pinning.")
                Calculations.get_most_free_node(proxlb_data)
                most_free_node = proxlb_data.meta.balancing.balance_next_node
                if most_free_node:
                    guest_node_relation_list.append(most_free_node)

            # Get the most free node from the relationship list, or the most free node overall
            Calculations.get_most_free_node(proxlb_data, False, guest_node_relation_list)

            # Validate if the specified node name is really part of the cluster
            if proxlb_data.meta.balancing.balance_next_node in proxlb_data.nodes.keys():
                logger.debug(f"Guest '{guest_name}' has a specific relationship defined to node: {proxlb_data.meta.balancing.balance_next_node} is a known hypervisor node in the cluster.")
            else:
                logger.warning(f"Guest '{guest_name}' has a specific relationship defined to node: {proxlb_data.meta.balancing.balance_next_node} but this node name is not known in the cluster!")

        else:
            logger.debug(f"Guest '{guest_name}' does not have any specific node relationships.")

        logger.debug("Finished: val_node_relationships.")

    @staticmethod
    def update_node_resources(proxlb_data: ProxLbData) -> None:
        """
        Updates the resource allocation and usage statistics for nodes when a guest
        is moved from one node to another.

        Parameters:
             proxlb_data (dict): A dictionary containing information about the nodes and
                guests, including their resource allocations and usage.

        The function performs the following steps:
        1. Retrieves the guest name, current node, and target node from the provided data.
        2. Updates the resource allocations and usage statistics for the target node by
           adding the resources of the moved guest.
        3. Updates the resource allocations and usage statistics for the current node by
           subtracting the resources of the moved guest.
        4. Logs the start and end of the resource update process, as well as the movement
           of the guest from the current node to the target node.
        """
        logger.debug("Starting: update_node_resources.")
        guest_name = proxlb_data.meta.balancing.balance_next_guest

        if guest_name is None or guest_name == "":
            logger.debug("No guest defined to update node resources for.")
            return

        node_current = proxlb_data.guests[guest_name].node_current
        node_target = proxlb_data.meta.balancing.balance_next_node

        if node_target is None:
            logger.debug(f"No target node defined to update node resources for guest {guest_name}.")
            return

        # Update resources for the target node by the moved guest resources
        # Add assigned resources to the target node
        proxlb_data.nodes[node_target].cpu.assigned += proxlb_data.guests[guest_name].cpu.total
        proxlb_data.nodes[node_target].memory.assigned += proxlb_data.guests[guest_name].memory.total
        proxlb_data.nodes[node_target].disk.assigned += proxlb_data.guests[guest_name].disk.total
        # Update the assigned percentages of assigned resources for the target node
        proxlb_data.nodes[node_target].cpu.assigned_percent = proxlb_data.nodes[node_target].cpu.assigned / proxlb_data.nodes[node_target].cpu.total * 100
        proxlb_data.nodes[node_target].memory.assigned_percent = proxlb_data.nodes[node_target].memory.assigned / proxlb_data.nodes[node_target].memory.total * 100
        proxlb_data.nodes[node_target].disk.assigned_percent = proxlb_data.nodes[node_target].disk.assigned / proxlb_data.nodes[node_target].disk.total * 100
        # Add used resources to the target node
        proxlb_data.nodes[node_target].cpu.used += proxlb_data.guests[guest_name].cpu.used
        proxlb_data.nodes[node_target].memory.used += proxlb_data.guests[guest_name].memory.used
        proxlb_data.nodes[node_target].disk.used += proxlb_data.guests[guest_name].disk.used
        # Update the used percentages of usage resources for the target node
        proxlb_data.nodes[node_target].cpu.used_percent = proxlb_data.nodes[node_target].cpu.used / proxlb_data.nodes[node_target].cpu.total * 100
        proxlb_data.nodes[node_target].memory.used_percent = proxlb_data.nodes[node_target].memory.used / proxlb_data.nodes[node_target].memory.total * 100
        proxlb_data.nodes[node_target].disk.used_percent = proxlb_data.nodes[node_target].disk.used / proxlb_data.nodes[node_target].disk.total * 100

        # Update resources for the current node by the moved guest resources
        # Add assigned resources to the target node
        proxlb_data.nodes[node_current].cpu.assigned -= proxlb_data.guests[guest_name].cpu.total
        proxlb_data.nodes[node_current].memory.assigned -= proxlb_data.guests[guest_name].memory.total
        proxlb_data.nodes[node_current].disk.assigned -= proxlb_data.guests[guest_name].disk.total
        # Update the assigned percentages of assigned resources for the target node
        proxlb_data.nodes[node_current].cpu.assigned_percent = proxlb_data.nodes[node_current].cpu.assigned / proxlb_data.nodes[node_current].cpu.total * 100
        proxlb_data.nodes[node_current].memory.assigned_percent = proxlb_data.nodes[node_current].memory.assigned / proxlb_data.nodes[node_current].memory.total * 100
        proxlb_data.nodes[node_current].disk.assigned_percent = proxlb_data.nodes[node_current].disk.assigned / proxlb_data.nodes[node_current].disk.total * 100
        # Add used resources to the target node
        proxlb_data.nodes[node_current].cpu.used -= proxlb_data.guests[guest_name].cpu.used
        proxlb_data.nodes[node_current].memory.used -= proxlb_data.guests[guest_name].memory.used
        proxlb_data.nodes[node_current].disk.used -= proxlb_data.guests[guest_name].disk.used
        # Update the used percentages of usage resources for the target node
        proxlb_data.nodes[node_current].cpu.used_percent = proxlb_data.nodes[node_current].cpu.used / proxlb_data.nodes[node_current].cpu.total * 100
        proxlb_data.nodes[node_current].memory.used_percent = proxlb_data.nodes[node_current].memory.used / proxlb_data.nodes[node_current].memory.total * 100
        proxlb_data.nodes[node_current].disk.used_percent = proxlb_data.nodes[node_current].disk.used / proxlb_data.nodes[node_current].disk.total * 100

        # Assign guest to the new target node
        if not proxlb_data.guests[guest_name].ignore:
            proxlb_data.guests[guest_name].node_target = node_target
            logger.debug(f"Set guest {guest_name} from node {node_current} to node {node_target}.")
        else:
            logger.debug(f"Guest {guest_name} is marked as ignored. Skipping target node assignment.")

        Calculations.recalc_node_statistics(proxlb_data, node_target)
        Calculations.recalc_node_statistics(proxlb_data, node_current)

        logger.debug("Finished: update_node_resources.")

    @staticmethod
    def validate_affinity_map(proxlb_data: ProxLbData) -> None:
        """
        Validates the affinity and anti-affinity constraints for all guests in the ProxLB data structure.

        This function iterates through each guest and checks both affinity and anti-affinity rules.
        If any guest violates these constraints, it sets the enforce_affinity flag to trigger rebalancing
        and skips further validation for efficiency.

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing ProxLB configuration with the following structure:
                - "guests" (list): List of guest identifiers to validate
                - "meta" (dict): Metadata dictionary containing:
                    - "balancing" (dict): Balancing configuration with "enforce_affinity" flag

        Returns:
            None: Modifies proxlb_data in-place by updating the "enforce_affinity" flag in meta.balancing

        Raises:
            None: Function handles validation gracefully and logs outcomes
        """
        logger.debug("Starting: validate_current_affinity.")
        balancing_ok = True

        for guest in proxlb_data.guests:
            balancing_state_affinity = Calculations.validate_current_affinity(proxlb_data, guest)
            balancing_state_anti_affinity = Calculations.validate_current_anti_affinity(proxlb_data, guest)
            logger.debug(f"Affinity for guest {guest} is {'valid' if balancing_state_affinity else 'NOT valid'}")
            logger.debug(f"Anti-affinity for guest {guest} is {'valid' if balancing_state_anti_affinity else 'NOT valid'}")

            if not (balancing_state_affinity and balancing_state_anti_affinity):
                balancing_ok = False
                proxlb_data.meta.balancing.enforce_affinity = True
                logger.debug("Rebalancing based on affinity/anti-affinity map is required. Skipping further validation...")
                break

        if balancing_ok:
            logger.debug("Rebalancing based on affinity/anti-affinity map is not required.")
            proxlb_data.meta.balancing.enforce_affinity = False

        logger.debug("Finished: validate_current_affinity.")

    @staticmethod
    def get_guest_node(proxlb_data: ProxLbData, guest_name: str) -> str:
        """
        Return a currently assoicated PVE node where the guest is running on.

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing ProxLB configuration.

        Returns:
            node_name_current (str): The name of the current node where the guest runs on.

        """
        return proxlb_data.guests[guest_name].node_current

    @staticmethod
    def validate_current_affinity(proxlb_data: ProxLbData, guest_name: str) -> bool:
        """
        Validate that all guests in affinity groups containing the specified guest are on the same non-maintenance node.

        This function checks affinity group constraints for a given guest. It ensures that:
        1. All guests within an affinity group are located on the same physical node
        2. The node hosting the affinity group is not in maintenance mode

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing the complete ProxLB state including:
                - "groups": Dictionary with "affinity" key containing affinity group definitions
                - "guests": Dictionary with guest information
                - "nodes": Dictionary with node information including maintenance status
            guest_name (str): The name of the guest to validate affinity for

        Returns:
            bool: True if all affinity groups containing the guest are valid (all members on same
                non-maintenance node), False otherwise
        """
        logger.debug("Starting: validate_current_affinity.")
        for group_name, grp in proxlb_data.groups.affinity.items():
            if guest_name not in grp.guests:
                continue

            nodes = []
            for group in grp.guests:
                if group not in proxlb_data.guests:
                    continue

                node = Calculations.get_guest_node(proxlb_data, group)
                if proxlb_data.nodes[node].maintenance:
                    logger.debug(f"Group '{group_name}' invalid: node '{node}' in maintenance.")
                    return False
                nodes.append(node)

            if len(set(nodes)) != 1:
                logger.debug(f"Group '{group_name}' invalid: guests spread across nodes {set(nodes)}.")
                return False

        return True

    @staticmethod
    def validate_current_anti_affinity(proxlb_data: ProxLbData, guest_name: str) -> bool:
        """
        Validate that all guests in anti-affinity groups containing the specified guest are not on the same node.

        This function checks anti-affinity group constraints for a given guest. It ensures that:
        1. All guests within an anti-affinity group are located on the same physical node
        2. The node hosting the anti-affinity group is not in maintenance mode

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing the complete ProxLB state including:
                - "groups": Dictionary with "affinity" key containing affinity group definitions
                - "guests": Dictionary with guest information
                - "nodes": Dictionary with node information including maintenance status
            guest_name (str): The name of the guest to validate affinity for

        Returns:
            bool: True if all anti-affinity groups containing the guest are valid (all members on different
                non-maintenance node), False otherwise
        """
        logger.debug("Starting: validate_current_anti_affinity.")
        for group_name, grp in proxlb_data.groups.anti_affinity.items():
            if guest_name not in grp.guests:
                continue
            nodes = []
            for group in grp.guests:
                if group not in proxlb_data.guests:
                    continue

                node = Calculations.get_guest_node(proxlb_data, group)
                if proxlb_data.nodes[node].maintenance:
                    return False
                nodes.append(node)

            if len(nodes) != len(set(nodes)):
                return False

        return True

    @staticmethod
    def validate_node_resources(proxlb_data: ProxLbData, guest_name: str, node_target: Optional[str] = None) -> bool:
        """
        Validate that the target node has sufficient resources to host the specified guest.

        This function checks if the target node, determined by the balancing logic,
        has enough CPU, memory, and disk resources available to accommodate the guest.

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing the complete ProxLB state including:
                - "nodes": Dictionary with node resource information
                - "guests": Dictionary with guest resource requirements
                - "meta": Dictionary with balancing information including target node
            guest_name (str): The name of the guest to validate resources for
            node_target (str): The name of the node to validate the resources on. Defaults
                               to the target node of the current balancing action.
        Returns:
            bool: True if the target node has sufficient resources, False otherwise
                  or if there is no target node defined.
        """
        logger.debug("Starting: validate_node_resources.")

        if node_target is None:
            node_target = proxlb_data.meta.balancing.balance_next_node

        if node_target is None:
            logger.debug(f"No target node defined to validate node resources for guest {guest_name}.")
            return False

        node_memory_free = proxlb_data.nodes[node_target].memory.free

        guest_memory_required = proxlb_data.guests[guest_name].memory.used

        if guest_memory_required < node_memory_free:
            logger.debug(f"Node '{node_target}' has sufficient resources ({node_memory_free / (1024 ** 3):.2f} GB free) for guest '{guest_name}'.")
            logger.debug("Finished: validate_node_resources.")
            return True
        else:
            logger.debug(f"Node '{node_target}' lacks sufficient resources ({node_memory_free / (1024 ** 3):.2f} GB free) for guest '{guest_name}'.")
            logger.debug("Finished: validate_node_resources.")
            return False

    @staticmethod
    def recalc_node_statistics(proxlb_data: ProxLbData, node_name: str) -> None:
        """
        Recalculates node statistics including free resources and usage percentages.

        This function updates the computed statistics for a node based on its current
        resource allocation and usage. It calculates free resources, usage percentages,
        and assigned percentages for CPU, memory, and disk.

        Args:
            proxlb_data (Dict[str, Any]): A dictionary containing the complete ProxLB state including:
            - "nodes": Dictionary with node resource information
            node_name (str): The name of the node to recalculate statistics for

        Returns:
            None: Modifies proxlb_data in-place by updating node statistics
        """
        n = proxlb_data.nodes[node_name]
        n.cpu.free = max(0, n.cpu.total - n.cpu.used)
        n.memory.free = max(0, n.memory.total - n.memory.used)
        n.disk.free = max(0, n.disk.total - n.disk.used)
        n.cpu.used_percent = (n.cpu.used / n.cpu.total * 100) if n.cpu.total else 0
        n.memory.used_percent = (n.memory.used / n.memory.total * 100) if n.memory.total else 0
        n.disk.used_percent = (n.disk.used / n.disk.total * 100) if n.disk.total else 0
        n.cpu.assigned_percent = (n.cpu.assigned / n.cpu.total * 100) if n.cpu.total else 0
        n.memory.assigned_percent = (n.memory.assigned / n.memory.total * 100) if n.memory.total else 0
        n.disk.assigned_percent = (n.disk.assigned / n.disk.total * 100) if n.disk.total else 0
