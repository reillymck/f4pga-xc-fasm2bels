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

import functools
import json
import os


def make_bus(wires):
    """ Combine bus wires into a consecutive bus.

    Args:
        wires ([str]): Takes list of wire names.

    Returns list of (wire/bus name, max bus wire count).

    If the wire is NOT a bus, then max bus wire count will be None.
    If the wire was part of a bus, then max bus wire count will be the maximum
    observed bus index.  It is assumed that all buses will be sized as
    [max:0].

    >>> list(make_bus(['A', 'B']))
    [('A', None), ('B', None)]
    >>> list(make_bus(['A[0]', 'A[1]', 'B']))
    [('A', 1), ('B', None)]
    >>> list(make_bus(['A[0]', 'A[1]', 'B[0]']))
    [('A', 1), ('B', 0)]

    """
    output = {}
    buses = {}

    for w in wires:
        widx = w.rfind('[')
        if widx != -1 and w[-1] == ']':

            bus = w[0:widx]
            idx = int(w[widx + 1:-1])

            if bus not in buses:
                buses[bus] = []

            buses[bus].append(idx)
        else:
            output[w] = None

    for bus, values in buses.items():
        output[bus] = max(values)

    for name in sorted(output):
        yield name, output[name]


def escape_verilog_name(name):
    """ Transform net names into escaped id and bus selection (if any)

    Args:
        name (str): Net name

    Returns:
        Escape verilog name

    >>> escape_verilog_name(
    ...     '$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4]')
    '\\\\$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf [4]'
    >>> escape_verilog_name(
    ...     '$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4:0]')
    '\\\\$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4:0] '
    >>> escape_verilog_name(
    ...     '$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4:0][0]')
    '\\\\$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4:0] [0]'
    >>> escape_verilog_name(
    ...     'test')
    '\\\\test '
    """

    idx = name.rfind('[')
    bus_idx = None
    if idx != -1 and name[-1] == ']':
        try:
            bus_idx = int(name[idx + 1:-1])
        except ValueError:
            pass

    if bus_idx is None:
        # Escape whole name
        return '\\' + name + ' '

    return '\\' + name[:idx] + ' ' + name[idx:]


def unescape_verilog_name(name):
    """ Unescapes verilog names.

    >>> s0 = '$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4]'
    >>> s1 = escape_verilog_name(s0)
    >>> s1
    '\\\\$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf [4]'
    >>> s2 = unescape_verilog_name(s1)
    >>> assert s0 == s2
    >>> s2
    '$abc$6513$auto$alumacc.cc:474:replace_alu$1259.B_buf[4]'

    >>> s0 = 'test'

    >>> s1 = escape_verilog_name(
    ...     'test')
    >>> s1
    '\\\\test '
    >>> s2 = unescape_verilog_name(s1)
    >>> assert s0 == s2
    >>> s2
    'test'

    """
    # TODO: This is pretty terrible. Maybe defer usage of verilog.primitives calling escape_verilog_name?
    if name[0] != '\\':
        return name
    parts = name[1:].rsplit(' ', 1)
    return parts[0] + parts[1]


def add_bel_attributes(db_root, site_name, site_obj, bel_obj):
    """
    This function fills the attributes of a given bel with information
    taken from the corresponding cells data definition from the database.
    """

    attrs_file = os.path.join(db_root, "cells_data", f"{site_name}_attrs.json")
    with open(attrs_file, "r") as attrs_file:
        attrs = json.load(attrs_file)

    for attr, attr_info in attrs.items():
        attr_type = attr_info["type"]
        attr_digits = attr_info["digits"]

        value = None
        if attr_type == "INT":
            value = site_obj.decode_multi_bit_feature(feature=attr)

            encoding_idx = attr_info["encoding"].index(value)
            value = attr_info["values"][encoding_idx]
        elif attr_type == "BIN":
            value = site_obj.decode_multi_bit_feature(feature=attr)
            value = f"{attr_digits}'b{value:0{attr_digits}b}"
        elif attr_type == "BOOL":
            value = '"TRUE"' if site_obj.has_feature(attr) else '"FALSE"'
        elif attr_type == "STR":
            for val in attr_info["values"]:
                if site_obj.has_feature(f"{attr}.{val}"):
                    value = f'"{val}"'

            if value is None:
                continue

        bel_obj.parameters[attr] = value


def add_site_ports(db_root, site_name, site_obj, bel_obj, filter_ports=[]):
    """
    This function fills the given site's sinks and sources with information
    taken from the corresponding cells data definition from the database.
    """

    ports_file = os.path.join(db_root, "cells_data", "{}_ports.json".format(site_name))

    with open(ports_file, "r") as ports_file:
        ports = json.load(ports_file)

    for port, port_data in ports.items():
        if any(port.startswith(filter_port) for filter_port in filter_ports):
            continue

        width = int(port_data["width"])
        direction = port_data["direction"]

        for i in range(width):
            if width > 1:
                port_name = "{}[{}]".format(port, i)
                wire_name = "{}{}".format(port, i)
            else:
                port_name = port
                wire_name = port

            if direction == "input" or direction == "clock":
                site_obj.add_sink(bel_obj, port_name, wire_name, bel_obj.bel, wire_name)
            else:
                assert direction == "output", direction
                site_obj.add_source(bel_obj, port_name, wire_name, bel_obj.bel, wire_name)


def make_inverter_path(wire, inverted):
    """ Create site pip path through an inverter. """
    inv = f'{wire}INV'
    if inverted:
        return [('site_pip', inv, f'{wire}_B'), ('inverter', inv)]
    return [('site_pip', inv, wire)]


@functools.lru_cache(maxsize=None)
def make_site_pin_map(site_pins):
    """ Create map of site pin names to tile wire names. """
    return {site_pin.name: site_pin.wire for site_pin in site_pins}


def merge_exclusive_sets(set_a, set_b):
    """ set_b into set_a after verifying that set_a and set_b are disjoint. """
    assert set_a.isdisjoint(set_b), (set_a & set_b)
    set_a |= set_b


def merge_exclusive_dicts(dict_a, dict_b):
    """ dict_b into dict_a after verifying that dict_a and dict_b have disjoint keys. """
    assert dict_a.keys().isdisjoint(dict_b.keys())
    dict_a.update(dict_b)


def pin_to_wire_and_idx(pin):
    """ Break pin name into wire name and vector index.

    Arguments
    ---------
    pin : str
        Pin name, with optional vector index.

    Returns
    -------
    wire : str
        Wire name
    idx : int
        Vector index

    >>> pin_to_wire_and_idx('A')
    ('A', None)
    >>> pin_to_wire_and_idx('A[0]')
    ('A', 0)
    >>> pin_to_wire_and_idx('A[1]')
    ('A', 1)

    """
    idx = pin.rfind('[')
    if idx == -1:
        return (pin, None)
    else:
        assert pin[-1] == ']'
        return (pin[:idx], int(pin[idx + 1:-1]))


def get_shift_for_feat(set_feature):
    """ 
    Get the shift for a set_feature.
    """
    value = set_feature.value
    if value == 0:
        return iter(())

    start = set_feature.start
    if start is None:
        assert value == 1
        assert set_feature.end is None
        return iter([0])

    if set_feature.end is None:
        assert value == 1
        return iter([start])

    assert start is not None
    assert start >= 0
    assert set_feature.end >= start
    shifts = [
        address for address in range(start, set_feature.end + 1)
        if ((value >> (address - start)) & 1)
    ]
    return iter(shifts)


def _decode_multi_bit_feature(set_features, feature):
    """
    Decodes a "multi-bit" fasm feature. If not present returns 0.

    >>> import fasm
    >>> set_features=[
    ...         fasm.SetFasmFeature(
    ...             feature="VAL", start=0, end=10, value=682,
    ...             value_format=None),
    ...     ]
    >>> _decode_multi_bit_feature(set_features, "VAL")
    682
    >>> set_features=[
    ...         fasm.SetFasmFeature(
    ...             feature="VAL", start=0, end=0, value=1,
    ...             value_format=None),
    ...         fasm.SetFasmFeature(
    ...             feature="VAL", start=2, end=2, value=1,
    ...             value_format=None),
    ...     ]
    >>> _decode_multi_bit_feature(set_features, "VAL")
    5
    >>> set_features=[
    ...         fasm.SetFasmFeature(
    ...             feature="VAL", start=0, end=1, value=2,
    ...             value_format=None),
    ...         fasm.SetFasmFeature(
    ...             feature="VAL", start=2, end=3, value=3,
    ...             value_format=None),
    ...     ]
    >>> _decode_multi_bit_feature(set_features, "VAL")
    14
    """
    value = 0
    for f in set_features:
        if not f.value or f.feature != feature:
            continue
        start = f.start
        if start is None:
            value |= 1
            continue
        end = f.end
        if end is None or start == end:
            value |= (1 << start)
            continue
        mask = (2 << end) - 1  # Mask bits [end:0]
        value |= (f.value << start) & mask

    return value
