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

import unittest
from parameterized import parameterized
import os
import sys
import tempfile
import filecmp
import difflib
import itertools
import enum
import subprocess
import tarfile
from fasm2bels.fasm2bels import main


class PinConstraintType(enum.Enum):
    XDC = 0
    PCF = 1


test_names = ["simple_ff", "iddr", "oddr", "mmcm", "gtp", "pcie", "carry4", "pudc"]
pin_constraint_types = [PinConstraintType.XDC, PinConstraintType.PCF]

def verify_routes(lines_a, lines_b, temp_dir, top_v, part):
    """Extra effort beyond diff. Use vivado to see if the xdc routes actually differ."""
    lines_a = [line.strip() for line in lines_a if line.strip()]
    lines_b = [line.strip() for line in lines_b if line.strip()]

    # Verbatim compare cell properties
    golden_properties = {a for a in lines_a if a.startswith("set_property")}
    current_properties = {b for b in lines_b if b.startswith("set_property")}
    if golden_properties != current_properties:
        golden_extra = golden_properties - current_properties
        current_extra = current_properties - golden_properties
        sys.stderr.write(f"XDC files differ in properties. Mismatch: golden={golden_extra} current={current_extra}\n")
        return False



    # Compare routing, drc, extra tcl
    golden_routes = []
    current_routes = []
    golden = (iter(lines_a), golden_routes)
    current = (iter(lines_b), current_routes)
    # Parse Route clusters (set pin, set net, set route, set_property FIXED_ROUTE)
    for ln_iter, routes in (golden, current):
        ln = next(ln_iter, None)
        while ln is not None:
            if ln.startswith("set pin") or ln.startswith("set net"):
                route = []
                while not ln.startswith("set_property FIXED_ROUTE"):
                    route.append(ln)
                    ln = next(ln_iter, None)
                route.append(ln)
                routes.append(route)

            ln = next(ln_iter, None)

    if len(golden_routes) != len(current_routes):
        golden_routes = set(golden_routes)
        current_routes = set(current_routes)
        golden_extra = golden_routes - current_routes
        current_extra = current_routes - golden_routes
        sys.stderr.write(f"XDC files differ in routes. Mismatch: golden={golden_extra} current={current_extra}\n")
        return False

    # Sort by src pin or net name if no pin
    golden_routes = sorted(golden_routes, key=lambda x: x[0])
    current_routes = sorted(current_routes, key=lambda x: x[0])

    golden_tcl = []
    current_tcl = []
    for rh, lh in zip(golden_routes, current_routes):
        if rh[-2] != lh[-2]:
            golden_tcl.append(rh[-2].replace("set route ", "set route_rh ", 1))
            current_tcl.append(lh[-2].replace("set route ", "set route_lh ", 1))

    TCL_OUT_FILE = os.path.join(temp_dir, "verify_all_routes.tcl")
    with open(TCL_OUT_FILE, "w") as f:
        f.write(f"read_verilog {top_v}\n")
        f.write(f"set_part {part}\n")
        f.write("set_property design_mode GateLvl [current_fileset]\n")
        f.write("synth_design -top top\n\n")
        
        # Custom assertion proc for Vivado
        f.write("proc assert_routes_eq {lh rh} {\n")
        f.write("    if {$lh ne $rh} {\n")
        f.write("        puts \"ERROR: Route mismatch!\"\n")
        f.write("        puts \"Golden : $lh\"\n")
        f.write("        puts \"Current: $rh\"\n")
        f.write("        exit 1\n")
        f.write("    }\n")
        f.write("}\n\n")
        f.write("puts \"Starting route verification...\"\n\n")
        for routes in zip(golden_tcl, current_tcl):
            f.writelines(routes)
            f.write("assert_routes_eq $route_lh $route_rh\n\n")

    # Run Vivado in batch mode to verify routes
    vivado = os.environ.get('VIVADO_PATH') 
    assert vivado is not None, "VIVADO_PATH environmental variable was not set!"
    proc = subprocess.run([vivado, "-nolog", "-nojournal", "-mode", "batch", "-source", TCL_OUT_FILE])
    if proc.returncode:
        # Vivado process already prints failed route comparison.
        return False  # Vivado reported a mismatch
    return True  # All routes match


def unpack_tar(tar_file):
    tar = tarfile.open(name=tar_file, mode="r:gz")
    tar.extractall(path=os.path.dirname(tar_file))


class TestFasm2Bels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.channels_file = tempfile.NamedTemporaryFile(
            suffix='channels.db', delete=False)
        cls.channels_file.close()
        os.unlink(cls.channels_file.name)

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls.channels_file.name)

    @parameterized.expand(itertools.product(test_names, pin_constraint_types))
    def test_fasm2bels(self, test_name, pin_constraint_type):
        cur_dir = os.path.dirname(__file__)
        base_dir = os.path.join(cur_dir, '..')
        db_root = os.path.join(base_dir, 'third_party', 'prjxray-db', 'artix7')
        bitread = os.path.join(base_dir, 'third_party', 'prjxray', 'build',
                               'tools', 'bitread')
        bit_file = os.path.join(cur_dir, 'test_data', test_name,
                                '{}.bit'.format(test_name))
        pcf = os.path.join(cur_dir, 'test_data', test_name,
                           '{}.pcf'.format(test_name))
        xdc_input = os.path.join(cur_dir, 'test_data', test_name,
                                 '{}.xdc'.format(test_name))
        eblif = os.path.join(cur_dir, 'test_data', test_name,
                             '{}.eblif'.format(test_name))

        unpack_tar(os.path.join(cur_dir, 'test_data', test_name, "{}.tar.gz".format(test_name)))

        temp_dir = tempfile.mkdtemp(
            prefix="test_fasm2bels_{}_{}_".format(test_name,
                                                  pin_constraint_type.name),
            dir='/tmp')

        fasm_file = os.path.join(temp_dir, '{}.fasm'.format(test_name))

        iostandard = 'LVCMOS33'
        drive = '12'
        top = 'top'
        part = 'xc7a35tcpg236-1'

        generated_top_v = os.path.join(temp_dir, 'top_bit.v')
        generated_top_xdc = os.path.join(temp_dir, 'top_bit.xdc')
        interchange_netlist = os.path.join(temp_dir, 'top_bit.netlist')
        interchange_phys = os.path.join(temp_dir, 'top_bit.phys')
        interchange_xdc = os.path.join(temp_dir, 'top_bit.inter.xdc')

        sys.argv = [
            'fasm2bels',
            '--db_root',
            db_root,
            '--part',
            part,
            '--bitread',
            bitread,
            '--bit_file',
            bit_file,
            '--fasm_file',
            fasm_file,
            '--eblif',
            eblif,
            '--top',
            top,
            '--iostandard',
            iostandard,
            '--drive',
            drive,
            '--connection_database',
            self.channels_file.name,
            '--verilog_file',
            generated_top_v,
            '--xdc_file',
            generated_top_xdc,
            '--logical_netlist',
            interchange_netlist,
            '--physical_netlist',
            interchange_phys,
            '--interchange_xdc',
            interchange_xdc,
            '--interchange_capnp_schema_dir',
            os.environ['INTERCHANGE_SCHEMA_PATH'],
        ]
        if pin_constraint_type == PinConstraintType.XDC:
            sys.argv.extend(('--input_xdc', xdc_input))
        elif pin_constraint_type == PinConstraintType.PCF:
            sys.argv.extend(('--pcf', pcf))

        main()

        tmp_top_v = os.path.join(temp_dir, generated_top_v)
        tmp_top_xdc = os.path.join(temp_dir, generated_top_xdc)

        # Check if generated files exists
        self.assertTrue(os.path.exists(tmp_top_v))
        self.assertTrue(os.path.exists(tmp_top_xdc))

        # Check if generated files are equal to the golden ones
        def compare(file_a, file_b, temp_dir=temp_dir, top_v=generated_top_v, part=part):
            """
            Compares content of the two given files. When that fails assembles
            an unified diff and writes it to sys.stderr.
            """

            if filecmp.cmp(file_a, file_b):
                return True

            with open(file_a, "r") as fp:
                lines_a = fp.readlines()
            with open(file_b, "r") as fp:
                lines_b = fp.readlines()

            if not file_a.endswith(".xdc"):
                lines = difflib.unified_diff(lines_a, lines_b, "golden", "current")
                sys.stderr.writelines(lines)

            return verify_routes(lines_a, lines_b, temp_dir, top_v, part)
        
        golden = os.path.join(cur_dir, 'test_data', test_name, 'top_bit.golden.v')
        self.assertTrue(compare(golden, tmp_top_v), f"{golden} and {tmp_top_v} differ")
        golden = os.path.join(cur_dir, 'test_data', test_name, 'top_bit.golden.xdc')
        self.assertTrue(compare(golden, tmp_top_xdc), f"{golden} and {tmp_top_xdc} differ")



if __name__ == "__main__":
    unittest.main()
