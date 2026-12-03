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

from .verilog.primitives import Bel, Site

# =============================================================================


def insert_usr_access(top, db):
    """
    Inserts the USR_ACCESS site into the design if it exists on the part.
    cleanup_usr_access will remove it if it is not connected to the PL fabric.
    """
    assert "CFG_CENTER_MID" in db.get_tile_types()

    cfg_center_mid = [t for t in top.grid.tiles() if t.startswith("CFG_CENTER_MID")]
    assert len(cfg_center_mid) == 1, "Unexpected CFG_CENTER_MID count"
    tile = cfg_center_mid[0]

    gridinfo = top.grid.gridinfo_at_tilename(tile)
    tile_type = top.db.get_tile_type(gridinfo.tile_type)
    for site in tile_type.get_instance_sites(gridinfo):
        if site.prefix == "USR_ACCESS":
            usr_site = Site([], tile=tile, site=site)
            break
    else:
        assert False, "USR_ACCESS site type not found in CFG_CENTER_MID tile"

    usr_bel = Bel("USR_ACCESSE2", "USR_ACCESS")
    usr_bel.set_bel("USR_ACCESS")
    for pin in ("CFGCLK", "DATAVALID"):
        usr_site.add_source(usr_bel, pin, pin, usr_bel.bel, pin)

    for i in range(32):
        usr_site.add_source(usr_bel, f"DATA[{i}]", f"DATA{i}", usr_bel.bel, f"DATA{i}")
    usr_site.add_bel(usr_bel, usr_bel.name)
    usr_site.set_post_route_cleanup_function(cleanup_usr_access)
    top.add_site(usr_site)


def cleanup_usr_access(top, site):
    """
    Removes the USR_ACCESS site from the design if it is not connected to the PL fabric.
    """
    usr_bel = site.bel_map.get("USR_ACCESS")
    if usr_bel is None:
        return

    if any(
        s
        for source in site.sources
        for s in top.find_sinks_from_source(site, source)
        if s not in (0, 1)
    ):
        return

    top.remove_site(site)
