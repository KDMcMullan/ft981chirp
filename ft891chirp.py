
# Copyright 2026 Ken McMullan 2E0UMK
#
# Yaesu FT-891 live-mode CHIRP driver
#
# Initial implementation: read-only memory download.
# CAT settings: 4800 baud, 8 data bits, no parity, 1 stop bit.
#
# Memory reads use MRnnn; as documented in the FT-891 CAT manual.

import logging
import threading
import time

from chirp import chirp_common, directory, errors


LOG = logging.getLogger(__name__)

BAUD_RATE = 4800

MODE_MAP = {
    "1": "LSB",
    "2": "USB",
    "3": "CW",
    "4": "FM",
    "5": "AM",
    "6": "RTTY",
    "7": "CWR",
    "8": "USB",       # DATA-LSB: CHIRP has no separate DATA-LSB mode
    "9": "RTTY",
    "B": "NFM",
    "C": "USB",       # DATA-USB
    "D": "NAM",
}


@directory.register
class FT891Radio(chirp_common.LiveRadio):
    """Yaesu FT-891 CAT memory driver."""

    VENDOR = "Yaesu"
    MODEL = "FT-891"
    BAUD_RATE = BAUD_RATE
    HARDWARE_FLOW = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lock = threading.Lock()

        if self.pipe:
            self.pipe.timeout = 2
            radio_id = self._cat_read("ID")
            if radio_id != "0650":
                raise errors.RadioError(
                    "Unexpected radio ID: %s (expected 0650)" % radio_id
                )


    def _cat_read(self, command):
        """Send a CAT read command and return its response payload."""

        if not self.pipe:
            raise errors.RadioError("Radio is not connected")

        with self._lock:
            try:
                self.pipe.reset_input_buffer()
                self.pipe.write((command + ";").encode("ascii"))
                raw_response = self.pipe.read_until(b";")

                LOG.warning(
                    "FT891 CAT TX=%r RX=%r", command, raw_response
                )

            except Exception as exc:
                raise errors.RadioError(
                    "CAT communication error: %s" % exc
                )

        if not raw_response or not raw_response.endswith(b";"):
            raise errors.RadioError(
                "No complete response to CAT command %s" % command
            )

        try:
            response = raw_response.decode("ascii").strip()
        except UnicodeDecodeError:
            raise errors.RadioError("Non-ASCII CAT response")

        # The radio returns '?;' for an unavailable/empty memory.
        if response == "?;":
            return "?"

        if not response.startswith(command):
            raise errors.RadioError(
                "Unexpected response to %s: %r" % (command, response)
            )

        # Remove the echoed command prefix and terminating semicolon.
        return response[len(command):-1]


    def _cat_write(self, command):
        """Send a CAT command which has no response."""

        if not self.pipe:
            raise errors.RadioError("Radio is not connected")

        with self._lock:
            try:
                self.pipe.write((command + ";").encode("ascii"))
            except Exception as exc:
                raise errors.RadioError(
                    "CAT communication error: %s" % exc
                )
                
    def get_features(self):
        rf = chirp_common.RadioFeatures()

        rf.has_bank = False
        rf.has_name = False
        rf.has_settings = False
        rf.has_offset = False
        rf.has_mode = True
        rf.has_tuning_step = False
        rf.has_ctone = False
        rf.has_dtcs = False
        rf.has_rx_dtcs = False
        rf.has_dtcs_polarity = False
        rf.has_cross = False

        rf.can_delete = False
        rf.can_odd_split = False

        rf.valid_modes = [
            "LSB", "USB", "CW", "CWR", "AM", "NAM",
            "FM", "NFM", "RTTY"
        ]
        rf.valid_duplexes = [""]
        rf.valid_tmodes = [""]
        rf.valid_skips = []

        rf.memory_bounds = (1, 99)
        rf.valid_bands = [(30000000, 56000000),
                          (1800000, 30000000)]

        return rf

    def get_memory(self, number):
        """Read one regular memory channel."""

        if not isinstance(number, int) or not 1 <= number <= 99:
            raise errors.InvalidMemoryLocation(
                "Invalid FT-891 memory channel: %s" % number
            )

        self._cat_write("MC%03d" % number)
        time.sleep(0.1) # settling time
        response = self._cat_read("MR%03d" % number)

        if response == "?":
            mem = chirp_common.Memory()
            mem.number = number
            mem.empty = True
            return mem
            
        # _cat_read() removes "MRnnn" and the terminating ";"
        # Remaining fields:
        #  0-8   Frequency (Hz)
        #  9     Clarifier direction (+/-)
        # 10-13  Clarifier offset (Hz)
        # 14    Clarifier enabled
        # 15    Fixed
        # 16    Operating mode
        # 17    VFO/Memory indicator
        # 18    CTCSS state
        # 19-20  Fixed
        # 21    Repeater shift

        if len(response) != 22:
            raise errors.RadioError(
                "Unexpected MR response length for channel %d: %r"
                % (number, response)
            )

        frequency = response[0:9]
        mode_code = response[16]

        if not frequency.isdigit():
            raise errors.RadioError(
                "Invalid frequency in MR response: %r" % response
            )

        mem = chirp_common.Memory()
        mem.number = number

        freq = int(frequency)

        if freq == 0:
            mem.empty = True
            return mem

        if mode_code not in MODE_MAP:
            raise errors.RadioError(
                "Unsupported FT-891 mode code %r in channel %d"
                % (mode_code, number)
            )

        mem.freq = freq
        mem.mode = MODE_MAP[mode_code]

        return mem

    def set_memory(self, memory):
        raise errors.RadioError(
            "FT-891 driver is currently read-only"
        )
