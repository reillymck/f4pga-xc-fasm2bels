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

import sqlite3
from ..lib.progressbar_utils import ProgressBar
"""
This is a database cache. Its a kind of proxy object for Python sqlite3 connection
which operates on a memory copy of the database.

Upon object creation the database is "backed up" to memory. All subsequent
operations are then pefromed on this copy which yields in performance increase.
"""

# =============================================================================


class DatabaseCache(object):

    __slots__ = ('file_name', 'read_only', 'bar', 'progress', 'memory_connection',
                 'file_connection')

    def __init__(self, file_name, read_only=False, progress=True):

        self.file_name = file_name
        self.read_only = read_only
        self.bar = None
        self.progress = progress
        self.memory_connection = None
        self.file_connection = None

    def __enter__(self):
        """
        Opens the database file and makes its copy in memory
        """

        # File URI
        if self.read_only:
            uri = f"file:{self.file_name}?mode=ro"
        else:
            uri = f"file:{self.file_name}?mode=rwc"

        # Open connections
        self.memory_connection = sqlite3.connect(":memory:")
        self.file_connection = sqlite3.connect(uri, uri=True)

        # Load the database
        if self.progress:
            print(f"Loading database from '{self.file_name}'")
            self.file_connection.backup(self.memory_connection, pages=100, progress=self._progress)

            self.bar.finish()
            self.bar = None
        else:
            self.file_connection.backup(self.memory_connection, pages=100)

        # Return the connection
        return self.memory_connection

    def __exit__(self, exc_type, exc_value, traceback):
        """
        Writes back the database to file if the database was open as not read-only
        """

        # Write back only if not read-only
        if not self.read_only:
            if self.memory_connection.in_transaction:
                assert exc_type is not None, "Outstanding transaction, but no exception?"
                self.memory_connection.rollback()

            if self.progress:
                print(f"Dumping database to '{self.file_name}'")
                self.memory_connection.backup(self.file_connection,
                                              pages=100,
                                              progress=self._progress)

                self.bar.finish()
                self.bar = None
            else:
                self.memory_connection.backup(self.file_connection, pages=100)

        # Close connections
        self.memory_connection.close()
        self.file_connection.close()

    def _progress(self, status, remaining, total):
        """
        Prints database copy progress.
        """
        if self.bar is None:
            self.bar = ProgressBar(max_value=total)
        else:
            self.bar.update(total - remaining)
