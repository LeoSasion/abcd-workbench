from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400


class TrustedPathError(ValueError):
    pass


def stat_metadata_is_link_like(metadata: os.stat_result) -> bool:
    """Classify link-like stat metadata without accessing the path or its handle."""
    attributes = int(getattr(metadata, "st_file_attributes", 0) or 0)
    reparse_tag = int(getattr(metadata, "st_reparse_tag", 0) or 0)
    return (
        stat.S_ISLNK(metadata.st_mode)
        or bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
        or bool(reparse_tag)
    )


def _identity(metadata: os.stat_result) -> tuple[int, int]:
    identity = (int(metadata.st_dev), int(metadata.st_ino))
    if identity[1] == 0:
        raise TrustedPathError("安全路径缺少可验证文件身份")
    return identity


def _component(value: str) -> str:
    name = str(value or "")
    if not name or name in {".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
        raise TrustedPathError("安全路径子项名称格式错误")
    return name


def lexical_ancestor_chain(path: Path) -> list[Path]:
    """Return the filesystem anchor through the absolute path without following links."""
    lexical = Path(os.path.abspath(path))
    anchor = Path(lexical.anchor)
    current = anchor
    candidates = [anchor]
    for part in lexical.relative_to(anchor).parts:
        current = current / part
        candidates.append(current)
    return candidates


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _DELETE = 0x00010000
    _FILE_SHARE_READ = 0x00000001
    _FILE_SHARE_WRITE = 0x00000002
    _CREATE_NEW = 1
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_DIRECTORY = 0x00000010
    _FILE_ATTRIBUTE_NORMAL = 0x00000080
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_ID_INFO_CLASS = 18
    _FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
    _FILE_DISPOSITION_INFO_CLASS = 4
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _FILE_ID_INFO(ctypes.Structure):
        _fields_ = [
            ("VolumeSerialNumber", ctypes.c_ulonglong),
            ("FileId", ctypes.c_ubyte * 16),
        ]

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [
            ("FileAttributes", wintypes.DWORD),
            ("ReparseTag", wintypes.DWORD),
        ]

    class _FILE_DISPOSITION_INFO(ctypes.Structure):
        _fields_ = [("DeleteFile", wintypes.BOOL)]

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _KERNEL32.CreateFileW.restype = wintypes.HANDLE
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL
    _KERNEL32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _KERNEL32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _KERNEL32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_wchar_p,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _KERNEL32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    _KERNEL32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _KERNEL32.SetFileInformationByHandle.restype = wintypes.BOOL


def _windows_error(message: str) -> TrustedPathError:
    if os.name != "nt":
        return TrustedPathError(message)
    return TrustedPathError(f"{message}：{ctypes.WinError(ctypes.get_last_error())}")


def _windows_path(path: Path) -> Path:
    candidates = lexical_ancestor_chain(path)
    lexical = candidates[-1]
    for candidate in candidates:
        try:
            metadata = candidate.lstat()
        except OSError as error:
            raise TrustedPathError(f"无法验证 Windows lexical 安全路径：{candidate}") from error
        link_like = stat_metadata_is_link_like(metadata)
        is_junction = getattr(candidate, "is_junction", None)
        if link_like or (callable(is_junction) and is_junction()):
            raise TrustedPathError(f"Windows lexical 安全路径包含 reparse point：{candidate}")
    try:
        candidate = lexical.resolve(strict=True)
    except OSError as error:
        raise TrustedPathError(f"无法解析 Windows lexical 安全路径：{lexical}") from error
    text = str(candidate)
    if not candidate.is_absolute() or not candidate.anchor or candidate.anchor.startswith("\\\\"):
        raise TrustedPathError("安全路径不支持无法锁定的 UNC 或相对路径")
    if text.startswith("\\\\?\\"):
        raise TrustedPathError("安全路径不支持 Windows 扩展路径前缀")
    return candidate


def _windows_open_handle(
    path: Path,
    *,
    access: int,
    creation: int,
    directory: bool,
    share: int = _FILE_SHARE_READ,
) -> int:
    flags = _FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= _FILE_FLAG_BACKUP_SEMANTICS
    else:
        flags |= _FILE_ATTRIBUTE_NORMAL
    handle = _KERNEL32.CreateFileW(
        str(path),
        access,
        share,
        None,
        creation,
        flags,
        None,
    )
    value = int(handle or 0)
    if not value or value == _INVALID_HANDLE_VALUE:
        raise _windows_error(f"无法安全打开路径：{path}")
    return value


def _windows_close_handle(handle: int) -> None:
    if handle:
        _KERNEL32.CloseHandle(wintypes.HANDLE(handle))


def _windows_handle_identity(handle: int) -> tuple[int, int]:
    info = _FILE_ID_INFO()
    if not _KERNEL32.GetFileInformationByHandleEx(
        wintypes.HANDLE(handle),
        _FILE_ID_INFO_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        raise _windows_error("无法读取安全路径文件身份")
    return int(info.VolumeSerialNumber), int.from_bytes(bytes(info.FileId), "little")


def _windows_handle_attributes(handle: int) -> tuple[int, int]:
    info = _FILE_ATTRIBUTE_TAG_INFO()
    if not _KERNEL32.GetFileInformationByHandleEx(
        wintypes.HANDLE(handle),
        _FILE_ATTRIBUTE_TAG_INFO_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        raise _windows_error("无法读取安全路径属性")
    return int(info.FileAttributes), int(info.ReparseTag)


def _windows_final_path(handle: int) -> Path:
    required = int(_KERNEL32.GetFinalPathNameByHandleW(wintypes.HANDLE(handle), None, 0, 0))
    if required <= 0:
        raise _windows_error("无法解析安全路径句柄")
    buffer = ctypes.create_unicode_buffer(required + 1)
    written = int(
        _KERNEL32.GetFinalPathNameByHandleW(
            wintypes.HANDLE(handle),
            buffer,
            len(buffer),
            0,
        )
    )
    if written <= 0 or written >= len(buffer):
        raise _windows_error("无法解析安全路径句柄")
    text = buffer.value
    if text.startswith("\\\\?\\UNC\\"):
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(text)


def _windows_assert_handle_path(handle: int, path: Path, *, directory: bool) -> None:
    metadata = path.lstat()
    attributes, reparse_tag = _windows_handle_attributes(handle)
    if (
        _identity(metadata) != _windows_handle_identity(handle)
        or bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)
        or bool(reparse_tag)
        or bool(attributes & _FILE_ATTRIBUTE_DIRECTORY) != bool(directory)
        or os.path.normcase(str(_windows_final_path(handle))) != os.path.normcase(str(path))
    ):
        raise TrustedPathError(f"安全路径句柄与 lexical 路径不一致：{path}")


def _windows_mark_delete(handle: int) -> None:
    info = _FILE_DISPOSITION_INFO(True)
    if not _KERNEL32.SetFileInformationByHandle(
        wintypes.HANDLE(handle),
        _FILE_DISPOSITION_INFO_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        raise _windows_error("无法按已绑定句柄清理安全路径")


class TrustedDirectory:
    """Hold a lexical directory chain stable while opening or creating children.

    Windows may deny metadata handles for OS-owned ancestors above ``trusted_anchor``.
    Those ancestors are treated as OS-trusted after lexical reparse checks; the anchor
    itself and every descendant through ``path`` must be opened and identity-verified.
    POSIX instead opens the complete absolute chain from the filesystem root with
    ``openat``/``O_NOFOLLOW`` so path replacement never redirects child I/O.
    """

    def __init__(
        self,
        path: Path,
        *,
        expected_identity: tuple[int, int] | None = None,
        trusted_anchor: Path | None = None,
    ) -> None:
        self.path = Path(os.path.abspath(path))
        self._trusted_anchor = Path(os.path.abspath(trusted_anchor)) if trusted_anchor is not None else None
        self._posix_descriptors: list[int] = []
        self._windows_handles: list[int] = []
        self._closed = False
        try:
            if os.name == "nt":
                self.path = _windows_path(self.path)
                self._trusted_anchor = _windows_path(self._trusted_anchor or self.path)
                self._acquire_windows(expected_identity)
            else:
                self._acquire_posix(expected_identity)
        except BaseException:
            self.close()
            raise

    @property
    def identity(self) -> tuple[int, int]:
        if self._closed:
            raise TrustedPathError("安全目录句柄已关闭")
        if os.name == "nt":
            return _windows_handle_identity(self._windows_handles[-1])
        return _identity(os.fstat(self._posix_descriptors[-1]))

    def _acquire_posix(self, expected_identity: tuple[int, int] | None) -> None:
        required_dir_fd = (os.open, os.stat, os.mkdir, os.unlink, os.rmdir)
        if (
            not int(getattr(os, "O_NOFOLLOW", 0))
            or any(function not in os.supports_dir_fd for function in required_dir_fd)
        ):
            raise TrustedPathError("当前 POSIX 运行时不支持安全 openat/O_NOFOLLOW 路径操作")
        trusted_anchor = Path(self._trusted_anchor or self.path.anchor or "/")
        try:
            self.path.relative_to(trusted_anchor)
        except ValueError as error:
            raise TrustedPathError("安全目录不属于可信 anchor") from error
        anchor = Path(self.path.anchor or "/")
        relative_parts = self.path.relative_to(anchor).parts
        flags = (
            os.O_RDONLY
            | int(getattr(os, "O_DIRECTORY", 0))
            | int(getattr(os, "O_NOFOLLOW", 0))
            | int(getattr(os, "O_CLOEXEC", 0))
        )
        descriptor = os.open(anchor, flags)
        self._posix_descriptors.append(descriptor)
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise TrustedPathError(f"安全路径祖先不是目录：{anchor}")
        for part in relative_parts:
            descriptor = os.open(part, flags, dir_fd=descriptor)
            self._posix_descriptors.append(descriptor)
            metadata = os.fstat(descriptor)
            if not stat.S_ISDIR(metadata.st_mode):
                raise TrustedPathError(f"安全路径祖先不是目录：{part}")
        if expected_identity is not None and self.identity != expected_identity:
            raise TrustedPathError("安全目录在锁定前发生变化")

    def _acquire_windows(self, expected_identity: tuple[int, int] | None) -> None:
        anchor = Path(self._trusted_anchor or self.path)
        try:
            relative_parts = self.path.relative_to(anchor).parts
        except ValueError as error:
            raise TrustedPathError("安全目录不属于可信 anchor") from error
        current = anchor
        candidates = [anchor]
        for part in relative_parts:
            current = current / part
            candidates.append(current)
        for candidate in candidates:
            handle = _windows_open_handle(
                candidate,
                access=_GENERIC_READ,
                creation=_OPEN_EXISTING,
                directory=True,
            )
            self._windows_handles.append(handle)
            _windows_assert_handle_path(handle, candidate, directory=True)
        if expected_identity is not None and self.identity != expected_identity:
            raise TrustedPathError("安全目录在锁定前发生变化")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        while self._posix_descriptors:
            try:
                os.close(self._posix_descriptors.pop())
            except OSError:
                pass
        while self._windows_handles:
            _windows_close_handle(self._windows_handles.pop())

    def __enter__(self) -> "TrustedDirectory":
        return self

    def __exit__(self, _type, _value, _traceback) -> None:
        self.close()

    def _child_path(self, name: str) -> Path:
        child = self.path / _component(name)
        if os.name == "nt" and str(child).startswith("\\\\?\\"):
            raise TrustedPathError("安全子路径不支持 Windows 扩展路径前缀")
        return child

    def _posix_final(self) -> int:
        if self._closed or not self._posix_descriptors:
            raise TrustedPathError("安全目录句柄已关闭")
        return self._posix_descriptors[-1]

    def _windows_final(self) -> int:
        if self._closed or not self._windows_handles:
            raise TrustedPathError("安全目录句柄已关闭")
        return self._windows_handles[-1]

    def open_file(self, name: str) -> int:
        child = self._child_path(name)
        if os.name == "nt":
            handle = _windows_open_handle(
                child,
                access=_GENERIC_READ,
                creation=_OPEN_EXISTING,
                directory=False,
            )
            try:
                _windows_assert_handle_path(handle, child, directory=False)
                descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | int(getattr(os, "O_BINARY", 0)))
            except BaseException:
                _windows_close_handle(handle)
                raise
        else:
            flags = os.O_RDONLY | int(getattr(os, "O_NOFOLLOW", 0)) | int(getattr(os, "O_CLOEXEC", 0))
            descriptor = os.open(name, flags, dir_fd=self._posix_final())
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or int(metadata.st_nlink) != 1:
            os.close(descriptor)
            raise TrustedPathError(f"安全路径不是 single-link 普通文件：{child}")
        return descriptor

    def create_file(self, name: str, *, mode: int = 0o600) -> int:
        child = self._child_path(name)
        if os.name == "nt":
            handle = _windows_open_handle(
                child,
                access=_GENERIC_READ | _GENERIC_WRITE,
                creation=_CREATE_NEW,
                directory=False,
                share=_FILE_SHARE_READ,
            )
            try:
                _windows_assert_handle_path(handle, child, directory=False)
                descriptor = msvcrt.open_osfhandle(
                    handle,
                    os.O_RDWR | int(getattr(os, "O_BINARY", 0)),
                )
            except BaseException:
                _windows_close_handle(handle)
                raise
        else:
            flags = (
                os.O_RDWR
                | os.O_CREAT
                | os.O_EXCL
                | int(getattr(os, "O_NOFOLLOW", 0))
                | int(getattr(os, "O_CLOEXEC", 0))
            )
            descriptor = os.open(name, flags, mode, dir_fd=self._posix_final())
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or int(metadata.st_nlink) != 1:
            self.discard_file(descriptor, name)
            raise TrustedPathError(f"无法创建 single-link 普通文件：{child}")
        return descriptor

    def create_directory(self, name: str, *, mode: int = 0o700) -> "TrustedDirectory":
        child = self._child_path(name)
        if os.name == "nt":
            try:
                child.mkdir(mode=mode)
            except OSError as error:
                raise TrustedPathError(f"无法在安全目录中创建子目录：{child}") from error
            metadata = child.lstat()
        else:
            os.mkdir(name, mode=mode, dir_fd=self._posix_final())
            metadata = os.stat(name, dir_fd=self._posix_final(), follow_symlinks=False)
        if not stat.S_ISDIR(metadata.st_mode):
            raise TrustedPathError(f"安全路径子项不是目录：{child}")
        return TrustedDirectory(
            child,
            expected_identity=_identity(metadata),
            trusted_anchor=self.path,
        )

    def list_names(self) -> list[str]:
        """List the bound directory, never a later object at the same lexical path."""

        if os.name == "nt":
            # Every Windows component through ``self.path`` is held without
            # FILE_SHARE_WRITE/DELETE, so the lexical directory cannot switch.
            return os.listdir(self.path)
        if os.listdir not in os.supports_fd:
            raise TrustedPathError("当前 POSIX 运行时不支持按目录句柄枚举")
        return os.listdir(self._posix_final())

    def _discard_identity(self, name: str, expected: tuple[int, int]) -> None:
        component = _component(name)
        if os.name == "nt":
            handle = _windows_open_handle(
                self._child_path(component),
                access=_GENERIC_READ | _DELETE,
                creation=_OPEN_EXISTING,
                directory=False,
            )
            try:
                _windows_assert_handle_path(handle, self._child_path(component), directory=False)
                if _windows_handle_identity(handle) != expected:
                    raise TrustedPathError("拒绝清理已被替换的安全文件路径")
                _windows_mark_delete(handle)
            finally:
                _windows_close_handle(handle)
            return
        descriptor = self.open_file(component)
        try:
            if _identity(os.fstat(descriptor)) != expected:
                raise TrustedPathError("拒绝清理已被替换的安全文件路径")
            self._discard_posix_descriptor(descriptor, component, expected)
        finally:
            os.close(descriptor)

    def _discard_posix_descriptor(
        self,
        descriptor: int,
        name: str,
        expected: tuple[int, int],
    ) -> None:
        """Unlink the lexical single-link file while its verified fd stays bound."""

        component = _component(name)
        bound = os.fstat(descriptor)
        if (
            _identity(bound) != expected
            or not stat.S_ISREG(bound.st_mode)
            or int(bound.st_nlink) != 1
        ):
            raise TrustedPathError("拒绝清理非 single-link 的安全文件")
        try:
            current = os.stat(component, dir_fd=self._posix_final(), follow_symlinks=False)
        except FileNotFoundError as error:
            if int(os.fstat(descriptor).st_nlink) == 0:
                return
            raise TrustedPathError("拒绝清理已移出安全目录的文件") from error
        if _identity(current) != expected or int(current.st_nlink) != 1:
            raise TrustedPathError("拒绝清理已被替换或硬链接的安全文件路径")
        os.unlink(component, dir_fd=self._posix_final())
        if int(os.fstat(descriptor).st_nlink) != 0:
            raise TrustedPathError("安全文件清理后仍存在外部硬链接或已被移出目录")

    def seal_file_read_only(self, descriptor: int, name: str) -> int:
        """Consume a created writer and return the same file sealed read-only.

        Windows keeps a no-delete bridge handle across the writer-to-reader
        transition. The bridge temporarily shares writes only so the final
        narrow reader can be opened without ever leaving a rename/delete gap;
        identity is rechecked before the bridge is released.
        """

        expected = _identity(os.fstat(descriptor))
        component = _component(name)
        if os.name != "nt":
            reader = -1
            try:
                flags = os.O_RDONLY | int(getattr(os, "O_NOFOLLOW", 0)) | int(getattr(os, "O_CLOEXEC", 0))
                reader = os.open(component, flags, dir_fd=self._posix_final())
                if _identity(os.fstat(reader)) != expected:
                    raise TrustedPathError("安全文件在封存期间被替换")
                os.close(descriptor)
                descriptor = -1
                result = reader
                reader = -1
                return result
            except BaseException:
                if reader >= 0:
                    os.close(reader)
                try:
                    if descriptor >= 0:
                        self.discard_file(descriptor, component)
                        descriptor = -1
                    else:
                        self._discard_identity(component, expected)
                except (OSError, TrustedPathError):
                    pass
                raise

        bridge = 0
        final_handle = 0
        try:
            child = self._child_path(component)
            bridge = _windows_open_handle(
                child,
                access=_GENERIC_READ,
                creation=_OPEN_EXISTING,
                directory=False,
                share=_FILE_SHARE_READ | _FILE_SHARE_WRITE,
            )
            _windows_assert_handle_path(bridge, child, directory=False)
            if _windows_handle_identity(bridge) != expected:
                raise TrustedPathError("安全文件在封存期间被替换")
            os.close(descriptor)
            descriptor = -1
            final_handle = _windows_open_handle(
                child,
                access=_GENERIC_READ,
                creation=_OPEN_EXISTING,
                directory=False,
                share=_FILE_SHARE_READ,
            )
            _windows_assert_handle_path(final_handle, child, directory=False)
            if _windows_handle_identity(final_handle) != expected:
                raise TrustedPathError("安全文件在封存期间被替换")
            _windows_close_handle(bridge)
            bridge = 0
            descriptor = msvcrt.open_osfhandle(
                final_handle,
                os.O_RDONLY | int(getattr(os, "O_BINARY", 0)),
            )
            final_handle = 0
            if _identity(os.fstat(descriptor)) != expected:
                raise TrustedPathError("安全文件在封存期间被替换")
            result = descriptor
            descriptor = -1
            return result
        except BaseException:
            _windows_close_handle(final_handle)
            final_handle = 0
            _windows_close_handle(bridge)
            bridge = 0
            try:
                if descriptor >= 0:
                    self.discard_file(descriptor, component)
                    descriptor = -1
                else:
                    self._discard_identity(component, expected)
            except (OSError, TrustedPathError):
                pass
            raise
        finally:
            _windows_close_handle(final_handle)
            _windows_close_handle(bridge)

    def discard_file(self, descriptor: int, name: str) -> None:
        """Delete the bound file and consume ``descriptor`` without path-only cleanup."""

        try:
            expected = _identity(os.fstat(descriptor))
            if os.name == "nt":
                os.close(descriptor)
                descriptor = -1
                try:
                    self._discard_identity(name, expected)
                except FileNotFoundError:
                    return
            else:
                self._discard_posix_descriptor(descriptor, name, expected)
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def remove_directory(self, name: str, child: "TrustedDirectory") -> None:
        component = _component(name)
        expected = child.identity
        if os.name == "nt":
            child_path = child.path
            if expected != _identity(child_path.lstat()):
                raise TrustedPathError("拒绝清理已被替换的安全目录")
            child.close()
            handle = _windows_open_handle(
                child_path,
                access=_GENERIC_READ | _DELETE,
                creation=_OPEN_EXISTING,
                directory=True,
            )
            try:
                _windows_assert_handle_path(handle, child_path, directory=True)
                if _windows_handle_identity(handle) != expected:
                    raise TrustedPathError("拒绝清理已被替换的安全目录")
                _windows_mark_delete(handle)
            finally:
                _windows_close_handle(handle)
            return
        if child.list_names():
            raise TrustedPathError("拒绝清理仍含子项的安全目录")
        current = os.stat(component, dir_fd=self._posix_final(), follow_symlinks=False)
        if _identity(current) != expected:
            raise TrustedPathError("拒绝清理已被替换的安全目录")
        try:
            os.rmdir(component, dir_fd=self._posix_final())
        except FileNotFoundError as error:
            if int(os.fstat(child._posix_final()).st_nlink) != 0:
                raise TrustedPathError("拒绝清理已移出安全父目录的子目录") from error
        if int(os.fstat(child._posix_final()).st_nlink) != 0:
            raise TrustedPathError("安全目录清理时 lexical 子项已被替换")
        child.close()


@contextmanager
def trusted_directory(
    path: Path,
    *,
    expected_identity: tuple[int, int] | None = None,
    trusted_anchor: Path | None = None,
) -> Iterator[TrustedDirectory]:
    directory = TrustedDirectory(
        path,
        expected_identity=expected_identity,
        trusted_anchor=trusted_anchor,
    )
    try:
        yield directory
    finally:
        directory.close()
