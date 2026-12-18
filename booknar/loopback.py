"""What Windows plays on the default output device, through WASAPI loopback and ctypes. Windows only.

`open_default()` initializes COM on the calling thread and returns a `Source`, which is used and
closed on that thread. `packets()` gives what arrived since the last call as `(at_s, frames, data)`:
`at_s` is the packet's time in seconds from `start()`, and `data` its frames as bytes, or None when
Windows marks the packet silent. Windows delivers nothing while nothing plays.
"""

import ctypes
from ctypes import POINTER, byref, c_byte, c_int64, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p

CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_AUDIO_CLIENT = "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"
IID_CAPTURE_CLIENT = "{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"
PKEY_FRIENDLY_NAME = ("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)
FLOAT_SUBTYPE = "{00000003-0000-0010-8000-00AA00389B71}"
FORMAT_FLOAT = 3
FORMAT_EXTENSIBLE = 0xFFFE
CLSCTX_ALL = 23
LOOPBACK = 0x20000
BUFFER_100NS = 10_000_000
SILENT = 2
NOT_FOUND = 0x80070490
INVALIDATED = 0x88890004

MESSAGES = {NOT_FOUND: "Windows has no output device", INVALIDATED: "the output device went away"}


class GUID(ctypes.Structure):
    _fields_ = [("a", c_uint32), ("b", c_uint16), ("c", c_uint16), ("d", c_byte * 8)]

    def __init__(self, text=None):
        super().__init__()
        if text:
            ctypes.oledll.ole32.CLSIDFromString(c_wchar_p(text), byref(self))

    def __eq__(self, other):
        return bytes(self) == bytes(other)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_uint32)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_uint16), ("r1", c_uint16), ("r2", c_uint16), ("r3", c_uint16), ("value", c_void_p),
                ("pad", c_void_p)]


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", c_uint16), ("channels", c_uint16), ("rate", c_uint32), ("bytes_per_s", c_uint32),
                ("block", c_uint16), ("bits", c_uint16), ("extra", c_uint16)]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("format", WAVEFORMATEX), ("valid_bits", c_uint16), ("mask", c_uint32), ("subtype", GUID)]


class DeviceError(OSError):
    pass


def _method(obj, index, *argtypes):
    """Method `index` of a COM object's table; a failure code raises OSError."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    f = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)(table[index])
    return lambda *args: f(obj, *args)


def _release(obj):
    if obj:
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        ctypes.WINFUNCTYPE(c_uint32, c_void_p)(table[2])(obj)


def _message(e):
    code = (e.winerror or 0) & 0xFFFFFFFF
    return MESSAGES.get(code, f"the output device failed: {e.strerror or e} (0x{code:08X})")


def _qpc_100ns():
    count, frequency = c_int64(), c_int64()
    ctypes.windll.kernel32.QueryPerformanceCounter(byref(count))
    ctypes.windll.kernel32.QueryPerformanceFrequency(byref(frequency))
    return count.value * 10_000_000 // frequency.value


class Source:
    """The default output device, opened for loopback capture: `name`, `rate`, `channels`, `bits` and
    `float32`, whether its samples are 32-bit float."""

    def __init__(self):
        self._objects = []  # released in reverse order by `close`
        self._started = False
        self._closed = False
        self._began = 0
        try:
            self._open()
        except BaseException:
            for obj in reversed(self._objects):
                _release(obj)
            raise

    def _open(self):
        ole = ctypes.oledll.ole32
        enumerator, device, store, client, capture = (c_void_p() for _ in range(5))
        ole.CoCreateInstance(byref(GUID(CLSID_ENUMERATOR)), None, CLSCTX_ALL, byref(GUID(IID_ENUMERATOR)),
                             byref(enumerator))
        self._objects.append(enumerator)
        _method(enumerator, 4, c_uint32, c_uint32, c_void_p)(0, 0, byref(device))
        self._objects.append(device)
        _method(device, 4, c_uint32, c_void_p)(0, byref(store))
        try:
            key, value = PROPERTYKEY(GUID(PKEY_FRIENDLY_NAME[0]), PKEY_FRIENDLY_NAME[1]), PROPVARIANT()
            _method(store, 5, c_void_p, c_void_p)(byref(key), byref(value))
            self.name = ctypes.wstring_at(value.value) if value.value else "the output device"
            ole.PropVariantClear(byref(value))
        finally:
            _release(store)
        _method(device, 3, c_void_p, c_uint32, c_void_p, c_void_p)(
            byref(GUID(IID_AUDIO_CLIENT)), CLSCTX_ALL, None, byref(client))
        self._objects.append(client)
        mix = POINTER(WAVEFORMATEX)()
        _method(client, 8, c_void_p)(byref(mix))
        try:
            f = mix.contents
            self.rate, self.channels, self.bits, self._block = f.rate, f.channels, f.bits, f.block
            subtype = None
            if f.tag == FORMAT_EXTENSIBLE and f.extra >= 22:
                subtype = ctypes.cast(mix, POINTER(WAVEFORMATEXTENSIBLE)).contents.subtype
            self.float32 = f.bits == 32 and (f.tag == FORMAT_FLOAT or subtype == GUID(FLOAT_SUBTYPE))
            _method(client, 3, c_uint32, c_uint32, c_uint64, c_uint64, c_void_p, c_void_p)(
                0, LOOPBACK, BUFFER_100NS, 0, mix, None)
        finally:
            ole.CoTaskMemFree(mix)
        _method(client, 14, c_void_p, c_void_p)(byref(GUID(IID_CAPTURE_CLIENT)), byref(capture))
        self._objects.append(capture)
        self._client, self._capture = client, capture
        self._get = _method(capture, 3, c_void_p, c_void_p, c_void_p, c_void_p, c_void_p)
        self._give_back = _method(capture, 4, c_uint32)
        self._waiting = _method(capture, 5, c_void_p)

    def start(self):
        self._began = _qpc_100ns()
        try:
            _method(self._client, 10)()
        except OSError as e:
            raise DeviceError(_message(e)) from None
        self._started = True

    def packets(self):
        found = []
        data, frames, flags, position, clock, size = c_void_p(), c_uint32(), c_uint32(), c_uint64(), c_uint64(), \
            c_uint32()
        try:
            self._waiting(byref(size))
            while size.value:
                self._get(byref(data), byref(frames), byref(flags), byref(position), byref(clock))
                n = frames.value
                if not n:
                    break
                found.append(((clock.value - self._began) / 10_000_000, n,
                              None if flags.value & SILENT else ctypes.string_at(data, n * self._block)))
                self._give_back(n)
                self._waiting(byref(size))
        except OSError as e:
            raise DeviceError(_message(e)) from None
        return found

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._started:
            try:
                _method(self._client, 11)()
            except OSError:
                pass
        for obj in reversed(self._objects):
            _release(obj)
        ctypes.oledll.ole32.CoUninitialize()


def open_default():
    """Initializes COM on this thread and opens the default output device. Raises DeviceError."""
    ctypes.oledll.ole32.CoInitializeEx(None, 0)
    try:
        return Source()
    except OSError as e:
        ctypes.oledll.ole32.CoUninitialize()
        raise DeviceError(_message(e)) from None
