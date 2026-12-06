"""Lambda entry point for the mdr-read-tools Gateway Target."""

from tools.lambda_entry import make_handler

lambda_handler = make_handler("mdr-read-tools")
