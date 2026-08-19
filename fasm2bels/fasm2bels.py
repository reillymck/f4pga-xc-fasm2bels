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
""" 
Converts FASM out into BELs and nets.

If given [--bit_file bitstream] argument, will convert bitstream to FASM first,
then convert FASM to BELs and nets.

The BELs will be Xilinx tech primatives.
The nets will be wires and the route those wires takes.

Output is a Verilog file and a XDC TCL script.  Procedure to load the output
into Vivado is roughly:
    create_project -force -part <part> design design
    read_verilog <verilog file name>
    synth_design -top top
    source <tcl script file name>
"""

import argparse
import csv
from collections import defaultdict
import gc
import os.path
import sqlite3
import subprocess
import sys
import tempfile
import json
import os
import tracemalloc

gc.disable()

import fasm
import fasm.output
from fasm import SetFasmFeature
from prjxray import fasm_disassembler
from prjxray import bitstream
from rr_graph.capnp import graph2 as capnp_graph2
import prjxray.db

TRACEMEM = os.environ.get('FASM2BELS_TRACEMEM', '0') == '1'
if TRACEMEM:
    tracemalloc.start()  # Start tracing memory allocations

from .net_map import create_net_list

from .models.verilog.primitives import Module
from .models.cmt_models import process_cmt_upper_t, process_cmt_lower_b
from .models.bram_models import process_bram
from .models.cfg_models import insert_usr_access
from .models.clb_models import process_clb
from .models.clk_models import process_hrow, process_bufg
from .models.iob_models import process_iobs, ibufs_append_iostandard_params
from .models.ioi_models import process_ioi
from .models.hclk_ioi3_models import process_hclk_ioi3
from .models.pss_models import maybe_insert_ps7
from .models.gtp_common_models import process_gtp_common
from .models.gtp_channel_models import process_gtp_channel
from .models.pcie_models import process_pcie
from .models.dsp_models import process_dsp

from .database.create_channels import create_channels
from .database.connection_database_cache import DatabaseCache
from .database.connection_db_utils import (get_tile_type, init_utils, get_tile_wires,
                                           get_named_tile_wires)
from .database.verify_db import verify_db

from .lib.parse_pcf import parse_simple_pcf
from .lib.parse_xdc import parse_simple_xdc
from .lib import eblif
from .lib import vpr_io_place
from .lib.interchange import output_interchange

CONSERVE_RAM = False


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


def null_process(conn, top, tile, tiles):
    return


PROCESS_TILE = {
    'DSP_L': process_dsp,
    'DSP_R': process_dsp,
    'CLBLL_L': process_clb,
    'CLBLL_R': process_clb,
    'CLBLM_L': process_clb,
    'CLBLM_R': process_clb,
    'INT_L': null_process,
    'INT_R': null_process,
    'LIOB33': process_iobs,
    'RIOB33': process_iobs,
    'LIOB33_SING': process_iobs,
    'RIOB33_SING': process_iobs,
    'LIOI3': process_ioi,
    'RIOI3': process_ioi,
    'LIOI3_SING': process_ioi,
    'RIOI3_SING': process_ioi,
    'LIOI3_TBYTESRC': process_ioi,
    'RIOI3_TBYTESRC': process_ioi,
    'LIOI3_TBYTETERM': process_ioi,
    'RIOI3_TBYTETERM': process_ioi,
    'HCLK_L': null_process,
    'HCLK_R': null_process,
    'HCLK_L_BOT_UTURN': null_process,
    'HCLK_R_BOT_UTURN': null_process,
    'CLK_BUFG_REBUF': null_process,
    'CLK_BUFG_BOT_R': process_bufg,
    'CLK_BUFG_TOP_R': process_bufg,
    'CLK_HROW_BOT_R': process_hrow,
    'CLK_HROW_TOP_R': process_hrow,
    'HCLK_CMT': null_process,
    'HCLK_CMT_L': null_process,
    'HCLK_IOI3': process_hclk_ioi3,
    'BRAM_L': process_bram,
    'BRAM_R': process_bram,
    'CMT_TOP_R_UPPER_T': process_cmt_upper_t,
    'CMT_TOP_L_UPPER_T': process_cmt_upper_t,
    'CMT_TOP_R_LOWER_B': process_cmt_lower_b,
    'CMT_TOP_L_LOWER_B': process_cmt_lower_b,
    'CFG_CENTER_MID': null_process,
    'GTP_COMMON': process_gtp_common,
    'GTP_COMMON_MID_LEFT': process_gtp_common,
    'GTP_COMMON_MID_RIGHT': process_gtp_common,
    'GTP_CHANNEL_0': process_gtp_channel,
    'GTP_CHANNEL_1': process_gtp_channel,
    'GTP_CHANNEL_2': process_gtp_channel,
    'GTP_CHANNEL_3': process_gtp_channel,
    'GTP_CHANNEL_0_MID_LEFT': process_gtp_channel,
    'GTP_CHANNEL_1_MID_LEFT': process_gtp_channel,
    'GTP_CHANNEL_2_MID_LEFT': process_gtp_channel,
    'GTP_CHANNEL_3_MID_LEFT': process_gtp_channel,
    'GTP_CHANNEL_0_MID_RIGHT': process_gtp_channel,
    'GTP_CHANNEL_1_MID_RIGHT': process_gtp_channel,
    'GTP_CHANNEL_2_MID_RIGHT': process_gtp_channel,
    'GTP_CHANNEL_3_MID_RIGHT': process_gtp_channel,
    'GTP_INT_INTERFACE': null_process,
    'GTP_INT_INTERFACE_L': null_process,
    'GTP_INT_INTERFACE_R': null_process,
    'GTP_INT_INTERFACE_R': null_process,
    'INT_INTERFACE_L': null_process,
    'INT_INTERFACE_R': null_process,
    'IO_INT_INTERFACE_L': null_process,
    'IO_INT_INTERFACE_R': null_process,
    'PCIE_BOT': process_pcie,
}


def process_tile(top, tile, tile_features):
    """ Process a tile emits BELs to module top. """
    tile_type = get_tile_type(tile)

    PROCESS_TILE[tile_type](top.conn, top, tile, tile_features)


# A map of wires that require "SING" in their name for [LR]IOI3_SING tiles.
IOI_SING_WIRES = {
    "IOI_IOCLK0": "IOI_SING_IOCLK0",
    "IOI_IOCLK1": "IOI_SING_IOCLK1",
    "IOI_IOCLK2": "IOI_SING_IOCLK2",
    "IOI_IOCLK3": "IOI_SING_IOCLK3",
    "IOI_LEAF_GCLK0": "IOI_SING_LEAF_GCLK0",
    "IOI_LEAF_GCLK1": "IOI_SING_LEAF_GCLK1",
    "IOI_LEAF_GCLK2": "IOI_SING_LEAF_GCLK2",
    "IOI_LEAF_GCLK3": "IOI_SING_LEAF_GCLK3",
    "IOI_LEAF_GCLK4": "IOI_SING_LEAF_GCLK4",
    "IOI_LEAF_GCLK5": "IOI_SING_LEAF_GCLK5",
    "IOI_RCLK_FORIO0": "IOI_SING_RCLK_FORIO0",
    "IOI_RCLK_FORIO1": "IOI_SING_RCLK_FORIO1",
    "IOI_RCLK_FORIO2": "IOI_SING_RCLK_FORIO2",
    "IOI_RCLK_FORIO3": "IOI_SING_RCLK_FORIO3",
    "IOI_TBYTEIN": "IOI_SING_TBYTEIN",
}


def process_set_feature(top, set_feature):
    """
    Processes fasm features as they are read from the file and modifies them
    if it is required.
    """
    # Get tile name
    parts = set_feature.feature.split(".")
    tile = parts[0]

    if len(parts) != 3:
        # Return unchanged feature
        return tile, set_feature

    # Some wires in [LR]IOI3_SING tiles have different names than in regular
    # IOI3 tiles. Rename them in PIP features.
    if "IOI3_SING" in tile:
        # Rename wires
        wires = [tile]
        for wire in parts[1:]:
            # The connection database contains only wires with suffix "0" for
            # SING tiles. Change the wire name accordingly.
            wire = wire.replace("_1", "_0")
            wire = wire.replace("ILOGIC1", "ILOGIC0")
            wire = wire.replace("IDELAY1", "IDELAY0")
            wire = wire.replace("OLOGIC1", "OLOGIC0")

            # Add the "SING" part to wire name if applicable.
            if wire in IOI_SING_WIRES:
                wire = IOI_SING_WIRES[wire]

            wires.append(wire)

        # Return the modified PIP feature
        feature = '.'.join(wires)
        parts = wires
        set_feature = SetFasmFeature(feature=feature,
                                     start=set_feature.start,
                                     end=set_feature.end,
                                     value=set_feature.value,
                                     value_format=set_feature.value_format)

    if set_feature.value == 1:
        top.maybe_add_pip(set_feature.feature, parts)

    return tile, set_feature


def find_io_standards(feature):
    """ Scan given feature and return list of possible IOSTANDARDs. """

    if 'IOB' not in feature:
        return

    for part in feature.split('.'):
        if 'LVCMOS' in part or 'LVTTL' in part:
            return part.split('_')


def bit2fasm(db_root, db, grid, bit_file, fasm_file, bitread, part):
    """ Convert bitstream to FASM file. """
    part_yaml = os.path.join(db_root, part, 'part.yaml')
    with tempfile.NamedTemporaryFile() as f:
        bits_file = f.name
        subprocess.check_output(
            f'{bitread} --part_file {part_yaml} -o {bits_file} -z -y {bit_file}', shell=True)

        disassembler = fasm_disassembler.FasmDisassembler(db)

        with open(bits_file) as f:
            bitdata = bitstream.load_bitdata(f)

    model = fasm.output.merge_and_sort(
        disassembler.find_features_in_bitstream(bitdata, verbose=True),
        zero_function=disassembler.is_zero_feature,
        sort_key=grid.tile_key,
    )

    with open(fasm_file, 'w') as f:
        print(fasm.fasm_tuple_to_string(model, canonical=False), end='', file=f)


def load_io_sites(db_root, part, pcf, xdc, eblif, top):
    """ Load map of sites to signal names from pcf or eblif and part pin definitions.

    Args:
        db_root (str): Path to database root folder
        part (str): Part name being targeted.
        pcf (str): Full path to pcf file for this bitstream.
        xdc (str): Full path to xdc file for this bitstream.
        eblif (str): Parsed contents of EBLIF file.

    Returns:
        Dict from pad site name to net name.

    """
    pin_to_signal = {}
    if pcf:
        with open(pcf) as f:
            for pcf_constraint in parse_simple_pcf(f):
                assert pcf_constraint.pad not in pin_to_signal, pcf_constraint.pad
                pin_to_signal[pcf_constraint.pad] = pcf_constraint.net

    if xdc:
        with open(xdc) as f:
            for xdc_constraint in parse_simple_xdc(f):
                assert xdc_constraint.pad not in pin_to_signal, xdc_constraint.pad
                pin_to_signal[xdc_constraint.pad] = xdc_constraint.net
                top.add_iosettings_from_xdc(xdc_constraint)

    if eblif:
        io_place = vpr_io_place.IoPlace()
        io_place.read_io_loc_pairs(eblif)
        for net, pad in io_place.net_to_pad:
            if pad not in pin_to_signal:
                pin_to_signal[pad] = net
            elif net != pin_to_signal[pad]:
                pad_info = f"{pad}:\n{net}\n{pin_to_signal[pad]}"
                print(f"ERROR: Conflicting pin constraints for pad {pad_info}", file=sys.stderr)
                sys.exit(1)

    site_to_signal = {}

    with open(os.path.join(db_root, part, 'package_pins.csv')) as f:
        for d in csv.DictReader(f):
            if d['pin'] in pin_to_signal:
                site_to_signal[d['site']] = pin_to_signal[d['pin']]
                del pin_to_signal[d['pin']]

    assert len(pin_to_signal) == 0, pin_to_signal.keys()

    return site_to_signal


def load_net_list(conn, vpr_capnp_schema_dir, rr_graph_file, route_file, vpr_grid_map):
    capnp_graph = capnp_graph2.Graph(
        rr_graph_schema_fname=os.path.join(vpr_capnp_schema_dir, 'rr_graph_uxsdcxx.capnp'),
        input_file_name=rr_graph_file,
        build_pin_edges=False,
        rebase_nodes=False,
        filter_nodes=False,
        load_nodes=False,
    )
    graph = capnp_graph.graph

    net_map = {}
    with open(route_file) as f:
        for net in create_net_list(conn, graph, f, vpr_grid_map):
            net_map[net.wire_pkey] = net.name

    return net_map


def parse_args():
    "Parse the command line arguments and error check option combos."
    parser = argparse.ArgumentParser(prog="fasm2bels.py", description=__doc__)
    parser.add_argument(
        '--connection_database',
        required=True,
        help="Path to SQLite3 database for given FASM file part. (Created if it doesn't exist).")
    parser.add_argument('--db_root',
                        required=True,
                        help="Path to prjxray database for given FASM file part.")
    parser.add_argument('--fasm_file', help="FASM file to convert BELs and routes.", required=True)
    parser.add_argument('--part', help="Name of part being targeted.", required=True)

    behavior_group = parser.add_argument_group(
        "Behavior", "Fasm2bels behavioral options and default overrides")
    behavior_group.add_argument('--allow_orphan_sinks',
                                action='store_true',
                                help="Allow sinks to have no connection.")
    behavior_group.add_argument(
        '--prune-unconnected-ports',
        action='store_true',
        help="Prune top-level I/O ports that are not connected to any logic.")
    behavior_group.add_argument('--allow-non-dedicated-clk-routes',
                                action='store_true',
                                help="Effectively sets CLOCK_DEDICATED_ROUTE to FALSE on all nets.")
    behavior_group.add_argument(
        '--iostandard',
        help="Change the default IOSTANDARD to use for IO buffers, if not provided in constraints.")
    behavior_group.add_argument(
        '--drive',
        type=int,
        help="Change the default DRIVE to use for IO buffers, if not provided in constraints.")
    behavior_group.add_argument('--top', default="top", help="Root level module name. Default: top")

    preprocessing_group = parser.add_argument_group(
        "Preprocessing",
        "Preprocess the bitstream to generate fasm_file. If used, both args must be provided.")
    preprocessing_group.add_argument('--bit_file', help="Bitstream file to convert to FASM.")
    preprocessing_group.add_argument(
        '--bitread', help="Path to bitread executable, required if --bit_file is provided.")

    xdc_group = parser.add_argument_group(
        "Hardware Constraints", "Design-specific hardware constraints to augment FASM processing.")
    xdc_group.add_argument('--pcf', help="Mapping of top-level pins to pads, PCF format.")
    xdc_group.add_argument('--input_xdc', help="Mapping of top-level pints to pads, XDC format.")
    xdc_group.add_argument('--eblif', help="EBLIF file used to generate design")

    vpr_group = parser.add_argument_group(
        "VPR",
        "VPR routing information to map site wires to net names. If used, all args must be provided."
    )
    vpr_group.add_argument('--route_file', help="VPR route output file.")
    vpr_group.add_argument('--rr_graph', help="Real or virt xc7 graph")
    vpr_group.add_argument('--vpr_capnp_schema_dir', help="VPR capnp schemas directory.")
    vpr_group.add_argument('--vpr_grid_map', help="VPR grid to Canonical grid map")

    output_group = parser.add_argument_group("Output", "Output files generated by fasm2bels.")
    output_group.add_argument('--verilog_file', help="Filename of output verilog file")
    output_group.add_argument('--xdc_file', help="Filename of output xdc constraints file.")

    capnp_group = parser.add_argument_group(
        "Interchange",
        "Interchange output files generated by fasm2bels. If used, all args must be provided.")
    capnp_group.add_argument('--logical_netlist',
                             help="Filename of output interchange logical netlist capnp.")
    capnp_group.add_argument('--physical_netlist',
                             help="Filename of output interchange physical netlist capnp.")
    capnp_group.add_argument('--interchange_xdc', help="Filename of output interchange XDC.")
    capnp_group.add_argument('--interchange_capnp_schema_dir',
                             help="Folder containing interchange capnp definitions.")

    args = parser.parse_args()

    vpr = set((args.route_file, args.rr_graph, args.vpr_capnp_schema_dir, args.vpr_grid_map))
    vpr -= set((None, ))
    if vpr and len(vpr) != 4:
        parser.error(
            "If any VPR arguments are provided, all must be provided: --route_file, --rr_graph, --vpr_capnp_schema_dir, --vpr_grid_map"
        )

    prep = set((args.bit_file, args.bitread)) - set((None, ))
    if prep and len(prep) != 2:
        parser.error(
            "If any preprocessing arguments are provided, both must be provided: --bit_file, --bitread"
        )

    verilog_xdc = set((args.verilog_file, args.xdc_file)) - set((None, ))
    if verilog_xdc and len(verilog_xdc) != 2:
        parser.error(
            "Both verilog and xdc output desinations must be provided: --verilog_file, --xdc_file")

    interchange = set((args.logical_netlist, args.physical_netlist, args.interchange_xdc,
                       args.interchange_capnp_schema_dir))
    interchange -= set((None, ))
    if interchange and len(interchange) != 4:
        parser.error(
            "If any interchange arguments are provided, all must be provided: --logical_netlist, --physical_netlist, --interchange_xdc, --interchange_capnp_schema_dir"
        )

    if not verilog_xdc and not interchange:
        parser.error(
            "At least one output format must be provided: [--verilog_file, --xdc_file] and/or [--logical_netlist, --physical_netlist, --interchange_xdc, --interchange_capnp_schema_dir]"
        )

    return args


def collect():
    gc.collect(2)

    # 4. Print the first 20 trapped cyclic objects
    print(f"Collected objects after function end scope:")
    for i, obj in enumerate(gc.garbage[:20]):
        print(f"[{i}] Type: {type(obj).__name__} | Preview: {str(obj)[:80]}")


def check_memory_usage():
    try:
        import resource  # Not supported for Windows. Not mandatory to run f2b.
    except ImportError:
        return

    multiplier = 1024 * 1024 if sys.platform == "linux" else 1024 * 1024 * 1024
    peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / multiplier

    print(f"Peak memory used: {peak_gb:.3f} GB")


def main():
    args = parse_args()

    ####################### Fasm2bels database setup ##########################
    db_path = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    db_path = os.path.join(db_path, args.connection_database)

    if not os.path.exists(db_path):
        create_channels(args.db_root, args.part, args.connection_database)

    if CONSERVE_RAM:
        # Use this instead of DatabaseCache if you're low on RAM
        conn = sqlite3.connect(f'file:{args.connection_database}?mode=ro', uri=True)
        conn.execute("PRAGMA cache_size = -65536")
    else:
        # DB Cached in RAM. 1.7G+ for xc7a200t, 3.3G+ for xc7k410t
        db_cache = DatabaseCache(args.connection_database, read_only=True, progress=False)
        conn = db_cache.__enter__()
        db_cache.file_connection.close()

    verify_db(db_path, conn)
    init_utils(conn)

    db = prjxray.db.Database(args.db_root, args.part)
    grid = db.grid()
    # There seems to be nothing for gc to collect beyond this point
    # Top, Site, BEL will have cyclical references that the gc cleans up (after main return)
    # Needlessly running the gc to cleanup zero objects adds +20% runtime
    gc.collect(0)

    ####################### Optional Bitstream Preprocessing ##################
    if args.bit_file:
        bit2fasm(args.db_root, db, grid, args.bit_file, args.fasm_file, args.bitread, args.part)

    ####################### Known Hardware/Design Constraints #################
    top = Module(db, grid, conn, name=args.top)
    with open(os.path.join(args.db_root, args.part, 'part.json')) as f:
        part_data = json.load(f)
        top.set_io_banks(part_data['iobanks'])

    top.set_default_iostandard(args.iostandard, args.drive)

    if args.eblif:
        with open(args.eblif) as f:
            parsed_eblif = eblif.parse_blif(f)
        top.set_site_to_signal(
            load_io_sites(args.db_root, args.part, args.pcf, args.input_xdc, parsed_eblif, top))
        top.add_to_cname_map(parsed_eblif)
        top.make_iosettings_map(parsed_eblif)
        del parsed_eblif
    elif args.pcf or args.input_xdc:
        top.set_site_to_signal(
            load_io_sites(args.db_root, args.part, args.pcf, args.input_xdc, None, top))

    ####################### Known VPR Routing Information #####################
    if args.route_file:
        grid_map = defaultdict(list)
        with open(args.vpr_grid_map, 'r') as csv_grid_map:
            csv_reader = csv.DictReader(csv_grid_map)
            for row in csv_reader:
                vpr_x = int(row['vpr_x'])
                vpr_y = int(row['vpr_y'])
                can_x = int(row['canon_x'])
                can_y = int(row['canon_y'])

                grid_map[(vpr_x, vpr_y)].append((can_x, can_y))

        wire_to_net_map = load_net_list(conn, args.vpr_capnp_schema_dir, args.rr_graph,
                                        args.route_file, grid_map)
        top.set_net_map(wire_to_net_map)
        del csv_reader

    ####################### Begin Fasm2bels Processing ########################
    if TRACEMEM:
        mems = []
        current, init_peak = tracemalloc.get_traced_memory()
        start_snapshot = tracemalloc.take_snapshot()
        print(f"Initial Mem Peak: {init_peak / 10**6:.2f} MB. Current: {current / 10**6:.2f} MB.")
        tracemalloc.stop()
        tracemalloc.start()
        mems.append((init_peak, start_snapshot, "Initial"))
    tiles = defaultdict(list)
    for ln in fasm.parse_fasm_filename(args.fasm_file):
        if ln.set_feature:
            tile, set_feature = process_set_feature(top, ln.set_feature)
            tiles[tile].append(set_feature)

    if TRACEMEM:
        current, fasm_peak = tracemalloc.get_traced_memory()
        fasm_snapshot = tracemalloc.take_snapshot()
        print(f"Fasm Mem Peak: {fasm_peak / 10**6:.2f} MB. Current: {current / 10**6:.2f} MB.")
        tracemalloc.stop()
        tracemalloc.start()
        mems.append((fasm_peak, fasm_snapshot, "Fasm"))

    for tile, tile_features in tiles.items():
        process_tile(top, tile, tile_features)

    del tiles  # free up memory

    # Some sites are only detected from active connections. Preemptively add now,
    # and let the site cleanup function remove it if it is not used.
    # Check if the PS7 is present in the tilegrid. If so then insert it.
    maybe_insert_ps7(top, db, args.db_root)

    # USR_ACCESS is detectable by connections only, let the cleanup remove it
    insert_usr_access(top, db)

    if os.environ.get('FASM2BELS_PERFTEST', '0') == '1':
        info = get_named_tile_wires.cache_info()
        if info.misses:
            hit_perc = (info.hits / (info.hits + info.misses) * 100)
            print(f"get_named_tile_wires hit %: {hit_perc:.2f}%. info: {info}")

    get_named_tile_wires.cache_clear()  # not used beyond this point
    # free up memory if not needed for interchange output
    if not args.logical_netlist:
        get_wire_in_tile_pkey.cache_clear()
        get_tile_type_pkey.cache_clear()

    if TRACEMEM:
        current, tile_peak = tracemalloc.get_traced_memory()
        tile_snapshot = tracemalloc.take_snapshot()
        print(f"Tile Mem Peak: {tile_peak / 10**6:.2f} MB. Current: {current / 10**6:.2f} MB.")
        tracemalloc.stop()
        tracemalloc.start()
        mems.append((tile_peak, tile_snapshot, "Tile"))

    top.make_routes(args.allow_orphan_sinks)

    if TRACEMEM:
        current, routes_peak = tracemalloc.get_traced_memory()
        routes_snapshot = tracemalloc.take_snapshot()
        print(f"Routes Mem Peak: {routes_peak / 10**6:.2f} MB. Current: {current / 10**6:.2f} MB.")
        tracemalloc.stop()
        tracemalloc.start()
        mems.append((routes_peak, routes_snapshot, "Routes"))

    # Free up memory if not needed for interchange output
    if not args.logical_netlist:
        get_tile_wires.cache_clear()

    if args.prune_unconnected_ports:
        top.prune_unconnected_ports()
    else:  # Check if any got missed.
        missed = top.top_level_signal_nets - top.all_root
        if missed:
            print("WARNING: The following top-level ports were not successfully connected to" \
                 f" logic and will be excluded from the output files:\n{missed}")

    # IBUF IOSTANDARDS are checked here, after routing and pruning,
    # as we don't need to issue IOSTANDARD warnings/errors for
    # removed IBUFs (eg the PUDC pin)
    ibufs_append_iostandard_params(top)

    if args.allow_non_dedicated_clk_routes:
        top.add_extra_tcl_line("set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets]")

    ####################### Render Outputs ####################################
    top.finalize()

    if TRACEMEM:
        current, cleanup_peak = tracemalloc.get_traced_memory()
        cleanup_snapshot = tracemalloc.take_snapshot()
        print(
            f"Cleanup Mem Peak: {cleanup_peak / 10**6:.2f} MB. Current: {current / 10**6:.2f} MB.")
        tracemalloc.stop()
        tracemalloc.start()
        mems.append((cleanup_peak, cleanup_snapshot, "Cleanup"))

    if args.logical_netlist:  # Do this first to free up memory not needed for verilog/xdc output
        schema_dir = args.interchange_capnp_schema_dir
        with open(args.logical_netlist, 'wb') as f_log, \
                open(args.physical_netlist, 'wb') as f_phys, \
                open(args.interchange_xdc, 'w') as f_xdc:
            res = output_interchange(top, schema_dir, args.part, f_log, f_phys, f_xdc)
            if TRACEMEM:
                mems.append(res)

    if args.verilog_file:
        with open(args.verilog_file, 'w') as f:
            f.writelines(top.output_verilog())

        with open(args.xdc_file, 'w') as f:
            f.writelines(top.output_bel_locations())
            f.writelines(top.output_nets())
            f.writelines(top.output_disabled_drcs())
            f.writelines(top.output_extra_tcl())

    if TRACEMEM:
        current, output_peak = tracemalloc.get_traced_memory()
        # Take a snapshot of all memory allocations
        output_snapshot = tracemalloc.take_snapshot()
        # Optional: stop tracing
        tracemalloc.stop()
        print(
            f"Output Mem Peak: {output_peak / 10**6:.2f} MB. Current usage: {current / 10**6:.2f} MB."
        )
        mems.append((output_peak, output_snapshot, "Output"))
        sorted_mems = sorted(mems, key=lambda x: x[0], reverse=True)
        for peak_mem, snapshot, label in sorted_mems:
            print(f"{label} Peak Memory Usage: {peak_mem / 10**6:.2f} MB")
            # Display the top 25 memory allocations for this snapshot
            top_stats = snapshot.statistics('lineno')
            for stat in top_stats[:25]:
                print(str(stat).replace('/home/reilly/retime/third_party/fasm2bels/', ''))

    from .database.connection_db_utils import get_wire_in_tile_pkey, get_tile_type_pkey
    for func in (get_tile_wires, get_wire_in_tile_pkey, get_tile_type_pkey, get_named_tile_wires):
        if 'cache_info' in dir(func):
            if os.environ.get('FASM2BELS_PERFTEST', '0') == '1':
                info = func.cache_info()
                if info.misses:
                    hit_perc = (info.hits / (info.hits + info.misses) * 100)
                    print(f"{func.__name__} hit %: {hit_perc:.2f}%. info: {info}")
            func.cache_clear()  # Free up memory so gc does not iterate it

    check_memory_usage()
    # collect_cnt = gc.collect(2)
    # assert collect_cnt < 100, f"Many objects collected, revisit strategy of disabling gc"
    # Garbage collection for this function, for a large design, can take 10 seconds.
    gc.enable()


if __name__ == "__main__":
    main()
