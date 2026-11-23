import os
import sys
import threading

import clr

ROOT_DIR = os.path.dirname(os.path.realpath(__file__))
DLL_DIR = os.path.join(ROOT_DIR, 'gtautil')
sys.path.append(DLL_DIR)
clr.AddReference(os.path.join(DLL_DIR, 'RPFUtilsLib.dll'))
from RpfUtilsLib import RpfUtils

# CodeWalker mutates shared game keys and name indexes during import.
_import_lock = threading.Lock()


def get_inner_path(input_path: str, rpf_path: str) -> str:
    rpf_name = os.path.basename(rpf_path).casefold()
    if rpf_name == 'update2.rpf':
        rpf_name = 'update.rpf'
    parts = os.path.normpath(input_path).split(os.sep)
    try:
        index = [part.casefold() for part in parts].index(rpf_name)
    except ValueError as exc:
        raise ValueError(f"模组路径中找不到对应归档 {rpf_name}：{input_path}") from exc

    remaining = parts[index + 1:]
    if os.path.isfile(input_path):
        remaining = remaining[:-1]
    if remaining and remaining[-1].casefold() == 'enhanced':
        remaining = remaining[:-1]
    return os.sep.join(remaining)


def has_rpf_directory(input_dir: str, rpf_path: str, is_gen9: bool, gta_folder: str) -> bool:
    inner_path = get_inner_path(input_dir, rpf_path)
    try:
        with _import_lock:
            return RpfUtils.ContainsDirectory(rpf_path, inner_path, gta_folder, is_gen9)
    except Exception as exc:
        reason = getattr(exc, 'Message', None) or str(exc)
        raise RuntimeError(f'读取 {rpf_path} 失败：{reason}') from exc


def import2rpf(input_dir: str, rpf_path: str, is_gen9: bool, gta_folder: str, *,
               check_cancelled=None) -> str:
    if check_cancelled is not None:
        check_cancelled()
    inner_path = get_inner_path(input_dir, rpf_path)
    with os.scandir(input_dir) as entries:
        files = sorted(entry.path for entry in entries if entry.is_file())
    if not files:
        raise ValueError(f'没有可导入的文件：{input_dir}')

    with _import_lock:
        if check_cancelled is not None:
            check_cancelled()
        try:
            logs = list(RpfUtils.ImportFilesToRpf(rpf_path, inner_path, gta_folder, is_gen9, files))
        except Exception as exc:
            reason = getattr(exc, 'Message', None) or str(exc)
            raise RuntimeError(f'导入 {input_dir} 失败：{reason}') from exc
    imported = sum(log.startswith('Imported ') for log in logs)
    if imported != len(files):
        errors = [log for log in logs if not log.startswith(('[Status]', 'Imported '))]
        detail = '\n'.join(errors)
        raise RuntimeError(f'RPF 导入未完成（{imported}/{len(files)}）\n{detail}')
    return '\n'.join(logs)
