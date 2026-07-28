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

def verify_routes(diffs, temp_dir, top_v, part):
    """Extra effort beyond diff. Use vivado to see if the xdc routes actually differ."""
    # Extract the differing routes
    golden_routes = []
    current_routes = []
    diff_lines = list(diffs)  # save lines to print on error
    diffs = iter(diff_lines)
    next(diffs)  # skip: --- golden
    next(diffs)  # skip: +++ current

    # to speed up comparison, difflib will lump common lines into the diff, even if they haven't changed.
    golden_false_diffs = []
    current_false_diffs = []
    
    for line in diffs:
        if line[0] == '-':
            if line[1:].startswith("set route "):
                golden_routes.append(line.replace("-set route ", "set route_lh ", 1))
            else:
                golden_false_diffs.append(line[1:])
        elif line[0] == '+':
            if line[1:].startswith("set route "):
                current_routes.append(line.replace("+set route ", "set route_rh ", 1))
            else:
                current_false_diffs.append(line[1:])

    if len(golden_false_diffs) != len(current_false_diffs) or any(g != c for g, c in zip(golden_false_diffs, current_false_diffs)):
        sys.stderr.writelines(diff_lines)
        sys.stderr.write(f"XDC files differ beyond set_route commands")
        return False # diffs exist but not just routes
    
    if not (golden_routes and current_routes) or len(golden_routes) != len(current_routes):
        sys.stderr.writelines(diff_lines) 
        sys.stderr.write(f"XDC files differ in number of set_route commands: golden={len(golden_routes)} current={len(current_routes)}")
        return False  # diffs exist but not a 1:1 replacement of routes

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
        for routes in zip(golden_routes, current_routes):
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

            lines = difflib.unified_diff(lines_a, lines_b, "golden", "current")
            if not file_a.endswith(".xdc"):
                sys.stderr.writelines(lines)
                return False

            return verify_routes(lines, temp_dir, top_v, part)
        
        golden = os.path.join(cur_dir, 'test_data', test_name, 'top_bit.golden.v')
        self.assertTrue(compare(golden, tmp_top_v), f"{golden} and {tmp_top_v} differ")
        golden = os.path.join(cur_dir, 'test_data', test_name, 'top_bit.golden.xdc')
        self.assertTrue(compare(golden, tmp_top_xdc), f"{golden} and {tmp_top_xdc} differ")



if __name__ == "__main__":
    unittest.main()
