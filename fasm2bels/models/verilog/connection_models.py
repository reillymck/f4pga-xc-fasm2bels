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
# SPDX-License-Identifier: Apache-2.0\
"""
Different ways to represent connections between verilog primitives.
"""
from collections import defaultdict

from ..utils import unescape_verilog_name, merge_exclusive_dicts


class ConnectionModel(object):
    """ 
    Parent class for Constant, Wire, Bus and NoConnect objects to represent a 
    small interface for Verilog module instance connection descriptions.

    Has global NET_RENAME_MAP : map of str to str
    Optional wire renaming map.  If present, leaf wires should be
    renamed through the map.

    Has global CONSTANT_NETS : Map of 0/1 to net names for constants nets
    (e.g. {0: "<const0>", 1: "<const1>"}).
    """
    __slots__ = ('bus_width', )

    NET_RENAME_MAP = {}
    CONSTANT_NETS = {}

    def __init__(self, bus_width=None):
        self.bus_width = bus_width  # width of the bus if a bussed port, otherwise None.

    def __str__(self):
        """ Returns the verilog string representing this models connection"""
        return ''

    def __repr__(self):
        return 'NoConnect()'

    def __iter__(self):
        """
        Iterates over wires present on this object. Empry iterable for 
        NoConnect and Constant objects.

        Yields
        ------
        Vector index : int
            Is None for scalar connections, otherwise an integer that
            represents the index into the vector.
        Connection : str
            Verilog representing this connection.
        """
        yield from ()

    def output_interchange(self, parent_cell, instance_name, port, idx=None):
        """ Output interchange format for connection.

        parent_cell : Cell python object
            Cell that contains this connection.

        instance_name : str
            Name of cell instance that this connection belongs too.

        port : str
            Name of port on cell instance this connection is connected too.

        idx : int, optional
            Bus index for bussed ports, should be None otherwise.

        """
        return


class Constant(ConnectionModel):
    """ Represents a boolean constant, e.g. 1'b0 or 1'b1. """

    __slots__ = ('value', )

    def __init__(self, value):
        super().__init__()
        assert value in [0, 1]
        self.value = value

    def __str__(self):
        return f"1'b{self.value}"

    def __repr__(self):
        return f"Constant({self.value})"

    def output_interchange(self, parent_cell, instance_name, port, idx=None):
        name = ConnectionModel.CONSTANT_NETS[self.value]
        parent_cell.connect_net_to_instance(name, instance_name, port, idx)


class Wire(ConnectionModel):
    """ Represents a single wire connection. """

    __slots__ = ('wire', )

    def __init__(self, wire):
        super().__init__()
        self.wire = wire

    def __str__(self):
        return ConnectionModel.NET_RENAME_MAP.get(self.wire, self.wire)

    def __repr__(self):
        return f'Wire({repr(self.wire)})'

    def __iter__(self):
        yield (None, self.wire)

    def output_interchange(self, parent_cell, instance_name, port, idx=None):
        net_name = unescape_verilog_name(self.__str__())

        if net_name == "1'b1":
            net_name = ConnectionModel.CONSTANT_NETS[1]
        elif net_name == "1'b0":
            net_name = ConnectionModel.CONSTANT_NETS[0]

        parent_cell.connect_net_to_instance(net_name, instance_name, port, idx)


class Bus(ConnectionModel):
    """ Represents a vector wire connection.

    Arguments
    ---------
    wires : list of Constant or Wire objects.

    """

    __slots__ = ('wires', )

    def __init__(self, wires):
        super().__init__(bus_width=len(wires))
        self.wires = wires

    def __str__(self):
        return '{' + ', '.join(str(wire) for wire in reversed(self.wires)) + '}'

    def __repr__(self):
        return f'Bus({repr(self.wires)})'

    def __iter__(self):
        return ((idx, w[1]) for idx, wire in enumerate(self.wires) for w in wire)

    def output_interchange(self, parent_cell, instance_name, port):
        for idx, wire in enumerate(self.wires):
            wire.output_interchange(parent_cell, instance_name, port, idx)


class NoConnect(ConnectionModel):
    """ Represents an unconnected port. """
    __slots__ = ()

    def __init__(self):
        super().__init__()


class WireAssignsBimap():
    """ Bidirectional map of sink wires to source wires modelling wires.

    Provides methods to add and remove assignments to the bimap.

    Supports having multiple sources per sink in the event of ambiguous models.
    Extra sources must be removed before final wire assignments can be
    generated.

    """

    def __init__(self):
        self.sink_to_source_wires = defaultdict(set)
        self.source_to_sink_wires = defaultdict(set)

    def add_wire(self, sink_wire, src_wire):
        """
        Add a wire assignment to the bimap.

        Models the verilog:
        assign <sink_wire> = <source_wire>;
        """
        self.sink_to_source_wires[sink_wire].add(src_wire)
        self.source_to_sink_wires[src_wire].add(sink_wire)

    def yield_wires(self):
        """
        Yields (sink, source) pairs.

        AssertionError : If multiple sources are currently defined for
        this sink.
        """
        for sink_wire, source_wires in self.sink_to_source_wires.items():
            assert len(source_wires) == 1, (sink_wire, source_wires)

            yield sink_wire, list(source_wires)[0]

    def is_sink(self, wire):
        """ Is the wire a sink wire? """
        return wire in self.sink_to_source_wires

    def is_source(self, wire):
        """ Is the wire a source wire? """
        return wire in self.source_to_sink_wires

    def get_source_for_sink(self, wire):
        """ Get the root source for a specified sink.

        In the event that the source is also a sink, returns the source of
        that wire, repeated until the root is found.
        """
        while self.is_sink(wire):
            wires = self.sink_to_source_wires[wire]
            assert len(wires) == 1, wires
            wire = list(wires)[0]

        return wire

    def find_sources_from_sink(self, sink_wire):
        """ Return a set of sources from the sink, empty if there are no sources. """
        return self.sink_to_source_wires[sink_wire]

    def find_sinks_from_source(self, source_wire):
        """ Return a set of sinks from the source, empty if there are no sink. """
        return self.source_to_sink_wires[source_wire]

    def remove_source(self, source_wire):
        """ Remove a source from the map.

        Generates an AssertionError if the last source from a sink is removed.

        """
        if source_wire not in self.source_to_sink_wires:
            return

        for sink in self.source_to_sink_wires[source_wire]:
            other_source_wires = self.sink_to_source_wires[sink]
            if len(other_source_wires) == 1 and source_wire == other_source_wires[0]:
                raise AssertionError(source_wire)

            other_source_wires.remove(source_wire)

        del self.source_to_sink_wires[source_wire]

    def remove_sink(self, sink_wire):
        """ Remove a sink from the map. """
        if sink_wire not in self.sink_to_source_wires:
            return

        for source_wire in self.sink_to_source_wires[sink_wire]:
            self.source_to_sink_wires[source_wire].remove(sink_wire)
        del self.sink_to_source_wires[sink_wire]

    def merge_wire_assigns_dict(self, wire_assigns_dict):
        """ Add additional wire assigns in the form of a sink to source list map. """
        merge_exclusive_dicts(self.sink_to_source_wires, wire_assigns_dict)
        for sink_wire, source_wires in wire_assigns_dict.items():
            for source_wire in source_wires:
                self.source_to_sink_wires[source_wire].add(sink_wire)
