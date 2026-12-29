"""Runs the SpoolBuddy daemon tests without the kiosk hardware.

The daemon talks to the PN5180 over ``gpiod`` and ``spidev``, which only exist on
the kiosk itself. The tests build their reader through ``PN5180.__new__`` and
attach their own lines, so they only need the modules to be importable: a stub
keeps the real ones when they are installed and otherwise replaces them with the
handful of attributes the driver reads.
"""

from __future__ import annotations

import sys
import types


class _Value:
    ACTIVE = 1
    INACTIVE = 0


class _Direction:
    INPUT = "input"
    OUTPUT = "output"


def _gpiod() -> types.ModuleType:
    module = types.ModuleType("gpiod")
    module.line = types.SimpleNamespace(Value=_Value, Direction=_Direction)
    module.LineSettings = lambda **kwargs: kwargs
    module.request_lines = lambda **kwargs: None
    return module


def _spidev() -> types.ModuleType:
    module = types.ModuleType("spidev")

    class SpiDev:  # pragma: no cover - never used without hardware
        max_speed_hz = 0
        mode = 0
        no_cs = True

        def open(self, _bus, _device):
            raise OSError("no SPI device in the test environment")

        def close(self):
            pass

        def xfer2(self, data):
            return [0] * len(data)

    module.SpiDev = SpiDev
    return module


def _install(name: str, factory) -> None:
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = factory()


for _module_name, _factory in (("gpiod", _gpiod), ("spidev", _spidev)):
    _install(_module_name, _factory)
