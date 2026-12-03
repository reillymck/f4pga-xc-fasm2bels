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

import doctest
import unittest

import fasm2bels.models.utils
import fasm2bels.models.verilog.primitives
from fasm2bels.models.verilog.connection_models import (
    Bus,
    ConnectionModel,
    Constant,
    NoConnect,
    Wire,
)


class TestVerilogModeling(unittest.TestCase):

    def test_connections(self):
        self.assertEqual("a", Wire("a").__str__())
        self.assertEqual("1'b0", Constant(0).__str__())
        self.assertEqual("1'b1", Constant(1).__str__())
        self.assertEqual("{1'b0, 1'b1}", Bus([Constant(1), Constant(0)]).__str__())
        self.assertEqual("{a, 1'b1}", Bus([Constant(1), Wire("a")]).__str__())
        self.assertEqual("", NoConnect().__str__())

    def test_rename(self):
        ConnectionModel.NET_RENAME_MAP = {"a": "b"}
        self.assertEqual("b", Wire("a").__str__())
        self.assertEqual("{b, 1'b1}", Bus([Constant(1), Wire("a")]).__str__())

    def test_iter_connections(self):
        self.assertEqual(list(iter(Wire("a"))), [(None, "a")])
        self.assertEqual(list(iter(Bus([Constant(1), Wire("a")]))), [(1, "a")])
        self.assertEqual(list(iter(Bus([Wire("b"), Wire("a")]))), [(0, "b"), (1, "a")])
        self.assertEqual(list(iter(Constant(0))), [])
        self.assertEqual(list(iter(NoConnect())), [])

    def test_doctest(self):
        doctest.testmod(fasm2bels.models.verilog.primitives)
        doctest.testmod(fasm2bels.models.utils)
