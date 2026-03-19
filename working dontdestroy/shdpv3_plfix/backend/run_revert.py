"""
One-time script: revert Bigbang_df back to valid ADF DSL.
Run from the backend directory:
    python run_revert.py

Delete this file after running.
"""
import logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

from adf_client import revert_dataflow_to_valid_state

revert_dataflow_to_valid_state("Bigbang_df")
