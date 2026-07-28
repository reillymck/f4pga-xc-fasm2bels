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

_conn : sqlite3.Connection = None
_c : sqlite3.Cursor = None

def init_utils(conn: sqlite3.Connection):
    global _conn, _c
    _conn = conn
    _c = conn.cursor()

"""
get_tile_type_pkey - avg: 98.94% hits: hits=6912659, misses=74136
get_wire_in_tile_pkey - avg: 1.00 hits: 5832213 misses: 1719
get_wire - avg: 0.04 hits: 321977 misses: 7683133
maybe_get_wire - avg: 0.17 hits: 1152863 misses: 5833932
get_node_pkey (No max size)- avg: 0.56 hits: 9387256 misses: 7418729 
get_node_pkey (max 131072) - avg: 0.39, hits=6582809, misses=10223176

GWC res: perc = 20.39% CacheInfo(hits=617252, misses=2409633, maxsize=None, currsize=2409633)
get_wire_in_tile_pkey hit %: 99.94%. info: CacheInfo(hits=6987949, misses=4417, maxsize=None, currsize=4417)
get_tile_type_pkey hit %: 98.94%. info: CacheInfo(hits=6912659, misses=74136, maxsize=None, currsize=74136)
get_wire_cached hit %: 82.95%. info: CacheInfo(hits=293694, misses=60353, maxsize=None, currsize=60353)
"""

@functools.lru_cache(maxsize=None)
def get_tile_type_pkey(tile):
    _c.execute('SELECT pkey, tile_type_pkey FROM phy_tile WHERE name = ?',
                    (tile, ))
    return _c.fetchone()


@functools.lru_cache(maxsize=None)
def get_wire_in_tile_pkey(tile_type_pkey, wire_name):
    _c.execute(
        'SELECT pkey FROM wire_in_tile WHERE name = ? AND phy_tile_type_pkey = ?',
        (wire_name, tile_type_pkey))
    result = _c.fetchone()
    return result[0] if result is not None else None


# @functools.lru_cache(maxsize=None)
def get_wire(phy_tile_pkey, wire_in_tile_pkey):
    _c.execute(
        "SELECT pkey, node_pkey FROM wire WHERE wire_in_tile_pkey = ? AND phy_tile_pkey = ?;",
        (
            wire_in_tile_pkey,
            phy_tile_pkey,
        ))
    return _c.fetchone()

@functools.lru_cache(maxsize=131072)
def get_wire_cached(phy_tile_pkey, wire_in_tile_pkey):
    _c.execute(
        "SELECT pkey, node_pkey FROM wire WHERE wire_in_tile_pkey = ? AND phy_tile_pkey = ?;",
        (
            wire_in_tile_pkey,
            phy_tile_pkey,
        ))
    return _c.fetchone()

# @functools.lru_cache(maxsize=None)
def maybe_get_wire(tile, wire):
    phy_tile_pkey, tile_type_pkey = get_tile_type_pkey(tile)

    wire_in_tile_pkey = get_wire_in_tile_pkey(tile_type_pkey, wire)
    if wire_in_tile_pkey is None:
        return None

    res = get_wire(phy_tile_pkey, wire_in_tile_pkey)
    return res[0] if res is not None else None


# @functools.lru_cache(maxsize=None)
def get_node_pkey(wire_pkey):
    _c.execute("SELECT node_pkey FROM wire WHERE pkey = ?", (wire_pkey, ))
    return _c.fetchone()[0]


def get_wires_in_node(node_pkey):
    _c.execute("SELECT pkey FROM wire WHERE node_pkey = ?", (node_pkey, ))
    return _c.fetchall()


def get_wire_rows_in_node(node_pkey, fields="*"):
    _c.execute(f"SELECT {fields} FROM wire WHERE node_pkey = ?", (node_pkey, ))
    return _c.fetchall()


def get_filtered_wire_rows_in_node(node_pkey, exclude_wire_pkey, fields="*"):
    _c.execute(f"SELECT {fields} FROM wire WHERE node_pkey = ? AND pkey != ?", (node_pkey, exclude_wire_pkey))
    return _c.fetchall()


def get_tile_type(tile_name):
    _c.execute(
        """
SELECT name FROM tile_type WHERE pkey = (
    SELECT tile_type_pkey FROM phy_tile WHERE name = ?);""", (tile_name, ))

    return _c.fetchone()[0]


def get_wire_pkey(tile_name, wire):
    _c.execute(
        """
WITH selected_tile(phy_tile_pkey, tile_type_pkey) AS (
  SELECT
    pkey,
    tile_type_pkey
  FROM
    phy_tile
  WHERE
    name = ?
)
SELECT
  wire.pkey
FROM
  wire
WHERE
  wire.phy_tile_pkey = (
    SELECT
      selected_tile.phy_tile_pkey
    FROM
      selected_tile
  )
  AND wire.wire_in_tile_pkey = (
    SELECT
      wire_in_tile.pkey
    FROM
      wire_in_tile
    WHERE
      wire_in_tile.name = ?
      AND wire_in_tile.phy_tile_type_pkey = (
        SELECT
          tile_type_pkey
        FROM
          selected_tile
      )
  );
""", (tile_name, wire))

    results = _c.fetchone()
    assert results is not None, (tile_name, wire)
    return results[0]
