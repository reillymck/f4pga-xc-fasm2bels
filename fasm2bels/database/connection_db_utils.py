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
import sqlite3
from array import array

_conn: sqlite3.Connection = None
_c: sqlite3.Cursor = None


def init_utils(conn: sqlite3.Connection):
    global _conn, _c, get_wire
    _conn = conn
    _c = conn.cursor()


@functools.lru_cache(maxsize=None)  # hit rate: 98.21% - hits=3928434, misses=71548
def get_tile_name_type(phy_tile_pkey):
    _c.execute(
        """
        SELECT pt.name, tt.name 
        FROM phy_tile pt
        JOIN tile_type tt ON pt.tile_type_pkey = tt.pkey
        WHERE pt.pkey = ?
        """,
        (phy_tile_pkey,),
    )
    return _c.fetchone()


@functools.lru_cache(maxsize=None)  # hit rate: 97.93% - hits=3498991, misses=74136
def get_tile_type_pkey(tile):
    _c.execute("SELECT pkey, tile_type_pkey FROM phy_tile WHERE name = ?", (tile,))
    return _c.fetchone()


@functools.lru_cache(maxsize=None)  # hit rate: 99.98% - hits=6983813, misses=1719
def get_wire_in_tile_pkey(tile_type_pkey, wire_name):
    sql = "SELECT pkey FROM wire_in_tile WHERE name = ? AND phy_tile_type_pkey = ?"
    _c.execute(sql, (wire_name, tile_type_pkey))
    result = _c.fetchone()
    return result[0] if result is not None else None


@functools.lru_cache(maxsize=None)
def get_tile_wires(phy_tile_pkey):
    """Returns (base, pkeys, nodes). Index with wire_in_tile_pkey - base."""
    sql_select = "SELECT wire_in_tile_pkey, pkey, node_pkey FROM wire WHERE phy_tile_pkey = ? "
    sql_order = "ORDER BY wire_in_tile_pkey"
    _c.execute(sql_select + sql_order, (phy_tile_pkey,))
    rows = _c.fetchall()
    base = rows[0][0]
    pkeys = array("i", (r[1] for r in rows))
    nodes = array("i", (r[2] for r in rows))
    return base, pkeys, nodes


@functools.lru_cache(maxsize=1)  # hit rate: 50.47% - hits=32791, misses=32179, currsize=1
def get_named_tile_wires(tile_name):
    """
    Returns a dictionary mapping wire_name -> (wire.pkey, wire.node_pkey)
    for all wires in the specified tile.

    This gets called by verilog.primitives.Site.integrate_site(). But, the main
    f2b routine pre-sorts features by tile, and then handles all sites in a tile
    at once. Hence the cache size of 1 to avoid refactoring nested function
    calls to manually cache/pass this result to the sites.
    """
    _c.execute(
        """
        SELECT
            wit.name,
            w.pkey,
            w.node_pkey
        FROM
            phy_tile pt
        JOIN
            wire w ON w.phy_tile_pkey = pt.pkey
        JOIN
            wire_in_tile wit ON wit.pkey = w.wire_in_tile_pkey
        WHERE
            pt.name = ?;
        """,
        (tile_name,),
    )

    return {row[0]: row[1:] for row in _c.fetchall()}


def maybe_get_pip_wires(tile, src_wire, sink_wire):
    phy_tile_pkey, tile_type_pkey = get_tile_type_pkey(tile)

    sink_wire_in_tile_pkey = get_wire_in_tile_pkey(tile_type_pkey, sink_wire)
    if sink_wire_in_tile_pkey is None:
        return None

    src_wire_in_tile_pkey = get_wire_in_tile_pkey(tile_type_pkey, src_wire)
    if src_wire_in_tile_pkey is None:
        return None

    base, pkeys, _ = get_tile_wires(phy_tile_pkey)

    return (pkeys[sink_wire_in_tile_pkey - base], pkeys[src_wire_in_tile_pkey - base])


def get_node_pkey(wire_pkey):
    "Always called with a valid wire_pkey"
    _c.execute("SELECT node_pkey FROM wire WHERE pkey = ?", (wire_pkey,))
    return _c.fetchone()[0]


def get_wires_in_node(node_pkey):
    sql = "SELECT pkey, phy_tile_pkey, wire_in_tile_pkey FROM wire WHERE node_pkey = ?"
    _c.execute(sql, (node_pkey,))
    return _c.fetchall()


def get_tile_type(tile_name):
    sel_namne = "SELECT name FROM tile_type WHERE pkey = "
    sel_tile_type_pkey = "(SELECT tile_type_pkey FROM phy_tile WHERE name = ?)"
    _c.execute(sel_namne + sel_tile_type_pkey, (tile_name,))
    return _c.fetchone()[0]


def get_tile_name_from_wire(wire_pkey):
    sql = "SELECT name FROM phy_tile WHERE pkey = (SELECT phy_tile_pkey FROM wire WHERE pkey = ?)"
    _c.execute(sql, (wire_pkey,))
    return _c.fetchone()[0]


def get_node_from_site_pins(site_inst_name, site_pin):
    sql = "SELECT w.node_pkey \
        FROM site_instance si JOIN wire_in_tile wit \
        JOIN site_pin sp ON sp.pkey = wit.site_pin_pkey \
        JOIN wire w ON w.phy_tile_pkey = si.phy_tile_pkey AND w.wire_in_tile_pkey = wit.pkey \
        WHERE si.name = ? AND sp.name = ?"

    return _c.execute(sql, (site_inst_name, site_pin)).fetchone()
