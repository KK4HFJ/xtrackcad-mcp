"""Starts the server inside the Claude desktop app."""
from xtcmcp.server import main, make_library

if __name__ == "__main__":
    make_library(quiet=True)        # nobody runs setup-library by hand here
    main([])
