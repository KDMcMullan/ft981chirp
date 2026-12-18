
# Copyright 2026 Ken McMullan 2E0UMK
#
# Yaesu FT-891 staged-mode CHIRP driver
# First working download and upload version.
#
# Downloads all 99 memories into a local CHIRP image.
# CAT settings: 4800 baud, 8 data bits, no parity, 1 stop bit.
#
# Each image record is the 22-character payload returned by MR.
# Empty/unavailable memories are represented by 22 zero bytes.

import logging
import time

from chirp import chirp_common, directory, errors, memmap

LOG = logging.getLogger(__name__)

BAUD_RATE = 4800
MEMORY_COUNT = 99
RECORD_LENGTH = 22

MODE_MAP = {
    "1": "LSB",
    "2": "USB",
    "3": "CW",
    "4": "FM",
    "5": "AM",
    "6": "RTTY",
    "7": "CWR",
    "8": "USB",
    "9": "RTTY",
    "B": "NFM",
    "C": "USB",
    "D": "NAM",
}

MODE_TO_CODE = {
    "LSB": "1",
    "USB": "2",
    "CW": "3",
    "FM": "4",
    "AM": "5",
    "RTTY": "6",
    "CWR": "7",
    "NFM": "B",
    "NAM": "D",
}

EMPTY_RECORD = b"\x00" * RECORD_LENGTH

# A default record for a newly populated memory.
# Individual fields will be replaced when the memory is edited.
DEFAULT_RECORD = bytearray(b"000000000+000000000000")


@directory.register
class FT891Radio(chirp_common.CloneModeRadio):

    VENDOR = "Yaesu"
    MODEL = "FT-891"
    BAUD_RATE = BAUD_RATE
    HARDWARE_FLOW = False

    def _cat_read(self, command):
        """Send a CAT read command and return its response payload."""

        if not self.pipe:
            raise errors.RadioError("Radio is not connected")

        try:
            self.pipe.reset_input_buffer()
            self.pipe.write((command + ";").encode("ascii"))
            response = self.pipe.read_until(b";")
            LOG.debug("FT891 CAT TX=%r RX=%r", command, response)
        except Exception as exc:
            raise errors.RadioError(
                "CAT communication error: %s" % exc
            )

        if not response or not response.endswith(b";"):
            raise errors.RadioError(
                "No complete response to CAT command %s" % command
            )

        try:
            response = response.decode("ascii").strip()
        except UnicodeDecodeError:
            raise errors.RadioError("Non-ASCII CAT response")

        if response == "?;":
            return "?"

        if not response.startswith(command):
            raise errors.RadioError(
                "Unexpected response to %s: %r" % (command, response)
            )

        return response[len(command):-1]

    def _cat_write(self, command):
        """Send a CAT command which has no response."""

        if not self.pipe:
            raise errors.RadioError("Radio is not connected")

        try:
            self.pipe.write((command + ";").encode("ascii"))
        except Exception as exc:
            raise errors.RadioError(
                "CAT communication error: %s" % exc
            )

    def sync_in(self):
        """Download all memories into the local CHIRP image."""

        self.pipe.timeout = 2

        radio_id = self._cat_read("ID")
        if radio_id != "0650":
            raise errors.RadioError(
                "Unexpected radio ID: %s (expected 0650)" % radio_id
            )

        image = bytearray()

        status = chirp_common.Status()
        status.max = MEMORY_COUNT
        status.cur = 0
        status.msg = "Downloading FT-891 memories"

        for number in range(1, MEMORY_COUNT + 1):

            # Select the memory before reading it.
            self._cat_write("MC%03d" % number)

            # The radio needs a short interval after memory selection.
            time.sleep(0.2)

            response = self._cat_read("MR%03d" % number)

            if response == "?":
                record = EMPTY_RECORD
            else:
                if len(response) != RECORD_LENGTH:
                    raise errors.RadioError(
                        "Unexpected MR response length for "
                        "channel %d: %r" % (number, response)
                    )

                if not response[0:9].isdigit():
                    raise errors.RadioError(
                        "Invalid frequency in channel %d: %r"
                        % (number, response)
                    )

                record = response.encode("ascii")

            image.extend(record)

            status.cur = number
            self.status_fn(status)

        self._mmap = memmap.MemoryMapBytes(bytes(image))
        self._original_image = bytearray(image)
        self.process_mmap()


    def sync_out(self):
        """Upload changed memories and verify each by reading it back."""

#        if not hasattr(self, "_original_image"):
#            raise errors.RadioError(
#                "No original image available. Download from the radio first."
#            )

        baseline_available = (
            hasattr(self, "_original_image")
            and len(self._original_image) == MEMORY_COUNT * RECORD_LENGTH )

        self.pipe.timeout = 2

        radio_id = self._cat_read("ID")
        if radio_id != "0650":
            raise errors.RadioError(
                "Unexpected radio ID: %s (expected 0650)" % radio_id
            )

        status = chirp_common.Status()
        status.max = MEMORY_COUNT
        status.cur = 0
        status.msg = "Uploading changed FT-891 memories"

        changed_count = 0

        for number in range(1, MEMORY_COUNT + 1):

            offset = (number - 1) * RECORD_LENGTH

            record = bytes(
                self._mmap[offset:offset + RECORD_LENGTH]
            )

#            original = bytes(
#                self._original_image[offset:offset + RECORD_LENGTH]
#            )

            if baseline_available:
                original = bytes(
                    self._original_image[offset:offset + RECORD_LENGTH]
                )

                # Nothing to do if this memory has not changed.
                if record == original:
                    status.cur = number
                    self.status_fn(status)
                    continue

            # Deleting an existing memory is not yet supported.
            if record == EMPTY_RECORD:

                if baseline_available and original != EMPTY_RECORD:
                    raise errors.RadioError(
                        "Channel %d has been cleared in CHIRP, "
                        "but radio memory erasure is not implemented."
                        % number
                    )

                continue

            try:
                record_text = record.decode("ascii")
            except UnicodeDecodeError:
                raise errors.RadioError(
                    "Invalid image data in channel %d" % number
                )

            if len(record_text) != RECORD_LENGTH:
                raise errors.RadioError(
                    "Invalid record length in channel %d" % number
                )

            if not record_text[0:9].isdigit():
                raise errors.RadioError(
                    "Invalid frequency in channel %d" % number
                )

            command = (
                "MW"
                + ("%03d" % number)
                + record_text[0:17]
                + "0"
                + record_text[18:22]
            )

            self._cat_write(command)
            time.sleep(0.2)

            self._cat_write("MC%03d" % number)
            time.sleep(0.2)

            response = self._cat_read("MR%03d" % number)

            if response == "?":
                raise errors.RadioError(
                    "Channel %d could not be read back after writing"
                    % number
                )

            if len(response) != RECORD_LENGTH:
                raise errors.RadioError(
                    "Unexpected read-back length for channel %d: %r"
                    % (number, response)
                )

            if (
                response[0:17] != record_text[0:17]
                or response[18:22] != record_text[18:22]
            ):
                raise errors.RadioError(
                    "Verification failed for channel %d.\n"
                    "Written: %s\n"
                    "Read:    %s"
                    % (number, record_text, response)
                )

            # Mark this memory as successfully uploaded.
            if baseline_available:
                self._original_image[offset:offset + RECORD_LENGTH] = record

            changed_count += 1

            LOG.info(
                "FT-891 memory %03d written and verified",
                number
            )

            status.cur = number
            self.status_fn(status)

        LOG.info(
            "FT-891 upload complete: %d memories written",
            changed_count
        )


    def process_mmap(self):
        """The memory image consists of fixed-length CAT records."""

        expected_length = MEMORY_COUNT * RECORD_LENGTH

        if len(self._mmap) != expected_length:
            raise errors.RadioError(
                "Invalid FT-891 image size: %d bytes (expected %d)"
                % (len(self._mmap), expected_length)
            )

    def get_features(self):

        rf = chirp_common.RadioFeatures()

        rf.has_bank = False
        rf.has_name = False
        rf.has_settings = False
        rf.has_offset = False
        rf.has_mode = True
        rf.has_tuning_step = False
        rf.has_nostep_tuning = True # added
        rf.has_ctone = False
        rf.has_dtcs = False
        rf.has_rx_dtcs = False
        rf.has_dtcs_polarity = False
        rf.has_cross = False
        rf.can_delete = False # don't see how to delete a channel
        rf.can_odd_split = False

        rf.valid_tuning_steps = list(chirp_common.COMMON_TUNING_STEPS)

        rf.valid_modes = [
            "LSB", "USB", "CW", "CWR", "AM", "NAM",
            "FM", "NFM", "RTTY"
        ]

        rf.valid_duplexes = [""]
        rf.valid_tmodes = [""]
        rf.valid_skips = []

        rf.memory_bounds = (1, MEMORY_COUNT)
        rf.valid_bands = [
            (1800000, 30000000),
            (30000000, 56000000),
        ]

        return rf

    def get_memory(self, number):
        """Return a memory from the local image, not the radio."""

        if not isinstance(number, int) or not 1 <= number <= MEMORY_COUNT:
            raise errors.InvalidMemoryLocation(
                "Invalid FT-891 memory channel: %s" % number
            )

        offset = (number - 1) * RECORD_LENGTH
        record = bytes(self._mmap[offset:offset + RECORD_LENGTH])

        mem = chirp_common.Memory()
        mem.number = number

        if record == EMPTY_RECORD:
            mem.empty = True
            return mem

        try:
            record = record.decode("ascii")
        except UnicodeDecodeError:
            raise errors.RadioError(
                "Invalid image data in channel %d" % number
            )

        frequency = record[0:9]
        mode_code = record[16]

        if not frequency.isdigit():
            raise errors.RadioError(
                "Invalid frequency in channel %d" % number
            )

        if mode_code not in MODE_MAP:
            raise errors.RadioError(
                "Unsupported mode code %r in channel %d"
                % (mode_code, number)
            )

        mem.freq = int(frequency)

        if mem.freq == 0:
            mem.empty = True
            return mem

        mem.mode = MODE_MAP[mode_code]

        return mem


    def set_memory(self, memory):
        """Modify the local image only. No CAT command is sent here."""

        if not 1 <= memory.number <= MEMORY_COUNT:
            raise errors.InvalidMemoryLocation(
                "Invalid FT-891 memory channel: %s" % memory.number
            )

        offset = (memory.number - 1) * RECORD_LENGTH

        if memory.empty:
            self._mmap.set(offset, EMPTY_RECORD)
            return

        if memory.mode not in MODE_TO_CODE:
            raise errors.RadioError(
                "Unsupported FT-891 mode: %s" % memory.mode
            )

        if memory.freq < 0 or memory.freq > 999999999:
            raise errors.RadioError("Invalid frequency")

        record = bytearray(
            self._mmap[offset:offset + RECORD_LENGTH]
        )

        if record == EMPTY_RECORD:
            record = bytearray(DEFAULT_RECORD)

        record[0:9] = ("%09d" % memory.freq).encode("ascii")
        record[16:17] = MODE_TO_CODE[memory.mode].encode("ascii")

        self._mmap.set(offset, bytes(record))

                    
    def get_raw_memory(self, number):

        offset = (number - 1) * RECORD_LENGTH
        record = bytes(self._mmap[offset:offset + RECORD_LENGTH])

        return repr(record)
