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

from collections import defaultdict

from .verilog.primitives import Site, Bel


def process_idelayctrl(top, tile):
    gridinfo = top.grid.gridinfo_at_tilename(tile)
    tile_type = top.db.get_tile_type(gridinfo.tile_type)

    idelayctrl_sites = [
        site for site in tile_type.get_instance_sites(gridinfo) if site.type == 'IDELAYCTRL'
    ]
    assert len(idelayctrl_sites) == 1, tile

    site = Site([], tile=tile, site=idelayctrl_sites[0])

    idelayctrl = Bel('IDELAYCTRL')
    idelayctrl.set_bel('IDELAYCTRL')
    site.add_source(idelayctrl, 'RDY', 'RDY', idelayctrl.bel, 'RDY')
    site.add_sink(idelayctrl, 'RST', 'RST', idelayctrl.bel, 'RST')
    site.add_sink(idelayctrl, 'REFCLK', 'REFCLK', idelayctrl.bel, 'REFCLK')
    site.add_bel(idelayctrl)

    top.add_site(site)


def process_bufr(top, tile, bufr, features):
    "Process BUFR features into Site + Bel"
    set_features = set()
    for f in features:
        parts = f.feature.split('.')
        set_features.add('.'.join(parts[2:]))

    if 'IN_USE' not in set_features:
        return
    set_features.remove('IN_USE')
    # Only BUFR_DIVIDE supported right now
    assert len(set_features) == 1, set_features

    site_name = features[0].feature.split('.')[1]
    y = int(site_name.rsplit('Y', 1)[1])
    y_offset = int(tile.rsplit('Y', 1)[1]) - 26
    assert y_offset % 52 == 0, (tile, site_name)
    y_offset = y_offset // 52
    y += 4 * y_offset

    site_name = f'BUFR_X0Y{y}'

    gridinfo = top.grid.gridinfo_at_tilename(tile)

    tile_type = top.db.get_tile_type(gridinfo.tile_type)
    for site in tile_type.get_instance_sites(gridinfo):
        if site.name == site_name:
            bufr_site = Site(features, site=site)
            break
    else:
        assert False, (tile, site_name, "Not found in db")

    bufr = Bel('BUFR')
    bufr.set_bel('BUFR')

    bufr.parameters["BUFR_DIVIDE"] = set_features.pop().split(".")[-1]
    for sink in ('CE', 'CLR', 'I'):
        bufr_site.add_sink(bufr, sink, sink, bufr.bel, sink)
    bufr_site.add_source(bufr, 'O', 'O', bufr.bel, 'O')
    bufr_site.add_bel(bufr)
    top.add_site(bufr_site)


def process_hclk_ioi3(conn, top, tile, features):
    bufrs = defaultdict(list)
    for f in features:
        if f.value == 0:
            continue

        if 'HCLK_IOI_IDELAYCTRL_REFCLK' in f.feature:
            process_idelayctrl(top, tile)
            continue

        parts = f.feature.split('.')

        if parts[1].startswith("BUFR"):
            bufrs[parts[1]].append(f)

        elif parts[1] == 'VREF':
            # HCLK_IOI3_X113Y26.VREF.V_675_MV
            tile, vref_str, vref_value = parts
            assert vref_str == 'VREF', f
            v_str, value, mv_str = vref_value.split('_')
            assert v_str == 'V', f
            assert mv_str == 'MV', f

            iobank = top.find_iobank(tile.split('_')[-1])

            top.add_extra_tcl_line(
                'set_property INTERNAL_VREF 0.{VREF} [get_iobanks {iobank}]'.format(VREF=value,
                                                                                    iobank=iobank))

    for bufr, bufr_features in bufrs.items():
        process_bufr(top, tile, bufr, bufr_features)
