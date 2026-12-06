"""Lambda entry point for the mdr-destructive-tools Gateway Target."""

from tools.lambda_entry import make_handler

lambda_handler = make_handler("mdr-destructive-tools")
