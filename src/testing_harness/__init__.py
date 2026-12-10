"""AVA Testing Harness: monitor a Genesys AVA's calls and voice test it, from your own machine."""

from importlib import metadata

try:
    __version__ = metadata.version("testing-harness")
except metadata.PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0"
