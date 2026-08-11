"""
Utils to verify the connection database confirms with code assumptions.
"""
import json
import sqlite3
import subprocess

from pathlib import Path

DB_HASHES_FILE = Path(__file__).parent / "db_hashes.json"
SHA256_EXEC = "sha256sum"


class IncompatibleDatabase(Exception):
    """Raised when the database is incompatible with f2b code assumptions."""
    pass


def verify_db(db_path, conn):
    """
    Verify the db is compatible with current code assumptions.
    Hash the db file and cache the passing hashes to avoid re-running sql checks

    Returns True if all compatibility checks pass, False if optional checks fail,
    and raises an AssertionError if mandatory checks fail.

    Current assumptions:
    Mandatory:
    All pkeys are between the range of 1 and 2^31-1 (inclusive). 
        - Const nets are represented by -1 and -2.
        - Zero is a falsey value, and I've not verified that conditionals explicity check for None.
        - To save memory, pkeys are loaded as 32-bit array integers instead of python's 64-bit ints.

    Optional:
    wire_in_tile.pkeys are contiguous in a tile. This lets use an indexed array instead of a dict.
    SELECT phy_tile_pkey, wire_in_tile_pkey, FROM wire -> matches no more than one wire row.
    """
    with open(DB_HASHES_FILE, "r") as f:
        valid_hashes = json.load(f)

    sha256 = subprocess.check_output([SHA256_EXEC, str(db_path)]).decode().split()[0]

    if sha256 in valid_hashes:
        return True

    cursor = conn.cursor()
    verify_pkeys(cursor)

    verify_wire_in_tile_contiguity(cursor)

    # Only save fully passing hashes. Optional checks are not expected to fail, so it is preferable
    # to fix create_channels.py to long-term support the memory optimizations.
    valid_hashes.append(sha256)
    with open(DB_HASHES_FILE, "w") as f:
        json.dump(valid_hashes, f)

    return True


def verify_pkeys(cursor):
    """
    Make sure pkeys are compatible with fasm2bels assumptions.

    The code assumes non-negative pkeys, pkey != 0, and pkey values can be 
    represented in a 32 bit integer. However, sqlite can behave otherwise.

    Raises IncompatibleDatabase Exception if any check fails.
    """
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    tables = [row[0] for row in cursor.fetchall()]

    MAX_32BIT = 2147483647

    print("Begin database structural verification...")
    print(f"{'Table Name':<20} | {'Min pkey':<10} | {'Max pkey':<15} | {'Status'}")
    print("-" * 70)

    for table in tables:
        try:
            # Query the first and last entries in the primary key index
            cursor.execute(f"SELECT MIN(pkey), MAX(pkey) FROM {table};")
            min_pk, max_pk = cursor.fetchone()
        except sqlite3.OperationalError:
            # Triggers if a table exists that doesn't have a column named 'pkey'
            print(f"{table:<20} | {'N/A':<10} | {'N/A':<15} | SKIPPED (No 'pkey' column)")
            continue

        status = "PASS"
        if min_pk is None or max_pk is None:
            # Handle empty tables
            status = "PASS (Empty Table)"
            min_pk, max_pk = "N/A", "N/A"
        elif min_pk <= 0:
            status = "FAIL: Negative or Zero"
        elif max_pk > MAX_32BIT:
            status = "FAIL: Exceeds 32-bit limit"

        print(f"{table:<20} | {min_pk:<10} | {max_pk:<15} | {status}")

        if status.startswith("FAIL"):
            general_err = f"fasm2bels does not support pkeys outside the range 1 to {MAX_32BIT}. "
            details = f"Table '{table}' has pkeys in the range {min_pk} to {max_pk}."
            raise IncompatibleDatabase(general_err + details)


def verify_wire_in_tile_contiguity(cursor):
    """
    Verify that wire_in_tile.pkeys are contiguous for each tile.

    Raises IncompatibleDatabase Exception if any check fails.
    """
    # Check that there is only one wire_in_tile.pkey per (phy_tile_type_pkey, name) pair
    cursor.execute("""
        SELECT phy_tile_pkey, wire_in_tile_pkey, COUNT(*) AS c
        FROM wire
        GROUP BY phy_tile_pkey, wire_in_tile_pkey
        HAVING c > 1
        LIMIT 1;
    """)

    if cursor.fetchone() is not None:
        raise IncompatibleDatabase("wire_in_tile.pkey not unique for (phy_tile_type_pkey, name)")

    # Verify that wire_in_tile.pkeys are contiguous for each tile
    cursor.execute("""
    SELECT
        COUNT(*) AS total_tiles,
        SUM(is_dense) AS dense_tiles
    FROM (
        SELECT
            phy_tile_pkey,
            (MAX(wire_in_tile_pkey) - MIN(wire_in_tile_pkey) + 1 = COUNT(*)) AS is_dense
        FROM wire
        GROUP BY phy_tile_pkey);
    """)
    res = cursor.fetchone()
    if res is None or (res[0] != res[1]):
        raise IncompatibleDatabase("wire_in_tile.pkey not contiguous for each tile")
