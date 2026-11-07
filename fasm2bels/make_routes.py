#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright 2021-2022 F4PGA Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# SPDX-License-Identifier: Apache-2.0

import array
from collections import defaultdict
import functools
import sqlite3

import prjxray.db
from prjxray.tile_segbits import PsuedoPipType

from .database.connection_db_utils import (get_tile_name_from_wire, get_tile_wires, get_node_pkey,
                                           get_wires_in_node, get_wire_in_tile_pkey,
                                           get_tile_name_type)

ZERO_NET = -1
ONE_NET = -2

# Net.make_fixed_route expects ZERO_NET and ONE_NET to be negative
assert ZERO_NET < 0
assert ONE_NET < 0

DEBUG = False


def interpreter(local=None):
    """Start an interactive Python interpreter with the given locals. UNIX ONLY"""
    import atexit
    import code
    import os
    import readline
    import rlcompleter
    if local is None:
        local = globals().copy()
    else:
        local.update(globals())

    completer = rlcompleter.Completer(local)

    # Enable tab completion
    # Define the history file path
    history_file = os.path.join(os.path.expanduser("~"), ".python_history")

    # Read existing history if available
    try:
        readline.read_history_file(history_file)
    except FileNotFoundError:
        pass

    # Set the maximum number of lines in the history file
    readline.set_history_length(50)

    # Register a function to write the history on exit
    atexit.register(readline.write_history_file, history_file)

    # Enable tab completion
    readline.set_completer(completer.complete)
    readline.parse_and_bind("tab: complete")
    code.interact(local=local)


# The following constants are used to wrap lists so that 1-length
# lists do not get trimmed away producing errors during parsing
#
# Error example:
#   - Input: [list a b c [list d e] [list f] [list g h]]
#   - Output: a b c {d e} f {g h}
#
#   In this example, the `f` list gets evaluated into a string, which is not
#   the expected result
#
# Correct example:
#   - Input: [list a b c " [list d e] " " [list f] " " [list g h] " ]]
#   - Output: a b c {d e} {f} {g h}
#
#   The correct example has the `f` list correctly evaluated into an
#   actual list
TCL_LIST_OPEN = '"[list '
TCL_LIST_CLOSE = '] "'

ERROR_FILE = "node_errors.txt"
_ERROR_NODES = []

_c: sqlite3.Cursor = None
_db: prjxray.db.Database = None


def init_defaults(cursor, db):
    "Pin global cursor and db to avoid creation overhead."
    global _c
    global _db

    _c = cursor
    _db = db


@functools.lru_cache(maxsize=None)  # hit rate: 99.82% - hits=10585499, misses=18568
def check_for_default(wire_in_tile_pkey):
    """Returns upstream wire_in_tile_pkey from given wire_in_tile_pkey.

    This function traverses "always" or "default" ppips upstream. Because
    this function will traverse "default" ppips, it should only be invoked
    on wire_in_tile_pkey that have no active upstream pips, otherwise an
    invalid connection could be made.

    Returns None if no ppips are found for the given wire_in_tile_pkey.

    """
    _c.execute("SELECT name, phy_tile_type_pkey FROM wire_in_tile WHERE pkey = ?",
               (wire_in_tile_pkey, ))
    name, phy_tile_type_pkey = _c.fetchone()

    # The xMUX wires have multiple "hint" connections.  Deal with them
    # specially.
    if name in {
            "CLBLM_L_AMUX",
            "CLBLM_L_BMUX",
            "CLBLM_L_CMUX",
            "CLBLM_L_DMUX",
            "CLBLM_M_AMUX",
            "CLBLM_M_BMUX",
            "CLBLM_M_CMUX",
            "CLBLM_M_DMUX",
            "CLBLL_L_AMUX",
            "CLBLL_L_BMUX",
            "CLBLL_L_CMUX",
            "CLBLL_L_DMUX",
            "CLBLL_LL_AMUX",
            "CLBLL_LL_BMUX",
            "CLBLL_LL_CMUX",
            "CLBLL_LL_DMUX",
    }:
        upstream_wire = name[:-3]  # name.replace("MUX", "")
        return get_wire_in_tile_pkey(phy_tile_type_pkey, upstream_wire), None

    _c.execute("SELECT name FROM tile_type WHERE pkey = ?", (phy_tile_type_pkey, ))
    tile_type = _c.fetchone()[0]

    tile = _db.get_tile_segbits(tile_type)

    for k, pip_type in tile.ppips.items():
        if k.startswith(f"{tile_type}.{name}."):
            assert pip_type in [PsuedoPipType.ALWAYS, PsuedoPipType.DEFAULT], (
                k,
                pip_type,
            )
            parts = k.split(".")
            assert len(parts) == 3

            upstream_wire = parts[2]
            return get_wire_in_tile_pkey(phy_tile_type_pkey, upstream_wire), k

    return None, None


@functools.lru_cache(maxsize=None)  # hit rate: 99.87% - hits=1741476, misses=2332
def check_downstream_default(wire_in_tile_pkey):
    """Returns downstream wire_in_tile_pkey from given wire_in_tile_pkey.

    This function traverses "always" ppips downstream.
    Returns None if no ppips are found for the given wire_in_tile_pkey.

    Every sink should belong to exactly 1 net
    Every net should have exactly 1 source

    """
    _c.execute("SELECT name, phy_tile_type_pkey FROM wire_in_tile WHERE pkey = ?",
               (wire_in_tile_pkey, ))
    name, phy_tile_type_pkey = _c.fetchone()

    _c.execute("SELECT name FROM tile_type WHERE pkey = ?", (phy_tile_type_pkey, ))
    tile_type = _c.fetchone()[0]

    tile = _db.get_tile_segbits(tile_type)

    for k, pip_type in tile.ppips.items():
        if pip_type != PsuedoPipType.ALWAYS:
            continue

        parts = k.split(".")
        assert len(parts) == 3
        assert parts[0] == tile_type

        if parts[2] == name:
            downstream_wire = parts[1]
            return get_wire_in_tile_pkey(phy_tile_type_pkey, downstream_wire), k

    return None, None


def get_a_wire(node_pkey):
    _c.execute(
        """
        SELECT pt.name || '/' || wt.name
        FROM wire w
        JOIN phy_tile pt ON w.phy_tile_pkey = pt.pkey
        JOIN wire_in_tile wt ON w.wire_in_tile_pkey = wt.pkey
        WHERE w.node_pkey = ?
        LIMIT 1
    """, (node_pkey, ))

    return _c.fetchone()[0]


def descend_fixed_route(source_node_pkey, fixed_route, incoming_wire_map, source_to_sink_node_map):
    if source_node_pkey in incoming_wire_map:
        _c.execute(
            """
            SELECT pt.name || '/' || wit.name 
            FROM wire w
            JOIN phy_tile pt ON w.phy_tile_pkey = pt.pkey
            JOIN wire_in_tile wit ON w.wire_in_tile_pkey = wit.pkey
            WHERE w.pkey = ?
        """, (incoming_wire_map[source_node_pkey], ))

        # Unpack the single concatenated string directly
        wire_name = _c.fetchone()[0]
    else:
        # We don't have a specific upstream wire, use any from the node
        wire_name = get_a_wire(source_node_pkey)
        wire_name = f"[get_nodes -of_object [get_wires {wire_name}]]"

    fixed_route.append(wire_name)

    if source_node_pkey not in source_to_sink_node_map:
        return

    sinks = source_to_sink_node_map[source_node_pkey]
    descend_routes = [[] for _ in range(len(sinks) - 1)]

    fixed_route.extend(descend_routes)

    descend_routes.append(fixed_route)

    for fixed_route, next_node_pkey in zip(descend_routes, sinks):
        descend_fixed_route(next_node_pkey, fixed_route, incoming_wire_map, source_to_sink_node_map)


# def output_builder(fixed_route):
#     yield TCL_LIST_OPEN

#     for i in fixed_route:
#         if type(i) is list:
#             yield from output_builder(i)
#         else:
#             yield i

#     yield TCL_LIST_CLOSE


def output_builder(fixed_route):
    output = [TCL_LIST_OPEN]
    while fixed_route:
        i = fixed_route.pop(0)
        if type(i) is list:
            fixed_route = i + fixed_route
        else:
            output.append(i)

    output.append(TCL_LIST_CLOSE)
    return output


def find_downstream_node(wire_rows):
    """Finds a downstream node starting from source_node_pkey.

    This function only traverses "always" ppips downstream, not active pips.
    Expects wire_rows to be list of tuples of (wire_pkey, phy_tile_pkey, wire_in_tile_pkey)

    Returns None if no nodes downstream are connected via "always" ppips.
    """
    for _, phy_tile_pkey, wire_in_tile_pkey in wire_rows:

        downstream_wire_in_tile_pkey, pip = check_downstream_default(wire_in_tile_pkey)
        if downstream_wire_in_tile_pkey is not None:
            pip = replace_tile(pip, phy_tile_pkey)
            base, _, nodes = get_tile_wires(phy_tile_pkey)
            downstream_node_pkey = nodes[downstream_wire_in_tile_pkey - base]
            return downstream_node_pkey, pip

    return None, None


class Net(object):
    """Object to present a net (e.g. a source and it sinks)."""

    __slots__ = ("source_wire_pkey", "source_node_pkey", "route_wire_pkeys", "parent_nodes",
                 "incoming_wire_map", "pips")

    def __init__(self, source_wire_pkey, source_node_pkey):
        """Create a net.

        source_wire_pkey (int): A pkey from the wire table that is the source
            of this net.  This wire must be the wire connected to a site pin.

        source_node_pkey (int): A pkey from the node table that is the source
            of this net.  This node must be the node connected to the source wire.

        """

        self.source_wire_pkey = source_wire_pkey
        self.source_node_pkey = source_node_pkey
        self.route_wire_pkeys = array.array('i')
        self.parent_nodes = {}
        self.incoming_wire_map = {}
        self.pips = {}

    def add_node(self,
                 net_map,
                 node_pkey,
                 parent_node_pkey,
                 wire_rows,
                 incoming_wire_pkey=None,
                 pip=None):
        """Add a node to a net.
        net_map (defaultdict): {wire_pkey: [src_wire_pkey]}
        node_pkey (int): A pkey from the node table that is part of this net.
        parent_node_pkey (int): A pkey from the node table that is the source
            for node_pkey.
        wire_rows (iterable of tuples): Precached sql query for wires with node_pkey.
            The first element of each tuple must be the wire pkey.
        incoming_wire_pkey (int): incoming_wire_pkey is the wire_pkey that is
            the connecting wire in this node.  For example, if this node is
            connected to the net via a pip, then incoming_wire_pkey should be
            the source wire_pkey from the pip.  This is important when dealing
            with bidirection pips.
        pip (str): Name of pip that connects this node to it's parent node.
            Pip format is "{tile_name}.{wire1}.{wire0}".
        """
        if DEBUG:
            print(f"// sink node {node_pkey} connected to source {self.source_wire_pkey}")

        if incoming_wire_pkey is not None:
            assert node_pkey not in self.incoming_wire_map, node_pkey
            self.incoming_wire_map[node_pkey] = incoming_wire_pkey

        if pip is not None:
            self.pips[node_pkey] = pip

        self.parent_nodes[node_pkey] = parent_node_pkey

        src = self.source_wire_pkey
        route_append = self.route_wire_pkeys.append
        for row in wire_rows:
            wire_pkey = row[0]
            net_map[wire_pkey].append(src)
            route_append(wire_pkey)

    def expand_source_ppips(self, net_map):
        """Propigate net downstream through trival PPIP connections."""
        root_wire_pkey = self.source_wire_pkey
        source_node_pkey = self.source_node_pkey
        parents = self.parent_nodes
        pips = self.pips
        route_append = self.route_wire_pkeys.append
        wire_rows = get_wires_in_node(source_node_pkey)
        parents[source_node_pkey] = None

        parent_node_pkey = source_node_pkey
        source_node_pkey, pip = find_downstream_node(wire_rows)

        while source_node_pkey is not None:
            new_row = get_wires_in_node(source_node_pkey)
            wire_rows += new_row
            parents[source_node_pkey] = parent_node_pkey
            if pip is not None:
                pips[source_node_pkey] = pip
            parent_node_pkey = source_node_pkey
            source_node_pkey, pip = find_downstream_node(new_row)

        for row in wire_rows:
            wire_pkey = row[0]
            net_map[wire_pkey].append(root_wire_pkey)
            route_append(wire_pkey)

        return self

    def prune_antennas(self, sink_node_pkeys):
        """Remove entries from parent_nodes that belong to antenna wires.

        The expand_source may add entires in parent_nodes that are
        disconnected. These nodes should be removed prior to outputting fixed
        routes.
        """

        alive_nodes = set()

        for node in (self.parent_nodes.keys() & sink_node_pkeys):
            alive_nodes.add(node)
            node = self.parent_nodes.get(node)
            while node is not None:
                alive_nodes.add(node)
                node = self.parent_nodes.get(node)

        dead_nodes = self.parent_nodes.keys() - alive_nodes

        for dead_node in dead_nodes:
            del self.parent_nodes[dead_node]
            self.pips.pop(dead_node, None)

    def is_net_alive(self):
        """True if this net is connected to sinks.

        Call this method after invoked prune_antennas to avoid false positives.

        """
        return len(self.parent_nodes) > 0

    def make_fixed_route(self):
        """Yields a TCL statement that is the value for the FIXED_ROUTE param.

        Should invoke this method after calling prune_antennas.
        """

        source_to_sink_node_map = defaultdict(list)

        for sink, src in self.parent_nodes.items():
            source_to_sink_node_map[src].append(sink)

        if self.source_wire_pkey > 0:
            fixed_route = []
            descend_fixed_route(self.source_node_pkey, fixed_route, self.incoming_wire_map,
                                source_to_sink_node_map)

            # yield from output_builder(fixed_route)
            return output_builder(fixed_route)

        else:
            output = [TCL_LIST_OPEN]
            for source_node in source_to_sink_node_map[self.source_wire_pkey]:
                output.append("(")
                fixed_route = []
                descend_fixed_route(source_node, fixed_route, self.incoming_wire_map,
                                    source_to_sink_node_map)
                output.extend(output_builder(fixed_route))

                output.append(")")

            output.append(TCL_LIST_CLOSE)
            return output

            # yield TCL_LIST_OPEN

            # for source_node in source_to_sink_node_map[self.source_wire_pkey]:
            #     yield "("
            #     fixed_route = []
            #     descend_fixed_route(source_node, fixed_route, self.incoming_wire_map,
            #                         source_to_sink_node_map)
            #     yield from output_builder(fixed_route)

            #     yield ")"

            # yield TCL_LIST_CLOSE

    def output_pips(self):
        """Append list of pips from this net to list in out.

        Returns a list of pips: [tuple(tile, src, dest), ...]

        """
        # TODO: Output pips into route tree, rather than flat list.
        return [pip.split('.') for pip in self.pips.values()]


def replace_tile(pip, phy_tile_pkey):
    """Replace tile type with tile name for given pip.

    pip (str) - Pip string in form of "{tile_type}.{wire1}.{wire0}"
    phy_tile_pkey (int) - phy_tile primary key containing this pip.

    Returns pip string in form of "{tile_name}.{wire1}.{wire0}".

    """
    # _c.execute(
    #     """
    #     SELECT pt.name, tt.name
    #     FROM phy_tile pt
    #     JOIN tile_type tt ON pt.tile_type_pkey = tt.pkey
    #     WHERE pt.pkey = ?
    # """, (phy_tile_pkey, ))

    # tile_name, tile_type = _c.fetchone()
    tile_name, tile_type = get_tile_name_type(phy_tile_pkey)
    assert pip.startswith(tile_type + "."), (pip, tile_name, tile_type)
    return tile_name + pip[len(tile_type):]


def check_for_const_source(sink_node_pkey, tile_name, net_map, nets, wires):
    "Check if a sink node contains a site wire driven by vcc or gnd."
    _c.execute("SELECT site_wire_pkey FROM node WHERE pkey = ?", (sink_node_pkey, ))
    site_wire_pkey = _c.fetchone()[0]
    if site_wire_pkey is None:
        return False

    _c.execute(
        """
        SELECT 
            wit.name, 
            wit.site_pin_pkey, 
            sp.name, 
            sp.direction
        FROM wire w
        JOIN wire_in_tile wit ON w.wire_in_tile_pkey = wit.pkey
        LEFT JOIN site_pin sp ON wit.site_pin_pkey = sp.pkey
        WHERE w.pkey = ?
    """, (site_wire_pkey, ))

    wire_name, site_pin_pkey, site_pin, direction = _c.fetchone()
    assert site_pin_pkey is not None

    if direction != "OUT":
        return False

    if DEBUG:
        print(f"// {tile_name}/{wire_name} is connected to const")

    if site_pin == "HARD1":
        # If the site pin is HARD1, we want to connect it to the VCC net.
        nets[ONE_NET].add_node(net_map, sink_node_pkey, parent_node_pkey=ONE_NET, wire_rows=wires)

    elif site_pin == "HARD0":
        nets[ZERO_NET].add_node(net_map, sink_node_pkey, parent_node_pkey=ZERO_NET, wire_rows=wires)
    else:
        # It appears some things, like DSP carry pins, are always connected, but whether the site uses
        # it is toggled with other bitstream features. It's up to the DSP models to support this signal.
        tile = get_tile_name_from_wire(site_wire_pkey)
        _ERROR_NODES.append(f"Warning: {site_pin} in tile {tile} has no active pips and is not " +
                            "connected to a constant net. Assuming gnd. DEBUG INFO: " +
                            f"sink_node_pkey={sink_node_pkey}, wire_name={wire_name}\n")
        nets[ZERO_NET].add_node(net_map, sink_node_pkey, parent_node_pkey=ZERO_NET, wire_rows=wires)

    return True


def infer_ppips(wires):
    """Infer possible ppip in xray database gaps. Last resort after regular methods fail."""
    for row in wires:
        _, phy_tile_pkey, wire_in_tile_pkey = row
        _c.execute("SELECT name, phy_tile_type_pkey FROM wire_in_tile WHERE pkey = ?",
                   (wire_in_tile_pkey, ))
        name, phy_tile_type_pkey = _c.fetchone()
        _c.execute("SELECT name FROM tile_type WHERE pkey = ?", (phy_tile_type_pkey, ))
        tile_type = _c.fetchone()[0]

        tile = _db.get_tile_type(tile_type)

        possible_ppips = [p for p in tile.get_pips() if p.net_to == name]
        if not possible_ppips:
            continue

        # A ppip (short) should be the only pip available.
        # A default route needs to be fuzzed and updated from the xray side.
        assert len(possible_ppips) == 1, (tile_type, name, possible_ppips)
        ppip = possible_ppips[0]

        # A ppip shouldn't be configurable in any way.
        assert ppip.is_directional, (tile_type, name, ppip)
        ppip_name = f'{tile.tilename}.{ppip.net_from}.{ppip.net_to}'
        # Sanity check that this pip isn't known as bitstream configurable
        tile_bits = _db.get_tile_segbits(tile_type)
        assert ppip_name not in tile_bits.segbits, (tile.tilename, name, ppip)

        # There is nothing else for this wire to connect to
        # So a ppip/pseudo-pip has likely been missed by xray.

        upstream_wire = ppip.net_from
        upstream_sink_wire_in_tile_pkey = get_wire_in_tile_pkey(phy_tile_type_pkey, upstream_wire)
        ppip = replace_tile(ppip_name, phy_tile_pkey)
        base, pkeys, nodes = get_tile_wires(phy_tile_pkey)
        idx = upstream_sink_wire_in_tile_pkey - base
        return pkeys[idx], nodes[idx], ppip

    return None, None, None


def expand_sink(
    nets,
    net_map,
    source_to_sink_pip_map,
    sink_wire_pkey,
    allow_orphan_sinks,
    sink_node_pkey,
):
    """
    Attempt to expand a sink to its source.
    
    Returns (parent_node_pkey, (Nets,)) if successful, None if unsuccessful.
    parent_node_pkey is the for the wire directly connecting to sink_node_pkey.
    Nets is all nets driving sink_node_pkey.
    """
    # DEBUG = True
    assert sink_node_pkey is not None

    _c.execute(
        """
        SELECT 
            w.wire_in_tile_pkey, 
            w.phy_tile_pkey, 
            pt.name, 
            wit.name
        FROM wire w
        JOIN phy_tile pt ON w.phy_tile_pkey = pt.pkey
        JOIN wire_in_tile wit ON w.wire_in_tile_pkey = wit.pkey
        WHERE w.pkey = ?
    """, (sink_wire_pkey, ))

    wire_in_tile_pkey, phy_tile_pkey, tile_name, wire_name = _c.fetchone()
    if DEBUG:
        print(f"// Expanding {tile_name}/{wire_name} ({sink_wire_pkey})")

    # Look for active pips or ppips upstream.
    upstream_wire_pkey, upstream_node_pkey, pip = None, None, None
    wires = get_wires_in_node(sink_node_pkey)
    for row in wires:
        node_wire_pkey, phy_tile_pkey, wire_in_tile_pkey = row

        assert node_wire_pkey not in net_map

        # Check for an active pip indicated from fasm/tile processing.
        if node_wire_pkey in source_to_sink_pip_map:
            upstream_wire_pkey, pip = source_to_sink_pip_map[node_wire_pkey]
            upstream_node_pkey = get_node_pkey(upstream_wire_pkey)
            break

        # Check for a ppip connection.
        try:
            res = check_for_default(wire_in_tile_pkey)
            upstream_wire_in_tile_pkey, pip = res
        except AssertionError as e:
            # A gnd lut generator has been missed, set to HARD0 for now.
            err = f"Warning: Missed a gnd lut generator driving {tile_name}/{wire_name}"
            _ERROR_NODES.append(err)
            gnd_net = nets[ZERO_NET]
            gnd_net.add_node(net_map, sink_node_pkey, ZERO_NET, wires)
            return sink_node_pkey, (gnd_net, )

        if upstream_wire_in_tile_pkey is not None:
            if pip is not None:
                pip = replace_tile(pip, phy_tile_pkey)
            base, pkeys, nodes = get_tile_wires(phy_tile_pkey)
            idx = upstream_wire_in_tile_pkey - base
            upstream_wire_pkey, upstream_node_pkey = pkeys[idx], nodes[idx]
            break
    else:
        # There are no active pips or ppips upstream from this node, check if this is a
        # site pin connected to a HARD0 or HARD1 pin.  These are connected to the
        # global ZERO_NET or ONE_NET.
        if check_for_const_source(sink_node_pkey, tile_name, net_map, nets, wires):
            return sink_node_pkey

        # For Zynq PSS tiles ignore unconnected sinks. The fact that a sink is
        # connected or not is used to determine whether the PS7 is in use.
        is_pss = tile_name.startswith("PSS")
        if is_pss:
            return None

        # There does not appear to be an upstream connection, handle it.
        if not allow_orphan_sinks:
            assert False, (sink_node_pkey, tile_name, wire_name, sink_wire_pkey)

        try:
            upstream_wire_pkey, upstream_node_pkey, pip = infer_ppips(wires)
        except AssertionError as e:
            upstream_wire_pkey = None

    if upstream_wire_pkey is None:
        debug_str = f"{sink_node_pkey} ({tile_name}/{wire_name})"
        _ERROR_NODES.append(f"// ERROR, failed to find source for node = {debug_str}\n")
        return None

    # Continue expanding upstream
    parent_pkey = None
    if upstream_wire_pkey not in net_map:
        parent_pkey = expand_sink(  # Returns None if unsuccessful
            nets=nets,
            net_map=net_map,
            source_to_sink_pip_map=source_to_sink_pip_map,
            sink_wire_pkey=upstream_wire_pkey,
            allow_orphan_sinks=allow_orphan_sinks,
            sink_node_pkey=upstream_node_pkey)
    else:
        parent_pkey = upstream_node_pkey or get_node_pkey(upstream_wire_pkey)

    if parent_pkey is not None:
        if DEBUG:
            debug_wire = f"{tile_name}/{wire_name}"
            print(f"// {debug_wire} is connected to net via wire_pkey {upstream_wire_pkey}")

        for src_pkey in set(net_map[upstream_wire_pkey]):
            nets[src_pkey].add_node(
                net_map=net_map,
                node_pkey=sink_node_pkey,
                parent_node_pkey=parent_pkey,
                wire_rows=wires,
                incoming_wire_pkey=node_wire_pkey,
                pip=pip,
            )
        return sink_node_pkey

    debug_str = f"{sink_node_pkey} ({tile_name}/{wire_name})"
    _ERROR_NODES.append(f"// ERROR, failed to find source for node = {debug_str}\n")
    return None


def init_sources(sources, net_map):
    "Create net objects for source pkeys, vcc, and gnd, and propagate nets through any ppips."
    # if DEBUG:
    #     print("// Source wire pkeys:")
    #     for wire_pkey, _ in sources:
    #         _c.execute("SELECT phy_tile_pkey, wire_in_tile_pkey FROM wire WHERE pkey = ?",
    #                    (wire_pkey, ))
    #         phy_tile_pkey, wire_in_tile_pkey = _c.fetchone()

    #         _c.execute("SELECT name FROM wire_in_tile WHERE pkey = ?", (wire_in_tile_pkey, ))
    #         name = _c.fetchone()[0]

    #         _c.execute("SELECT name FROM phy_tile WHERE pkey = ?", (phy_tile_pkey, ))
    #         tile = _c.fetchone()[0]

    #         print("//", wire_pkey, tile, name)

    nets = {w: Net(w, n).expand_source_ppips(net_map) for w, n in sources.items()}

    nets[ZERO_NET] = Net(ZERO_NET, ZERO_NET)
    nets[ONE_NET] = Net(ONE_NET, ONE_NET)
    return nets


def make_routes(unrouted_sinks, unrouted_sources, module, allow_orphan_sinks=False):
    """
    Form nets (and their routes) based:

    unrouted_sinks - Set of pkey tuples (wire, node) of graph BEL sinks.
    unrouted_sources - Set of pkey tuples (wire, node) of graph BEL sources.
    allow_orphan_sinks - Supress exception if sinks don't have sources.
    nets - Update this dictionary for each unrouted_source: {source_wire_pkey: Net}
    module - The top module to which the routes belong.

    Once nets are formed, yields wire names to their sources (which may be 0
    or 1 when connected to a constant net).
    """
    wire_pkey_to_wire = module.wire_pkey_to_wire
    source_to_sink_pip_map = module.source_to_sink_pip_map
    assert unrouted_sinks.keys() <= wire_pkey_to_wire.keys()
    assert unrouted_sources.keys() <= wire_pkey_to_wire.keys()

    net_map = defaultdict(lambda: array.array('i'))

    nets = init_sources(unrouted_sources, net_map)

    for wire_pkey, node_pkey in unrouted_sinks.items():
        if wire_pkey not in net_map:
            expand_sink(nets=nets,
                        net_map=net_map,
                        source_to_sink_pip_map=source_to_sink_pip_map,
                        sink_wire_pkey=wire_pkey,
                        allow_orphan_sinks=allow_orphan_sinks,
                        sink_node_pkey=node_pkey)
            if wire_pkey not in net_map:
                tile_name = get_tile_name_from_wire(wire_pkey)
                if not tile_name.startswith("PSS"):
                    debug_str = f"{tile_name}/{wire_pkey_to_wire[wire_pkey]}"
                    _ERROR_NODES.append(f"// ERROR, failed to find source for sink {debug_str}\n")
                continue

        for source_wire_pkey in set(net_map[wire_pkey]):
            if source_wire_pkey == ZERO_NET:
                yield wire_pkey_to_wire[wire_pkey], 0
            elif source_wire_pkey == ONE_NET:
                yield wire_pkey_to_wire[wire_pkey], 1
            else:
                yield wire_pkey_to_wire[wire_pkey], wire_pkey_to_wire[source_wire_pkey]

    if _ERROR_NODES:
        with open(ERROR_FILE, "w") as f:
            f.writelines(_ERROR_NODES)

    module.nets = nets


def prune_antennas(nets, unrouted_sinks):
    """Prunes antenna routes from nets based on active sinks."""
    active_sink_nodes = set(unrouted_sinks.values())

    for net in nets.values():
        net.route_wire_pkeys = None  # No longer used; free memory
        net.prune_antennas(active_sink_nodes)
